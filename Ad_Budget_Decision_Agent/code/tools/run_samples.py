"""Full pipeline on the 37 samples: allocation check vs worked plans + judgment stats.

Usage: python3 code/tools/run_samples.py [--no-judge]
"""
import collections
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.data import load_dataset  # noqa: E402
from agent.judge import make_judge  # noqa: E402
from agent.llm import GeminiClient  # noqa: E402
from agent.output import to_csv  # noqa: E402
from agent.pipeline import TRACE_DIR, run  # noqa: E402


def alloc_key(rows):
    return sorted((a["ad_variant_id"], a["scope"]["scope_id"], float(a["allocation_usd"])) for a in rows)


ds = load_dataset()
ids = sorted(ds.sample_outputs)
client = GeminiClient(enabled="--cache-only" not in sys.argv)  # --cache-only: a cache miss never calls
refresh = set(sys.argv[sys.argv.index("--refresh") + 1].split(",")) if "--refresh" in sys.argv else set()
judge = None if "--no-judge" in sys.argv else make_judge(ds, client, refresh=refresh)
rows = run(ds, ids, client, judge=judge)
ok, stats = 0, collections.Counter()
for r in rows:
    o = ds.sample_outputs[r["case_id"]]
    match = alloc_key(r["allocations_json"]) == alloc_key(json.loads(o["allocations_json"])) and \
        abs(r["unallocated_budget_usd"] - float(o["unallocated_budget_usd"])) < 0.01
    ok += match
    t = json.loads((TRACE_DIR / f"{r['case_id']}.json").read_text())
    j = t["judgment"] or {}
    stats["judged"] += bool(t["judgment"])
    stats["with_media"] += bool(j.get("media"))
    stats["rationale_from_ai"] += bool(j.get("rationale"))
    stats["creative_recs"] += len(r["creative_recommendations_json"])
    stats["proposed_tests"] += sum(c["status"] == "proposed" for c in r["comparisons_json"])
    stats["analyzed"] += sum(c["status"] == "analyzed" for c in r["comparisons_json"])
    stats["judgment_validation_errors"] += len(j.get("errors", []))
    if not match:
        print("ALLOCATION DIFF", r["case_id"])
    for e in j.get("errors", []):
        print(f"  {r['case_id']} validation: {e}")
out = Path(__file__).resolve().parents[1] / "evaluation" / "sample_output_run.csv"
out.write_text(to_csv(rows), encoding="utf-8")
print(f"allocations {ok}/{len(rows)}", dict(stats))

"""Generate output.csv for every scored request in dataset/marketing_requests.csv.

    python3 code/main.py                 # AI path with cache (key from GEMINI_API_KEY or .env)
    python3 code/main.py --no-ai         # rules-only fallback for every row, no calls
    python3 code/main.py --limit 20      # first 20 scored cases (writes to code/evaluation/partial_output.csv)

The run writes output.csv at the repository root only if the schema check passes:
exact header, one row per scored case_id in input order, every *_json cell a compact
JSON array of objects, UTF-8 with LF line endings. It also writes one trace per case
to code/traces/scored/ and a run summary to code/evaluation/run_summary.json.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from agent.data import load_dataset  # noqa: E402
from agent.judge import make_judge  # noqa: E402
from agent.llm import CACHE_DIR, GeminiClient  # noqa: E402
from agent.output import COLUMNS, to_csv  # noqa: E402
from agent.pipeline import SCORED_TRACE_DIR, run  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
CODE = ROOT / "code"


def refresh_ids(spec: str) -> set[str]:
    if spec.startswith("@"):
        return {ln.strip() for ln in Path(spec[1:]).read_text().splitlines() if ln.strip()}
    return {c.strip() for c in spec.split(",") if c.strip()}


def schema_errors(text: str, expected_ids: list[str]) -> list[str]:
    errs: list[str] = []
    try:
        text.encode("utf-8")
    except UnicodeEncodeError as e:
        errs.append(f"not UTF-8 encodable: {e}")
    if "\r" in text:
        errs.append("contains CR characters (must be LF only)")
    if not text.endswith("\n"):
        errs.append("does not end with LF")
    rows = list(csv.reader(io.StringIO(text)))
    if not rows or rows[0] != COLUMNS:
        errs.append(f"header mismatch: {rows[0] if rows else None}")
        return errs
    body = rows[1:]
    if len(body) != len(expected_ids):
        errs.append(f"{len(body)} rows, expected {len(expected_ids)}")
    ids = [r[0] for r in body]
    if ids != expected_ids:
        dup = [k for k, n in Counter(ids).items() if n > 1]
        errs.append(f"case_id coverage/order mismatch: missing={sorted(set(expected_ids) - set(ids))[:5]} "
                    f"extra={sorted(set(ids) - set(expected_ids))[:5]} duplicates={dup[:5]}")
    for r in body:
        if len(r) != len(COLUMNS):
            errs.append(f"{r[0]}: {len(r)} fields")
            continue
        cell = dict(zip(COLUMNS, r))
        try:
            float(cell["unallocated_budget_usd"])
        except ValueError:
            errs.append(f"{r[0]}: unallocated_budget_usd not a number")
        if not cell["rationale"].strip():
            errs.append(f"{r[0]}: empty rationale")
        for c in COLUMNS:
            if not c.endswith("_json"):
                continue
            try:
                v = json.loads(cell[c])
            except json.JSONDecodeError:
                errs.append(f"{r[0]}.{c}: invalid JSON")
                continue
            if not isinstance(v, list) or not all(isinstance(x, dict) for x in v):
                errs.append(f"{r[0]}.{c}: not an array of objects")
            if json.dumps(v, ensure_ascii=False, separators=(",", ":")) != cell[c]:
                errs.append(f"{r[0]}.{c}: not compact JSON")
    return errs


def budget_warnings(rows: list[dict], ds) -> list[str]:
    out = []
    for r in rows:
        req = ds.requests[r["case_id"]]
        spent = sum(a["allocation_usd"] for a in r["allocations_json"])
        if abs(spent + r["unallocated_budget_usd"] - req.budget_usd) > 0.011:
            out.append(f"{r['case_id']}: allocations {spent} + unallocated {r['unallocated_budget_usd']} != budget {req.budget_usd}")
    return out


def summarize(rows: list[dict], calls_before: int) -> dict:
    s: Counter = Counter()
    tokens: Counter = Counter()
    retry: list[str] = []
    for r in rows:
        t = json.loads((SCORED_TRACE_DIR / f"{r['case_id']}.json").read_text(encoding="utf-8"))
        p, j = t["parsed"], t["judgment"]
        s[f"parse_{p['source']}"] += 1
        s["mode_overridden_by_rule"] += bool(p["overridden"])
        s["judgment_ai" if j else "judgment_template"] += 1
        if j:
            s["rationale_ai" if j.get("rationale") else "rationale_template"] += 1
            s["with_media"] += bool(j.get("media"))
            s["template_tests_after_check"] += sum(1 for e in j.get("errors", []) if "replaced by single-ad template" in e)
            if any("required test missing" in e for e in j.get("errors", [])):
                s["required_test_missing_template"] += 1
                retry.append(r["case_id"])
            s["creative_recs_dropped_visual_or_timestamp"] += sum(
                1 for e in j.get("errors", []) if "visual claim" in e or "match no video segment" in e)
        full_ai = p["source"] == "ai" and j is not None and bool(j.get("rationale"))
        s["row_full_ai_path" if full_ai else ("row_partial_ai" if (p["source"] == "ai" or j) else "row_rules_only")] += 1
        for usage in [p.get("usage"), (j or {}).get("usage")] + [a.get("usage") for a in t["arms"].values()]:
            for k, v in ((usage or {}).get("share") or {}).items():
                if isinstance(v, (int, float)):
                    tokens[k] += v
    calls = [json.loads(line) for line in (CACHE_DIR / "calls.jsonl").read_text().splitlines()[calls_before:]] \
        if (CACHE_DIR / "calls.jsonl").exists() else []
    return {"rows": len(rows), "paths": dict(s), "ai_retry_cases_required_test": retry,
            "new_calls_this_run": len(calls),
            "new_call_tokens": {k: sum(c.get(k) or 0 for c in calls)
                                for k in ("prompt_tokens", "output_tokens", "thoughts_tokens", "total_tokens")},
            "new_calls_by_step": dict(Counter(c["tag"].split(":")[0] for c in calls)),
            "attributed_tokens_all_cached_calls": {k: round(v) for k, v in tokens.items()}}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-ai", action="store_true")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--refresh", default="",
                    help="comma-separated case_ids, or @file with one per line: ask the AI judgment again for "
                         "these cases with the current prompt even if a cached answer exists")
    ap.add_argument("--cache-only", action="store_true",
                    help="use cached model answers only; a cache miss falls back to rules, never a call")
    args = ap.parse_args()

    ds = load_dataset()
    scored = [cid for cid, r in ds.requests.items() if not r.is_sample]
    ids = scored[: args.limit] if args.limit else scored
    client = None if args.no_ai else GeminiClient(enabled=not args.cache_only)
    calls_log = CACHE_DIR / "calls.jsonl"
    calls_before = len(calls_log.read_text().splitlines()) if calls_log.exists() else 0
    t0 = time.time()
    rows = run(ds, ids, client, judge=make_judge(ds, client, refresh=refresh_ids(args.refresh)), trace_dir=SCORED_TRACE_DIR)
    text = to_csv(rows)
    errs = schema_errors(text, ids)
    if errs:
        print("SCHEMA CHECK FAILED; output not written:", *errs[:20], sep="\n  ")
        return 1
    for w in budget_warnings(rows, ds):
        print("budget warning:", w)
    out = ROOT / "output.csv" if not args.limit else CODE / "evaluation" / "partial_output.csv"
    out.write_bytes(text.encode("utf-8"))
    summary = summarize(rows, calls_before)
    summary.update({"output": str(out.relative_to(ROOT)), "seconds": round(time.time() - t0),
                    "model": client.model if client else None,
                    "pacer_wait_seconds": round(client.pacer.waited) if client else 0})
    (CODE / "evaluation" / "run_summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    print(f"schema check passed: {len(rows)} rows, header ok, compact JSON, UTF-8, LF -> {out.relative_to(ROOT)}")
    print(json.dumps(summary, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())

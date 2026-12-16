"""Second-opinion judge (gemini-3.8-flash) on the 10 held-out samples.

    python3 code/tools/judge_holdout.py            # dry run: no calls, prints the plan and token estimates
    ALLOW_JUDGE_MODEL=1 python3 code/tools/judge_holdout.py --go   # makes at most 10 calls (1 per case)

The judge sees, per case: the request, the exact evidence summary the agent used,
the agent's output row and the worked sample plan. Python has already compared the
allocations, so the judge grades the text: evidence use, reasoning (metrics,
creative claims, test design, cost and timing) and decision, plus closeness to the
worked plan on creatives, tests and rationale. Answers are cached under
code/cache/holdout_judge/, written to code/evaluation/holdout_judge.md, and never
change output.csv.
"""
import argparse
import csv
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CODE = ROOT / "code"
sys.path.insert(0, str(CODE))

from agent.llm import JUDGE_MODEL, estimate_tokens  # noqa: E402

NAMESPACE = "holdout_judge"
JUDGE_VERSION = "holdout-judge-v1"
MAX_CALLS = 10          # of the 20/day; the other 10 stay free for retries

# Stratified by question type (decided 2026-12-13, before any judge call):
HOLDOUT = {
    "case_01": "completed A/B + proposed test with timestamp + creative",
    "case_32": "completed A/B with element-credit claim + follow-up test",
    "case_34": "creative edit with video timestamp + proposed test",
    "case_33": "peer benchmark + creative edit + proposed test",
    "case_636": "test slot: per-arm cost, room above the minimum",
    "case_03": "max_confirmed_outcomes objective + forecast",
    "case_12": "net_value objective (gross minus spend)",
    "case_22": "peer benchmark with a comparison",
    "case_08": "cost_per_outcome with forecast",
    "case_15": "cost_per_outcome with a comparison question",
}

SYSTEM = """You are an independent reviewer of marketing budget plans. You get one client request, the evidence
summary the planner used, the planner's output row, and a worked reference plan written by an expert.
Allocation amounts were already compared by code; the result is given as "allocation_match". Do not recompute.
Grade three areas, each "pass", "warn" or "fail", with a one- or two-sentence reason that names the record or field:
- evidence: right scopes and records, nothing after the cutoff, the citations support the claims;
- reasoning: metrics and comparisons read correctly; creative claims follow from the ad copy, frames or segment data;
  any proposed test answers the client's question, varies one element, holds the rest fixed, has a decision rule on
  the primary and secondary metric, and states cost and timing when the request gives them;
- decision: the plan follows the objective, budget, eligibility and the secondary limit, and explains what is not funded.
Then score closeness to the reference: creative (0-2), tests (0-2), rationale (0-2), where 2 = same substance,
1 = partly, 0 = missing or contradicting; use 2 when neither has content in that area.
Return JSON: {"case_id", "evidence": {"verdict", "reason"}, "reasoning": {"verdict", "reason"},
"decision": {"verdict", "reason"}, "vs_reference": {"creative", "tests", "rationale", "notes"}, "overall": "pass"|"warn"|"fail"}"""


def payloads():
    from agent.arms import assign_arms
    from agent.asof import build_case_view
    from agent.data import load_dataset
    from agent.judge import case_payload
    from agent.output import proposed_test_costs
    from agent.parser import parse_cases
    from agent.plan import plan
    ds = load_dataset()
    ours = {r["case_id"]: r for r in csv.DictReader(open(CODE / "evaluation" / "sample_output_run.csv", encoding="utf-8"))}
    views = [build_case_view(ds, c) for c in HOLDOUT]
    from agent.llm import GeminiClient
    cache_only = GeminiClient(enabled=False)   # Flash-Lite answers from the cache; a miss raises, no call is made
    parsed = parse_cases(views, cache_only, log=print)
    arms = assign_arms(views, cache_only, log=print)
    out = {}
    for v in views:
        cid = v.request.case_id
        res = plan(v, parsed[cid].inputs)
        ev = case_payload(ds, v, parsed[cid], res, arms, proposed_test_costs(parsed[cid], res.unallocated))
        ref = ds.sample_outputs[cid]
        key = lambda s: sorted((a["ad_variant_id"], a["scope"]["scope_id"], float(a["allocation_usd"])) for a in json.loads(s))  # noqa: E731
        match = key(ours[cid]["allocations_json"]) == key(ref["allocations_json"]) and \
            abs(float(ours[cid]["unallocated_budget_usd"]) - float(ref["unallocated_budget_usd"])) < 0.01
        out[cid] = {"case_id": cid, "type": HOLDOUT[cid], "allocation_match": match,
                    "evidence_summary": ev,
                    "planner_output": {k: (json.loads(x) if k.endswith("_json") else x) for k, x in ours[cid].items()},
                    "reference_plan": {k: (json.loads(x) if k.endswith("_json") else x) for k, x in ref.items()}}
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--go", action="store_true", help="make the judge calls (needs ALLOW_JUDGE_MODEL=1)")
    args = ap.parse_args()
    ps = payloads()
    est = {c: estimate_tokens(SYSTEM, json.dumps(p, ensure_ascii=False), 0) for c, p in ps.items()}
    print(f"judge model {JUDGE_MODEL}; {len(ps)} cases, 1 per call, at most {MAX_CALLS} calls (4/min pacing)")
    for c, p in ps.items():
        print(f"  {c:9s} est {est[c]:>6,} tokens  allocation_match={p['allocation_match']}  {p['type']}")
    tot = sum(est.values())
    print(f"  total est {tot:,} tokens; at paid prices about ${tot / 1e6 * 0.75 + len(ps) * 2000 / 1e6 * 3.75:.2f} "
          "(input $0.75/M, output $3.75/M; free tier = $0)")
    if not args.go:
        print("dry run: no calls made. Re-run with ALLOW_JUDGE_MODEL=1 and --go to judge.")
        return
    if not os.environ.get("ALLOW_JUDGE_MODEL"):
        sys.exit("refusing: set ALLOW_JUDGE_MODEL=1")
    from agent.llm import GeminiClient, LLMError, read_cache, stable_hash, write_cache
    client = GeminiClient(model=JUDGE_MODEL)
    results, calls = {}, 0
    for c, p in ps.items():
        h = stable_hash({"v": JUDGE_VERSION, "system": SYSTEM, "p": p, "model": JUDGE_MODEL})
        hit = read_cache(NAMESPACE, c, h)
        if hit:
            results[c] = hit["response"]
            continue
        if calls >= MAX_CALLS:
            break
        try:
            calls += 1
            resp, usage, call_id = client.generate_json(SYSTEM, json.dumps(p, ensure_ascii=False), tag=f"{NAMESPACE}:{c}")
        except LLMError as e:
            print(f"{c}: {e}")
            continue
        write_cache(NAMESPACE, c, {"case_id": c, "model": JUDGE_MODEL, "input_hash": h, "response": resp,
                                   "usage": {"call_id": call_id, "call_totals": usage.__dict__}})
        results[c] = resp
    md = ["# Held-out sample review (gemini-3.8-flash judge)", "",
          "Second opinion on 10 held-out samples. These samples were seen during development, so this is "
          "a check on text quality, not an unbiased score.", "",
          "| Case | Type | Alloc match | Evidence | Reasoning | Decision | Creative | Tests | Rationale | Overall |",
          "| --- | --- | --- | --- | --- | --- | ---: | ---: | ---: | --- |"]
    for c, p in ps.items():
        r = results.get(c)
        if not r:
            md.append(f"| {c} | {p['type']} | {p['allocation_match']} | not judged | | | | | | |")
            continue
        vr = r.get("vs_reference", {})
        md.append(f"| {c} | {p['type']} | {p['allocation_match']} | {r['evidence']['verdict']} | "
                  f"{r['reasoning']['verdict']} | {r['decision']['verdict']} | {vr.get('creative')} | "
                  f"{vr.get('tests')} | {vr.get('rationale')} | {r.get('overall')} |")
    md.append("")
    for c, r in results.items():
        md += [f"## {c}", "", *[f"- {k}: {r[k]['verdict']}. {r[k]['reason']}" for k in ("evidence", "reasoning", "decision")],
               f"- vs reference: {r.get('vs_reference', {}).get('notes', '')}", ""]
    (CODE / "evaluation" / "holdout_judge.md").write_text("\n".join(md), encoding="utf-8")
    print(f"{calls} judge calls made; wrote code/evaluation/holdout_judge.md")


if __name__ == "__main__":
    main()

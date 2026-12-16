"""Compare sample allocations: core (no rules) vs rules-only parse vs AI parse.

Usage: python3 code/tools/compare_samples.py [--no-ai]
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.asof import build_case_view  # noqa: E402
from agent.data import load_dataset  # noqa: E402
from agent.llm import GeminiClient, LLMError  # noqa: E402
from agent.parser import parse_cases, rule_parse  # noqa: E402
from agent.plan import PlanInputs, plan  # noqa: E402


def key(p):
    return sorted((a.ad_id, a.scope_id, a.amount_usd) for a in p.allocations), round(p.unallocated, 2)


def expected(o):
    return (sorted((a["ad_variant_id"], a["scope"]["scope_id"], float(a["allocation_usd"]))
                   for a in json.loads(o["allocations_json"])), round(float(o["unallocated_budget_usd"]), 2))


def main():
    ds = load_dataset()
    ids = sorted(ds.sample_outputs)
    views = [build_case_view(ds, c) for c in ids]
    client = None
    if "--no-ai" not in sys.argv:
        try:
            client = GeminiClient()
        except LLMError as e:
            print(f"AI disabled: {e}")
    ai = parse_cases(views, client)

    score = {"core": 0, "rules": 0, "ai": 0}
    for v in views:
        cid = v.request.case_id
        exp = expected(ds.sample_outputs[cid])
        results = {"core": key(plan(v, PlanInputs())),
                   "rules": key(plan(v, rule_parse(v).inputs)),
                   "ai": key(plan(v, ai[cid].inputs))}
        for k, r in results.items():
            score[k] += r == exp
        pr = ai[cid]
        if results["ai"] != exp or pr.errors:
            print(f"{cid} [{pr.source}] ai={'OK' if results['ai'] == exp else 'DIFF'}")
            if results["ai"] != exp:
                print(f"   expected {exp}\n   ai got   {results['ai']}")
                print(f"   ai rules: closed={pr.inputs.rules.closed_scope_ids} min={pr.inputs.rules.min_confirmed_outcomes} "
                      f"mode={pr.inputs.mode} blocks={pr.inputs.blocks}")
            for e in pr.errors:
                print(f"   validation: {e}")
    n = len(views)
    src = sum(1 for c in ids if ai[c].source == "ai")
    print(f"\nsamples: {n}  ai-parsed: {src}  rules-only fallback: {n - src}")
    for k, s in score.items():
        print(f"{k:>5}: {s}/{n}")


if __name__ == "__main__":
    main()

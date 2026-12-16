"""AI vs rules-only parse on cases whose question or limit notes mention blocks/reservations.

Usage: python3 code/tools/check_blocks.py [case_id ...]
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.asof import build_case_view  # noqa: E402
from agent.data import load_dataset  # noqa: E402
from agent.llm import GeminiClient, LLMError  # noqa: E402
from agent.parser import parse_cases, rule_parse  # noqa: E402
from agent.plan import plan  # noqa: E402

SIG = re.compile(r"block|reservation|indivisible|full \$[\d.]+ booking|full-budget", re.I)


def blocks_str(inputs):
    if inputs.mode != "block":
        return "fill_to_caps"
    return f"block(max {inputs.max_blocks}): " + ", ".join(
        f"{b.ad_id}@{b.scope_id} ${b.price:g} c={b.contribution}" for b in sorted(inputs.blocks, key=lambda b: (b.scope_id, b.ad_id)))


def main():
    ds = load_dataset()
    ids = sys.argv[1:] or [c for c, r in ds.requests.items() if not r.is_sample and (
        SIG.search(r.question) or any(SIG.search(lv.row["reason"]) for lv in build_case_view(ds, c).limits))]
    views = [build_case_view(ds, c) for c in ids]
    try:
        client = GeminiClient()
    except LLMError as e:
        print(f"AI disabled: {e}")
        client = None
    ai = parse_cases(views, client)
    agree = 0
    for v in views:
        cid = v.request.case_id
        rp, ap = rule_parse(v), ai[cid]
        same = blocks_str(rp.inputs) == blocks_str(ap.inputs)
        agree += same
        pa = plan(v, ap.inputs)
        alloc = [(a.ad_id, a.scope_id, a.amount_usd) for a in pa.allocations]
        print(f"{cid} [{ap.source}] {v.request.objective} {'AGREE' if same else 'DIFFER'}")
        print(f"   rules: {blocks_str(rp.inputs)}")
        if not same:
            print(f"   ai:    {blocks_str(ap.inputs)}")
        print(f"   ai plan: {alloc} unallocated {pa.unallocated}")
        for e in ap.errors:
            if not e.startswith("note: AI mode"):
                print(f"   validation: {e}")
    print(f"\nblock-signal cases: {len(views)}  ai/rules mode+offers agree: {agree}")


if __name__ == "__main__":
    main()

"""Run AI arm assignment on every case with a multi-delivery A/B arm and print decisions."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.arms import arm_results, assign_arms, needs_ai  # noqa: E402
from agent.asof import build_case_view  # noqa: E402
from agent.data import load_dataset  # noqa: E402
from agent.llm import GeminiClient  # noqa: E402

ds = load_dataset()
views = [v for v in (build_case_view(ds, c) for c in ds.requests) if any(needs_ai(r) for r in v.ab_tests.values())]
dec = assign_arms(views, GeminiClient())
for v in views:
    for cid, rows in v.ab_tests.items():
        if not needs_ai(rows):
            continue
        d = dec[(v.request.case_id, cid)]
        print(f"{v.request.case_id} {cid} [{d.source}] status={d.result_status} credit={d.element_credit_allowed}")
        print(f"   include={d.include} exclude={ {k: r[:70] for k, r in d.exclude.items()} }")
        for e in d.errors:
            print(f"   validation: {e}")
        for a in arm_results(v, d):
            print(f"   {a.arm_id}: {a.delivery_ids} spend={a.spend_usd:.2f} out={a.outcomes} ({a.outcome_status}) "
                  f"sec={a.sec_numerator}/{a.sec_denominator} meets={a.meets_limit} cpo={a.cost_per_outcome and round(a.cost_per_outcome, 2)}")
print(len(views), "cases")

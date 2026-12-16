import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.arms import arm_results, assign_arms, pooled_deliveries, validate  # noqa: E402
from agent.asof import build_case_view  # noqa: E402
from agent.data import load_dataset  # noqa: E402
from agent.plan import PlanInputs, plan  # noqa: E402

DS = load_dataset()
V = build_case_view(DS, "case_412")
GOOD = {"comparison_id": "ab-test_412", "result_status": "valid", "element_credit_allowed": True,
        "arms": [{"arm_id": "arm_01", "include": ["delivery_535"], "exclude": []},
                 {"arm_id": "arm_02", "include": ["delivery_536", "delivery_537"], "exclude": []}]}


class Validate(unittest.TestCase):
    def test_good(self):
        d = validate(V, "ab-test_412", GOOD)
        self.assertEqual((d.source, d.result_status, d.errors), ("ai", "valid", []))
        r = {a.arm_id: a for a in arm_results(V, d)}
        self.assertEqual((r["arm_02"].outcomes, round(r["arm_02"].spend_usd, 2)), (192, 880.16))

    def test_cannot_move_delivery_to_other_arm(self):
        bad = {**GOOD, "arms": [{"arm_id": "arm_01", "include": ["delivery_535", "delivery_536"]},
                                {"arm_id": "arm_02", "include": ["delivery_537"]}]}
        d = validate(V, "ab-test_412", bad)
        self.assertEqual(d.source, "unassigned")

    def test_missing_delivery_is_unassigned(self):
        bad = {**GOOD, "arms": [GOOD["arms"][0], {"arm_id": "arm_02", "include": ["delivery_536"]}]}
        self.assertEqual(validate(V, "ab-test_412", bad).source, "unassigned")

    def test_excluded_refill_not_summed(self):
        v = build_case_view(DS, "case_219")
        raw = {"result_status": "invalid", "element_credit_allowed": True,
               "arms": [{"arm_id": "arm_01", "include": ["delivery_539"]},
                        {"arm_id": "arm_02", "include": ["delivery_540"],
                         "exclude": [{"delivery_id": "delivery_541", "reason": "refill"}]}]}
        d = validate(v, "ab-test_219", raw)
        self.assertFalse(d.element_credit_allowed)          # credit needs a valid result
        self.assertEqual({a.arm_id: a.delivery_ids for a in arm_results(v, d)}["arm_02"], ["delivery_540"])


class FundingUsesAssignment(unittest.TestCase):
    def test_unassigned_blocked_assigned_fundable(self):
        no_ai = assign_arms([V], client=None)
        self.assertEqual(no_ai[("case_412", "ab-test_412")].source, "unassigned")
        self.assertEqual(pooled_deliveries(V, no_ai), {})
        d = {("case_412", "ab-test_412"): validate(V, "ab-test_412", GOOD)}
        pool = pooled_deliveries(V, d)
        self.assertEqual(pool[("scope_135", "ad_146")], ["delivery_536", "delivery_537"])
        row = next(r for r in plan(V, PlanInputs(pooled_deliveries=pool)).rows
                   if (r.metrics.scope_id, r.metrics.ad_id) == ("scope_135", "ad_146"))
        self.assertEqual(row.pooling, "ai_assigned")


if __name__ == "__main__":
    unittest.main()

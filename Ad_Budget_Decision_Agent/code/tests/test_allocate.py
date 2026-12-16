import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.allocate import Block, Candidate, book_blocks, fill_to_caps  # noqa: E402
from agent.asof import build_case_view  # noqa: E402
from agent.data import load_dataset  # noqa: E402
from agent.metrics import ExtraRules, compute_metrics, funding_gate, meets  # noqa: E402
from agent.netvalue import (block_net, contribution_from_limit_note,  # noqa: E402
                            contributions_from_question, observed_net, project_outcomes)
from agent.plan import BlockOffer, PlanInputs, plan  # noqa: E402

DS = load_dataset()


class FillToCaps(unittest.TestCase):
    def test_best_first_then_next_within_scope(self):
        # case_16 shape: ad A capped at $30 by an ad limit, B fills the rest of the scope.
        c = [Candidate("A", "s1", 3.0, ad_room=30), Candidate("B", "s1", 4.0), Candidate("B", "s2", 5.0)]
        allocs, left = fill_to_caps(c, {"s1": 75, "s2": 89}, 200, "cost_per_outcome")
        self.assertEqual([(a.ad_id, a.scope_id, a.amount_usd) for a in allocs],
                         [("A", "s1", 30), ("B", "s1", 45), ("B", "s2", 89)])
        self.assertEqual(left, 36)

    def test_budget_runs_out_partial_last(self):
        c = [Candidate("A", "s1", 2.0), Candidate("A", "s2", 3.0)]
        allocs, left = fill_to_caps(c, {"s1": 103, "s2": 77}, 177, "cost_per_outcome")
        self.assertEqual([a.amount_usd for a in allocs], [103, 74])
        self.assertEqual(left, 0)

    def test_uncapped_scope_limited_by_budget_and_ad_limit(self):  # decision D
        allocs, left = fill_to_caps([Candidate("A", "s1", 2.0, ad_room=62)], {"s1": None}, 145, "cost_per_outcome")
        self.assertEqual(allocs[0].amount_usd, 62)
        allocs, left = fill_to_caps([Candidate("A", "s1", 2.0)], {"s1": None}, 145, "cost_per_outcome")
        self.assertEqual((allocs[0].amount_usd, left), (145, 0))

    def test_higher_is_better_objectives(self):
        c = [Candidate("A", "s1", 10), Candidate("B", "s1", 14)]
        allocs, _ = fill_to_caps(c, {"s1": 50}, 50, "max_confirmed_outcomes")
        self.assertEqual(allocs[0].ad_id, "B")

    def test_budget_always_reconciles(self):
        c = [Candidate("A", "s1", 1.0, ad_room=33.33), Candidate("B", "s2", 2.0)]
        allocs, left = fill_to_caps(c, {"s1": 100, "s2": 50}, 100.0, "cost_per_outcome")
        self.assertAlmostEqual(sum(a.amount_usd for a in allocs) + left, 100.0, places=6)


class Blocks(unittest.TestCase):
    def test_all_or_nothing_never_partial(self):
        allocs, left = book_blocks([Block("A", "s1", 131, 20), Block("B", "s1", 62, 10)],
                                   100, "max_confirmed_outcomes")
        self.assertEqual([a.ad_id for a in allocs], ["B"])
        self.assertEqual(left, 38)

    def test_at_most_one_alternative(self):
        allocs, left = book_blocks([Block("A", "s1", 60, 9), Block("B", "s2", 60, 8)],
                                   135, "max_confirmed_outcomes", max_blocks=1)
        self.assertEqual(len(allocs), 1)
        self.assertEqual(left, 75)

    def test_net_value_never_funds_non_positive(self):
        allocs, left = book_blocks([Block("A", "s1", 135, -4.5), Block("B", "s1", 135, 0.0)], 135, "net_value")
        self.assertEqual((allocs, left), ([], 135))

    def test_net_value_picks_highest_net(self):
        allocs, _ = book_blocks([Block("A", "s1", 125, 40), Block("B", "s1", 125, 75)], 125, "net_value")
        self.assertEqual(allocs[0].ad_id, "B")


class NetValueMath(unittest.TestCase):
    def test_observed_matches_samples(self):
        self.assertEqual(observed_net(19, 58, 26).net, 436)   # case_12 ad_51
        self.assertEqual(observed_net(16, 52, 42).net, 620)   # case_27 ad_124
        self.assertEqual(observed_net(16, 52, 42).gross, 672)

    def test_projection_floors_exactly(self):
        self.assertEqual(project_outcomes(15, 61, 125), 30)   # 30.737...
        self.assertEqual(project_outcomes(10, 50, 125), 25)   # exact whole number stays 25
        self.assertEqual(project_outcomes(7, 3.3, 9.9), 21)   # float trap: 7/3.3*9.9 = 20.999... in floats

    def test_block_subtracts_incentive_then_price(self):
        nv = block_net(outcomes=12, spend=60, price=135, contribution=9.20, incentive=0.55)
        self.assertEqual(nv.projected_outcomes, 27)
        self.assertAlmostEqual(nv.gross, 27 * 8.65)
        self.assertAlmostEqual(nv.net, 27 * 8.65 - 135)

    def test_contribution_extraction(self):
        self.assertEqual(contribution_from_limit_note(
            "Signed account finance terms for this full $135 booking. Contribution is $9.20 per "
            "qualifying order, after merchandise and fulfillment costs and before the per-order incentive."), 9.20)
        self.assertIsNone(contribution_from_limit_note("Next-cycle finance revision: contribution $11.45 before incentive."))
        q = DS.requests["case_36"].question
        self.assertEqual(contributions_from_question(q), {"ad_09": 22.0, "ad_11": 25.0})


class GateRules(unittest.TestCase):
    """'At least N', test slots, unknown = fail, both operator directions."""

    def setUp(self):
        self.v = build_case_view(DS, "case_01")
        self.m = compute_metrics(self.v, "scope_29", "ad_13")   # Seattle video, 15 orders

    def test_at_least_n(self):
        self.assertTrue(funding_gate(self.v, self.m, ExtraRules(min_confirmed_outcomes=15), None).fundable)
        g = funding_gate(self.v, self.m, ExtraRules(min_confirmed_outcomes=16), None)
        self.assertFalse(g.fundable)
        self.assertIn("15 outcomes < required 16", g.reasons)

    def test_test_slot_exempt_from_outcome_minimum(self):
        g = funding_gate(self.v, self.m, ExtraRules(min_confirmed_outcomes=99, test_slot_scope_ids={"scope_29"}), None)
        self.assertTrue(g.fundable)

    def test_closed_scope(self):
        self.assertFalse(funding_gate(self.v, self.m, ExtraRules(closed_scope_ids={"scope_29"}), None).fundable)

    def test_pending_secondary_fails(self):
        m = compute_metrics(self.v, "scope_29", "ad_12")
        g = funding_gate(self.v, m, ExtraRules(), None)
        self.assertIn("secondary pending", g.reasons)

    def test_operators(self):
        self.assertTrue(meets(10.0, "<=", 10))
        self.assertFalse(meets(10.01, "<=", 10))
        self.assertTrue(meets(82.0, ">=", 82))
        self.assertFalse(meets(81.9, ">=", 82))
        self.assertIsNone(meets(None, ">=", 82))


class BlockModeRealCase(unittest.TestCase):
    def test_case_59_full_budget_alternatives(self):
        """Two $135 reservations, contribution from signed limit notes, $0.55 incentive."""
        v = build_case_view(DS, "case_59")
        blocks = []
        for lv in v.limits:
            c = contribution_from_limit_note(lv.row["reason"])
            if lv.in_effect and c is not None:
                blocks.append(BlockOffer(lv.row["ad_id"], lv.row["scope_id"], lv.row["max_spend_usd"], c))
        self.assertEqual(len(blocks), 2)
        p = plan(v, PlanInputs(mode="block", blocks=blocks, max_blocks=1))
        self.assertLessEqual(len(p.allocations), 1)
        self.assertAlmostEqual(sum(a.amount_usd for a in p.allocations) + p.unallocated, 135)
        for a in p.allocations:
            row = next(r for r in p.rows if (r.metrics.scope_id, r.metrics.ad_id) == (a.scope_id, a.ad_id))
            self.assertGreater(row.block_value.net, 0)
            self.assertEqual(a.amount_usd, 135)


class SampleRegression(unittest.TestCase):
    def test_all_37_worked_allocations(self):
        for cid, o in DS.sample_outputs.items():
            p = plan(build_case_view(DS, cid))
            got = sorted((a.ad_id, a.scope_id, a.amount_usd) for a in p.allocations)
            exp = sorted((a["ad_variant_id"], a["scope"]["scope_id"], float(a["allocation_usd"]))
                         for a in json.loads(o["allocations_json"]))
            self.assertEqual(got, exp, cid)
            self.assertAlmostEqual(p.unallocated, float(o["unallocated_budget_usd"]), places=2, msg=cid)


if __name__ == "__main__":
    unittest.main()


class ArmReviewDecisionF(unittest.TestCase):
    """Pooling never overrides decision F."""

    CASE, SCOPE, AD = "case_412", "scope_135", "ad_146"   # two Starbucks arm deliveries

    def _row(self, p):
        return next(r for r in p.rows if (r.metrics.scope_id, r.metrics.ad_id) == (self.SCOPE, self.AD))

    def test_default_blocks_until_ai_assigns(self):
        r = self._row(plan(build_case_view(DS, self.CASE)))
        self.assertEqual(r.pooling, "unreviewed_blocked")
        self.assertFalse(r.gate.fundable)
        self.assertTrue(any("decision F" in x for x in r.gate.reasons))

    def test_ai_assignment_sums_only_assigned(self):
        v = build_case_view(DS, self.CASE)
        first = sorted(e.delivery["delivery_id"] for e in v.evidence_for(self.SCOPE, self.AD))[0]
        r = self._row(plan(v, PlanInputs(pooled_deliveries={(self.SCOPE, self.AD): [first]})))
        self.assertEqual(r.pooling, "ai_assigned")
        self.assertEqual(r.metrics.delivery_ids, [first])

    def test_rules_only_fallback_never_funds_unassigned(self):
        from agent.parser import rule_parse
        v = build_case_view(DS, self.CASE)
        p = plan(v, rule_parse(v).inputs)
        r = self._row(p)
        self.assertEqual(r.pooling, "unreviewed_blocked")
        self.assertNotIn((self.SCOPE, self.AD), {(a.scope_id, a.ad_id) for a in p.allocations})

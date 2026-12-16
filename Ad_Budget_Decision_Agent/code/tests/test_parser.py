import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.asof import build_case_view  # noqa: E402
from agent.data import load_dataset  # noqa: E402
from agent.parser import allowed_numbers, numbers_in, rule_parse, validate_ai  # noqa: E402

DS = load_dataset()


class NumberCheck(unittest.TestCase):
    def test_numbers_in(self):
        self.assertEqual(numbers_in("$1,250.50 and 8 confirmed, 0.65 each"), {1250.5, 8.0, 0.65})

    def test_limit_note_numbers_allowed(self):  # decision A
        v = build_case_view(DS, "case_59")
        self.assertIn(9.20, allowed_numbers(v))     # signed contribution in a limit note
        self.assertIn(480.0, allowed_numbers(v))    # brief total budget
        self.assertNotIn(11.45, allowed_numbers(v))  # next-cycle note is reported after as_of


class Validation(unittest.TestCase):
    def setUp(self):
        self.v = build_case_view(DS, "case_01")
        self.fb = rule_parse(self.v)

    def test_invented_number_dropped(self):
        pr = validate_ai(self.v, {"min_confirmed_outcomes": 9999}, self.fb)
        self.assertIsNone(pr.inputs.rules.min_confirmed_outcomes)
        self.assertTrue(any("9999" in e for e in pr.errors))

    def test_foreign_scope_dropped(self):
        pr = validate_ai(self.v, {"closed_scope_ids": ["scope_999999"]}, self.fb)
        self.assertEqual(pr.inputs.rules.closed_scope_ids, set())
        self.assertTrue(pr.errors)

    def test_valid_closed_scope_kept(self):
        pr = validate_ai(self.v, {"closed_scope_ids": ["scope_110"]}, self.fb)
        self.assertEqual(pr.inputs.rules.closed_scope_ids, {"scope_110"})

    def test_bad_limit_label_dropped(self):
        pr = validate_ai(self.v, {"limit_labels": {"ad-limit_01": "maybe"}}, self.fb)
        self.assertEqual(pr.inputs.limit_labels["ad-limit_01"], "in_force")

    def test_block_with_invented_price_falls_back(self):
        pr = validate_ai(self.v, {"allocation_mode": "block",
                                  "blocks": [{"ad_id": "ad_13", "scope_id": "scope_29", "price_usd": 123.45}]}, self.fb)
        self.assertEqual(pr.inputs.mode, "fill_to_caps")


class RulesOnlyParse(unittest.TestCase):
    def test_min_outcomes(self):
        self.assertEqual(rule_parse(build_case_view(DS, "case_70")).inputs.rules.min_confirmed_outcomes, 8)

    def test_block_case_59(self):
        pr = rule_parse(build_case_view(DS, "case_59"))
        self.assertEqual(pr.inputs.mode, "block")
        self.assertEqual(sorted(b.contribution for b in pr.inputs.blocks), [6.30, 9.20])



if __name__ == "__main__":
    unittest.main()


class ExtraSafetyCheck(unittest.TestCase):
    """Question-stated second check overrides decision E (2026-12-12)."""

    def test_rules_only_finds_zero_misroutes(self):
        for cid in ("case_382", "case_429"):
            checks = rule_parse(build_case_view(DS, cid)).inputs.rules.extra_checks
            self.assertEqual([(c.metric, c.operator, c.limit_pct) for c in checks],
                             [("live_mode_misrouting_rate", "<=", 0.0)], cid)

    def test_no_extra_check_when_question_silent(self):
        for cid in ("case_349", "case_380", "case_389"):
            self.assertEqual(rule_parse(build_case_view(DS, cid)).inputs.rules.extra_checks, [], cid)

    def test_gate_enforces_it(self):
        from agent.metrics import SecondaryCheck, compute_metrics, funding_gate, ExtraRules
        v = build_case_view(DS, "case_429")
        m = compute_metrics(v, "scope_548", "ad_107")   # 0 misroutes of 318
        ok = funding_gate(v, m, ExtraRules(extra_checks=[SecondaryCheck("live_mode_misrouting_rate", "<=", 0.0)]), None)
        self.assertFalse(any("extra check" in r for r in ok.reasons))
        strict = funding_gate(v, m, ExtraRules(extra_checks=[SecondaryCheck("live_mode_misrouting_rate", ">=", 1.0)]), None)
        self.assertTrue(any("extra check live_mode_misrouting_rate misses" in r for r in strict.reasons))

    def test_missing_report_fails(self):
        from agent.metrics import SecondaryCheck, compute_metrics, funding_gate, ExtraRules
        v = build_case_view(DS, "case_429")
        m = compute_metrics(v, "scope_548", "ad_107")
        g = funding_gate(v, m, ExtraRules(extra_checks=[SecondaryCheck("no_such_metric", "<=", 0.0)]), None)
        self.assertTrue(any("extra check no_such_metric unavailable" in r for r in g.reasons))

    def test_ai_extra_check_validated(self):
        v = build_case_view(DS, "case_429")
        fb = rule_parse(v)
        pr = validate_ai(v, {"extra_secondary_checks": [{"metric": "made_up_rate", "operator": "<=", "limit_pct": 0}]}, fb)
        self.assertTrue(any("extra check dropped" in e for e in pr.errors))
        # rules-only match is still kept
        self.assertEqual([c.metric for c in pr.inputs.rules.extra_checks], ["live_mode_misrouting_rate"])


class OneMoreBlock(unittest.TestCase):
    def test_case_36_rules_only_block(self):
        pr = rule_parse(build_case_view(DS, "case_36"))
        self.assertEqual(pr.inputs.mode, "block")
        self.assertEqual(sorted((b.ad_id, b.scope_id, b.price, b.contribution) for b in pr.inputs.blocks),
                         [("ad_09", "scope_1379", 125.0, 22.0), ("ad_11", "scope_1379", 125.0, 25.0)])


class BlockRuleOverride(unittest.TestCase):
    def test_note_phrase_overrides_ai_fill(self):
        v = build_case_view(DS, "case_346")
        pr = validate_ai(v, {"allocation_mode": "fill_to_caps", "block_triggers": []}, rule_parse(v))
        self.assertTrue(pr.mode_overridden_by_rule)
        self.assertEqual(pr.inputs.mode, "block")
        self.assertEqual(sorted(b.contribution for b in pr.inputs.blocks), [17.8, 27.85])

    def test_question_only_phrase_does_not_override(self):
        v = build_case_view(DS, "case_36")   # "one more $125 block" is in the question, not a note
        pr = validate_ai(v, {"allocation_mode": "fill_to_caps", "block_triggers": []}, rule_parse(v))
        self.assertFalse(pr.mode_overridden_by_rule)
        self.assertEqual(pr.inputs.mode, "fill_to_caps")

    def test_no_override_without_note_phrase(self):
        v = build_case_view(DS, "case_01")
        pr = validate_ai(v, {"allocation_mode": "fill_to_caps"}, rule_parse(v))
        self.assertFalse(pr.mode_overridden_by_rule)

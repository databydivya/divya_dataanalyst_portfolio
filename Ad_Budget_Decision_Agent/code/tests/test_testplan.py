"""Required-test detection, single base ad, slot cost/capacity/timing/deadline, and creative checks."""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.asof import build_case_view  # noqa: E402
from agent.data import load_dataset  # noqa: E402
from agent.judge import case_payload, validate  # noqa: E402
from agent.llm import GeminiClient  # noqa: E402
from agent.output import proposed_test_costs  # noqa: E402
from agent.parser import parse_cases  # noqa: E402
from agent.plan import plan  # noqa: E402
from agent.testplan import base_ad, test_feasibility, test_requirement  # noqa: E402

DS = load_dataset()
CASES = ["case_50", "case_88", "case_433", "case_55", "case_83", "case_161", "case_34"]
VIEWS = {c: build_case_view(DS, c) for c in CASES}
PARSED = parse_cases(list(VIEWS.values()), GeminiClient(enabled=False), log=lambda *a: None)  # cached AI parse or rules


def res(c):
    return plan(VIEWS[c], PARSED[c].inputs)


class Requirement(unittest.TestCase):
    def test_condition_met_and_not_met(self):
        self.assertEqual(test_requirement(VIEWS["case_55"], PARSED["case_55"])[0], "required")      # cohort settled at 0
        self.assertEqual(test_requirement(VIEWS["case_83"], PARSED["case_83"])[0], "conditional_not_met")  # pending

    def test_slot_question_and_non_test(self):
        self.assertEqual(test_requirement(VIEWS["case_88"], PARSED["case_88"])[0], "required")
        self.assertEqual(test_requirement(VIEWS["case_161"], PARSED["case_161"])[0], "none")         # "If needed, propose one way"


class SlotTerms(unittest.TestCase):
    def test_case_50_base_ad_and_deadline(self):
        r = res("case_50")
        self.assertEqual(base_ad(VIEWS["case_50"], r, PARSED["case_50"]), "ad_01")   # funded, passes, New York slot
        f = test_feasibility(VIEWS["case_50"], PARSED["case_50"], r.unallocated)
        self.assertEqual((f["estimated_cost_usd"], f["delivery_days"], f["review_days"], f["result_date"],
                          f["fits_deadline"], f["fits_budget"]), (50, 1, 2, "2026-01-31", True, True))

    def test_case_88_balance_too_small(self):
        r = res("case_88")
        f = test_feasibility(VIEWS["case_88"], PARSED["case_88"], r.unallocated)
        self.assertEqual((f["available_for_test_usd"], f["fits_budget"], f["feasible"]), (17, False, False))

    def test_case_433_largest_feasible_option(self):
        r = res("case_433")
        f = test_feasibility(VIEWS["case_433"], PARSED["case_433"], r.unallocated)
        opts = {o["option"]: o for o in f["slot_options"]}
        self.assertEqual((opts["standard"]["result_date"], opts["standard"]["fits_deadline"]), ("2026-02-26", False))
        self.assertEqual((f["estimated_cost_usd"], f["result_date"], f["fits_deadline"]), (22, "2026-02-25", True))


class CreativeChecks(unittest.TestCase):
    def _validate(self, recs):
        c = "case_34"
        r = res(c)
        payload = case_payload(DS, VIEWS[c], PARSED[c], r, {}, proposed_test_costs(PARSED[c], r.unallocated))
        return validate(DS, VIEWS[c], {"case_id": c, "creative_recommendations": recs}, payload, [], PARSED[c], r)

    def test_visual_claim_without_media_rejected(self):
        ad = next(iter(VIEWS["case_34"].client_ads))
        j = self._validate([{"ad_variant_id": ad, "element": "opening", "proposed_change": "Lead with pickup",
                             "reference": "the opening frame shows a crowded counter", "reason": None}])
        self.assertEqual(j["creative"], [])
        self.assertTrue(any("visual claim" in e for e in j["errors"]))

    def test_copy_claim_kept(self):
        ad = next(iter(VIEWS["case_34"].client_ads))
        j = self._validate([{"ad_variant_id": ad, "element": "CTA", "proposed_change": "Name the pickup time",
                             "reference": None, "reason": "The CTA does not say when pickup is ready."}])
        self.assertEqual(len(j["creative"]), 1)

    def test_timestamp_outside_segments_rejected(self):
        ad = next(iter(VIEWS["case_34"].client_ads))
        j = self._validate([{"ad_variant_id": ad, "element": "opening", "proposed_change": "Move the CTA to 09:59",
                             "reference": None, "reason": None}])
        self.assertEqual(j["creative"], [])


if __name__ == "__main__":
    unittest.main()

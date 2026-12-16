"""Single-base-ad check on proposed tests (case_636) and the calls+tokens pacer."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.asof import build_case_view  # noqa: E402
from agent.data import load_dataset  # noqa: E402
from agent.judge import case_payload, validate  # noqa: E402
from agent.llm import Pacer, estimate_tokens  # noqa: E402
from agent.output import asks_two_ad_comparison, check_single_base_ad, proposed_test_costs  # noqa: E402
from agent.parser import rule_parse  # noqa: E402
from agent.plan import plan  # noqa: E402

DS = load_dataset()
V = build_case_view(DS, "case_636")
PARSED = rule_parse(V)
RES = plan(V, PARSED.inputs)
PAYLOAD = case_payload(DS, V, PARSED, RES, {}, proposed_test_costs(PARSED, RES.unallocated))
RULE = "Switch to B if workflow_verification_failure_rate stays <= 6% and cost per outcome is lower."


def raw(arms, varied):
    return {"case_id": "case_636", "rationale": None, "proposed_tests": [
        {"arms": arms, "varied": varied, "held_fixed": ["audience"], "decision_rule": RULE}]}


class SingleBaseAd(unittest.TestCase):
    def test_case_636_question_is_not_a_two_ad_request(self):
        self.assertFalse(asks_two_ad_comparison(V.request.question))

    def test_two_ads_replaced_by_single_ad_template(self):
        j = validate(DS, V, raw(["A: ad_139", "B: ad_187"], ["verification sentence"]), PAYLOAD, [], PARSED, RES)
        self.assertEqual(len(j["proposed"]), 1)
        t = j["proposed"][0]
        self.assertEqual(t["source"], "template")
        self.assertEqual(t["arms"], ["A: ad_139 as it runs now", "B: ad_139 with one change: verification sentence"])
        self.assertTrue(any("single-ad template" in e for e in j["errors"]))
        self.assertEqual((t["estimated_cost_usd"], t["available_for_test_usd"], t["fits_budget"]), (50, 60, True))

    def test_one_base_ad_kept(self):
        j = validate(DS, V, raw(["A: ad_139 current sentence", "B: ad_139 with the expected-output check"],
                                ["verification sentence"]), PAYLOAD, [], PARSED, RES)
        self.assertEqual(j["proposed"][0]["source"], "ai")

    def test_made_up_number_also_uses_template(self):
        bad = raw(["A: ad_139", "B: ad_139 new"], ["verification sentence"])
        bad["proposed_tests"][0]["decision_rule"] = "Switch if B cuts failures by 37.5%."
        j = validate(DS, V, bad, PAYLOAD, [], PARSED, RES)
        self.assertEqual(j["proposed"][0]["source"], "template")

    def test_two_ads_allowed_when_request_names_them(self):
        class Q:  # minimal view stand-in
            client_ads = {"ad_139": {}, "ad_187": {}}
            request = type("R", (), {"question": "Test ad_139 against ad_187 for the rollout."})
        self.assertIsNone(check_single_base_ad(Q, {"arms": ["A: ad_139", "B: ad_187"], "varied": []}))
        self.assertIsNotNone(check_single_base_ad(Q, {"arms": ["A: ad_139", "B: ad_999"], "varied": []}))


class FakeClock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t

    def sleep(self, d):
        self.t += d


class PacerLimits(unittest.TestCase):
    def test_calls_per_minute(self):
        c = FakeClock()
        p = Pacer(14, 200_000, clock=c, sleep=c.sleep)
        for _ in range(14):
            p.wait(1_000)
        self.assertEqual(c.t, 1000.0)          # 14 calls go through at once
        p.wait(1_000)                          # the 15th waits for the first to leave the window
        self.assertGreaterEqual(c.t, 1060.0)

    def test_tokens_per_minute(self):
        c = FakeClock()
        p = Pacer(14, 200_000, clock=c, sleep=c.sleep)
        for _ in range(9):
            p.wait(20_000)                     # 180K in the window
        self.assertEqual(c.t, 1000.0)
        p.wait(25_000)                         # would make 205K: must pause though only 9 calls
        self.assertGreaterEqual(c.t, 1060.0)

    def test_record_uses_real_count(self):
        c = FakeClock()
        p = Pacer(14, 200_000, clock=c, sleep=c.sleep)
        ev = p.wait(190_000)
        Pacer.record(ev, 20_000)               # estimate was high; real usage frees room
        p.wait(150_000)
        self.assertEqual(c.t, 1000.0)

    def test_media_case_636_estimate(self):
        system, prompt = "s" * 8_000, "p" * 60_000
        self.assertEqual(estimate_tokens(system, prompt, 8), 17_000 + 8 * 270 + 2_000)


if __name__ == "__main__":
    unittest.main()

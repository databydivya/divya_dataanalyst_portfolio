import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.asof import CaseView, LimitView, build_case_view  # noqa: E402
from agent.data import load_dataset  # noqa: E402
from agent.limits import NOT_APPROVED, SUPERSEDED, IN_FORCE, resolve_limits, rule_label  # noqa: E402

DS = load_dataset()


def _row(lid, eff, rep, spend, reason, units=None, scope="s1", ad="a1"):
    return {"limit_id": lid, "scope_id": scope, "ad_id": ad, "max_spend_usd": spend,
            "remaining_capacity": units, "effective_on": eff, "reported_on": rep, "reason": reason}


def _view(rows, as_of):
    v = CaseView.__new__(CaseView)
    v.limits = [LimitView(row=r, in_effect=r["effective_on"] <= as_of) for r in rows if r["reported_on"] <= as_of]
    return v


class RuleLabel(unittest.TestCase):
    def test_labels(self):
        self.assertEqual(rule_label("Earlier provisional allocation limit."), SUPERSEDED)
        self.assertEqual(rule_label("Earlier provisional booking quote. The signed quote supersedes it."), SUPERSEDED)
        self.assertEqual(rule_label("Preliminary slot spec superseded by the signed handoff. X"), SUPERSEDED)
        self.assertEqual(rule_label("Next-cycle finance revision: contribution $11.45 before incentive. "
                                    "Not approved for the current booking."), NOT_APPROVED)
        self.assertEqual(rule_label("Current signed spend clearance for this placement."), IN_FORCE)

    def test_signed_note_mentioning_preliminary_stays_in_force(self):
        self.assertEqual(rule_label("Signed trafficking handoff for both trial variants in this placement. "
                                    "The preliminary art is withdrawn."), IN_FORCE)


class Resolve(unittest.TestCase):
    def test_latest_in_effect_wins_and_future_ignored(self):
        rows = [_row("l1", "2026-09-29", "2026-09-29", 84, "Earlier provisional allocation limit."),
                _row("l2", "2026-10-05", "2026-10-05", 72, "Current signed spend clearance for this placement."),
                _row("l3", "2026-10-10", "2026-10-06", 125, "Next allocation window after the current booking closes.")]
        r = resolve_limits(_view(rows, "2026-10-06"))[("s1", "a1")]
        self.assertEqual((r.limit_id, r.spend_cap), ("l2", 72))
        self.assertEqual({lid for lid, _ in r.ignored}, {"l1", "l3"})

    def test_not_approved_never_wins_even_if_latest(self):
        rows = [_row("l1", "2026-07-23", "2026-07-23", 135, "Signed account finance terms for this full $135 booking."),
                _row("l2", "2026-07-25", "2026-07-25", 135, "Next-cycle finance revision: contribution $11.45 "
                     "before incentive. Not approved for the current booking.")]
        r = resolve_limits(_view(rows, "2026-07-30"))[("s1", "a1")]
        self.assertEqual(r.limit_id, "l1")

    def test_ai_label_overrides_rule(self):
        rows = [_row("l1", "2026-01-01", "2026-01-01", 50, "Approved local backup capacity."),
                _row("l2", "2026-01-02", "2026-01-02", 40, "Some revised clearance.")]
        r = resolve_limits(_view(rows, "2026-01-05"), labels={"l2": SUPERSEDED})[("s1", "a1")]
        self.assertEqual(r.limit_id, "l1")

    def test_ai_cannot_bring_future_limit_into_force(self):
        rows = [_row("l1", "2026-01-10", "2026-01-01", 50, "Next release.")]
        r = resolve_limits(_view(rows, "2026-01-05"), labels={"l1": IN_FORCE})[("s1", "a1")]
        self.assertIsNone(r.limit_id)

    def test_zero_unit_cap_carried(self):
        rows = [_row("l1", "2026-01-01", "2026-01-01", 0.0, "Updated operations approval.", units=0)]
        r = resolve_limits(_view(rows, "2026-01-05"))[("s1", "a1")]
        self.assertEqual((r.spend_cap, r.unit_cap), (0.0, 0))

    def test_bad_label_rejected(self):
        with self.assertRaises(ValueError):
            resolve_limits(_view([], "2026-01-01"), labels={"x": "maybe"})


class RealData(unittest.TestCase):
    def test_case_01_boston_text_cap(self):
        r = resolve_limits(build_case_view(DS, "case_01"))[("scope_110", "ad_12")]
        self.assertEqual((r.spend_cap, r.unit_cap), (55.0, 12))

    def test_sample_limit_caps_match_worked_allocations(self):
        # Worked plans that funded an ad exactly at its ad-limit cap.
        for cid, scope, ad, cap in [("case_16", "scope_93", "ad_69", 30.0),
                                    ("case_26", "scope_70", "ad_120", 25.0),
                                    ("case_35", "scope_126", "ad_76", 50.0),
                                    ("case_636", "scope_327", "ad_139", 90.0),
                                    ("case_637", "scope_328", "ad_139", 120.0)]:
            r = resolve_limits(build_case_view(DS, cid))[(scope, ad)]
            self.assertEqual(r.spend_cap, cap, cid)

    def test_rule_matches_latest_in_effect_on_all_cases(self):
        """Text rule never changes the winner vs. plain latest-in-effect (data property)."""
        for cid in DS.requests:
            v = build_case_view(DS, cid)
            res = resolve_limits(v)
            for (scope, ad), r in res.items():
                live = [lv.row for lv in v.limits_for(scope, ad)]
                if live:
                    latest = max(live, key=lambda x: (x["effective_on"], x["reported_on"]))
                    if rule_label(latest["reason"]) == IN_FORCE:
                        self.assertEqual(r.limit_id, latest["limit_id"], cid)


if __name__ == "__main__":
    unittest.main()

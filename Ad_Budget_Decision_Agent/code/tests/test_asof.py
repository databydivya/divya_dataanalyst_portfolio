import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.asof import build_case_view, latest_visible, report_status  # noqa: E402
from agent.data import load_dataset, split_media_paths  # noqa: E402

DS = load_dataset()


class LatestVisibleUnit(unittest.TestCase):
    rows = [
        {"event": "e", "reported_on": "2026-03-21", "count": None, "settles_on": "2026-03-23"},
        {"event": "e", "reported_on": "2026-03-24", "count": 20, "settles_on": None},
        {"event": "e", "reported_on": "2026-03-30", "count": 15, "settles_on": None},
    ]

    def test_picks_latest_on_or_before_cutoff(self):
        latest, hidden = latest_visible(self.rows, ("event",), "2026-03-24")
        self.assertEqual(latest[("e",)]["count"], 20)
        self.assertEqual(hidden, 1)

    def test_cutoff_day_is_inclusive(self):
        latest, _ = latest_visible(self.rows, ("event",), "2026-03-30")
        self.assertEqual(latest[("e",)]["count"], 15)

    def test_before_any_settled_row_is_pending(self):
        latest, hidden = latest_visible(self.rows, ("event",), "2026-03-22")
        self.assertEqual(report_status(latest[("e",)], "count", "2026-03-22"), "pending")
        self.assertEqual(hidden, 2)

    def test_settle_date_passed_but_no_report_is_unavailable(self):
        latest, _ = latest_visible(self.rows[:1], ("event",), "2026-03-23")
        self.assertEqual(report_status(latest[("e",)], "count", "2026-03-23"), "unavailable")

    def test_nothing_visible(self):
        latest, hidden = latest_visible(self.rows, ("event",), "2026-01-01")
        self.assertEqual(latest, {})
        self.assertEqual(report_status(None, "count", "2026-01-01"), "unavailable")
        self.assertEqual(hidden, 3)

    def test_measured_zero_is_confirmed(self):
        row = {"count": 0, "settles_on": None}
        self.assertEqual(report_status(row, "count", "2026-01-01"), "confirmed")


class DataLoading(unittest.TestCase):
    def test_counts(self):
        scored = [r for r in DS.requests.values() if not r.is_sample]
        self.assertEqual(len(scored), 500)
        self.assertEqual(len(DS.requests) - len(scored), 37)
        self.assertEqual(len(DS.briefs), 30)

    def test_carousel_paths_split(self):
        self.assertEqual(split_media_paths("a.jpg\nb.jpg\n"), ["a.jpg", "b.jpg"])
        self.assertEqual(split_media_paths(""), [])
        self.assertEqual(len(DS.ads["ad_104"]["media_paths"]), 3)

    def test_every_media_file_exists(self):
        for ad in DS.ads.values():
            for p in ad["media_paths"]:
                self.assertTrue((DS.root / p).exists(), p)


class CaseViewNoLeak(unittest.TestCase):
    """Across all 537 cases, nothing in a view is dated after as_of."""

    def test_no_row_after_cutoff(self):
        for cid in DS.requests:
            v = build_case_view(DS, cid)
            a = v.as_of
            for e in list(v.evidence.values()) + list(v.peer_evidence.values()):
                self.assertLessEqual(e.delivery["delivery_date"], a, cid)
                for r in [e.outcome, e.secondary, *e.funnel.values(), *e.segments]:
                    if r is not None:
                        self.assertLessEqual(r["reported_on"], a, cid)
            for lv in v.limits:
                self.assertLessEqual(lv.row["reported_on"], a, cid)
                self.assertEqual(lv.in_effect, lv.row["effective_on"] <= a, cid)
            for rows in v.ab_tests.values():
                for r in rows:
                    self.assertLessEqual(r["reported_on"], a, cid)

    def test_only_request_secondary_metric_kept(self):
        for cid in DS.requests:
            v = build_case_view(DS, cid)
            for e in v.evidence.values():
                if e.secondary is not None:
                    self.assertEqual(e.secondary["metric"], v.request.secondary_metric)


class Case01Sample(unittest.TestCase):
    """Facts stated in the worked plan for sample case_01."""

    v = build_case_view(DS, "case_01")

    def _one(self, scope, ad):
        evs = self.v.evidence_for(scope, ad)
        self.assertEqual(len(evs), 1)
        return evs[0]

    def test_boston_video(self):  # 12 orders; 3 uninstalls of 25
        e = self._one("scope_110", "ad_13")
        self.assertEqual(e.outcome["report_id"], "outcome-report_02")
        self.assertEqual(e.outcome["count"], 12)
        self.assertEqual((e.secondary["numerator"], e.secondary["denominator"]), (3, 25))

    def test_seattle_text_secondary_pending(self):
        e = self._one("scope_29", "ad_12")
        self.assertEqual(e.secondary["report_id"], "secondary-report_04")
        self.assertEqual(e.secondary_status, "pending")

    def test_boston_text_limit(self):
        lims = self.v.limits_for("scope_110", "ad_12")
        self.assertEqual([lv.row["max_spend_usd"] for lv in lims], [55.0])

    def test_completed_comparison_visible(self):
        self.assertIn("ab-test_01", self.v.ab_tests)

    def test_peer_ads_separate(self):
        self.assertIn("ad_17", self.v.peer_ads)
        self.assertNotIn("ad_17", self.v.client_ads)


if __name__ == "__main__":
    unittest.main()

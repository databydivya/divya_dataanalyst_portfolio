"""Video segment math in Python: CTA clicks per 100 playbacks at the segment start,
retention through the segment, and which segment is the opening and which has the
highest CTA rate, per ad and delivery. The AI is given these numbers; it does not
compute rates or choose the segment by arithmetic."""
from __future__ import annotations

from .asof import CaseView


def r2(x):
    return None if x is None else (int(round(x, 2)) if round(x, 2) == int(round(x, 2)) else round(x, 2))


def mmss(ms: int) -> str:
    sec = ms / 1000
    whole = f"{int(sec // 60):02d}:{int(sec % 60):02d}"
    frac = round(sec % 1, 3)
    return whole if frac == 0 else whole + f"{frac:.3f}".rstrip("0")[1:]


def segment_rows(view: CaseView) -> list[dict]:
    rows = []
    for did, e in view.evidence.items():
        for s in e.segments:   # same order as the v3 payload (cache key)
            p0 = s["playbacks_at_start"]
            rows.append({
                "segment_id": s["segment_report_id"], "delivery_id": did, "ad_id": e.delivery["ad_id"],
                "start_ms": s["segment_start_ms"], "end_ms": s["segment_end_ms"],
                "time_range": f"{mmss(s['segment_start_ms'])}-{mmss(s['segment_end_ms'])}",
                "playbacks_start": p0, "playbacks_end": s["playbacks_at_end"], "cta_clicks": s["cta_clicks"],
                "cta_per_100_playbacks": None if s["cta_clicks"] is None or not p0 else r2(100 * s["cta_clicks"] / p0),
                "retention_pct": None if not p0 else r2(100 * s["playbacks_at_end"] / p0)})
    return rows


def video_summary(rows: list[dict]) -> list[dict]:
    by: dict[tuple[str, str], list[dict]] = {}
    for r in rows:
        by.setdefault((r["ad_id"], r["delivery_id"]), []).append(r)
    out = []
    for (ad, did), segs in sorted(by.items()):
        rated = [s for s in segs if s["cta_per_100_playbacks"] is not None]
        opening = min(segs, key=lambda s: s["start_ms"])
        best = max(rated, key=lambda s: (s["cta_per_100_playbacks"], -s["start_ms"])) if rated else None
        out.append({"ad_id": ad, "delivery_id": did, "opening_segment": opening["segment_id"],
                    "opening_cta_per_100": opening["cta_per_100_playbacks"],
                    "highest_cta_segment": best and best["segment_id"],
                    "highest_cta_time_range": best and best["time_range"],
                    "highest_cta_per_100": best and best["cta_per_100_playbacks"]})
    return out

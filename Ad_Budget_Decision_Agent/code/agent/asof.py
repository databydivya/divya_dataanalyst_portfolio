"""Build the evidence a case can see at its `as_of` cutoff.

Everything downstream (rule parse, math, AI judgment, allocation) reads only
a CaseView, so nothing dated after `as_of` can leak into a decision.
Dates are ISO `YYYY-MM-DD` strings, so string comparison is date comparison.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .data import Dataset, Request


def latest_visible(rows: list[dict], key_fields: tuple[str, ...], as_of: str) -> tuple[dict[tuple, dict], int]:
    """Per key, keep the latest row with reported_on <= as_of.

    A later row replaces an earlier one (signed reviews restate counts, a
    settled row replaces a pending one). Returns (latest_by_key, hidden_count)
    where hidden_count is the number of rows dated after the cutoff.
    """
    latest: dict[tuple, dict] = {}
    hidden = 0
    for r in rows:
        if r["reported_on"] > as_of:
            hidden += 1
            continue
        k = tuple(r[f] for f in key_fields)
        if k not in latest or r["reported_on"] > latest[k]["reported_on"]:
            latest[k] = r
    return latest, hidden


def report_status(row: dict | None, value_field: str, as_of: str) -> str:
    """Status of a visible snapshot, in the output-contract vocabulary.

    - no snapshot at the cutoff         -> unavailable
    - value null, settles after as_of   -> pending
    - value null, settles on/before     -> unavailable (expected, not arrived)
    - value present                     -> confirmed
    """
    if row is None:
        return "unavailable"
    if row[value_field] is None:
        so = row.get("settles_on")
        return "pending" if so and so > as_of else "unavailable"
    return "confirmed"


@dataclass
class DeliveryEvidence:
    delivery: dict
    outcome: dict | None            # latest visible success_event snapshot
    funnel: dict[str, dict]         # event -> latest visible funnel snapshot
    secondary: dict | None          # latest visible snapshot of the request's metric
    segments: list[dict]            # video segments visible at the cutoff
    as_of: str
    # Other secondary metrics on this delivery (latest visible). Ignored by
    # default (decision E); used only when the question names one as an
    # extra safety check (decision of 2026-12-12).
    other_secondary: dict[str, dict] = field(default_factory=dict)

    @property
    def outcome_status(self) -> str:
        return report_status(self.outcome, "count", self.as_of)

    @property
    def secondary_status(self) -> str:
        return report_status(self.secondary, "numerator", self.as_of)


@dataclass
class LimitView:
    row: dict
    in_effect: bool  # effective_on <= as_of; otherwise a note only


@dataclass
class CaseView:
    request: Request
    brief: dict
    scopes: list[dict]
    client_ads: dict[str, dict]
    peer_ads: dict[str, dict]
    evidence: dict[str, DeliveryEvidence]           # client deliveries by delivery_id
    peer_evidence: dict[str, DeliveryEvidence]      # peer deliveries by delivery_id
    limits: list[LimitView]                         # visible ad_limits for the case's scopes
    ab_tests: dict[str, list[dict]]                 # comparison_id -> visible arm rows
    hidden_after_cutoff: dict[str, int] = field(default_factory=dict)
    ignored_secondary_metrics: set[str] = field(default_factory=set)

    @property
    def as_of(self) -> str:
        return self.request.as_of

    def evidence_for(self, scope_id: str, ad_id: str) -> list[DeliveryEvidence]:
        return [e for e in self.evidence.values()
                if e.delivery["scope_id"] == scope_id and e.delivery["ad_id"] == ad_id]

    def limits_for(self, scope_id: str, ad_id: str, in_effect_only: bool = True) -> list[LimitView]:
        return [lv for lv in self.limits
                if lv.row["scope_id"] == scope_id and lv.row["ad_id"] == ad_id
                and (lv.in_effect or not in_effect_only)]


def _delivery_evidence(ds: Dataset, d: dict, req: Request, hidden: dict[str, int],
                       ignored: set[str]) -> DeliveryEvidence:
    as_of = req.as_of
    did = d["delivery_id"]

    outs, h = latest_visible(ds.outcomes_by_delivery.get(did, []), ("event",), as_of)
    hidden["outcome_reports"] += h
    outcome = outs.get((req.success_event,))
    funnel = {k[0]: r for k, r in outs.items() if r["stage"] == "funnel"}

    secs, h = latest_visible(ds.secondary_by_delivery.get(did, []), ("metric",), as_of)
    hidden["secondary_reports"] += h
    secondary = secs.get((req.secondary_metric,))  # decision E: match by name only
    ignored.update(k[0] for k in secs if k[0] != req.secondary_metric)

    segs = []
    for s in ds.segments_by_delivery.get(did, []):
        if s["reported_on"] <= as_of:
            segs.append(s)
        else:
            hidden["video_segment_metrics"] += 1
    segs.sort(key=lambda s: s["segment_start_ms"])

    others = {k[0]: r for k, r in secs.items() if k[0] != req.secondary_metric}
    return DeliveryEvidence(delivery=d, outcome=outcome, funnel=funnel, secondary=secondary,
                            segments=segs, as_of=as_of, other_secondary=others)


def build_case_view(ds: Dataset, case_id: str) -> CaseView:
    req = ds.requests[case_id]
    as_of = req.as_of
    hidden = {k: 0 for k in ("delivery_report", "outcome_reports", "secondary_reports",
                             "ad_limits", "ab_tests", "video_segment_metrics")}
    ignored: set[str] = set()

    scopes = list(ds.scopes_by_case.get(case_id, []))
    campaign_ads = ds.ads_by_campaign.get(req.campaign_id, [])
    client_ads = {a["ad_id"]: a for a in campaign_ads if a["ad_source"] == "campaign"}
    peer_ads = {a["ad_id"]: a for a in campaign_ads if a["ad_source"] == "peer"}

    evidence: dict[str, DeliveryEvidence] = {}
    for s in scopes:
        for d in ds.deliveries_by_scope.get(s["scope_id"], []):
            if d["delivery_date"] > as_of:
                hidden["delivery_report"] += 1
                continue
            evidence[d["delivery_id"]] = _delivery_evidence(ds, d, req, hidden, ignored)

    # Peer deliveries: peer ads of this campaign, in peer scopes (case_id NULL).
    peer_evidence: dict[str, DeliveryEvidence] = {}
    for ad_id in peer_ads:
        for d in ds.deliveries_by_ad.get(ad_id, []):
            if d["delivery_date"] > as_of:
                hidden["delivery_report"] += 1
                continue
            pe = _delivery_evidence(ds, d, req, hidden, set())
            # Peers report their own outcome event and measurement definition;
            # keep every outcome-stage snapshot so comparability can be judged.
            outs, _ = latest_visible(ds.outcomes_by_delivery.get(d["delivery_id"], []), ("event",), as_of)
            pe.outcome = pe.outcome or next((r for r in outs.values() if r["stage"] == "outcome"), None)
            peer_evidence[d["delivery_id"]] = pe

    limits: list[LimitView] = []
    for s in scopes:
        for r in ds.limits_by_scope.get(s["scope_id"], []):
            if r["reported_on"] > as_of:
                hidden["ad_limits"] += 1
                continue
            limits.append(LimitView(row=r, in_effect=r["effective_on"] <= as_of))

    ab: dict[str, list[dict]] = {}
    comparison_ids = {r["comparison_id"] for did in evidence for r in ds.ab_by_delivery.get(did, [])}
    for cid in sorted(comparison_ids):
        rows = ds.ab_by_comparison[cid]
        visible = [r for r in rows if r["reported_on"] <= as_of and r["delivery_id"] in evidence]
        hidden["ab_tests"] += len(rows) - len(visible)
        if visible:
            ab[cid] = visible

    return CaseView(
        request=req,
        brief=ds.briefs[req.campaign_id],
        scopes=scopes,
        client_ads=client_ads,
        peer_ads=peer_ads,
        evidence=evidence,
        peer_evidence=peer_evidence,
        limits=limits,
        ab_tests=ab,
        hidden_after_cutoff=hidden,
        ignored_secondary_metrics=ignored,
    )

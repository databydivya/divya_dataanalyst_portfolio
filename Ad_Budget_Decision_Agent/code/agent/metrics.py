"""Exact per-(scope, ad) metrics and the funding gate. Python only.

Rates are percentages. Values are rounded to 2 decimals only for display
(`as_output`); comparisons use the exact values.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .asof import CaseView, DeliveryEvidence, report_status
from .limits import ResolvedLimit


def meets(value: float | None, operator: str, limit: float) -> bool | None:
    if value is None:
        return None
    if operator == "<=":
        return value <= limit
    if operator == ">=":
        return value >= limit
    raise ValueError(operator)


@dataclass
class AdScopeMetrics:
    scope_id: str
    ad_id: str
    delivery_ids: list[str]
    spend_usd: float
    outcomes: int | None             # None unless every pooled delivery is confirmed
    outcome_status: str
    outcome_report_ids: list[str]
    sec_numerator: int | None
    sec_denominator: int | None
    sec_status: str
    sec_report_ids: list[str]
    secondary_rate: float | None      # percent; None if pending/unavailable/denominator 0
    meets_limit: bool | None
    cost_per_outcome: float | None    # None if outcomes is None or 0
    net_value: float | None           # outcomes*value - spend, when outcome_value_usd is given

    def primary_value(self, objective: str) -> float | None:
        return {"cost_per_outcome": self.cost_per_outcome,
                "max_confirmed_outcomes": None if self.outcomes is None else float(self.outcomes),
                "net_value": self.net_value}[objective]


def _pool_status(statuses: list[str]) -> str:
    for s in ("pending", "unavailable"):
        if s in statuses:
            return s
    return "confirmed"


def compute_metrics(view: CaseView, scope_id: str, ad_id: str,
                    delivery_ids: list[str] | None = None) -> AdScopeMetrics | None:
    """Pool the ad's deliveries in this exact scope (decision H).

    `delivery_ids` restricts the pool, e.g. to the deliveries the A/B arm
    reading assigned to an arm (decision F). Returns None if the ad has no
    delivery in the scope at the cutoff.
    """
    evs: list[DeliveryEvidence] = view.evidence_for(scope_id, ad_id)
    if delivery_ids is not None:
        evs = [e for e in evs if e.delivery["delivery_id"] in set(delivery_ids)]
    if not evs:
        return None
    req = view.request

    spend = sum(e.delivery["spend_usd"] for e in evs)
    o_status = _pool_status([e.outcome_status for e in evs])
    outcomes = sum(e.outcome["count"] for e in evs) if o_status == "confirmed" else None
    s_status = _pool_status([e.secondary_status for e in evs])
    num = den = None
    if s_status == "confirmed":
        num = sum(e.secondary["numerator"] for e in evs)
        den = sum(e.secondary["denominator"] for e in evs)
    rate = (100.0 * num / den) if (num is not None and den) else None
    if s_status == "confirmed" and not den:
        s_status = "unavailable"  # zero denominator
    cpo = (spend / outcomes) if outcomes else None
    net = (outcomes * req.outcome_value_usd - spend) if (outcomes is not None and req.outcome_value_usd is not None) else None

    return AdScopeMetrics(
        scope_id=scope_id, ad_id=ad_id,
        delivery_ids=[e.delivery["delivery_id"] for e in evs],
        spend_usd=spend, outcomes=outcomes, outcome_status=o_status,
        outcome_report_ids=[e.outcome["report_id"] for e in evs if e.outcome],
        sec_numerator=num, sec_denominator=den, sec_status=s_status,
        sec_report_ids=[e.secondary["report_id"] for e in evs if e.secondary],
        secondary_rate=rate,
        meets_limit=meets(rate, req.secondary_operator, req.secondary_limit_pct),
        cost_per_outcome=cpo, net_value=net,
    )


@dataclass(frozen=True)
class SecondaryCheck:
    """A second safety check the question states explicitly (overrides decision E
    for that metric only), e.g. live_mode_misrouting_rate <= 0."""
    metric: str
    operator: str
    limit_pct: float


@dataclass
class CheckResult:
    check: SecondaryCheck
    numerator: int | None
    denominator: int | None
    rate: float | None
    status: str
    report_ids: list[str]
    meets_limit: bool | None


def evaluate_check(view: CaseView, m: "AdScopeMetrics", check: SecondaryCheck) -> CheckResult:
    """Pool the named metric over the same deliveries as the primary metrics."""
    rows = [view.evidence[d].other_secondary.get(check.metric) for d in m.delivery_ids]
    statuses = [report_status(r, "numerator", view.as_of) for r in rows]
    status = _pool_status(statuses)
    num = den = rate = None
    if status == "confirmed":
        num = sum(r["numerator"] for r in rows)
        den = sum(r["denominator"] for r in rows)
        if den:
            rate = 100.0 * num / den
        else:
            status = "unavailable"
    return CheckResult(check, num, den, rate, status, [r["report_id"] for r in rows if r],
                       meets(rate, check.operator, check.limit_pct))


@dataclass
class ExtraRules:
    """Rules the parser extracts from the question (decision C). Defaults = none."""
    closed_scope_ids: set[str] = field(default_factory=set)
    min_confirmed_outcomes: int | None = None
    test_slot_scope_ids: set[str] = field(default_factory=set)
    extra_checks: list[SecondaryCheck] = field(default_factory=list)


@dataclass
class Gate:
    fundable: bool
    reasons: list[str]  # why not fundable (empty when fundable)


def funding_gate(view: CaseView, m: AdScopeMetrics, rules: ExtraRules,
                 limit: ResolvedLimit | None) -> Gate:
    """Decision 4 + H: every condition must hold; unknown fails."""
    why: list[str] = []
    scope = next((s for s in view.scopes if s["scope_id"] == m.scope_id), None)
    if m.ad_id not in view.client_ads:
        why.append("not a client ad")
    if scope is None or scope["eligible"] != 1:
        why.append("scope not eligible")
    if m.scope_id in rules.closed_scope_ids:
        why.append("scope closed by request")
    if m.outcome_status != "confirmed":
        why.append(f"primary outcome {m.outcome_status}")
    test_slot = m.scope_id in rules.test_slot_scope_ids
    if m.outcomes is not None and m.outcomes <= 0 and not test_slot:
        why.append("no confirmed outcomes")
    if (rules.min_confirmed_outcomes is not None and m.outcomes is not None
            and m.outcomes < rules.min_confirmed_outcomes and not test_slot):
        why.append(f"{m.outcomes} outcomes < required {rules.min_confirmed_outcomes}")
    if m.meets_limit is None:
        why.append(f"secondary {m.sec_status}")
    elif m.meets_limit is False:
        why.append("secondary misses limit")
    for check in rules.extra_checks:
        cr = evaluate_check(view, m, check)
        if cr.meets_limit is None:
            why.append(f"extra check {check.metric} {cr.status}")
        elif cr.meets_limit is False:
            why.append(f"extra check {check.metric} misses {check.operator} {check.limit_pct:g}%")
    if limit is not None and limit.spend_cap is not None and limit.spend_cap <= 0:
        why.append("ad limit is $0")
    if limit is not None and limit.unit_cap is not None and limit.unit_cap <= 0:
        why.append("no remaining unit capacity")
    if scope is not None and scope["max_spend_usd"] is not None and scope["max_spend_usd"] <= 0:
        why.append("scope cap is $0")
    return Gate(not why, why)


def spend_room(view: CaseView, m: AdScopeMetrics, limit: ResolvedLimit | None) -> float | None:
    """Max spend for this ad in this scope from ad-level limits (None = no ad-level cap).

    A unit cap converts to spend at the ad's historical cost per outcome.
    The scope cap and budget are applied by the allocator (decision D).
    """
    caps = []
    if limit is not None:
        if limit.spend_cap is not None:
            caps.append(limit.spend_cap)
        if limit.unit_cap is not None:
            caps.append(limit.unit_cap * m.cost_per_outcome if m.cost_per_outcome else 0.0)
    return min(caps) if caps else None

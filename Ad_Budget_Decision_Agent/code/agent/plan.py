"""Deterministic core: case view + extracted rules -> metrics, gates, allocations.

The AI layers (rule parse, arm assignment, creative judgment, rationale) feed
`ExtraRules`, limit labels and arm delivery sets in; everything here is exact.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .allocate import Allocation, Block, Candidate, book_blocks, fill_to_caps
from .asof import CaseView
from .limits import ResolvedLimit, resolve_limits
from .metrics import AdScopeMetrics, ExtraRules, Gate, compute_metrics, evaluate_check, funding_gate, spend_room
from .netvalue import NetValue, block_net


@dataclass
class BlockOffer:
    """A signed block (from the question or a limit note, via the parser)."""
    ad_id: str
    scope_id: str
    price: float
    contribution: float | None = None   # per outcome, before incentive (net_value)


@dataclass
class PlanInputs:
    rules: ExtraRules = field(default_factory=ExtraRules)
    limit_labels: dict[str, str] = field(default_factory=dict)
    mode: str = "fill_to_caps"           # or "block"
    blocks: list[BlockOffer] = field(default_factory=list)
    max_blocks: int = 1
    pooled_deliveries: dict[tuple[str, str], list[str]] = field(default_factory=dict)  # decision F
    # Decision F (+ 2026-12-12): when an ad has several deliveries in one scope
    # and any is an A/B arm delivery, only an AI arm assignment in
    # `pooled_deliveries` makes it fundable. Without one (including the
    # rules-only fallback) it is never funded: unknown = fail.


@dataclass
class Row:
    metrics: AdScopeMetrics
    gate: Gate
    limit: ResolvedLimit | None
    room: float | None
    block_value: NetValue | None = None
    pooling: str = "single"   # single | ai_assigned | unreviewed_blocked
    extra_checks: list = field(default_factory=list)   # metrics.CheckResult per question-stated check


def needs_arm_review(view: CaseView, scope_id: str, ad_id: str) -> bool:
    evs = view.evidence_for(scope_id, ad_id)
    if len(evs) < 2:
        return False
    in_view = {r["delivery_id"] for rows in view.ab_tests.values() for r in rows}
    return any(e.delivery["delivery_id"] in in_view for e in evs)


@dataclass
class PlanResult:
    rows: list[Row]
    allocations: list[Allocation]
    unallocated: float
    limits: dict[tuple[str, str], ResolvedLimit]


def build_rows(view: CaseView, inputs: PlanInputs) -> tuple[list[Row], dict]:
    limits = resolve_limits(view, inputs.limit_labels)
    pairs = sorted({(e.delivery["scope_id"], e.delivery["ad_id"]) for e in view.evidence.values()})
    rows: list[Row] = []
    for scope_id, ad_id in pairs:
        assigned = inputs.pooled_deliveries.get((scope_id, ad_id))
        m = compute_metrics(view, scope_id, ad_id, assigned)
        if m is None:
            continue
        lim = limits.get((scope_id, ad_id))
        gate = funding_gate(view, m, inputs.rules, lim)
        pooling = "single"
        if assigned is not None:
            pooling = "ai_assigned"
        elif needs_arm_review(view, scope_id, ad_id):
            pooling = "unreviewed_blocked"
            gate.fundable = False
            gate.reasons.append("A/B arm deliveries not assigned by the AI; "
                                "pooled result unknown, so not funded (decision F)")
        checks = [evaluate_check(view, m, c) for c in inputs.rules.extra_checks]
        rows.append(Row(m, gate, lim, spend_room(view, m, lim), pooling=pooling, extra_checks=checks))
    return rows, limits


def _fill_value(m: AdScopeMetrics, objective: str) -> float | None:
    if objective == "net_value":
        if m.net_value is None or not m.spend_usd:
            return None
        return m.net_value / m.spend_usd       # net per dollar of observed spend
    return m.primary_value(objective)


def plan(view: CaseView, inputs: PlanInputs | None = None) -> PlanResult:
    inputs = inputs or PlanInputs()
    req = view.request
    rows, limits = build_rows(view, inputs)
    budget = req.budget_usd

    if inputs.mode == "fill_to_caps":
        cands = []
        for r in rows:
            if not r.gate.fundable:
                continue
            value = _fill_value(r.metrics, req.objective)
            if value is None:   # e.g. net_value with no per-outcome value outside a block
                r.gate.fundable = False
                r.gate.reasons.append(f"no {req.objective} value to rank by")
                continue
            cands.append(Candidate(r.metrics.ad_id, r.metrics.scope_id, value,
                                   tiebreak=float(r.metrics.outcomes or 0), ad_room=r.room))
        scope_caps = {s["scope_id"]: s["max_spend_usd"] for s in view.scopes}
        allocs, left = fill_to_caps(cands, scope_caps, budget, req.objective)
    elif inputs.mode == "block":
        by_pair = {(r.metrics.scope_id, r.metrics.ad_id): r for r in rows}
        blocks: list[Block] = []
        for b in inputs.blocks:
            r = by_pair.get((b.scope_id, b.ad_id))
            if r is None or not r.gate.fundable or not r.metrics.spend_usd:
                continue
            m = r.metrics
            if req.objective == "net_value":
                if b.contribution is None:
                    continue
                nv = block_net(m.outcomes, m.spend_usd, b.price, b.contribution, req.incentive_cost_usd)
                r.block_value = nv
                value = nv.net
            else:
                proj = block_net(m.outcomes, m.spend_usd, b.price, 0.0).projected_outcomes
                r.block_value = NetValue(proj, 0.0, 0.0, b.price, -b.price)
                value = (b.price / proj if proj else float("inf")) if req.objective == "cost_per_outcome" else proj
            blocks.append(Block(b.ad_id, b.scope_id, b.price, value, tiebreak=float(m.outcomes)))
        allocs, left = book_blocks(blocks, budget, req.objective, inputs.max_blocks)
    else:
        raise ValueError(f"unknown mode {inputs.mode}")
    return PlanResult(rows, allocs, left, limits)

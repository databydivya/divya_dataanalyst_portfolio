"""The two allocation modes (decision B). Pure functions, no I/O.

fill_to_caps: rank fundable (ad, scope) candidates by the objective and fill
  each up to min(budget left, scope cap left, ad-level room), best first.
block: all-or-nothing blocks at their signed price; at most `max_blocks`
  are booked, each only if its whole price fits the budget left. For
  net_value a block must have net > 0.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

INF = math.inf


@dataclass(frozen=True)
class Candidate:
    ad_id: str
    scope_id: str
    objective_value: float     # cost per outcome / outcomes / net value per dollar
    tiebreak: float = 0.0      # higher is better (e.g. outcomes)
    ad_room: float | None = None


@dataclass(frozen=True)
class Allocation:
    ad_id: str
    scope_id: str
    amount_usd: float


def rank_key(objective: str):
    """Sort key: best candidate first. Ties fall back to tiebreak, then IDs."""
    if objective == "cost_per_outcome":       # lower is better
        return lambda c: (c.objective_value, -c.tiebreak, c.scope_id, c.ad_id)
    if objective in ("max_confirmed_outcomes", "net_value"):   # higher is better
        return lambda c: (-c.objective_value, -c.tiebreak, c.scope_id, c.ad_id)
    raise ValueError(f"unknown objective {objective}")


def _money(x: float) -> float:
    return round(x + 0.0, 2)


def fill_to_caps(candidates: list[Candidate], scope_caps: dict[str, float | None],
                 budget: float, objective: str) -> tuple[list[Allocation], float]:
    """Returns (allocations, unallocated). A scope missing from scope_caps or
    mapped to None has no scope-level cap (decision D)."""
    left = budget
    scope_left = {s: (INF if c is None else c) for s, c in scope_caps.items()}
    out: list[Allocation] = []
    seen: set[tuple[str, str]] = set()
    for c in sorted(candidates, key=rank_key(objective)):
        if (c.scope_id, c.ad_id) in seen:
            raise ValueError(f"duplicate candidate {c.scope_id}/{c.ad_id}")
        seen.add((c.scope_id, c.ad_id))
        room = min(left, scope_left.get(c.scope_id, INF), INF if c.ad_room is None else c.ad_room)
        room = _money(math.floor(room * 100) / 100) if room != INF else room
        if room <= 0:
            continue
        out.append(Allocation(c.ad_id, c.scope_id, room))
        left = _money(left - room)
        scope_left[c.scope_id] = scope_left.get(c.scope_id, INF) - room
        if left <= 0:
            break
    return out, _money(left)


@dataclass(frozen=True)
class Block:
    ad_id: str
    scope_id: str
    price: float
    objective_value: float     # projected net (net_value), projected outcomes, or projected cost/outcome
    tiebreak: float = 0.0


def book_blocks(blocks: list[Block], budget: float, objective: str,
                max_blocks: int = 1) -> tuple[list[Allocation], float]:
    left = budget
    out: list[Allocation] = []
    used_scopes: set[str] = set()
    key = rank_key(objective)
    for b in sorted(blocks, key=lambda b: key(Candidate(b.ad_id, b.scope_id, b.objective_value, b.tiebreak))):
        if len(out) >= max_blocks:
            break
        if objective == "net_value" and not b.objective_value > 0:
            continue
        if objective == "max_confirmed_outcomes" and not b.objective_value > 0:
            continue
        if b.scope_id in used_scopes or b.price > left + 1e-9 or b.price <= 0:
            continue
        out.append(Allocation(b.ad_id, b.scope_id, _money(b.price)))
        used_scopes.add(b.scope_id)
        left = _money(left - b.price)
    return out, _money(left)

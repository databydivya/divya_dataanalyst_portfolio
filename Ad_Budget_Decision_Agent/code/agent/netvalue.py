"""net_value math. The price paid is always subtracted (README, decided 2026-12-12).

Observed history: gross = outcomes * value_per_outcome, net = gross - spend.
Block:            projected = floor(outcomes / spend * block_price)
                  gross = projected * (contribution - incentive)
                  net = gross - block_price
A block with net <= 0 is never funded.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from fractions import Fraction


@dataclass(frozen=True)
class NetValue:
    projected_outcomes: int | None   # None for observed history
    unit_value: float                # contribution (or value) minus incentive, per outcome
    gross: float
    price: float
    net: float


def observed_net(outcomes: int, spend: float, value_per_outcome: float, incentive: float | None = None) -> NetValue:
    unit = value_per_outcome - (incentive or 0.0)
    gross = outcomes * unit
    return NetValue(None, unit, gross, spend, gross - spend)


def project_outcomes(outcomes: int, spend: float, price: float) -> int:
    """floor(outcomes / spend * price), exact (no float rounding at whole numbers)."""
    if spend <= 0:
        raise ValueError("historical spend must be positive")
    q = Fraction(outcomes) * Fraction(str(price)) / Fraction(str(spend))
    return math.floor(q)


def block_net(outcomes: int, spend: float, price: float, contribution: float,
              incentive: float | None = None) -> NetValue:
    projected = project_outcomes(outcomes, spend, price)
    unit = contribution - (incentive or 0.0)
    gross = projected * unit
    return NetValue(projected, unit, gross, price, gross - price)


# ---- fallback extraction of signed contributions (the parser normally supplies these)

_LIMIT_CONTRIB = re.compile(r"Contribution is \$([\d.]+) per qualifying", re.I)
_QUESTION_CONTRIB = re.compile(r"\$([\d.]+) per qualifying \w+ for (ad_\d+)", re.I)


def contribution_from_limit_note(reason: str) -> float | None:
    """Signed per-outcome contribution in an in-force limit note, before incentive."""
    m = _LIMIT_CONTRIB.search(reason or "")
    return float(m.group(1)) if m else None


def contributions_from_question(question: str) -> dict[str, float]:
    """'$22 per qualifying unit for ad_09 and $25 for ad_11' -> {ad_09: 22, ad_11: 25}."""
    out: dict[str, float] = {}
    first = _QUESTION_CONTRIB.search(question)
    if not first:
        return out
    out[first.group(2)] = float(first.group(1))
    for m in re.finditer(r"\$([\d.]+) for (ad_\d+)", question[first.end():]):
        out[m.group(2)] = float(m.group(1))
    return out

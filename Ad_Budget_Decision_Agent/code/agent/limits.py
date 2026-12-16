"""Resolve which ad_limits apply to each (scope, ad) at the cutoff.

Python owns the dates: a limit applies only if it was reported and took
effect on or before as_of. Whether a note is in force, superseded or not
approved comes from the rule parser's labels (decision A). When no label is
given (fallback path), a start-anchored text rule supplies one.

Among the applicable in-force limits for a (scope, ad), the latest
effective_on wins (ties: latest reported_on). In the data every
provisional/preliminary limit has an earlier effective date than the signed
one that replaces it, so this also handles notes without an explicit label.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .asof import CaseView

IN_FORCE, SUPERSEDED, NOT_APPROVED = "in_force", "superseded", "not_approved"
LABELS = (IN_FORCE, SUPERSEDED, NOT_APPROVED)

# Anchored at the start: signed notes can mention "preliminary" later on.
_SUPERSEDED_START = re.compile(
    r"^\s*(earlier provisional|preliminary|the preliminary|provisional accelerated quote)", re.I)
_NOT_APPROVED_ANY = re.compile(r"not approved for the current booking", re.I)
_NOT_CURRENT_START = re.compile(r"^\s*next[- ](cycle|booking proposal)", re.I)


def rule_label(reason: str) -> str:
    """Fallback label for a limit note when the AI gave none."""
    if _NOT_APPROVED_ANY.search(reason) or _NOT_CURRENT_START.search(reason):
        return NOT_APPROVED
    if _SUPERSEDED_START.search(reason):
        return SUPERSEDED
    return IN_FORCE


@dataclass
class ResolvedLimit:
    scope_id: str
    ad_id: str
    spend_cap: float | None          # max_spend_usd of the winning limit
    unit_cap: int | None             # remaining_capacity of the winning limit
    limit_id: str | None
    reason: str | None
    ignored: list[tuple[str, str]] = field(default_factory=list)  # (limit_id, why)


def resolve_limits(view: CaseView, labels: dict[str, str] | None = None) -> dict[tuple[str, str], ResolvedLimit]:
    """Return the applicable limit per (scope_id, ad_id) that has any visible limit."""
    labels = labels or {}
    bad = {k: v for k, v in labels.items() if v not in LABELS}
    if bad:
        raise ValueError(f"unknown limit labels: {bad}")

    groups: dict[tuple[str, str], list] = {}
    for lv in view.limits:
        groups.setdefault((lv.row["scope_id"], lv.row["ad_id"]), []).append(lv)

    out: dict[tuple[str, str], ResolvedLimit] = {}
    for (scope_id, ad_id), lvs in groups.items():
        ignored: list[tuple[str, str]] = []
        candidates = []
        for lv in lvs:
            r = lv.row
            if not lv.in_effect:
                ignored.append((r["limit_id"], f"effective {r['effective_on']} after as_of"))
                continue
            label = labels.get(r["limit_id"]) or rule_label(r["reason"])
            if label != IN_FORCE:
                ignored.append((r["limit_id"], label))
                continue
            candidates.append(r)
        if candidates:
            win = max(candidates, key=lambda r: (r["effective_on"], r["reported_on"]))
            for r in candidates:
                if r is not win:
                    ignored.append((r["limit_id"], f"replaced by {win['limit_id']}"))
            out[(scope_id, ad_id)] = ResolvedLimit(scope_id, ad_id, win["max_spend_usd"],
                                                   win["remaining_capacity"], win["limit_id"],
                                                   win["reason"], ignored)
        else:
            out[(scope_id, ad_id)] = ResolvedLimit(scope_id, ad_id, None, None, None, None, ignored)
    return out

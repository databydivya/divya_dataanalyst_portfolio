"""A/B arm delivery assignment (decision F) and exact per-arm results.

For comparisons where an arm has several deliveries, the AI reads the
assignment_method notes and decides, per delivery, include or exclude
(with a reason), whether the pooled result is valid, and whether a single
element can be credited. It may not move a delivery to another arm.
Python validates the answer and sums only included deliveries.

Comparisons with one delivery per arm need no AI: every delivery counts.
Without a valid AI answer, multi-delivery arms stay unassigned, and the
affected ads are not funded (decision of 2026-12-12).
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field

from .asof import CaseView
from .llm import DailyQuotaExceeded, GeminiClient, LLMError, read_cache, stable_hash, write_cache
from .metrics import meets

ARMS_VERSION = "arms-v2"
NAMESPACE = "arm_assign"
STATUSES = ("valid", "pending", "invalid")

SYSTEM = """You review A/B comparison records for a marketing agency. For each comparison you get every arm's
deliveries with their assignment notes, the changed element and what was held fixed.
Decide, for every delivery, whether it belongs in its arm's pooled result. Exclude a delivery when its notes show it
was not drawn from the comparison's assignment roster or audience (e.g. refills from an expanded or unlinked pool,
a separate scope, overlapping or repeat subjects, keys that cannot be joined). Keep deliveries that were preassigned on
the same roster with disjoint subjects. Never move a delivery to a different arm.
Then check the deliveries you keep: if the notes say a kept delivery was itself changed after assignment (re-paced or
retargeted to a different audience, limited to a self-selected subset such as opt-in responders, or counted with
keys that cannot be reconciled), the comparison is "invalid" and no element can be credited, even after excluding a refill.

Return a JSON array, one object per comparison:
{"comparison_id": str,
 "arms": [{"arm_id": str, "include": [delivery_id], "exclude": [{"delivery_id": str, "reason": str}]}],
 "result_status": "valid"|"pending"|"invalid",   // pending if a check named in the notes is still open; invalid if assignment was broken
 "element_credit_allowed": bool,   // true only if the arms differ in one element and assignment held
 "note": str}                      // one or two sentences quoting the decisive phrase"""


@dataclass
class ArmDecision:
    comparison_id: str
    include: dict[str, list[str]]                  # arm_id -> included delivery_ids
    exclude: dict[str, str]                        # delivery_id -> reason
    result_status: str
    element_credit_allowed: bool
    note: str
    source: str                                    # "ai" | "single" | "unassigned"
    errors: list[str] = field(default_factory=list)
    usage: dict | None = None


def _arms(rows: list[dict]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for r in rows:
        out.setdefault(r["arm_id"], []).append(r["delivery_id"])
    return {a: sorted(ds) for a, ds in sorted(out.items())}


def needs_ai(rows: list[dict]) -> bool:
    return any(len(ds) > 1 for ds in _arms(rows).values())


def payload(view: CaseView, cid: str) -> dict:
    rows = view.ab_tests[cid]
    first = rows[0]
    arms = []
    for arm_id, dids in _arms(rows).items():
        arms.append({"arm_id": arm_id, "deliveries": [
            {"delivery_id": d,
             "scope_id": view.evidence[d].delivery["scope_id"],
             "ad_id": view.evidence[d].delivery["ad_id"],
             "delivery_date": view.evidence[d].delivery["delivery_date"],
             "assignment_note": next(r["assignment_method"] for r in rows if r["delivery_id"] == d)}
            for d in dids],
            "changed_element": next(r["changed_element"] for r in rows if r["arm_id"] == arm_id)})
    return {"comparison_id": cid, "held_fixed": first["held_fixed"], "reported_on": first["reported_on"], "arms": arms}


def validate(view: CaseView, cid: str, raw: dict) -> ArmDecision:
    truth = _arms(view.ab_tests[cid])
    errs: list[str] = []
    include: dict[str, list[str]] = {}
    exclude: dict[str, str] = {}
    by_arm = {a.get("arm_id"): a for a in raw.get("arms") or [] if isinstance(a, dict)}
    for arm_id, dids in truth.items():
        a = by_arm.get(arm_id, {})
        inc = [d for d in a.get("include") or [] if d in dids]
        exc = {e.get("delivery_id"): str(e.get("reason", ""))[:300] for e in a.get("exclude") or []
               if isinstance(e, dict) and e.get("delivery_id") in dids}
        stray = [d for d in (a.get("include") or []) if d not in dids] + \
                [e.get("delivery_id") for e in (a.get("exclude") or []) if isinstance(e, dict) and e.get("delivery_id") not in dids]
        if stray:
            errs.append(f"{arm_id}: deliveries not in this arm ignored: {stray}")
        both = set(inc) & set(exc)
        missing = set(dids) - set(inc) - set(exc)
        if both or missing:
            errs.append(f"{arm_id}: incomplete or conflicting assignment (both={sorted(both)}, missing={sorted(missing)})")
            return ArmDecision(cid, {}, {}, "invalid", False, "", "unassigned", errs)
        include[arm_id] = sorted(inc)
        exclude.update(exc)
    status = raw.get("result_status")
    if status not in STATUSES:
        errs.append(f"bad result_status {status}")
        status = "invalid"
    if any(not v for v in include.values()) and status == "valid":
        errs.append("an arm has no included delivery; result cannot be valid")
        status = "invalid"
    credit = bool(raw.get("element_credit_allowed")) and status == "valid"
    return ArmDecision(cid, include, exclude, status, credit, str(raw.get("note", ""))[:600], "ai", errs)


def assign_arms(views: list[CaseView], client: GeminiClient | None, batch_size: int = 15,
                log=print) -> dict[tuple[str, str], ArmDecision]:
    """Returns {(case_id, comparison_id): ArmDecision} for every visible comparison."""
    out: dict[tuple[str, str], ArmDecision] = {}
    todo = []
    for v in views:
        for cid, rows in v.ab_tests.items():
            key = (v.request.case_id, cid)
            if not needs_ai(rows):
                out[key] = ArmDecision(cid, _arms(rows), {}, "valid", True, "", "single")
                continue
            p = payload(v, cid)
            h = stable_hash({"v": ARMS_VERSION, "system": SYSTEM, "p": p, "model": client.model if client else None})
            hit = read_cache(NAMESPACE, f"{v.request.case_id}__{cid}", h) if client else None
            if hit:
                d = validate(v, cid, hit["response"])
                d.usage = hit["usage"]
                out[key] = d
            else:
                todo.append((v, cid, p, h))

    stop = client is None
    for i in range(0, len(todo), batch_size):
        chunk = todo[i:i + batch_size]
        if not stop:
            try:
                parsed, usage, call_id = client.generate_json(
                    SYSTEM, json.dumps([p for _, _, p, _ in chunk], ensure_ascii=False), tag=f"{NAMESPACE}:{chunk[0][1]}")
                by_id = {r.get("comparison_id"): r for r in parsed if isinstance(r, dict)} if isinstance(parsed, list) else {}
                share = {k: round(val / len(chunk), 1) for k, val in usage.__dict__.items()}
                for v, cid, _, h in chunk:
                    raw = by_id.get(cid)
                    if raw is None:
                        continue
                    entry = {"case_id": v.request.case_id, "comparison_id": cid, "model": client.model,
                             "input_hash": h, "response": raw,
                             "usage": {"call_id": call_id, "batch_size": len(chunk),
                                       "call_totals": usage.__dict__, "share": share}}
                    write_cache(NAMESPACE, f"{v.request.case_id}__{cid}", entry)
                    d = validate(v, cid, raw)
                    d.usage = entry["usage"]
                    out[(v.request.case_id, cid)] = d
            except DailyQuotaExceeded as e:
                log(f"stopping arm assignment: {e}")
                stop = True
            except LLMError as e:
                log(f"arm assignment failed at {chunk[0][1]}: {e}")
        for v, cid, _, _ in chunk:
            out.setdefault((v.request.case_id, cid), ArmDecision(
                cid, {}, {}, "invalid", False, "", "unassigned", ["AI arm assignment unavailable"]))
    return out


def pooled_deliveries(view: CaseView, decisions: dict[tuple[str, str], ArmDecision]) -> dict[tuple[str, str], list[str]]:
    """PlanInputs.pooled_deliveries from AI-assigned comparisons: per (scope, ad),
    the included deliveries. Unassigned comparisons contribute nothing."""
    out: dict[tuple[str, str], list[str]] = {}
    for (case_id, cid), d in decisions.items():
        if case_id != view.request.case_id or d.source != "ai":
            continue
        for dids in d.include.values():
            for did in dids:
                e = view.evidence[did]
                out.setdefault((e.delivery["scope_id"], e.delivery["ad_id"]), []).append(did)
    return {k: sorted(set(v)) for k, v in out.items()}


@dataclass
class ArmResult:
    arm_id: str
    delivery_ids: list[str]
    ad_ids: list[str]
    scope_ids: list[str]
    spend_usd: float
    outcomes: int | None
    outcome_status: str
    sec_numerator: int | None
    sec_denominator: int | None
    secondary_rate: float | None
    sec_status: str
    meets_limit: bool | None
    cost_per_outcome: float | None
    report_ids: list[str]


def arm_results(view: CaseView, d: ArmDecision) -> list[ArmResult]:
    """Exact pooled results over the included deliveries of each arm."""
    from .metrics import _pool_status
    req = view.request
    out = []
    for arm_id, dids in d.include.items():
        evs = [view.evidence[x] for x in dids]
        o_status = _pool_status([e.outcome_status for e in evs]) if evs else "unavailable"
        s_status = _pool_status([e.secondary_status for e in evs]) if evs else "unavailable"
        spend = sum(e.delivery["spend_usd"] for e in evs)
        outcomes = sum(e.outcome["count"] for e in evs) if o_status == "confirmed" else None
        num = sum(e.secondary["numerator"] for e in evs) if s_status == "confirmed" else None
        den = sum(e.secondary["denominator"] for e in evs) if s_status == "confirmed" else None
        rate = 100.0 * num / den if (num is not None and den) else None
        out.append(ArmResult(
            arm_id, dids, sorted({e.delivery["ad_id"] for e in evs}), sorted({e.delivery["scope_id"] for e in evs}),
            spend, outcomes, o_status, num, den, rate, s_status if rate is not None or s_status != "confirmed" else "unavailable",
            meets(rate, req.secondary_operator, req.secondary_limit_pct),
            spend / outcomes if outcomes else None,
            [e.outcome["report_id"] for e in evs if e.outcome] + [e.secondary["report_id"] for e in evs if e.secondary]))
    return out

"""Python side of proposed tests: when a test is required, the single base ad,
and cost / capacity / timing / deadline from the request and in-effect limit notes.

The AI may describe a test (arms, varied element, decision rule); every number on
it (cost, budget fit, days, result date, deadline fit) is computed here.
"""
from __future__ import annotations

import datetime as dt
import math
import re

from .asof import CaseView
from .parser import ParsedRules
from .plan import PlanResult

MONTHS = {m: i for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july", "august",
                                      "september", "october", "november", "december"], 1)}
WORDNUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7}
_DATE = r"(\d{4}-\d{2}-\d{2}|(?:January|February|March|April|May|June|July|August|September|October|November|December) \d{1,2})"
_NUMW = r"(\d+|one|two|three|four|five|six|seven)"


def r2(x):
    if x is None:
        return None
    y = round(x + 0.0, 2)
    return int(y) if y == int(y) else y


def _to_date(s: str, as_of: str) -> str:
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        return s
    month, day = s.split()
    return dt.date(int(as_of[:4]), MONTHS[month.lower()], int(day)).isoformat()


def _n(s: str) -> int:
    return WORDNUM.get(s.lower(), None) or int(s)


# ------------------------------------------------------------------ is a test required?

_EXPLICIT = re.compile(r"\b(propose|design|recommend|specify|sketch|draft|plan)\b (one |a |an |the )?"
                       r"(([\w/-]+) ){0,3}(test|experiment|comparison)\b|"
                       r"\bfor a (future|later|follow-up|next) test\b|\bopening of a later test\b", re.I)
_CONDITIONAL_ZERO = re.compile(r"test for (ad_\d+) only if the current cohort has a settled count of zero", re.I)
_MENTIONS_TEST = re.compile(r"\b(test|experiment|comparison)\b", re.I)


def current_cohort_count(view: CaseView, ad_id: str) -> tuple[int | None, str | None]:
    """Settled outcome count of the ad's latest delivery visible at as_of (the current cohort)."""
    dels = [e for e in view.evidence.values() if e.delivery["ad_id"] == ad_id]
    if not dels:
        return None, None
    latest = max(dels, key=lambda e: (e.delivery["delivery_date"], e.delivery["delivery_id"]))
    o = latest.outcome
    return (o["count"] if o else None), latest.delivery["delivery_id"]


def test_requirement(view: CaseView, parsed: ParsedRules) -> tuple[str, str]:
    """('required' | 'conditional_not_met' | 'none', reason)."""
    q = view.request.question
    m = _CONDITIONAL_ZERO.search(q)
    if m:
        count, did = current_cohort_count(view, m.group(1))
        if count == 0:
            return "required", f"condition met: current cohort {did} of {m.group(1)} has a settled count of 0"
        return "conditional_not_met", (f"current cohort {did} of {m.group(1)} is "
                                       f"{'pending' if count is None else f'settled at {count}'} at the cutoff")
    for sent in re.split(r"(?<=[.?!])\s+", q):
        if _EXPLICIT.search(sent) and not re.match(r"\s*(if|only if|when)\b", sent, re.I):
            return "required", "the request asks for a test design"
    if re.search(r"\bA/B design\b|\bhow would you test\b", q, re.I):
        return "required", "the request asks for a test design"
    if (parsed.test_slot or {}).get("media_per_arm_usd") is not None and _MENTIONS_TEST.search(q):
        return "required", "the request asks whether a priced test slot can be bought"
    if slot_terms(view).get("options") and re.search(r"\b(result|trial|test)\b", q, re.I):
        return "required", "the request asks whether a signed test slot can deliver a result"
    return "none", ""


# ------------------------------------------------------------------ slot terms from limit notes

def slot_terms(view: CaseView) -> dict:
    """Parse the in-effect limit notes that state a test slot's terms."""
    out: dict = {}
    for lv in view.limits:
        if not lv.in_effect:
            continue
        t = lv.row["reason"]
        if not re.search(r"per arm (per|each) day|per arm each day|per arm per day", t):
            continue
        out["limit_id"] = lv.row["limit_id"]
        out["scope_id"] = lv.row["scope_id"]
        m = re.search(r"(?:test slot is|begins|Start) " + _DATE, t)
        if m:
            out["start_date"] = _to_date(m.group(1), view.as_of)
        m = re.search(r"Allow " + _NUMW + r" (?:more )?days? after delivery", t, re.I) or \
            re.search(r"allow " + _NUMW + r" (?:more )?days? after delivery", t, re.I)
        if m:
            out["review_days"] = _n(m.group(1))
        m = re.search(r"\$(\d+(?:\.\d+)?) (?:for each|per) arm", t)
        if m:
            out["media_per_arm_usd"] = float(m.group(1))
        m = re.search(r"setup is \$(\d+(?:\.\d+)?)", t)
        out["setup_fee_usd"] = float(m.group(1)) if m else (0.0 if "no setup" in t else None)
        if "Standard costs" in t:
            opts = []
            for name in ("Standard", "Accelerated"):
                seg = t[t.index(name + " costs"):]
                seg = seg[:seg.index(". ") if ". " in seg else len(seg)]
                cost = float(re.search(r"costs \$(\d+(?:\.\d+)?) total", seg).group(1))
                need = int(re.search(r"needs (\d+)", seg).group(1))
                per_day = int(re.search(r"(?:delivers|deliver) (\d+) per arm per day", seg).group(1))
                avail = int(re.search(r"(\d+) (?:available|approved unique users) per arm", seg).group(1))
                opts.append({"name": name.lower(), "total_cost_usd": cost, "required_per_arm": need,
                             "available_per_arm": avail, "per_arm_per_day": per_day})
            out["options"] = opts
        else:
            need = re.search(r"(?:must book|takes) (\d+)", t)
            avail = re.search(r"(\d+) available per arm", t)
            per_day = re.search(r"(\d+) assigned per arm per day|assign (\d+) per arm each day", t)
            if need and avail and per_day:
                out["options"] = [{"name": "slot", "total_cost_usd": None, "required_per_arm": int(need.group(1)),
                                   "available_per_arm": int(avail.group(1)),
                                   "per_arm_per_day": int(per_day.group(1) or per_day.group(2))}]
    return out


def result_needed_by(view: CaseView, parsed: ParsedRules) -> str | None:
    d = (parsed.test_slot or {}).get("result_needed_by")
    if d:
        return d
    m = re.search(r"(?:by|before|result deadline(?: of)?|deadline of) " + _DATE, view.request.question)
    if m:
        return _to_date(m.group(1), view.as_of)
    m = re.search(_DATE + r" result deadline", view.request.question)
    return _to_date(m.group(1), view.as_of) if m else None


def test_feasibility(view: CaseView, parsed: ParsedRules, unallocated: float) -> dict:
    """Cost, budget fit, capacity, timing and deadline fit, all from stated terms."""
    terms = slot_terms(view)
    ts = parsed.test_slot or {}
    media = terms.get("media_per_arm_usd", ts.get("media_per_arm_usd"))
    fee = terms.get("setup_fee_usd") if terms.get("setup_fee_usd") is not None else ts.get("setup_fee_usd")
    need_by = result_needed_by(view, parsed)
    out: dict = {}
    options = []
    for o in terms.get("options", []):
        cost = o["total_cost_usd"] if o["total_cost_usd"] is not None else \
            (2 * media + (fee or 0) if media is not None else None)
        days = math.ceil(o["required_per_arm"] / o["per_arm_per_day"])
        e = {"option": o["name"], "estimated_cost_usd": r2(cost),
             "required_per_arm": o["required_per_arm"], "available_per_arm": o["available_per_arm"],
             "capacity_ok": o["required_per_arm"] <= o["available_per_arm"],
             "fits_budget": None if cost is None else cost <= unallocated + 1e-9}
        if terms.get("start_date") and terms.get("review_days") is not None:
            res = dt.date.fromisoformat(terms["start_date"]) + dt.timedelta(days=days + terms["review_days"])
            e.update({"start_date": terms["start_date"], "delivery_days": days, "review_days": terms["review_days"],
                      "result_date": res.isoformat()})
            if need_by:
                e.update({"result_needed_by": need_by, "fits_deadline": res.isoformat() <= need_by})
        options.append(e)
    if media is not None and not options:
        cost = 2 * media + (fee or 0)
        options.append({"option": "slot", "estimated_cost_usd": r2(cost), "fits_budget": cost <= unallocated + 1e-9})
    if not options:
        return out
    ok = [o for o in options if o.get("capacity_ok", True) and o.get("fits_budget") is not False
          and o.get("fits_deadline", True) is not False]
    # largest feasible slot (most recipients per arm), then the cheaper one
    chosen = max(ok, key=lambda o: (o.get("required_per_arm") or 0, -(o["estimated_cost_usd"] or 0))) if ok else options[0]
    out.update({k: v for k, v in chosen.items() if k != "option"})
    basis = (f"2 arms x ${r2(media)}" + (f" + ${r2(fee)} setup" if fee else "")) if media is not None and \
        chosen.get("option") in ("slot",) else f"{chosen['option']} slot total"
    out["cost_basis"] = basis
    out["available_for_test_usd"] = r2(unallocated)
    if len(options) > 1:
        out["slot_options"] = options
    out["feasible"] = bool(ok)
    if terms.get("limit_id"):
        out["terms_source"] = terms["limit_id"]
    return out


# ------------------------------------------------------------------ the single base ad

def base_ad(view: CaseView, res: PlanResult, parsed: ParsedRules | None = None) -> str | None:
    """1) a client ad the request names; 2) a funded ad that passes the secondary limit in the
    test-slot scope; 3) the largest funded allocation; 4) the best-ranked passing client row."""
    for a in dict.fromkeys(re.findall(r"\bad_\d+\b", view.request.question)):
        if a in view.client_ads:
            return a
    slot_scope = (parsed.test_slot or {}).get("scope_id") if parsed else None
    slot_scope = slot_scope or slot_terms(view).get("scope_id")
    passing = {(r.metrics.scope_id, r.metrics.ad_id) for r in res.rows if r.metrics.meets_limit}
    if slot_scope:
        in_slot = [a for a in res.allocations if a.scope_id == slot_scope and (a.scope_id, a.ad_id) in passing]
        if in_slot:
            return max(in_slot, key=lambda a: a.amount_usd).ad_id
    if res.allocations:
        return max(res.allocations, key=lambda a: a.amount_usd).ad_id
    for r in res.rows:
        if r.metrics.ad_id in view.client_ads and r.metrics.meets_limit:
            return r.metrics.ad_id
    return next(iter(view.client_ads), None)


def template_proposed_test(view: CaseView, res: PlanResult, parsed: ParsedRules,
                           varied: str | None = None, why: str = "") -> dict | None:
    ad = base_ad(view, res, parsed)
    if ad is None:
        return None
    req = view.request
    element = varied or "the one creative element named in the request"
    entry = {"status": "proposed", "comparison_id": None,
             "arms": [f"A: {ad} as it runs now", f"B: {ad} with one change: {element}"],
             "varied": [element],
             "held_fixed": ["base ad " + ad, "audience", "placement and scope", "media per arm", "schedule",
                            "outcome definition"],
             "decision_rule": (f"Switch to B only if its {req.objective.replace('_', ' ')} beats A on settled "
                               f"{req.success_event} results and {req.secondary_metric} stays "
                               f"{req.secondary_operator} {r2(req.secondary_limit_pct)}%; otherwise keep A."),
             "source": "template", "template_reason": why}
    entry.update(test_feasibility(view, parsed, res.unallocated))
    return entry

"""Build one output.csv row from exact results plus (optional) AI judgment.

Every number in the JSON cells comes from Python. The AI judgment supplies
only text (findings, creative recommendations, proposed test designs,
rationale), and is validated before it is used. Without it, rules-only
templates fill the text.
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import json
import math
import re

from .arms import ArmDecision, arm_results
from .asof import CaseView
from .parser import ParsedRules
from .plan import PlanResult, Row
from .videometrics import segment_rows, video_summary
from .testplan import base_ad, template_proposed_test, test_feasibility, test_requirement  # noqa: F401

COLUMNS = ["case_id", "allocations_json", "unallocated_budget_usd", "decision_metrics_json",
           "creative_recommendations_json", "comparisons_json", "evidence_refs_json", "rationale"]


def r2(x: float | None) -> float | int | None:
    if x is None:
        return None
    y = round(x + 0.0, 2)
    return int(y) if y == int(y) else y


def _date(d: str) -> str:
    return dt.date.fromisoformat(d).strftime("%b %-d")


def _scope_name(view: CaseView, scope_id: str) -> str:
    s = next(s for s in view.scopes if s["scope_id"] == scope_id)
    return s["region"] or s["country"]


def _metric_label(name: str) -> str:
    return name.replace("_", " ").capitalize()


# ---------------------------------------------------------------- decision metrics

def decision_metrics(view: CaseView, res: PlanResult) -> list[dict]:
    req = view.request
    eligible = {s["scope_id"] for s in view.scopes if s["eligible"] == 1}
    out = []
    for row in sorted(res.rows, key=lambda r: (r.metrics.scope_id, r.metrics.ad_id)):
        m = row.metrics
        if m.scope_id not in eligible:
            continue
        unit = "count" if req.objective == "max_confirmed_outcomes" else "USD"
        value = m.primary_value(req.objective)
        status = m.outcome_status if value is not None or m.outcome_status != "confirmed" else "unavailable"
        entry = {"ad_variant_id": m.ad_id, "scope": {"scope_id": m.scope_id},
                 "spend_usd": r2(m.spend_usd), "qualifying_outcomes": m.outcomes,
                 "primary": {"name": req.objective, "unit": unit, "value": r2(value), "status": status},
                 "secondary": {"name": req.secondary_metric, "unit": "percent", "value": r2(m.secondary_rate),
                               "status": m.sec_status, "limit": r2(req.secondary_limit_pct),
                               "operator": req.secondary_operator, "meets_limit": m.meets_limit}}
        if req.objective == "net_value" and m.outcomes is not None and req.outcome_value_usd is not None:
            entry["gross_contribution_usd"] = r2(m.outcomes * req.outcome_value_usd)
            if m.net_value is not None and m.spend_usd:
                entry["net_value_per_dollar"] = r2(m.net_value / m.spend_usd)
        if row.block_value is not None:
            nv = row.block_value
            entry["block"] = {"price_usd": r2(nv.price), "projected_outcomes": nv.projected_outcomes,
                              "projection": f"floor({m.outcomes} / {r2(m.spend_usd)} * {r2(nv.price)})"}
            if req.objective == "net_value":
                entry["block"].update({"unit_value_usd": r2(nv.unit_value), "gross_contribution_usd": r2(nv.gross),
                                       "net_value_usd": r2(nv.net),
                                       "net_value_per_dollar": r2(nv.net / nv.price) if nv.price else None})
                entry["primary"] = {"name": "net_value", "unit": "USD", "value": r2(nv.net), "status": "projected"}
            else:
                entry["primary"] = {"name": req.objective, "unit": unit, "status": "projected",
                                    "value": nv.projected_outcomes if req.objective == "max_confirmed_outcomes"
                                    else r2(nv.price / nv.projected_outcomes) if nv.projected_outcomes else None}
        if row.limit is not None and row.limit.limit_id:
            entry["ad_limit"] = {"limit_id": row.limit.limit_id, "max_spend_usd": r2(row.limit.spend_cap),
                                 "remaining_units": row.limit.unit_cap}
        for cr in row.extra_checks:
            entry.setdefault("extra_checks", []).append({
                "name": cr.check.metric, "operator": cr.check.operator, "limit": r2(cr.check.limit_pct),
                "unit": "percent", "value": r2(cr.rate), "status": cr.status, "meets_limit": cr.meets_limit,
                "counts": None if cr.numerator is None else f"{cr.numerator}/{cr.denominator}"})
        if not row.gate.fundable:
            entry["not_funded_because"] = row.gate.reasons
        out.append(entry)
    return out


# ---------------------------------------------------------------- comparisons

def analyzed_comparisons(view: CaseView, decisions: dict[tuple[str, str], ArmDecision],
                         findings: dict[str, str] | None = None) -> list[dict]:
    out = []
    for cid, rows in view.ab_tests.items():
        d = decisions.get((view.request.case_id, cid))
        if d is None:
            continue
        first = {r["arm_id"]: r for r in rows}
        arms = sorted(first)
        entry = {"status": "analyzed", "comparison_id": cid, "arms": arms,
                 "varied": [first[arms[-1]]["changed_element"]],
                 "held_fixed": [first[arms[0]]["held_fixed"]],
                 "assignment_review": {"source": d.source, "result_status": d.result_status,
                                       "element_credit_allowed": d.element_credit_allowed,
                                       "excluded_deliveries": d.exclude}}
        res = []
        for a in arm_results(view, d):
            res.append({"arm_id": a.arm_id, "delivery_ids": a.delivery_ids, "ad_ids": a.ad_ids,
                        "spend_usd": r2(a.spend_usd), "qualifying_outcomes": a.outcomes,
                        "primary_status": a.outcome_status, "cost_per_outcome_usd": r2(a.cost_per_outcome),
                        "secondary_counts": None if a.sec_numerator is None else f"{a.sec_numerator}/{a.sec_denominator}",
                        "secondary_value_pct": r2(a.secondary_rate), "secondary_status": a.sec_status,
                        "meets_limit": a.meets_limit})
        entry["arm_results"] = res
        entry["finding"] = (findings or {}).get(cid) or _template_finding(view, d, res)
        out.append(entry)
    return out


def _template_finding(view: CaseView, d: ArmDecision, res: list[dict]) -> str:
    if d.source == "unassigned":
        return "Arm deliveries were not assigned, so the pooled result is unknown and is not used."
    parts = []
    for a in res:
        cpo = f"${a['cost_per_outcome_usd']} per outcome" if a["cost_per_outcome_usd"] is not None else f"primary {a['primary_status']}"
        sec = (f"{a['secondary_counts']} = {a['secondary_value_pct']}%" if a["secondary_value_pct"] is not None
               else f"secondary {a['secondary_status']}")
        lim = {True: "meets", False: "misses", None: "cannot be checked against"}[a["meets_limit"]]
        parts.append(f"{a['arm_id']}: {cpo}; {sec}, which {lim} the limit")
    tail = "" if d.element_credit_allowed else " The comparison does not isolate one element, so no element is credited."
    return "; ".join(parts) + "." + tail


def proposed_test_costs(parsed: ParsedRules, unallocated: float, timing: dict | None = None) -> dict:
    """Test cost and feasibility fields (Python), from parser-extracted prices."""
    ts = parsed.test_slot or {}
    out: dict = {}
    media, fee = ts.get("media_per_arm_usd"), ts.get("setup_fee_usd")
    if media is not None:
        cost = 2 * media + (fee or 0)
        out = {"estimated_cost_usd": r2(cost), "cost_basis": f"2 arms x ${r2(media)}" + (f" + ${r2(fee)} setup" if fee else ""),
               "available_for_test_usd": r2(unallocated), "fits_budget": cost <= unallocated + 1e-9}
    if timing and ts.get("result_needed_by"):
        start = dt.date.fromisoformat(timing["start_date"])
        result = start + dt.timedelta(days=int(timing["delivery_days"]) + int(timing["review_days"]))
        out.update({"start_date": timing["start_date"], "delivery_days": int(timing["delivery_days"]),
                    "review_days": int(timing["review_days"]), "result_date": result.isoformat(),
                    "result_needed_by": ts["result_needed_by"],
                    "fits_deadline": result.isoformat() <= ts["result_needed_by"]})
    return out


_TWO_ADS = re.compile(r"\b(two|both|different|separate|competing) (client )?(ads|variants|creatives|ad variants)\b|"
                      r"\b(ad_\d+) (versus|vs\.?|against) (ad_\d+)\b|head[- ]to[- ]head", re.I)


def question_ad_ids(question: str) -> list[str]:
    out = []
    for a in re.findall(r"\bad_\d+\b", question):
        if a not in out:
            out.append(a)
    return out


def asks_two_ad_comparison(question: str) -> bool:
    """True only when the request itself names two or more ads, or asks for a test between ads."""
    return len(question_ad_ids(question)) > 1 or bool(_TWO_ADS.search(question))


def check_single_base_ad(view: CaseView, test: dict) -> str | None:
    """Python gate on every proposed test. Returns a reason to reject, or None."""
    text = " ".join([str(x) for x in test.get("arms") or []] + [str(x) for x in test.get("varied") or []])
    named = set(re.findall(r"\bad_\d+\b", text))
    unknown = named - set(view.client_ads)
    if unknown:
        return f"names ads that are not this client's: {sorted(unknown)}"
    if len(named) > 1:
        q = view.request.question
        if not asks_two_ad_comparison(q):
            return f"compares {sorted(named)} but the request does not ask to compare two ads"
        qids = set(question_ad_ids(q))
        if qids and not named <= qids:
            return f"compares {sorted(named)}; the request names {sorted(qids)}"
    return None


def delivery_days(required_per_arm: int, per_arm_per_day: int) -> int:
    return math.ceil(required_per_arm / per_arm_per_day)


# ---------------------------------------------------------------- evidence refs

def evidence_refs(view: CaseView, res: PlanResult, comps: list[dict], extra: list[dict] | None = None) -> list[dict]:
    req = view.request
    refs = [{"source_id": req.case_id,
             "detail": f"Objective {req.objective}, budget ${r2(req.budget_usd)}, {req.secondary_metric} "
                       f"{req.secondary_operator} {r2(req.secondary_limit_pct)}%, evidence cutoff {_date(req.as_of)}."},
            {"source_id": req.campaign_id, "detail": f"Campaign brief {view.brief['path']}"}]
    eligible = {s["scope_id"] for s in view.scopes if s["eligible"] == 1}
    for s in view.scopes:
        cap = "no scope-level cap" if s["max_spend_usd"] is None else f"spend cap ${r2(s['max_spend_usd'])}"
        refs.append({"source_id": s["scope_id"],
                     "detail": f"{'Eligible' if s['eligible'] == 1 else 'Ineligible'} placement in "
                               f"{s['region'] or s['country']} ({s['audience']}); {cap}."})
    funded = {(a.scope_id, a.ad_id) for a in res.allocations}
    for row in sorted(res.rows, key=lambda r: (r.metrics.scope_id, r.metrics.ad_id)):
        m = row.metrics
        if m.scope_id not in eligible:
            continue
        where = _scope_name(view, m.scope_id)
        for did in m.delivery_ids:
            e = view.evidence[did]
            if e.outcome:
                refs.append({"source_id": e.outcome["report_id"],
                             "detail": f"{where} {req.success_event} for {m.ad_id}: "
                                       + (f"{e.outcome['count']}" if e.outcome["count"] is not None
                                          else f"pending, expected {_date(e.outcome['settles_on'])}")
                                       + f" (reported {_date(e.outcome['reported_on'])})."})
            if e.secondary:
                s = e.secondary
                refs.append({"source_id": s["report_id"],
                             "detail": f"{_metric_label(s['metric'])} for {m.ad_id} in {where}: "
                                       + (f"{s['numerator']} of {s['denominator']} over {s['window_days']} days."
                                          if s["numerator"] is not None
                                          else f"pending, expected {_date(s['settles_on'])}.")})
            for metric, o in e.other_secondary.items():
                if any(c.check.metric == metric for c in row.extra_checks) and o["numerator"] is not None:
                    refs.append({"source_id": o["report_id"], "detail": f"{_metric_label(metric)} for {m.ad_id}: "
                                 f"{o['numerator']} of {o['denominator']}."})
            if (m.scope_id, m.ad_id) in funded:
                d = e.delivery
                refs.append({"source_id": did, "detail": f"{m.ad_id} ran in {where} on {_date(d['delivery_date'])}, "
                                                         f"spent ${r2(d['spend_usd'])}, {d['impressions']} impressions, {d['clicks']} clicks."})
        if row.limit is not None and row.limit.limit_id:
            refs.append({"source_id": row.limit.limit_id,
                         "detail": f"Applicable limit for {m.ad_id} in {where}: max ${r2(row.limit.spend_cap)}"
                                   + (f", {row.limit.unit_cap} units" if row.limit.unit_cap is not None else "") + "."})
    segs = [r for r in segment_rows(view) if r["ad_id"] in view.client_ads]
    best = {(x["ad_id"], x["delivery_id"]): x for x in video_summary(segs)}
    for r in segs:
        sm = best[(r["ad_id"], r["delivery_id"])]
        tags = [t for t, ok in (("opening segment", sm["opening_segment"] == r["segment_id"]),
                                ("highest CTA rate in this video", sm["highest_cta_segment"] == r["segment_id"])) if ok]
        rate = "CTA rate n/a" if r["cta_per_100_playbacks"] is None else f"{r['cta_per_100_playbacks']} per 100 playbacks"
        refs.append({"source_id": r["segment_id"],
                     "detail": f"{r['ad_id']} video in {r['delivery_id']}, {r['time_range']}: {r['playbacks_start']} playbacks "
                               f"at start, {r['playbacks_end']} at end, {r['cta_clicks']} CTA clicks = {rate}"
                               + (f" ({', '.join(tags)})" if tags else "") + "."})
    for c in comps:
        if c.get("comparison_id"):
            refs.append({"source_id": c["comparison_id"], "detail": "Completed comparison: " + c["varied"][0][:160]})
    for e in extra or []:
        refs.append(e)
    seen, uniq = set(), []
    for r in refs:
        if r["source_id"] not in seen:
            seen.add(r["source_id"])
            uniq.append(r)
    return uniq


# ---------------------------------------------------------------- rationale (rules-only)

def template_rationale(view: CaseView, res: PlanResult, parsed: ParsedRules) -> str:
    req = view.request
    if res.allocations:
        parts = [f"Fund {a.ad_id} in {_scope_name(view, a.scope_id)} with ${r2(a.amount_usd)}" for a in res.allocations]
        s = "; ".join(parts) + "."
    else:
        s = "Fund nothing."
    s += (f" Only ads with settled results by {_date(req.as_of)} that meet {req.secondary_metric} "
          f"{req.secondary_operator} {r2(req.secondary_limit_pct)}% qualify, ranked by {req.objective.replace('_', ' ')}.")
    if res.unallocated > 0:
        s += f" ${r2(res.unallocated)} stays unallocated because no further eligible, passing placement has room."
    if parsed.inputs.mode == "block":
        s += " Bookings are whole blocks at the signed price."
        for row in res.rows:
            nv = row.block_value
            if nv is not None and req.objective == "net_value":
                s += (f" {row.metrics.ad_id}: {nv.projected_outcomes} projected outcomes, gross ${r2(nv.gross)}, "
                      f"net ${r2(nv.net)} after the ${r2(nv.price)} block.")
    if parsed.mode_overridden_by_rule:
        s += " Block mode was set by the verbatim limit-note rule."
    return s


# ---------------------------------------------------------------- row + CSV

def build_row(view: CaseView, parsed: ParsedRules, res: PlanResult,
              decisions: dict[tuple[str, str], ArmDecision], judgment: dict | None = None) -> dict:
    comps = analyzed_comparisons(view, decisions, (judgment or {}).get("findings"))
    if judgment is None and test_requirement(view, parsed)[0] == "required":
        t = template_proposed_test(view, res, parsed, why="required test; no AI judgment")
        comps += [t] if t else []
    judgment = judgment or {}
    comps += judgment.get("proposed", [])
    comps = [{k: v for k, v in c.items() if k not in ("source", "template_reason")} for c in comps]  # kept in the trace
    allocations = [{"ad_variant_id": a.ad_id, "scope": {"scope_id": a.scope_id}, "allocation_usd": r2(a.amount_usd)}
                   for a in res.allocations]
    return {
        "case_id": view.request.case_id,
        "allocations_json": allocations,
        "unallocated_budget_usd": r2(res.unallocated),
        "decision_metrics_json": decision_metrics(view, res),
        "creative_recommendations_json": judgment.get("creative", []),
        "comparisons_json": comps,
        "evidence_refs_json": evidence_refs(view, res, comps, judgment.get("evidence", [])),
        "rationale": judgment.get("rationale") or template_rationale(view, res, parsed),
    }


def to_csv(rows: list[dict]) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(COLUMNS)
    for row in rows:
        w.writerow([row["case_id"]] + [
            json.dumps(row[c], ensure_ascii=False, separators=(",", ":")) if c.endswith("_json") else row[c]
            for c in COLUMNS[1:]])
    return buf.getvalue()

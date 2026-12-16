"""Answer-free evaluator for output.csv (scored cases) plus the 37-sample regression.

    python3 code/evaluation/main.py

Makes no model calls. Reads output.csv, the dataset, and the per-case traces in
code/traces/scored/. It recomputes the evidence from the raw SQLite rows
(its own as_of filter, not the agent's), checks each row, and writes
code/evaluation/evaluation.md with one verdict per scored case:

  pass - every check holds
  warn - nothing breaks a hard rule, but a soft check needs a look
  fail - a hard rule is broken (budget, cap, eligibility, secondary limit,
         data after as_of, unknown ID, wrong recomputed metric, wrong test cost)
"""
from __future__ import annotations

import csv
import datetime as dt
import json
import math
import re
import sys
from collections import Counter, defaultdict
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CODE = ROOT / "code"
sys.path.insert(0, str(CODE))

from agent.data import load_dataset  # noqa: E402  (loader only: reads rows, no decisions)

EPS = 0.011
TRACES = CODE / "traces" / "scored"
TS = re.compile(r"\b(\d{1,2}):(\d{2})(?:\.(\d+))?\b")
NUM = re.compile(r"(?<![\w.])-?\$?\d[\d,]*(?:\.\d+)?")
ID_MENTION = re.compile(r"\b(ad|scope|case|delivery|arm|campaign|ab[ _-]test|outcome[ _-]report|secondary[ _-]report|"
                        r"ad[ _-]limit|video[ _-]segment|segment|limit|report)[ _-]?\d+\b", re.I)
ASKS_TEST = re.compile(r"\b(propose|draft|design|specify|sketch|plan|recommend|suggest)\b[^.]{0,80}"
                       r"\b(test|experiment|follow-up)\b", re.I)
PER_ARM = re.compile(r"\$(\d+(?:\.\d+)?)(?:[- ]per[- ]arm| (?:of media )?(?:for |in )?(?:each|per) arm)", re.I)
TWO_ADS = re.compile(r"\b(two|both|different|separate|competing) (client )?(ads|variants|creatives|ad variants)\b|"
                     r"\b(ad_\d+) (versus|vs\.?|against) (ad_\d+)\b|head[- ]to[- ]head", re.I)


# ------------------------------------------------------------------ independent evidence view

def latest(rows, as_of, key):
    """Latest visible report per key with reported_on <= as_of."""
    best = {}
    for r in rows:
        if r["reported_on"] > as_of:
            continue
        k = key(r)
        if k not in best or r["reported_on"] > best[k]["reported_on"]:
            best[k] = r
    return best


class Evidence:
    def __init__(self, ds, req):
        self.ds, self.req, self.as_of = ds, req, req.as_of

    def outcome(self, did):
        rows = [r for r in self.ds.outcomes_by_delivery[did]
                if r["stage"] == "outcome" and r["event"] == self.req.success_event]
        return latest(rows, self.as_of, lambda r: 0).get(0)

    def secondary(self, did, metric=None):
        rows = [r for r in self.ds.secondary_by_delivery[did] if r["metric"] == (metric or self.req.secondary_metric)]
        return latest(rows, self.as_of, lambda r: 0).get(0)

    def pooled(self, dids, metric=None):
        spend = sum(self.ds.deliveries[d]["spend_usd"] for d in dids)
        outs = [self.outcome(d) for d in dids]
        secs = [self.secondary(d, metric) for d in dids]
        outcomes = sum(o["count"] for o in outs) if outs and all(o and o["count"] is not None for o in outs) else None
        ok_sec = secs and all(s and s["numerator"] is not None for s in secs)
        num = sum(s["numerator"] for s in secs) if ok_sec else None
        den = sum(s["denominator"] for s in secs) if ok_sec else None
        return spend, outcomes, num, den


EXPLICIT_TEST = re.compile(r"\b(propose|design|recommend|specify|sketch|draft|plan)\b (one |a |an |the )?"
                           r"(([\w/-]+) ){0,3}(test|experiment|comparison)\b|\bA/B design\b|\bhow would you test\b|"
                           r"\bfor a (future|later|follow-up|next) test\b|\bopening of a later test\b", re.I)
COND_ZERO = re.compile(r"test for (ad_\d+) only if the current cohort has a settled count of zero", re.I)


def required_test(ev, req):
    """(required?, note). Independent of the agent: explicit test requests, the 'settled count of zero'
    condition on the ad's latest delivery, and priced or signed test slots the request asks about."""
    q = req.question
    m = COND_ZERO.search(q)
    if m:
        dels = [d for d in ev.ds.deliveries_by_ad[m.group(1)]
                if d["delivery_date"] <= req.as_of and d["scope_id"] in {s["scope_id"] for s in ev.ds.scopes_by_case[req.case_id]}]
        if not dels:
            return False, "no delivery for the conditional ad"
        last = max(dels, key=lambda d: (d["delivery_date"], d["delivery_id"]))
        o = ev.outcome(last["delivery_id"])
        if o and o["count"] == 0:
            return True, ""
        return False, f"current cohort {last['delivery_id']} {'pending' if not o or o['count'] is None else o['count']}"
    for sent in re.split(r"(?<=[.?!])\s+", q):
        if EXPLICIT_TEST.search(sent) and not re.match(r"\s*(if|only if|when)\b", sent, re.I):
            return True, ""
    if PER_ARM.search(q) and re.search(r"\b(test|experiment|comparison)\b", q, re.I):
        return True, ""
    notes = [l["reason"] for s in ev.ds.scopes_by_case[req.case_id] for l in ev.ds.limits_by_scope[s["scope_id"]]
             if l["effective_on"] <= req.as_of and l["reported_on"] <= req.as_of]
    if any("per arm per day" in n or "per arm each day" in n for n in notes) and re.search(r"\b(result|trial|test)\b", q, re.I):
        return True, ""
    return False, ""


def meets(rate, op, limit):
    if rate is None:
        return None
    return rate <= limit + 1e-9 if op == "<=" else rate >= limit - 1e-9


def numbers(text):
    out = set()
    for m in NUM.findall(ID_MENTION.sub(" ", text or "")):
        try:
            out.add(round(float(m.replace("$", "").replace(",", "")), 2))
        except ValueError:
            pass
    return out


# ------------------------------------------------------------------ checks

class Verdict:
    def __init__(self, case_id):
        self.case_id = case_id
        self.fails: list[str] = []
        self.warns: list[str] = []
        self.steps: list[str] = []

    def fail(self, area, msg):
        self.fails.append(f"[{area}] {msg}")

    def warn(self, area, msg):
        self.warns.append(f"[{area}] {msg}")

    @property
    def label(self):
        return "fail" if self.fails else "warn" if self.warns else "pass"


def check_case(ds, known_ids, row, trace) -> Verdict:
    req = ds.requests[row["case_id"]]
    v = Verdict(req.case_id)
    ev = Evidence(ds, req)
    scopes = {s["scope_id"]: s for s in ds.scopes_by_case[req.case_id]}
    allocs = json.loads(row["allocations_json"])
    dms = json.loads(row["decision_metrics_json"])
    creative = json.loads(row["creative_recommendations_json"])
    comps = json.loads(row["comparisons_json"])
    refs = json.loads(row["evidence_refs_json"])
    unalloc = float(row["unallocated_budget_usd"])

    # ---------------- Evidence
    cited = [r.get("source_id") for r in refs]
    case_media = {m for a in ds.ads.values() if a["campaign_id"] == req.campaign_id or a["ad_source"] == "peer"
                  for m in a["media_paths"]}
    unknown = [c for c in cited if c not in known_ids and not (c in case_media and (ROOT / "dataset" / c).exists())]
    if unknown:
        v.fail("evidence", f"cited IDs that do not exist: {unknown[:5]}")
    if req.campaign_id not in cited:
        v.warn("evidence", f"campaign brief {req.campaign_id} not cited")
    late = []
    for c in cited:
        for table, key in (("outcome_reports", "report_id"), ("secondary_reports", "report_id"),
                           ("ad_limits", "limit_id"), ("video_segment_metrics", "segment_report_id")):
            r = ds_index[table].get(c)
            if r and r["reported_on"] > req.as_of:
                late.append(c)
        if c in ds.deliveries and ds.deliveries[c]["delivery_date"] > req.as_of:
            late.append(c)
        if c in ds.ab_by_comparison and min(r["reported_on"] for r in ds.ab_by_comparison[c]) > req.as_of:
            late.append(c)
    if late:
        v.fail("evidence", f"cites records reported after as_of {req.as_of}: {late[:5]}")
    foreign = [c for c in cited if c in ds.scopes and c not in scopes]
    if foreign:
        v.fail("evidence", f"cites scopes outside this case: {foreign}")
    for d in dms:
        if d["scope"]["scope_id"] not in scopes:
            v.fail("evidence", f"decision metric for scope {d['scope']['scope_id']} outside this case")
        elif scopes[d["scope"]["scope_id"]]["eligible"] != 1:
            v.warn("evidence", f"decision metric for ineligible scope {d['scope']['scope_id']}")
    v.steps.append(f"evidence: {len(cited)} refs, as_of {req.as_of}")

    for r in refs:
        sg = ds_index["video_segment_metrics"].get(r.get("source_id"))
        mm = sg and re.search(r"= ([\d.]+) per 100 playbacks", r.get("detail", ""))
        if mm and sg["playbacks_at_start"]:
            exp = round(100 * sg["cta_clicks"] / sg["playbacks_at_start"], 2)
            if abs(float(mm.group(1)) - exp) > EPS:
                v.fail("reasoning", f"{r['source_id']} CTA per 100 playbacks {mm.group(1)} vs {exp}")

    # ---------------- Reasoning: recompute metrics from raw rows
    trows = {(r["scope_id"], r["ad_id"]): r for r in trace["rows"]}
    bad_metrics = 0
    for d in dms:
        key = (d["scope"]["scope_id"], d["ad_variant_id"])
        tr = trows.get(key)
        if tr is None:
            v.warn("reasoning", f"no trace row for {key}")
            continue
        dids = tr["metrics"]["delivery_ids"]
        wrong = [x for x in dids if (ds.deliveries[x]["scope_id"], ds.deliveries[x]["ad_id"]) != key
                 or ds.deliveries[x]["delivery_date"] > req.as_of]
        if wrong:
            v.fail("reasoning", f"{key} pools deliveries from another scope/ad or after as_of: {wrong}")
        all_dids = sorted(x["delivery_id"] for x in ds.deliveries_by_scope[key[0]]
                          if x["ad_id"] == key[1] and x["delivery_date"] <= req.as_of)
        if sorted(dids) != all_dids and tr["pooling"] != "ai_assigned":
            v.warn("reasoning", f"{key} uses {len(dids)} of {len(all_dids)} deliveries without an arm assignment")
        spend, outcomes, num, den = ev.pooled(dids)
        rate = 100.0 * num / den if num is not None and den else None
        problems = []
        if abs(spend - (d.get("spend_usd") or 0)) > EPS:
            problems.append(f"spend {d.get('spend_usd')} vs {round(spend, 2)}")
        if d.get("qualifying_outcomes") != outcomes:
            problems.append(f"outcomes {d.get('qualifying_outcomes')} vs {outcomes}")
        sv = d["secondary"].get("value")
        if (sv is None) != (rate is None) or (rate is not None and abs(sv - round(rate, 2)) > EPS):
            problems.append(f"secondary {sv} vs {None if rate is None else round(rate, 2)}")
        if d["secondary"].get("meets_limit") != meets(rate, req.secondary_operator, req.secondary_limit_pct):
            problems.append("meets_limit flag")
        p = d["primary"]
        if "block" in d and outcomes and spend:
            b = d["block"]
            proj = math.floor(Fraction(outcomes) / Fraction(str(spend)) * Fraction(str(b["price_usd"])))
            if b["projected_outcomes"] != proj:
                problems.append(f"block projection {b['projected_outcomes']} vs {proj}")
            if req.objective == "net_value" and "unit_value_usd" in b:
                net = proj * b["unit_value_usd"] - b["price_usd"]
                if abs(b["net_value_usd"] - net) > EPS:
                    problems.append(f"block net {b['net_value_usd']} vs {net}")
        elif p.get("value") is not None and outcomes:
            exp = {"cost_per_outcome": spend / outcomes, "max_confirmed_outcomes": outcomes,
                   "net_value": (outcomes * req.outcome_value_usd - spend) if req.outcome_value_usd is not None else None
                   }.get(req.objective)
            if exp is not None and abs(p["value"] - round(exp, 2)) > EPS:
                problems.append(f"primary {p['value']} vs {round(exp, 2)}")
        if "net_value_per_dollar" in d and outcomes and spend and req.outcome_value_usd is not None:
            npd = (outcomes * req.outcome_value_usd - spend) / spend
            if abs(d["net_value_per_dollar"] - round(npd, 2)) > EPS:
                problems.append(f"net_value_per_dollar {d['net_value_per_dollar']} vs {round(npd, 2)}")
        if req.objective == "net_value" and d["primary"].get("status") == "confirmed" and outcomes and "net_value_per_dollar" not in d:
            problems.append("net_value_per_dollar missing")
        if problems:
            bad_metrics += 1
            v.fail("reasoning", f"{key} metrics differ from raw records: {'; '.join(problems)}")
    v.steps.append(f"reasoning: recomputed {len(dms)} metric rows from raw reports ({bad_metrics} differ)")

    # creative claims
    client_ads = {a["ad_id"] for a in ds.ads_by_campaign[req.campaign_id] if a["ad_source"] == "campaign"}
    media_labels = " ".join((trace.get("judgment") or {}).get("media") or [])
    seg_bounds = {s["segment_start_ms"] // 1000 for d in ds.deliveries_by_ad.values() for x in d
                  if x["scope_id"] in scopes for s in ds.segments_by_delivery[x["delivery_id"]]}
    media_by_ad: dict[str, list[float | None]] = defaultdict(list)
    for lab in (trace.get("judgment") or {}).get("media") or []:
        mm = re.match(r"(ad_\d+) (image|video) \S+(?: frame at (\d+):(\d+\.\d+))?", lab)
        if mm:
            media_by_ad[mm.group(1)].append(None if mm.group(2) == "image" or not mm.group(3)
                                            else int(mm.group(3)) * 60 + float(mm.group(4)))
    seg_by_ad: dict[str, list[tuple[float, float]]] = defaultdict(list)
    for sid in scopes:
        for x in ds.deliveries_by_scope[sid]:
            if x["delivery_date"] <= req.as_of:
                for sg in ds.segments_by_delivery[x["delivery_id"]]:
                    if sg["reported_on"] <= req.as_of:
                        seg_by_ad[x["ad_id"]].append((sg["segment_start_ms"] / 1000, sg["segment_end_ms"] / 1000))
    for c in creative:
        ad = c.get("ad_variant_id")
        if ad is not None and ad not in client_ads:
            v.fail("reasoning", f"creative rec for non-client ad {ad}")
        src = c.get("source_id")
        if src and src not in known_ids and not (ROOT / "dataset" / src).exists():
            v.fail("reasoning", f"creative rec cites unknown source {src}")
        claim = " ".join(str(c.get(k) or "") for k in ("reference", "reason"))
        if ad and not media_by_ad.get(ad) and re.search(r"\b(frame|shot|scene|visual|image|photo|footage|render|"
                                                         r"on-screen|close-up|thumbnail|background|crop|framing|still)\b", claim, re.I):
            v.warn("reasoning", f"visual claim about {ad} without any stills of it sent to the model")
        text = " ".join(str(c.get(k) or "") for k in ("element", "proposed_change", "reference", "reason"))
        for m, sec_, frac in TS.findall(text):
            t_s = int(m) * 60 + int(sec_) + (float("0." + frac) if frac else 0)
            ok = any(a <= t_s <= b for a, b in seg_by_ad.get(ad, [])) or \
                any(f is not None and abs(f - t_s) <= 0.5 for f in media_by_ad.get(ad, []))
            if not ok:
                v.warn("reasoning", f"creative timestamp {m}:{sec_} matches no video segment or sent frame of {ad}")

    # comparisons and tests
    asks_test, cond_note = required_test(ev, req)
    proposed = [c for c in comps if c.get("status") == "proposed"]
    analyzed = [c for c in comps if c.get("status") == "analyzed"]
    if asks_test and not proposed:
        v.warn("reasoning", "request requires a test but none is proposed")
    if cond_note and not asks_test and proposed:
        v.warn("reasoning", f"test proposed although its condition is not met ({cond_note})")
    m = PER_ARM.search(req.question)
    per_arm = float(m.group(1)) if m else None
    qids = list(dict.fromkeys(re.findall(r"\bad_\d+\b", req.question)))
    for p in proposed:
        named = set(re.findall(r"\bad_\d+\b", " ".join(map(str, p.get("arms", []) + p.get("varied", [])))))
        if named - client_ads:
            v.fail("reasoning", f"proposed test names non-client ads {sorted(named - client_ads)}")
        if len(named) > 1 and not (len(qids) > 1 or TWO_ADS.search(req.question)):
            v.fail("reasoning", f"proposed test compares {sorted(named)} though the request does not ask for two ads")
        if not p.get("varied") or not p.get("held_fixed") or not p.get("decision_rule"):
            v.warn("reasoning", "proposed test lacks varied / held_fixed / decision_rule")
        if "estimated_cost_usd" in p:
            if per_arm is not None and abs(p["estimated_cost_usd"] - 2 * per_arm) > EPS and "setup" not in p.get("cost_basis", ""):
                v.fail("reasoning", f"test cost {p['estimated_cost_usd']} != 2 x ${per_arm}")
            if abs(p["available_for_test_usd"] - unalloc) > EPS:
                v.fail("reasoning", f"available_for_test {p['available_for_test_usd']} != unallocated {unalloc}")
            if p["fits_budget"] != (p["estimated_cost_usd"] <= p["available_for_test_usd"] + 1e-9):
                v.fail("reasoning", "fits_budget flag is inconsistent")
        elif per_arm is not None:
            v.warn("reasoning", f"request gives ${per_arm} per arm but the test has no cost fields")
        if p.get("capacity_ok") is not None and p["capacity_ok"] != (p["required_per_arm"] <= p["available_per_arm"]):
            v.fail("reasoning", "capacity_ok flag is inconsistent")
        if "result_date" in p:
            exp = (dt.date.fromisoformat(p["start_date"]) +
                   dt.timedelta(days=p["delivery_days"] + p["review_days"])).isoformat()
            if p["result_date"] != exp or ("result_needed_by" in p and p.get("fits_deadline") != (exp <= p["result_needed_by"])):
                v.fail("reasoning", "test timing arithmetic or fits_deadline is wrong")
    slot = trace["parsed"].get("test_slot") or {}
    if proposed and slot.get("result_needed_by") and not any("fits_deadline" in p for p in proposed):
        v.warn("reasoning", f"request has a result deadline ({slot['result_needed_by']}) but no test states fits_deadline")
    if proposed and slot.get("scope_id") in scopes:
        slot_ads = {x["ad_id"] for x in ds.deliveries_by_scope[slot["scope_id"]]}
        for p in proposed:
            named = set(re.findall(r"\bad_\d+\b", " ".join(map(str, p.get("arms", [])))))
            if named and not named & slot_ads:
                v.warn("reasoning", f"test base ad {sorted(named)} has no delivery in the test-slot scope {slot['scope_id']}")
    for c in analyzed:
        if c["comparison_id"] not in ds.ab_by_comparison:
            v.fail("reasoning", f"analyzed comparison {c['comparison_id']} does not exist")
        elif min(r["reported_on"] for r in ds.ab_by_comparison[c["comparison_id"]]) > req.as_of:
            v.fail("evidence", f"comparison {c['comparison_id']} reported after as_of")
        review = c.get("assignment_review", {})
        if review.get("element_credit_allowed") and review.get("result_status") != "valid":
            v.fail("reasoning", f"{c['comparison_id']} credits an element on a {review.get('result_status')} result")

    # rationale numbers
    notes_text = " ".join(l["reason"] for sid in scopes for l in ds.limits_by_scope[sid]
                          if l["reported_on"] <= req.as_of)
    allowed = numbers(req.question) | numbers(json.dumps([allocs, dms, comps, refs])) | numbers(ds.briefs.get(req.campaign_id, {}).get("text", "")) \
        | numbers(notes_text) \
        | {round(req.budget_usd, 2), round(unalloc, 2), round(req.secondary_limit_pct, 2),
           round(sum(a["allocation_usd"] for a in allocs), 2)}
    allowed |= {round(x, k) for x in list(allowed) for k in (0, 1)}
    rat = row["rationale"]
    known_dates = set(re.findall(r"\d{4}-\d{2}-\d{2}", req.question + notes_text + json.dumps(comps))) | {req.as_of, req.decision_deadline}
    bad_dates = sorted(set(re.findall(r"\d{4}-\d{2}-\d{2}", rat)) - known_dates)
    if bad_dates:
        v.warn("reasoning", f"rationale dates not in the inputs: {bad_dates}")
    rat = re.sub(r"\d{4}-\d{2}-\d{2}", " ", rat)
    stray = sorted(x for x in numbers(rat) if x not in allowed and x > 2)
    if stray:
        v.warn("reasoning", f"rationale numbers not found in the row or inputs: {stray[:5]}")

    # ---------------- Decision
    spent = sum(a["allocation_usd"] for a in allocs)
    if abs(spent + unalloc - req.budget_usd) > EPS:
        v.fail("decision", f"allocations {spent} + unallocated {unalloc} != budget {req.budget_usd}")
    if unalloc < -EPS or any(a["allocation_usd"] <= 0 for a in allocs):
        v.fail("decision", "negative or zero amount")
    per_scope = defaultdict(float)
    dm_by_key = {(d["scope"]["scope_id"], d["ad_variant_id"]): d for d in dms}
    mode = trace["parsed"]["mode"]
    for a in allocs:
        key = (a["scope"]["scope_id"], a["ad_variant_id"])
        s = scopes.get(key[0])
        per_scope[key[0]] += a["allocation_usd"]
        if s is None:
            v.fail("decision", f"funds scope {key[0]} outside this case"); continue
        if s["eligible"] != 1:
            v.fail("decision", f"funds ineligible scope {key[0]}")
        if key[1] not in client_ads:
            v.fail("decision", f"funds non-client ad {key[1]}")
        if key[0] in trace["parsed"]["rules"].get("closed_scope_ids", []):
            v.fail("decision", f"funds closed scope {key[0]}")
        d = dm_by_key.get(key)
        if d is None:
            v.fail("decision", f"funded {key} has no decision metric"); continue
        if d["secondary"].get("meets_limit") is not True:
            v.fail("decision", f"funded {key} does not meet the secondary limit")
        if not d.get("qualifying_outcomes") and key[0] not in trace["parsed"]["rules"].get("test_slot_scope_ids", []):
            v.fail("decision", f"funded {key} has no confirmed outcomes")
        mco = trace["parsed"]["rules"].get("min_confirmed_outcomes")
        if mco and (d.get("qualifying_outcomes") or 0) < mco:
            v.fail("decision", f"funded {key} has {d.get('qualifying_outcomes')} outcomes < required {mco}")
        for x in d.get("extra_checks", []):
            if x.get("meets_limit") is not True:
                v.fail("decision", f"funded {key} fails extra check {x['name']}")
        lim = d.get("ad_limit")
        if lim:
            lrow = ds_index["ad_limits"].get(lim["limit_id"])
            if lrow is None or lrow["effective_on"] > req.as_of or lrow["reported_on"] > req.as_of:
                v.fail("decision", f"applied limit {lim['limit_id']} not in effect at as_of")
            if lim.get("max_spend_usd") is not None and a["allocation_usd"] > lim["max_spend_usd"] + EPS:
                v.fail("decision", f"{key} ${a['allocation_usd']} exceeds ad limit ${lim['max_spend_usd']}")
        in_effect = [r for r in ds.limits_by_scope[key[0]] if r["ad_id"] == key[1]
                     and r["effective_on"] <= req.as_of and r["reported_on"] <= req.as_of]
        if in_effect and not lim:
            v.warn("decision", f"{key} has in-effect limits but none was applied")
        if mode == "block" and "block" in d and abs(a["allocation_usd"] - d["block"]["price_usd"]) > EPS:
            v.fail("decision", f"block mode but {key} amount {a['allocation_usd']} != price {d['block']['price_usd']}")
        if mode == "block" and req.objective == "net_value" and d.get("block", {}).get("net_value_usd", 1) <= 0:
            v.fail("decision", f"block for {key} has net value <= 0")
    for sid, amt in per_scope.items():
        cap = scopes.get(sid, {}).get("max_spend_usd")
        if cap is not None and amt > cap + EPS:
            v.fail("decision", f"scope {sid} gets ${amt} over its cap ${cap}")

    # ranking sanity in fill mode: an unfunded passing row with room left that ranks better
    # than a funded row while money is left (net_value ranks by net per dollar of observed spend)
    if mode == "fill_to_caps" and unalloc > EPS:
        funded = {(a["scope"]["scope_id"], a["ad_variant_id"]) for a in allocs}

        def score(d):
            val = d["primary"].get("value")
            if val is None:
                return None
            if req.objective == "net_value":
                return val / d["spend_usd"] if d.get("spend_usd") else None
            return -val if req.objective == "cost_per_outcome" else val

        funded_scores = [x for k in funded if (x := score(dm_by_key.get(k, {"primary": {}}))) is not None]
        alloc_by_key = {(a["scope"]["scope_id"], a["ad_variant_id"]): a["allocation_usd"] for a in allocs}
        for k, d in dm_by_key.items():
            if k in funded or d.get("not_funded_because") or d["secondary"].get("meets_limit") is not True:
                continue
            s_ = scopes.get(k[0], {})
            if s_.get("eligible") != 1:
                continue
            cap = s_.get("max_spend_usd")
            room = math.inf if cap is None else cap - per_scope.get(k[0], 0.0)
            lim = (d.get("ad_limit") or {}).get("max_spend_usd")
            if lim is not None:
                room = min(room, lim - alloc_by_key.get(k, 0.0))
            sc = score(d)
            if room > EPS and sc is not None and funded_scores and sc > min(funded_scores) + 1e-9:
                v.warn("decision", f"{k} passes every check, has ${min(room, unalloc):g} of room and ranks "
                                   f"better than a funded row, but is unfunded")
    v.steps.append(f"decision: {len(allocs)} allocations, ${spent:g} + ${unalloc:g} unallocated of ${req.budget_usd:g}, mode {mode}")
    return v


# ------------------------------------------------------------------ samples + summary

def sample_regression(ds):
    path = CODE / "evaluation" / "sample_output_run.csv"
    if not path.exists():
        return None
    key = lambda rows: sorted((a["ad_variant_id"], a["scope"]["scope_id"], float(a["allocation_usd"])) for a in rows)  # noqa: E731
    ok, n, diffs = 0, 0, []
    for r in csv.DictReader(open(path, encoding="utf-8")):
        o = ds.sample_outputs[r["case_id"]]
        n += 1
        same = key(json.loads(r["allocations_json"])) == key(json.loads(o["allocations_json"])) and \
            abs(float(r["unallocated_budget_usd"]) - float(o["unallocated_budget_usd"])) < EPS
        ok += same
        if not same:
            diffs.append(r["case_id"])
    return ok, n, diffs


ds_index: dict = {}


def main() -> int:
    ds = load_dataset()
    ds_index.update({
        "outcome_reports": {r["report_id"]: r for r in ds.tables["outcome_reports"]},
        "secondary_reports": {r["report_id"]: r for r in ds.tables["secondary_reports"]},
        "ad_limits": {r["limit_id"]: r for r in ds.tables["ad_limits"]},
        "video_segment_metrics": {r["segment_report_id"]: r for r in ds.tables["video_segment_metrics"]},
    })
    known = ds.all_ids()
    src = Path(sys.argv[sys.argv.index("--output") + 1]) if "--output" in sys.argv else ROOT / "output.csv"
    out_md = Path(sys.argv[sys.argv.index("--md") + 1]) if "--md" in sys.argv else CODE / "evaluation" / "evaluation.md"
    rows = list(csv.DictReader(open(src, encoding="utf-8")))
    scored = [c for c, r in ds.requests.items() if not r.is_sample]
    verdicts, paths = [], Counter()
    for row in rows:
        trace = json.loads((TRACES / f"{row['case_id']}.json").read_text(encoding="utf-8"))
        verdicts.append((check_case(ds, known, row, trace), trace))
        p, j = trace["parsed"], trace["judgment"]
        paths["rule parse: AI"] += p["source"] == "ai"
        paths["rule parse: rules-only fallback"] += p["source"] != "ai"
        paths["judgment: AI"] += bool(j)
        paths["judgment: template (no AI answer)"] += not j
        paths["rationale: AI"] += bool(j and j.get("rationale"))
        paths["rationale: template after number check"] += bool(j and not j.get("rationale"))
        paths["mode_overridden_by_rule"] += bool(p["overridden"])
        errs_ = (j or {}).get("errors", [])
        paths["AI test replaced by single-ad template (two ads or failed check)"] += sum(
            "replaced by single-ad template" in e for e in errs_)
        paths["required test missing from AI, single-ad template added"] += any("required test missing" in e for e in errs_)
        paths["creative recs dropped (visual claim without media, or bad timestamp)"] += sum(
            "visual claim" in e or "match no video segment" in e for e in errs_)
        paths["AI text fields replaced after number/ID checks"] += len((j or {}).get("errors", []))
        paths["rows with media sent"] += bool(j and j.get("media"))
    labels = Counter(v.label for v, _ in verdicts)
    by_path = defaultdict(Counter)
    for v, t in verdicts:
        full = t["parsed"]["source"] == "ai" and t["judgment"] and t["judgment"].get("rationale")
        by_path["full AI path" if full else "partial/template"][v.label] += 1
    reasons = Counter(re.sub(r"\d[\d.,]*|scope_\w+|ad_\w+|\(.*?\)|\[.*?\]$", "#", m.split("] ", 1)[1])[:90]
                      for v, _ in verdicts for m in v.fails + v.warns)
    reg = sample_regression(ds)

    md = ["# Evaluation", "",
          "Generated by `python3 code/evaluation/main.py` from `output.csv`, the dataset and the traces in "
          "`code/traces/scored/`. The evaluator makes no model calls. It recomputes the evidence "
          "from the raw SQLite rows with its own as_of filter and checks every row without the "
          "answers.", "",
          "Verdicts: **pass** means every check holds. **warn** means no hard rule is broken but a "
          "soft check needs a look. **fail** means a hard rule is broken (budget, cap, eligibility, "
          "secondary limit, data after as_of, an unknown ID, a metric that differs from the records, "
          "or a wrong test cost).", "",
          "## Summary", "",
          f"- Scored rows: {len(rows)} (expected {len(scored)}; case_id coverage "
          f"{'complete' if sorted(r['case_id'] for r in rows) == sorted(scored) else 'MISMATCH'}).",
          f"- Verdicts: pass {labels['pass']}, warn {labels['warn']}, fail {labels['fail']}.",
          *[f"- {k}: pass {c['pass']}, warn {c['warn']}, fail {c['fail']}" for k, c in sorted(by_path.items())],
          "", "### Paths", "", "| Path | Rows |", "| --- | --- |",
          *[f"| {k} | {n} |" for k, n in paths.items()], "",
          "### Sample regression (37 worked samples)", ""]
    if reg:
        ok, n, diffs = reg
        md += [f"- Allocations and unallocated amounts match the worked plans in **{ok}/{n}** samples"
               + (f" (differences: {', '.join(diffs)})" if diffs else "") + ".",
               "- The samples were seen during development. The rules-only core was built after "
               "studying the worked plans and was checked against all 37, including the 10 meant for "
               "holding out. This is a regression check, not an unbiased test score.", ""]
    hj = CODE / "evaluation" / "holdout_judge.md"
    if hj.exists():
        table_lines = [l for l in hj.read_text(encoding="utf-8").splitlines() if l.startswith("|")]
        md += ["### Held-out sample judge (gemini-3.8-flash, 10 samples)", "",
               "Second opinion on the text of 10 held-out samples (details in `holdout_judge.md`). The table below "
               "is the **second** run, made after the 2026-12-13 fixes: the required-test patterns, CTA rates and "
               "net value per dollar computed in Python, and the judge-v4 prompt rules. The 10 samples were asked again "
               "with that prompt first. The first run (`holdout_judge_before.md`) was made before these fixes. "
               "Before: 5 pass, 3 warn, 2 fail (case_32, case_34). After: 8 pass, 2 warn, 0 fail. case_08 went "
               "from pass to warn because the AI's own stress-test arithmetic (2/17) was rejected and replaced by "
               "a template rationale.", "", *table_lines, "",
               "**Scope of this evaluator.** It checks rules and math, and it uses the same required-test "
               "patterns as the agent. It cannot judge whether a text answer is good, and the agent already "
               "replaces anything it would flag, so a clean pass count does not mean the text is right. The "
               "held-out judge is what catches quality gaps, such as case_32 (wrong element in the "
               "follow-up test) and case_34 (wrong segment, no CTA rates) in the first run.", ""]
    md += ["### Most common findings", "", "| Finding (numbers and IDs masked) | Count |", "| --- | --- |",
           *[f"| {k.replace('|', '/')} | {n} |" for k, n in reasons.most_common(15)], "",
           "## Per-case verdicts", ""]
    for v, t in verdicts:
        md.append(f"### {v.case_id}: {v.label}")
        md.append("")
        md.append(f"- Path: {t['path']}")
        for s in v.steps:
            md.append(f"- {s}")
        for m in v.fails:
            md.append(f"- FAIL {m}")
        for m in v.warns:
            md.append(f"- WARN {m}")
        if v.label == "pass":
            md.append("- Reason: evidence from the case's own scopes at the cutoff; metrics match the raw "
                      "records; budget, caps, eligibility and the secondary limit hold.")
        md.append("")
    out = out_md
    out.write_text("\n".join(md), encoding="utf-8")
    print(f"wrote {out}: pass {labels['pass']}, warn {labels['warn']}, fail {labels['fail']}")
    print(dict(paths))
    for k, n in reasons.most_common(15):
        print(f"{n:4d}  {k}")
    if reg:
        print(f"samples {reg[0]}/{reg[1]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

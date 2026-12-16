"""Per-case AI judgment: creative recommendations, comparison findings, proposed
tests and the rationale. The allocation is already fixed by Python and is
given to the model as a fact; the model writes text only.

Media (image stills, video keyframes) is attached only when the request or a
placement note makes the creative decision-relevant. Media cases go 1 per
call; text-only cases 3 per call.

Validation: IDs must exist; every number in model text must appear in the
payload, the question, the brief, a limit note or a keyframe timestamp. A
text field that fails is replaced by the rules-only template and recorded.
"""
from __future__ import annotations

import hashlib
import json
import re

from .arms import ArmDecision, arm_results
from .asof import CaseView
from .data import Dataset
from .llm import DailyQuotaExceeded, GeminiClient, LLMError, read_cache, stable_hash, write_cache
from .media import load_stills, question_timestamps_ms
from .videometrics import segment_rows, video_summary
from .output import check_single_base_ad, proposed_test_costs, r2
from .testplan import template_proposed_test, test_feasibility, test_requirement
from .parser import ParsedRules, allowed_numbers, numbers_in
from .plan import PlanResult

JUDGE_VERSION = "judge-v3"  # cache key version; validation changes do not need new calls
# Prompt rules added after the v3 answers were cached. They are sent with every new call and
# recorded per answer as prompt_version, but are not part of the cache key, so the 500
# cached v3 answers stay valid; a case is re-asked only when listed in `refresh`.
PROMPT_VERSION = "judge-v4"
SYSTEM_RULES_V4 = """
Additional rules:
- Video numbers are computed for you: use video_segments[].cta_per_100_playbacks, retention_pct and video_summary
  (opening_segment, highest_cta_segment). Quote these values; never compute a rate or pick a segment by arithmetic.
- For net_value cases, use metrics[].net_value_per_dollar when comparing efficiency; do not compute it.
- When the question asks for a test, the test must vary the exact element the client asked about (for example
  cup-count framing, opening shot, headline wording, CTA text) and hold everything else fixed, including the
  product, flavor, offer, audience and placement. Name that element in "varied" in the client's own words.
  Do not swap in a different element, even one the evidence suggests is stronger; mention that in the rationale.
- If test_required is present, Python has decided this case needs a test (test_required.why says why). You must
  return exactly one proposed test on a single client ad, with arms, varied, held_fixed and decision_rule."""
# Payload fields derived only from other payload fields; excluded from the cache key.
DERIVED_KEYS = {"cta_per_100_playbacks", "retention_pct", "time_range", "video_summary", "net_value_per_dollar",
                "test_required"}


def _hash_view(o):
    if isinstance(o, dict):
        return {k: _hash_view(v) for k, v in o.items() if k not in DERIVED_KEYS}
    if isinstance(o, list):
        return [_hash_view(v) for v in o]
    return o
NAMESPACE = "judgment"
MEDIA_ASKS = {"creative_edit", "new_creative", "timestamp", "peer_benchmark"}
CREATIVE_WORDS = re.compile(r"\b(image|video|frame|opening|shot|artwork|caption|copy|headline|render|asset|cut|"
                            r"visible|scene|picture|photo|carousel|card|CTA|call to action)\b", re.I)

SYSTEM = """You are a senior media planner writing the text of a campaign budget plan. Python has already decided the
allocation from the evidence; treat "allocations" and "unallocated_usd" as final and never contradict them.
You get, per case: the client's question, the objective and secondary limit, exact metrics per ad and scope (with
reasons an ad was not funded), completed comparisons with exact per-arm results and an assignment review, client ad
copy and CTA, placement notes, video segment engagement, peer ads, test-slot terms, and possibly creative stills
(each labelled with ad, file and exact frame time).

Write, for each case:
- creative_recommendations: what to keep, edit or make, only where the question asks or a creative detail changes
  what to fund or test. Each: {"ad_variant_id": str|null, "element": str, "proposed_change": str,
  "reference": str|null (exact copy line, image detail, or mm:ss timestamp from a labelled frame/segment),
  "reason": str, "source_id": str|null (the record that supports it, e.g. a video-segment or delivery ID)}.
  Use null ad_variant_id for a new creative with no base variant, and give scene, copy and CTA for it.
- comparison_findings: {comparison_id: text} for each completed comparison given: what changed, how primary and
  secondary moved for each arm (use the given numbers), which arms meet the limit, what is pending, and whether it
  changes the recommendation. Credit a single element only if element_credit_allowed is true.
- proposed_tests: only if the question asks for a test or more evidence would change the decision. Each:
  {"arms": [str, str] (descriptive labels, e.g. "A: ad_139 with its current opening", "B: ad_139 with the CTA
  first"; vary one element of one base ad unless the question asks to compare ads), "varied": [str], "held_fixed": [str], "decision_rule": str naming the primary and secondary
  result that would make the client switch, "test_timing": null | {"start_date": "YYYY-MM-DD", "delivery_days": int,
  "review_days": int}} (test_timing only from terms given; Python computes cost, budget fit and deadline fit).
- rationale: 2-4 plain sentences: how the plan fits the goal, budget and secondary limit; why the main alternatives
  were not funded; what would change the plan. For net_value blocks state gross contribution and net value.
- evidence: [{"source_id": str, "detail": str}] for any extra record you relied on (creatives, segments).

Rules: use only IDs given, written exactly as given (ad_69, scope_93, outcome-report_508). Use only numbers present in
the inputs (copy them; do not compute new figures such as differences or ratios). A creative source_id may be a
video-segment ID, a delivery ID, or the ad's media path.
Return a JSON array, one object per case: {"case_id", "creative_recommendations", "comparison_findings",
"proposed_tests", "rationale", "evidence"}."""


# ---------------------------------------------------------------- payload

def wants_media(view: CaseView, parsed: ParsedRules) -> bool:
    if MEDIA_ASKS & set(parsed.asks):
        return True
    if CREATIVE_WORDS.search(view.request.question):
        return True
    return any(lv.in_effect and CREATIVE_WORDS.search(lv.row["reason"]) for lv in view.limits)


def media_ads(view: CaseView, res: PlanResult, parsed: ParsedRules) -> list[str]:
    q = view.request.question
    ids = [a.ad_id for a in res.allocations]
    ids += [r["delivery_id"] and view.evidence[r["delivery_id"]].delivery["ad_id"]
            for rows in view.ab_tests.values() for r in rows]
    ids += re.findall(r"\bad_\d+\b", q)
    if "peer_benchmark" in parsed.asks:
        ids += list(view.peer_ads)
    out = []
    for a in ids:
        if a not in out and (a in view.client_ads or a in view.peer_ads):
            out.append(a)
    if not out:  # nothing funded: look at the best-ranked fundable-or-not rows
        out = [r.metrics.ad_id for r in res.rows][:2]
    return out[:3]


def case_payload(ds: Dataset, view: CaseView, parsed: ParsedRules, res: PlanResult,
                 arms: dict[tuple[str, str], ArmDecision], test_costs: dict) -> dict:
    req = view.request
    elig = {s["scope_id"]: s for s in view.scopes}
    metrics = []
    for row in res.rows:
        m = row.metrics
        e = {"ad_id": m.ad_id, "scope_id": m.scope_id, "market": elig[m.scope_id]["region"],
             "eligible_scope": elig[m.scope_id]["eligible"] == 1, "spend_usd": r2(m.spend_usd),
             "outcomes": m.outcomes, "outcome_status": m.outcome_status,
             "primary_value": r2(m.primary_value(req.objective)),
             "secondary": None if m.sec_numerator is None else f"{m.sec_numerator}/{m.sec_denominator} = {r2(m.secondary_rate)}%",
             "secondary_status": m.sec_status, "meets_limit": m.meets_limit,
             "funded": any(a.ad_id == m.ad_id and a.scope_id == m.scope_id for a in res.allocations),
             "not_funded_because": row.gate.reasons or None,
             "report_ids": m.outcome_report_ids + m.sec_report_ids}
        if req.objective == "net_value" and m.net_value is not None and m.spend_usd:
            e["net_value_per_dollar"] = r2(m.net_value / m.spend_usd)
        if row.block_value is not None:
            nv = row.block_value
            e["block"] = {"price_usd": r2(nv.price), "projected_outcomes": nv.projected_outcomes,
                          "gross_contribution_usd": r2(nv.gross), "net_value_usd": r2(nv.net)}
        metrics.append(e)
    comps = []
    for cid, rows in view.ab_tests.items():
        d = arms.get((req.case_id, cid))
        if d is None:
            continue
        comps.append({"comparison_id": cid,
                      "arms": [{"arm_id": r["arm_id"], "delivery_id": r["delivery_id"],
                                "changed_element": r["changed_element"], "held_fixed": r["held_fixed"]} for r in rows],
                      "assignment_review": {"result_status": d.result_status,
                                            "element_credit_allowed": d.element_credit_allowed,
                                            "excluded": d.exclude, "note": d.note},
                      "arm_results": [{"arm_id": a.arm_id, "spend_usd": r2(a.spend_usd), "outcomes": a.outcomes,
                                       "cost_per_outcome": r2(a.cost_per_outcome),
                                       "secondary": None if a.sec_numerator is None else
                                       f"{a.sec_numerator}/{a.sec_denominator} = {r2(a.secondary_rate)}%",
                                       "secondary_status": a.sec_status, "meets_limit": a.meets_limit}
                                      for a in arm_results(view, d)]})
    segments = segment_rows(view)
    return {
        "case_id": req.case_id, "question": req.question, "objective": req.objective,
        "success_event": req.success_event, "budget_usd": r2(req.budget_usd), "as_of": req.as_of,
        "decision_deadline": req.decision_deadline,
        "secondary_limit": f"{req.secondary_metric} {req.secondary_operator} {r2(req.secondary_limit_pct)}%",
        "allocations": [{"ad_id": a.ad_id, "scope_id": a.scope_id, "usd": r2(a.amount_usd)} for a in res.allocations],
        "unallocated_usd": r2(res.unallocated), "allocation_mode": parsed.inputs.mode,
        "metrics": metrics, "comparisons": comps, "video_segments": segments,
        "video_summary": video_summary(segments),
        "client_ads": [{"ad_id": a["ad_id"], "copy": a["ad_copy"], "cta": a["cta"], "media": a["media_paths"]}
                       for a in view.client_ads.values()],
        "peer_ads": [{"ad_id": a["ad_id"], "brand": a["brand"], "copy": a["ad_copy"], "cta": a["cta"]}
                     for a in view.peer_ads.values()],
        "placement_notes": [{"limit_id": lv.row["limit_id"], "ad_id": lv.row["ad_id"], "scope_id": lv.row["scope_id"],
                             "note": lv.row["reason"]} for lv in view.limits if lv.in_effect],
        "test_slot": parsed.test_slot, "test_costs": test_costs or None,
        "test_required": _test_required(view, parsed),
    }


def _test_required(view, parsed):
    need, why = test_requirement(view, parsed)
    return {"required": True, "why": why} if need == "required" else None


# ---------------------------------------------------------------- validation

def _num_set(view: CaseView, payload: dict, stills: list) -> set[float]:
    nums = allowed_numbers(view) | numbers_in(json.dumps(payload, ensure_ascii=False))
    for s in stills:
        if s.t_ms is not None:
            nums |= {round(s.t_ms / 1000, 2), float(int(s.t_ms / 1000)), float(int(s.t_ms / 1000) // 60)}
    for seg in payload["video_segments"]:
        for k in ("start_ms", "end_ms"):
            nums |= {round(seg[k] / 1000, 2), float(int(seg[k] / 1000))}
    for t in question_timestamps_ms(view.request.question):
        nums.add(float(t // 1000))
    allocated = sum(a["usd"] for a in payload["allocations"])
    nums |= {round(allocated, 2), float(len(payload["allocations"]))}
    return nums


_ID_MENTION = re.compile(r"\b(ad|scope|case|delivery|arm|campaign|ab[ _-]test|outcome[ _-]report|secondary[ _-]report|"
                         r"ad[ _-]limit|video[ _-]segment|segment|limit|report)[ _-]?\d+\b", re.I)


def _numbers_ok(text: str, allowed: set[float]) -> list[float]:
    """Numbers in text not supported by the inputs (rounding to 0-2 decimals allowed).
    ID mentions (ad_69, "scope 93") are not figures and are skipped."""
    bad = []
    ok = allowed | {round(x, k) for x in allowed for k in (0, 1, 2)}
    for x in numbers_in(_ID_MENTION.sub(" ", text or "")):
        if x not in ok and not (x in (1.0, 2.0) or x < 1):   # small ordinal words like "one/two arms"
            bad.append(x)
    return bad


_ISO = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
_MD = re.compile(r"\b(January|February|March|April|May|June|July|August|September|October|November|December) (\d{1,2})\b")
_TS = re.compile(r"\b(\d{1,2}):(\d{2})(?:\.(\d+))?\b")
VISUAL_CLAIM = re.compile(r"\b(frame|shot|scene|visual|image|photo|footage|render|on-screen|onscreen|close-up|"
                          r"thumbnail|background|crop|cropped|framing|still|pictured|depicts?)\b", re.I)
_MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
           "november", "december"]


def _dates_in(text: str, year: str) -> set[str]:
    out = set(_ISO.findall(text or ""))
    for m, d in _MD.findall(text or ""):
        out.add(f"{year}-{_MONTHS.index(m.lower()) + 1:02d}-{int(d):02d}")
    return out


def _strip_dates(text: str) -> str:
    return _MD.sub(" ", _ISO.sub(" ", text or ""))


def _ts_seconds(text: str) -> list[float]:
    return [int(m) * 60 + int(s) + (float("0." + f) if f else 0.0) for m, s, f in _TS.findall(text or "")]


def validate(ds: Dataset, view: CaseView, raw: dict, payload: dict, stills: list, parsed: ParsedRules,
             res: PlanResult) -> dict:
    errs: list[str] = []
    allowed = _num_set(view, payload, stills)
    feas = test_feasibility(view, parsed, res.unallocated)
    allowed |= numbers_in(json.dumps(feas))
    year = view.as_of[:4]
    case_text = " ".join([view.request.question, view.brief["text"], json.dumps(payload, ensure_ascii=False),
                          json.dumps(feas)] + [lv.row["reason"] for lv in view.limits])
    allowed_dates = _dates_in(case_text, year) | {view.as_of, view.request.decision_deadline}
    stills_by_ad: dict[str, list] = {}
    for st in stills:
        stills_by_ad.setdefault(st.ad_id, []).append(st)
    seg_by_ad: dict[str, list[tuple[float, float]]] = {}
    for e in view.evidence.values():
        for sg in e.segments:
            seg_by_ad.setdefault(e.delivery["ad_id"], []).append((sg["segment_start_ms"] / 1000, sg["segment_end_ms"] / 1000))
    known = ds.all_ids() | {p for a in list(view.client_ads.values()) + list(view.peer_ads.values())
                            for p in a["media_paths"]}

    def text_ok(field: str, t) -> bool:
        if not isinstance(t, str) or not t.strip():
            return False
        bad_dates = sorted(_dates_in(t, year) - allowed_dates)
        if bad_dates:
            errs.append(f"{field}: unsupported dates {bad_dates}")
            return False
        bad = _numbers_ok(_strip_dates(t), allowed)
        if bad:
            errs.append(f"{field}: unsupported numbers {bad}")
            return False
        return True

    creative = []
    for c in raw.get("creative_recommendations") or []:
        if not isinstance(c, dict):
            continue
        if c.get("ad_variant_id") is not None and c["ad_variant_id"] not in view.client_ads:
            errs.append(f"creative rec dropped: ad {c.get('ad_variant_id')} is not a client ad"); continue
        if c.get("source_id") is not None and c["source_id"] not in known:
            errs.append(f"creative rec source dropped: {c['source_id']}"); c["source_id"] = None
        if not all(text_ok("creative", c.get(k)) for k in ("element", "proposed_change")):
            errs.append("creative rec dropped (text check)"); continue
        if c.get("reference") is not None and _numbers_ok(str(c["reference"]), allowed):
            errs.append(f"creative reference dropped: {c['reference']}"); c["reference"] = None
        if c.get("reason") is not None and not text_ok("creative reason", c["reason"]):
            c["reason"] = None
        ad = c.get("ad_variant_id")
        claim = " ".join(str(c.get(k) or "") for k in ("reference", "reason"))
        if ad is not None and not stills_by_ad.get(ad) and VISUAL_CLAIM.search(claim):
            errs.append(f"creative rec dropped: visual claim about {ad} but no image or frames of it were sent")
            continue
        bad_ts = []
        for t_s in _ts_seconds(" ".join(str(c.get(k) or "") for k in ("element", "proposed_change", "reference", "reason"))):
            in_seg = any(a <= t_s <= b for a, b in seg_by_ad.get(ad, []))
            at_frame = any(st.t_ms is not None and abs(st.t_ms / 1000 - t_s) <= 0.5 for st in stills_by_ad.get(ad, []))
            if not (in_seg or at_frame):
                bad_ts.append(t_s)
        if bad_ts:
            errs.append(f"creative rec dropped: timestamps {bad_ts} s match no video segment or sent frame of {ad}")
            continue
        creative.append({k: c.get(k) for k in ("ad_variant_id", "element", "proposed_change", "reference",
                                                "reason", "source_id")})

    findings = {}
    for cid, t in (raw.get("comparison_findings") or {}).items():
        if cid in view.ab_tests and text_ok(f"finding {cid}", t):
            findings[cid] = t

    proposed = []
    fallback_needed: list[dict] = []
    for p in raw.get("proposed_tests") or []:
        if not isinstance(p, dict):
            continue
        arms_ = [str(a) for a in p.get("arms") or []][:4]
        if len(arms_) < 2 or not text_ok("decision_rule", p.get("decision_rule")):
            errs.append("proposed test replaced by single-ad template: arms or decision rule failed the check")
            fallback_needed.append(p); continue
        why = check_single_base_ad(view, p)
        if why:
            errs.append(f"proposed test replaced by single-ad template: {why}")
            fallback_needed.append(p); continue
        if p.get("test_timing"):
            errs.append("AI test_timing ignored: cost, days and deadline fit come from Python")
        entry = {"status": "proposed", "comparison_id": None, "arms": arms_, "source": "ai",
                 "varied": [str(x) for x in p.get("varied") or []], "held_fixed": [str(x) for x in p.get("held_fixed") or []],
                 "decision_rule": p["decision_rule"]}
        entry.update(feas)
        proposed.append(entry)

    if fallback_needed and not proposed:
        v0 = next((str(x) for p in fallback_needed for x in (p.get("varied") or [])
                   if isinstance(x, str) and not re.search(r"\bad_\d+\b", x) and not _numbers_ok(x, allowed)), None)
        t = template_proposed_test(view, res, parsed, v0, why="AI test failed a check")
        if t:
            proposed.append(t)
    need, need_why = test_requirement(view, parsed)
    if need == "required" and not proposed:
        errs.append(f"required test missing from AI answer; single-ad template used ({need_why})")
        t = template_proposed_test(view, res, parsed, why=f"required test missing: {need_why}")
        if t:
            proposed.append(t)
    evidence = []
    for e in raw.get("evidence") or []:
        if isinstance(e, dict) and e.get("source_id") in known and text_ok("evidence", e.get("detail")):
            evidence.append({"source_id": e["source_id"], "detail": e["detail"]})

    rationale = raw.get("rationale") if text_ok("rationale", raw.get("rationale")) else None
    return {"creative": creative, "findings": findings, "proposed": proposed, "evidence": evidence,
            "rationale": rationale, "errors": errs, "media": [s.label for s in stills]}


# ---------------------------------------------------------------- driver

def make_judge(ds: Dataset, client: GeminiClient | None, text_batch: int = 3, log=print,
               refresh: set[str] | None = None):
    refresh = refresh or set()
    def judge(views, parsed, plans, arms) -> dict[str, dict]:
        out: dict[str, dict] = {}
        jobs = []
        for v in views:
            cid = v.request.case_id
            pr, res = parsed[cid], plans[cid]
            payload = case_payload(ds, v, pr, res, arms, proposed_test_costs(pr, res.unallocated))
            stills = []
            if wants_media(v, pr):
                for ad in media_ads(v, res, pr):
                    view_ad = v.client_ads.get(ad) or v.peer_ads.get(ad)
                    segs = [s for e in v.evidence.values() if e.delivery["ad_id"] == ad for s in e.segments]
                    stills += load_stills(ds.root, ad, view_ad["media_paths"], segs, v.request.question)
                stills = stills[:16]
            h = stable_hash({"v": JUDGE_VERSION, "system": SYSTEM, "p": _hash_view(payload),
                             "img": [hashlib.sha1(s.jpeg_b64.encode()).hexdigest() for s in stills],
                             "model": client.model if client else None})
            hit = read_cache(NAMESPACE, cid, h) if client and cid not in refresh else None
            if hit:
                j = validate(ds, v, hit["response"], payload, stills, pr, res)
                j["usage"] = hit["usage"]
                j["prompt_version"] = hit.get("prompt_version", JUDGE_VERSION)
                out[cid] = j
            else:
                jobs.append((v, payload, stills, h))
        if client is None:
            return out

        media_jobs = [[j] for j in jobs if j[2]]
        text_jobs = [j for j in jobs if not j[2]]
        batches = media_jobs + [text_jobs[i:i + text_batch] for i in range(0, len(text_jobs), text_batch)]
        log(f"judgment: {len(jobs)} cases need calls ({len(media_jobs)} with media) in {len(batches)} calls")
        for n, chunk in enumerate(batches, 1):
            if n % 10 == 0:
                log(f"judgment call {n}/{len(batches)} (pacer waited {client.pacer.waited:.0f}s so far)")
            try:
                images = [(s.label, s.jpeg_b64) for _, _, stills, _ in chunk for s in stills]
                parsed_json, usage, call_id = client.generate_json(
                    SYSTEM + SYSTEM_RULES_V4, json.dumps([p for _, p, _, _ in chunk], ensure_ascii=False),
                    tag=f"{NAMESPACE}:{chunk[0][0].request.case_id}", images=images)
            except DailyQuotaExceeded as e:
                log(f"stopping judgment: {e}; remaining cases use templates")
                break
            except LLMError as e:
                log(f"judgment failed at {chunk[0][0].request.case_id}: {e}")
                continue
            by_case = {r.get("case_id"): r for r in parsed_json if isinstance(r, dict)} if isinstance(parsed_json, list) else {}
            share = {k: round(val / len(chunk), 1) for k, val in usage.__dict__.items()}
            for v, payload, stills, h in chunk:
                raw = by_case.get(v.request.case_id)
                if raw is None:
                    continue
                entry = {"case_id": v.request.case_id, "model": client.model, "input_hash": h, "response": raw,
                         "prompt_version": PROMPT_VERSION,
                         "media": [s.label for s in stills],
                         "usage": {"call_id": call_id, "batch_size": len(chunk), "call_totals": usage.__dict__,
                                   "share": share}}
                write_cache(NAMESPACE, v.request.case_id, entry)
                j = validate(ds, v, raw, payload, stills, parsed[v.request.case_id], plans[v.request.case_id])
                j["usage"] = entry["usage"]
                j["prompt_version"] = PROMPT_VERSION
                out[v.request.case_id] = j
        return out
    return judge

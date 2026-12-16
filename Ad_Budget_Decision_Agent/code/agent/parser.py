"""Rule parser: question + visible limit notes -> extra rules (decisions A, B, C).

The AI (Flash Lite, ~20 cases per call) extracts only what the structured
request columns don't already give. Python validates every field:
- IDs must belong to the case (scopes, client ads, visible limits).
- Every number must appear in the question, the brief or a limit note.
An invalid field is dropped and recorded; the rules-only value is used.
If the AI is unavailable, `rule_parse` fills everything.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from .asof import CaseView
from .limits import LABELS, rule_label
from .llm import DailyQuotaExceeded, GeminiClient, LLMError, read_cache, stable_hash, write_cache
from .metrics import ExtraRules, SecondaryCheck
from .netvalue import contribution_from_limit_note, contributions_from_question
from .plan import BlockOffer, PlanInputs

PARSER_VERSION = "rules-v3"
NAMESPACE = "rule_parse"
ASKS = ("propose_test", "analyze_comparison", "creative_edit", "new_creative", "timestamp",
        "peer_benchmark", "forecast", "explain_metric")

SYSTEM = """You extract booking rules from marketing budget requests. You do not decide allocations.
For each case you get: the question, the case's scopes, its client ad IDs, the ad-limit notes visible at the cutoff,
and the names of other secondary metrics reported for the case's deliveries.
The objective, success event, main secondary metric, operator and limit are already known; do not repeat them.

Return a JSON array, one object per case, in this exact shape:
{"case_id": str,
 "closed_scope_ids": [scope_id],          // only scopes the question says are closed, ended, sold out or not part of this buy
 "min_confirmed_outcomes": int|null,      // only if the question states a minimum count of confirmed outcomes
 "extra_secondary_checks": [{"metric": str, "operator": "<="|">=", "limit_pct": number}],  // only checks the question explicitly requires on one of the listed other metrics; "zero X" means "<=" 0
 "block_triggers": [str],                 // exact quotes of block-mode triggers (see below) from the question or an in-force note; [] if none
 "allocation_mode": "fill_to_caps"|"block",  // MUST be "block" if block_triggers is non-empty, else "fill_to_caps"
 "max_blocks": int|null,
 "blocks": [{"ad_id": str, "scope_id": str, "price_usd": number, "contribution_usd": number|null}],
 "limit_labels": {limit_id: "in_force"|"superseded"|"not_approved"},  // one label for every limit note given
 "test_slot": null | {"scope_id": str|null, "media_per_arm_usd": number|null, "setup_fee_usd": number|null, "result_needed_by": "YYYY-MM-DD"|null, "funded_in_rollout": bool},
 "asks": [one or more of: "propose_test","analyze_comparison","creative_edit","new_creative","timestamp","peer_benchmark","forecast","explain_metric"],
 "quotes": [short exact quotes from the inputs that support each number you returned]}

Block mode. Fill block_triggers first. A trigger is an exact quote of any of these:
- in the question: "no partial blocks", "full-budget alternatives", "book at most one (complete) block", "one more $N block";
- in an in-force, in-effect limit note: "Signed indivisible booking" or "Signed account finance terms for this full $N booking".
Examples: "We can run one more $125 block for Target." -> trigger "one more $125 block".
A note "Signed account finance terms for this full $135 booking. Contribution is $9.20 per qualifying order" -> trigger
"Signed account finance terms for this full $135 booking", block price 135, contribution 9.20.
Otherwise use "fill_to_caps". Words like "delivery blocks" (past delivery records), "reservation" meaning a cap to fill,
"placement" or "slot" alone do NOT mean block mode.
In block mode, list one offer per (ad, scope) that could be booked: price_usd is the signed block price (from the note's
total or the question's "$N block"); scope_id is the eligible scope the block is for (if the question names only one
eligible market, use that scope); contribution_usd is the signed per-outcome contribution before any incentive, from
the in-force note or from the question's per-ad terms, else null. Never use a contribution from a not-approved or
next-cycle note. max_blocks is 1 unless the question explicitly allows more.

Rules: use only IDs given for that case. Copy numbers exactly as written; never compute new numbers.
A limit is "superseded" if a later signed or updated note replaces it, "not_approved" if it says it is not approved for
the current booking or is a next-cycle proposal; otherwise "in_force".
funded_in_rollout is true only if the question says to spend rollout budget on the test slot itself."""


@dataclass
class ParsedRules:
    case_id: str
    source: str                       # "ai" | "rules"
    inputs: PlanInputs
    test_slot: dict | None = None
    asks: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)   # validation drops (AI path)
    usage: dict | None = None
    block_rule_source: str | None = None   # rules-only: "limit_note" | "question" | None
    mode_overridden_by_rule: bool = False  # AI chose fill; a verbatim in-effect note forced block


# ---------------------------------------------------------------- payload

def other_metric_names(view: CaseView) -> list[str]:
    return sorted({m for e in view.evidence.values() for m in e.other_secondary})


def case_payload(view: CaseView) -> dict:
    return {
        "case_id": view.request.case_id,
        "question": view.request.question,
        "scopes": [{"scope_id": s["scope_id"], "region": s["region"], "audience": s["audience"],
                    "eligible": bool(s["eligible"]), "scope_cap_usd": s["max_spend_usd"]} for s in view.scopes],
        "client_ad_ids": sorted(view.client_ads),
        "other_secondary_metrics": other_metric_names(view),
        "limit_notes": [{"limit_id": lv.row["limit_id"], "scope_id": lv.row["scope_id"], "ad_id": lv.row["ad_id"],
                         "max_spend_usd": lv.row["max_spend_usd"], "remaining_units": lv.row["remaining_capacity"],
                         "effective_on": lv.row["effective_on"], "in_effect_at_cutoff": lv.in_effect,
                         "note": lv.row["reason"]} for lv in view.limits],
    }


# ---------------------------------------------------------------- number check

_NUM = re.compile(r"(?<![\w.])\$?(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d+))?")


def numbers_in(text: str) -> set[float]:
    out = {0.0} if re.search(r"\bzero\b", text or "", re.I) else set()
    for m in _NUM.finditer(text or ""):
        whole = m.group(1).replace(",", "")
        out.add(float(f"{whole}.{m.group(2)}" if m.group(2) else whole))
    return out


def allowed_numbers(view: CaseView) -> set[float]:
    """Decision A: numbers may come from the question, the brief or the limit notes."""
    nums = numbers_in(view.request.question) | numbers_in(view.brief["text"])
    for lv in view.limits:
        nums |= numbers_in(lv.row["reason"])
        for k in ("max_spend_usd", "remaining_capacity"):
            if lv.row[k] is not None:
                nums.add(float(lv.row[k]))
    return nums


# ---------------------------------------------------------------- rules-only parse

_MIN_OUT = re.compile(r"at least (\d+) confirmed outcomes", re.I)
_BLOCK_Q = re.compile(r"no partial blocks|full-budget alternatives|book at most one (complete )?block", re.I)
_BLOCK_NOTE = re.compile(r"indivisible booking|for this full \$[\d.,]+ booking", re.I)
_ONE_MORE_BLOCK = re.compile(r"one more \$([\d,]+(?:\.\d+)?) block", re.I)
_ZERO_CHECK = re.compile(r"\bzero ([a-z][a-z -]+?)s?\b(?: in| on| for|[.,;])", re.I)


def _stem_match(phrase: str, metric: str) -> bool:
    """'live-mode misroute' ~ live_mode_misrouting_rate (6-letter stems)."""
    words = [w for w in re.split(r"[\s-]+", phrase.lower()) if w]
    toks = [t for t in metric.lower().split("_") if t not in ("rate", "share")]
    return bool(words) and len(words) == len(toks) and all(w[:6] == t[:6] for w, t in zip(words, toks))


_PER_ARM = re.compile(r"\$(\d+(?:\.\d+)?)(?:[- ]per[- ]arm| (?:of media )?(?:for |in )?(?:each|per) arm)", re.I)
_ASKS_TEST = re.compile(r"\b(propose|draft|design|specify|sketch|plan|recommend|suggest)\b[^.]{0,80}\b(test|experiment|follow-up)\b",
                        re.I)


def rule_parse(view: CaseView) -> ParsedRules:
    q = view.request.question
    rules = ExtraRules()
    m = _MIN_OUT.search(q)
    if m:
        rules.min_confirmed_outcomes = int(m.group(1))
    for m in _ZERO_CHECK.finditer(q):
        for metric in other_metric_names(view):
            if _stem_match(m.group(1), metric):
                rules.extra_checks.append(SecondaryCheck(metric, "<=", 0.0))
    labels = {lv.row["limit_id"]: rule_label(lv.row["reason"]) for lv in view.limits}
    inputs = PlanInputs(rules=rules, limit_labels=labels)
    source = None
    block_notes = [lv for lv in view.limits if lv.in_effect and labels[lv.row["limit_id"]] == "in_force"
                   and _BLOCK_NOTE.search(lv.row["reason"])]
    if _BLOCK_Q.search(q) or block_notes:
        q_contrib = contributions_from_question(q)
        blocks = []
        for lv in block_notes:
            c = contribution_from_limit_note(lv.row["reason"]) or q_contrib.get(lv.row["ad_id"])
            blocks.append(BlockOffer(lv.row["ad_id"], lv.row["scope_id"], lv.row["max_spend_usd"], c))
        if blocks:
            inputs.mode, inputs.blocks, inputs.max_blocks = "block", blocks, 1
            source = "limit_note" if block_notes else "question"
    m = _ONE_MORE_BLOCK.search(q)
    if m and inputs.mode != "block":
        price = float(m.group(1).replace(",", ""))
        q_contrib = contributions_from_question(q)
        eligible = {s["scope_id"] for s in view.scopes if s["eligible"] == 1}
        blocks = [BlockOffer(e.delivery["ad_id"], e.delivery["scope_id"], price, q_contrib.get(e.delivery["ad_id"]))
                  for e in view.evidence.values()
                  if e.delivery["scope_id"] in eligible and e.delivery["ad_id"] in view.client_ads]
        blocks = list({(b.ad_id, b.scope_id): b for b in blocks}.values())
        if blocks:
            inputs.mode, inputs.blocks, inputs.max_blocks = "block", blocks, 1
            source = "question"
    test_slot, asks = None, []
    m = _PER_ARM.search(q)
    if m:
        test_slot = {"scope_id": None, "media_per_arm_usd": float(m.group(1)), "setup_fee_usd": None,
                     "result_needed_by": None, "funded_in_rollout": False}
    if _ASKS_TEST.search(q):
        asks.append("propose_test")
    return ParsedRules(view.request.case_id, "rules", inputs, test_slot, asks, block_rule_source=source)


# ---------------------------------------------------------------- AI result validation

def _num_ok(x, allowed: set[float]) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and float(x) in allowed


def validate_ai(view: CaseView, raw: dict, fallback: ParsedRules) -> ParsedRules:
    """Build PlanInputs from the AI's JSON, dropping anything that fails a check."""
    errs: list[str] = []
    allowed = allowed_numbers(view)
    scope_ids = {s["scope_id"] for s in view.scopes}
    limit_ids = {lv.row["limit_id"] for lv in view.limits}
    fb = fallback.inputs
    rules = ExtraRules()

    closed = raw.get("closed_scope_ids") or []
    if isinstance(closed, list) and all(s in scope_ids for s in closed):
        rules.closed_scope_ids = set(closed)
    else:
        errs.append(f"closed_scope_ids invalid: {closed}")

    mco = raw.get("min_confirmed_outcomes")
    if mco is None:
        rules.min_confirmed_outcomes = None
    elif isinstance(mco, int) and not isinstance(mco, bool) and _num_ok(mco, allowed):
        rules.min_confirmed_outcomes = mco
    else:
        errs.append(f"min_confirmed_outcomes not in sources: {mco}")
        rules.min_confirmed_outcomes = fb.rules.min_confirmed_outcomes

    metrics_ok = set(other_metric_names(view))
    for c in raw.get("extra_secondary_checks") or []:
        if (isinstance(c, dict) and c.get("metric") in metrics_ok and c.get("operator") in ("<=", ">=")
                and _num_ok(c.get("limit_pct"), allowed)):
            rules.extra_checks.append(SecondaryCheck(c["metric"], c["operator"], float(c["limit_pct"])))
        else:
            errs.append(f"extra check dropped: {c}")
    # A check the rules-only parser matched verbatim is kept even if the AI missed
    # it: dropping an explicit safety check would be the unsafe direction.
    for c in fb.rules.extra_checks:
        if c not in rules.extra_checks:
            rules.extra_checks.append(c)
            errs.append(f"extra check added from rules-only parse: {c.metric} {c.operator} {c.limit_pct:g}")

    labels = dict(fb.limit_labels)
    for lid, lab in (raw.get("limit_labels") or {}).items():
        if lid in limit_ids and lab in LABELS:
            labels[lid] = lab
        else:
            errs.append(f"limit label dropped: {lid}={lab}")

    test_slot = raw.get("test_slot")
    if test_slot is not None:
        if not isinstance(test_slot, dict):
            errs.append("test_slot not an object"); test_slot = None
        else:
            if test_slot.get("scope_id") not in (None, *scope_ids):
                errs.append(f"test_slot scope invalid: {test_slot.get('scope_id')}"); test_slot["scope_id"] = None
            for k in ("media_per_arm_usd", "setup_fee_usd"):
                if test_slot.get(k) is not None and not _num_ok(test_slot[k], allowed):
                    errs.append(f"test_slot.{k} not in sources: {test_slot[k]}"); test_slot[k] = None
            d = test_slot.get("result_needed_by")
            if d is not None and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(d)):
                errs.append(f"test_slot date invalid: {d}"); test_slot["result_needed_by"] = None
            if test_slot.get("funded_in_rollout") is True and test_slot.get("scope_id"):
                rules.test_slot_scope_ids = {test_slot["scope_id"]}

    inputs = PlanInputs(rules=rules, limit_labels=labels)
    mode = raw.get("allocation_mode", "fill_to_caps")
    # Consistency: a quoted trigger that really appears in the case text and
    # matches a block phrase means block mode, whatever the mode field says.
    texts = [view.request.question] + [lv.row["reason"] for lv in view.limits if lv.in_effect]
    triggers = [t for t in (raw.get("block_triggers") or []) if isinstance(t, str) and t.strip()
                and any(t.strip() in x for x in texts)
                and (_BLOCK_Q.search(t) or _BLOCK_NOTE.search(t) or _ONE_MORE_BLOCK.search(t)
                     or re.search(r"signed indivisible booking", t, re.I))]
    bad = [t for t in (raw.get("block_triggers") or []) if t not in triggers]
    if bad:
        errs.append(f"block trigger quotes dropped: {bad}")
    if triggers and mode != "block":
        errs.append(f"mode forced to block by quoted trigger(s): {triggers}")
        mode = "block"
    elif mode == "block" and not triggers:
        errs.append("AI chose block mode without a valid trigger quote; using fill_to_caps")
        mode = "fill_to_caps"
    if mode == "block":
        blocks = []
        for b in raw.get("blocks") or []:
            ok = (isinstance(b, dict) and b.get("ad_id") in view.client_ads and b.get("scope_id") in scope_ids
                  and _num_ok(b.get("price_usd"), allowed)
                  and (b.get("contribution_usd") is None or _num_ok(b.get("contribution_usd"), allowed)))
            if ok:
                blocks.append(BlockOffer(b["ad_id"], b["scope_id"], float(b["price_usd"]),
                                         None if b.get("contribution_usd") is None else float(b["contribution_usd"])))
            else:
                errs.append(f"block dropped: {b}")
        mb = raw.get("max_blocks") or 1
        if blocks:
            inputs.mode, inputs.blocks = "block", blocks
            inputs.max_blocks = mb if isinstance(mb, int) and 1 <= mb <= 5 else 1
        else:
            errs.append("block mode with no valid blocks; using rules-only mode")
            inputs.mode, inputs.blocks, inputs.max_blocks = fb.mode, fb.blocks, fb.max_blocks
    elif mode != "fill_to_caps":
        errs.append(f"unknown mode {mode}")

    # Safety net (decided 2026-12-12): the AI chooses the mode, but if it chose
    # fill while a known block phrase appears verbatim in an in-effect limit
    # note, the rule overrides to block mode with the rules-only offers.
    overridden = False
    if inputs.mode == "fill_to_caps" and fallback.block_rule_source == "limit_note":
        inputs.mode, inputs.blocks, inputs.max_blocks = "block", list(fb.blocks), fb.max_blocks
        overridden = True
        errs.append("mode_overridden_by_rule: verbatim block phrase in an in-effect limit note")
    elif inputs.mode != fb.mode:
        errs.append(f"note: AI mode {inputs.mode} differs from rules-only mode {fb.mode}")
    asks = [a for a in (raw.get("asks") or []) if a in ASKS]
    return ParsedRules(view.request.case_id, "ai", inputs, test_slot, asks, errs,
                       block_rule_source=fallback.block_rule_source, mode_overridden_by_rule=overridden)


# ---------------------------------------------------------------- batch driver

def parse_cases(views: list[CaseView], client: GeminiClient | None, batch_size: int = 20,
                log=print) -> dict[str, ParsedRules]:
    """AI parse with per-case cache; rules-only for anything the AI can't supply."""
    out: dict[str, ParsedRules] = {}
    todo: list[tuple[CaseView, dict, str]] = []
    for v in views:
        payload = case_payload(v)
        h = stable_hash({"v": PARSER_VERSION, "system": SYSTEM, "payload": payload,
                         "model": client.model if client else None})
        hit = read_cache(NAMESPACE, v.request.case_id, h) if client else None
        if hit:
            pr = validate_ai(v, hit["response"], rule_parse(v))
            pr.usage = hit["usage"]
            out[v.request.case_id] = pr
        else:
            todo.append((v, payload, h))

    stop = client is None
    for i in range(0, len(todo), batch_size):
        chunk = todo[i:i + batch_size]
        if not stop:
            try:
                prompt = json.dumps([p for _, p, _ in chunk], ensure_ascii=False)
                parsed, usage, call_id = client.generate_json(SYSTEM, prompt, tag=f"{NAMESPACE}:{chunk[0][0].request.case_id}")
                by_case = {r.get("case_id"): r for r in parsed if isinstance(r, dict)} if isinstance(parsed, list) else {}
                share = {k: round(val / len(chunk), 1) for k, val in usage.__dict__.items()}
                for v, _, h in chunk:
                    raw = by_case.get(v.request.case_id)
                    if raw is None:
                        continue
                    entry = {"case_id": v.request.case_id, "model": client.model, "input_hash": h,
                             "response": raw, "usage": {"call_id": call_id, "batch_size": len(chunk),
                                                        "call_totals": usage.__dict__, "share": share}}
                    write_cache(NAMESPACE, v.request.case_id, entry)
                    pr = validate_ai(v, raw, rule_parse(v))
                    pr.usage = entry["usage"]
                    out[v.request.case_id] = pr
            except DailyQuotaExceeded as e:
                log(f"stopping AI parse: {e}; cache kept, resume after reset")
                stop = True
            except LLMError as e:
                log(f"AI parse failed for batch at {chunk[0][0].request.case_id}: {e}")
        for v, _, _ in chunk:
            if v.request.case_id not in out:
                pr = rule_parse(v)
                pr.errors.append("AI parse unavailable; rules-only")
                out[v.request.case_id] = pr
    return out

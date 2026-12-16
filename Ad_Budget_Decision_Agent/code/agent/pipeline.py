"""End-to-end run: views -> rule parse -> arm assignment -> plan -> judgment -> rows.

Each row records which path produced it (rationale suffix and trace file).
"""
from __future__ import annotations

import json
from dataclasses import asdict, is_dataclass
from pathlib import Path

from .arms import assign_arms, pooled_deliveries
from .asof import build_case_view
from .data import Dataset
from .llm import GeminiClient
from .output import build_row
from .parser import parse_cases
from .plan import plan

TRACE_DIR = Path(__file__).resolve().parents[1] / "traces" / "samples"
SCORED_TRACE_DIR = Path(__file__).resolve().parents[1] / "traces" / "scored"


def _jsonable(o):
    if is_dataclass(o):
        return {k: _jsonable(v) for k, v in asdict(o).items()}
    if isinstance(o, dict):
        return {str(k): _jsonable(v) for k, v in o.items()}
    if isinstance(o, (list, tuple, set)):
        return [_jsonable(v) for v in (sorted(o) if isinstance(o, set) else o)]
    return o


def path_label(parsed, judged: bool, arm_sources: list[str]) -> str:
    parts = [f"rules parse: {parsed.source}"]
    if parsed.mode_overridden_by_rule:
        parts.append("mode_overridden_by_rule")
    if arm_sources:
        parts.append("arm assignment: " + ",".join(sorted(set(arm_sources))))
    if judged is None:
        parts.append("judgment: rules-only template")
    else:
        parts.append("judgment: ai" + ("" if judged.get("rationale") else " (rationale: template, AI text failed number check)"))
    return "; ".join(parts)


def run(ds: Dataset, case_ids: list[str], client: GeminiClient | None, judge=None,
        write_traces: bool = True, log=print, trace_dir: Path = TRACE_DIR) -> list[dict]:
    views = [build_case_view(ds, c) for c in case_ids]
    parsed = parse_cases(views, client, log=log)
    arms = assign_arms(views, client, log=log)
    plans = {}
    for v in views:
        cid = v.request.case_id
        inputs = parsed[cid].inputs
        inputs.pooled_deliveries = pooled_deliveries(v, arms)
        plans[cid] = plan(v, inputs)
    log(f"parsed {len(views)} cases; arm reviews {sum(d.source == 'ai' for d in arms.values())}; judging")
    judgments = judge(views, parsed, plans, arms) if judge else {}

    rows = []
    for v in views:
        cid = v.request.case_id
        j = judgments.get(cid)
        row = build_row(v, parsed[cid], plans[cid], arms, j)
        arm_src = [d.source for (c, _), d in arms.items() if c == cid and d.source != "single"]
        label = path_label(parsed[cid], j, arm_src)
        row["rationale"] = f"{row['rationale']} (Path: {label}.)"
        rows.append(row)
        if write_traces:
            trace_dir.mkdir(parents=True, exist_ok=True)
            trace = {"case_id": cid, "path": label, "as_of": v.as_of,
                     "hidden_after_cutoff": v.hidden_after_cutoff,
                     "parsed": {"source": parsed[cid].source, "errors": parsed[cid].errors,
                                "mode": parsed[cid].inputs.mode, "overridden": parsed[cid].mode_overridden_by_rule,
                                "rules": _jsonable(parsed[cid].inputs.rules), "blocks": _jsonable(parsed[cid].inputs.blocks),
                                "limit_labels": parsed[cid].inputs.limit_labels, "test_slot": parsed[cid].test_slot,
                                "asks": parsed[cid].asks, "usage": parsed[cid].usage},
                     "arms": {k[1]: _jsonable(d) for k, d in arms.items() if k[0] == cid},
                     "rows": [{"scope_id": r.metrics.scope_id, "ad_id": r.metrics.ad_id, "fundable": r.gate.fundable,
                               "reasons": r.gate.reasons, "pooling": r.pooling,
                               "metrics": _jsonable(r.metrics)} for r in plans[cid].rows],
                     "judgment": j and {k: v for k, v in j.items() if k != "raw"},
                     "output": row}
            (trace_dir / f"{cid}.json").write_text(json.dumps(trace, indent=1, ensure_ascii=False, default=str),
                                                    encoding="utf-8")
    return rows

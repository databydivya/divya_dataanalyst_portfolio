"""Load the read-only kickoff dataset into memory.

Every table is small (a few thousand rows), so the whole dataset is read
once into plain dicts with indexes. Nothing in dataset/ is ever written.
"""
from __future__ import annotations

import csv
import os
import re
import sqlite3
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

# The dataset sits next to code/; ORCHESTRATE_DATASET_DIR overrides it (e.g. for an unpacked code.zip).
DATASET_DIR = Path(os.environ.get("ORCHESTRATE_DATASET_DIR") or Path(__file__).resolve().parents[2] / "dataset")

TABLES = {
    "case_scopes": "case_scopes.sqlite",
    "ads": "ads.sqlite",
    "delivery_report": "delivery_report.sqlite",
    "outcome_reports": "outcome_reports.sqlite",
    "secondary_reports": "secondary_reports.sqlite",
    "ad_limits": "ad_limits.sqlite",
    "ab_tests": "ab_tests.sqlite",
    "video_segment_metrics": "video_segment_metrics.sqlite",
}


def _opt_float(v: str) -> float | None:
    v = (v or "").strip()
    return float(v) if v else None


@dataclass(frozen=True)
class Request:
    case_id: str
    campaign_id: str
    question: str
    as_of: str
    decision_deadline: str
    budget_usd: float
    objective: str
    success_event: str
    outcome_value_usd: float | None
    incentive_cost_usd: float | None
    secondary_metric: str
    secondary_operator: str
    secondary_limit_pct: float
    is_sample: bool

    @classmethod
    def from_row(cls, row: dict, is_sample: bool) -> "Request":
        op = row["secondary_operator"].strip()
        if op not in ("<=", ">="):
            raise ValueError(f"{row['case_id']}: unknown operator {op!r}")
        return cls(
            case_id=row["case_id"].strip(),
            campaign_id=row["campaign_id"].strip(),
            question=row["question"],
            as_of=row["as_of"].strip(),
            decision_deadline=row["decision_deadline"].strip(),
            budget_usd=float(row["budget_usd"]),
            objective=row["objective"].strip(),
            success_event=row["success_event"].strip(),
            outcome_value_usd=_opt_float(row["outcome_value_usd"]),
            incentive_cost_usd=_opt_float(row["incentive_cost_usd"]),
            secondary_metric=row["secondary_metric"].strip(),
            secondary_operator=op,
            secondary_limit_pct=float(row["secondary_limit_pct"]),
            is_sample=is_sample,
        )


def split_media_paths(media_path: str | None) -> list[str]:
    """Carousel ads store several paths separated by newlines."""
    return [p.strip() for p in (media_path or "").splitlines() if p.strip()]


def _read_table(path: Path, table: str) -> list[dict]:
    # mode=ro: never write to the kickoff inputs.
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in con.execute(f'SELECT * FROM "{table}"')]
    finally:
        con.close()


@dataclass
class Dataset:
    root: Path
    requests: dict[str, Request] = field(default_factory=dict)
    sample_outputs: dict[str, dict] = field(default_factory=dict)
    briefs: dict[str, dict] = field(default_factory=dict)  # campaign_id -> {path, text}
    tables: dict[str, list[dict]] = field(default_factory=dict)

    # indexes
    scopes: dict[str, dict] = field(default_factory=dict)
    scopes_by_case: dict[str, list[dict]] = field(default_factory=lambda: defaultdict(list))
    ads: dict[str, dict] = field(default_factory=dict)
    ads_by_campaign: dict[str, list[dict]] = field(default_factory=lambda: defaultdict(list))
    deliveries: dict[str, dict] = field(default_factory=dict)
    deliveries_by_scope: dict[str, list[dict]] = field(default_factory=lambda: defaultdict(list))
    deliveries_by_ad: dict[str, list[dict]] = field(default_factory=lambda: defaultdict(list))
    outcomes_by_delivery: dict[str, list[dict]] = field(default_factory=lambda: defaultdict(list))
    secondary_by_delivery: dict[str, list[dict]] = field(default_factory=lambda: defaultdict(list))
    limits_by_scope: dict[str, list[dict]] = field(default_factory=lambda: defaultdict(list))
    ab_by_delivery: dict[str, list[dict]] = field(default_factory=lambda: defaultdict(list))
    ab_by_comparison: dict[str, list[dict]] = field(default_factory=lambda: defaultdict(list))
    segments_by_delivery: dict[str, list[dict]] = field(default_factory=lambda: defaultdict(list))

    def all_ids(self) -> set[str]:
        """Every citable source ID (for the evidence-ref check)."""
        ids: set[str] = set(self.requests) | set(self.scopes) | set(self.ads) | set(self.deliveries)
        for t, key in (("outcome_reports", "report_id"), ("secondary_reports", "report_id"),
                       ("ad_limits", "limit_id"), ("video_segment_metrics", "segment_report_id")):
            ids.update(r[key] for r in self.tables[t])
        for r in self.tables["ab_tests"]:
            ids.add(r["comparison_id"])
        ids.update(self.briefs)
        return ids


def load_dataset(root: Path | str = DATASET_DIR) -> Dataset:
    root = Path(root)
    ds = Dataset(root=root)

    for fname, is_sample in (("marketing_requests.csv", False), ("sample_marketing_requests.csv", True)):
        with open(root / fname, newline="", encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                req = Request.from_row(row, is_sample)
                if req.case_id in ds.requests:
                    raise ValueError(f"duplicate case_id {req.case_id}")
                ds.requests[req.case_id] = req

    with open(root / "sample_output.csv", newline="", encoding="utf-8") as fh:
        ds.sample_outputs = {r["case_id"]: r for r in csv.DictReader(fh)}

    for path in sorted((root / "campaign_briefs").glob("*.md")):
        text = path.read_text(encoding="utf-8")
        m = re.search(r"\*\*Campaign ID\*\*\s*`(campaign_\d+)`", text)
        if not m:
            raise ValueError(f"no campaign ID in {path.name}")
        ds.briefs[m.group(1)] = {"path": str(path.relative_to(root)), "text": text}

    for table, fname in TABLES.items():
        ds.tables[table] = _read_table(root / fname, table)

    for s in ds.tables["case_scopes"]:
        ds.scopes[s["scope_id"]] = s
        ds.scopes_by_case[s["case_id"]].append(s)  # peer scopes under None
    for a in ds.tables["ads"]:
        a["media_paths"] = split_media_paths(a["media_path"])
        ds.ads[a["ad_id"]] = a
        ds.ads_by_campaign[a["campaign_id"]].append(a)
    for d in ds.tables["delivery_report"]:
        ds.deliveries[d["delivery_id"]] = d
        ds.deliveries_by_scope[d["scope_id"]].append(d)
        ds.deliveries_by_ad[d["ad_id"]].append(d)
    for r in ds.tables["outcome_reports"]:
        ds.outcomes_by_delivery[r["delivery_id"]].append(r)
    for r in ds.tables["secondary_reports"]:
        ds.secondary_by_delivery[r["delivery_id"]].append(r)
    for r in ds.tables["ad_limits"]:
        ds.limits_by_scope[r["scope_id"]].append(r)
    for r in ds.tables["ab_tests"]:
        ds.ab_by_delivery[r["delivery_id"]].append(r)
        ds.ab_by_comparison[r["comparison_id"]].append(r)
    for r in ds.tables["video_segment_metrics"]:
        ds.segments_by_delivery[r["delivery_id"]].append(r)

    missing = {r.campaign_id for r in ds.requests.values()} - set(ds.briefs)
    if missing:
        raise ValueError(f"requests reference campaigns with no brief: {sorted(missing)}")
    return ds

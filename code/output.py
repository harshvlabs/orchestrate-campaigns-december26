import csv
import json
import re
from pathlib import Path

try:
    from .models import CampaignRequest
except ImportError:
    from models import CampaignRequest


OUTPUT_FIELDS = [
    "case_id",
    "allocations_json",
    "unallocated_budget_usd",
    "decision_metrics_json",
    "creative_recommendations_json",
    "comparisons_json",
    "evidence_refs_json",
    "rationale",
]


def ad_variant_sort_key(ad_variant_id: str) -> tuple:
    parts = re.split(r"(\d+)", str(ad_variant_id))
    return tuple(
        int(part) if part.isdigit() else part.lower()
        for part in parts
        if part
    )


def sort_allocations_json(row: dict) -> dict:
    try:
        allocations = json.loads(row["allocations_json"])
    except (json.JSONDecodeError, TypeError):
        return row
    if not isinstance(allocations, list):
        return row
    allocations.sort(
        key=lambda item: (
            ad_variant_sort_key(item.get("ad_variant_id", "")),
            item.get("scope", {}).get("scope_id", "")
            if isinstance(item.get("scope"), dict)
            else "",
        )
    )
    row["allocations_json"] = json.dumps(
        allocations,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    try:
        decision_metrics = json.loads(row["decision_metrics_json"])
    except (json.JSONDecodeError, KeyError, TypeError):
        return row
    if not isinstance(decision_metrics, list):
        return row
    decision_metrics.sort(
        key=lambda item: (
            ad_variant_sort_key(item.get("ad_variant_id", "")),
            item.get("scope", {}).get("scope_id", "")
            if isinstance(item.get("scope"), dict)
            else "",
        )
    )
    row["decision_metrics_json"] = json.dumps(
        decision_metrics,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return row


def build_initial_row(request: CampaignRequest) -> dict:
    unallocated = request.budget_usd
    unallocated = int(unallocated) if unallocated.is_integer() else unallocated
    return {
        "case_id": request.case_id,
        "allocations_json": "[]",
        "unallocated_budget_usd": unallocated,
        "decision_metrics_json": "[]",
        "creative_recommendations_json": "[]",
        "comparisons_json": "[]",
        "evidence_refs_json": "[]",
        "rationale": "Case context resolved; evidence gathered; allocation reasoning not yet implemented.",
    }


def write_output(output_path: Path, rows: list[dict]) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8", newline="\n") as handle:
        writer = csv.DictWriter(handle, fieldnames=OUTPUT_FIELDS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(sort_allocations_json(dict(row)) for row in rows)


def write_trace(trace_dir: Path, evidence: dict) -> None:
    trace_dir.mkdir(parents=True, exist_ok=True)
    case_id = evidence["request"]["case_id"]
    trace_path = trace_dir / f"{case_id}.json"
    trace_path.write_text(
        json.dumps(evidence, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def finalize_output(
    output_path: Path,
    rows: list[dict],
    requests_path: Path,
) -> None:
    write_output(output_path, rows)
    with requests_path.open("r", encoding="utf-8", newline="") as handle:
        request_ids = {
            row["case_id"].strip()
            for row in csv.DictReader(handle)
        }

    with output_path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames != OUTPUT_FIELDS:
            raise RuntimeError("Generated CSV header does not match the output contract")
        parsed_rows = list(reader)

    parsed_ids = [row["case_id"] for row in parsed_rows]
    if len(parsed_ids) != len(set(parsed_ids)):
        raise RuntimeError("Generated CSV contains duplicate case IDs")
    if set(parsed_ids) != request_ids:
        raise RuntimeError("Generated CSV case coverage differs from the request file")

    json_fields = [
        "allocations_json",
        "decision_metrics_json",
        "creative_recommendations_json",
        "comparisons_json",
        "evidence_refs_json",
    ]
    for row in parsed_rows:
        for field in json_fields:
            value = json.loads(row[field])
            if not isinstance(value, list):
                raise TypeError(f"{row['case_id']} has non-array {field}")

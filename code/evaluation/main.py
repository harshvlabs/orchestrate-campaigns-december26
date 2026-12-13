import argparse
import csv
import decimal
import json
from pathlib import Path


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


def structural_verdict(
    case_id: str,
    row: dict,
    request: dict,
    trace: dict,
) -> tuple[str, str, list[str]]:
    failures = []
    json_fields = [
        "allocations_json",
        "decision_metrics_json",
        "creative_recommendations_json",
        "comparisons_json",
        "evidence_refs_json",
    ]
    for field in json_fields:
        try:
            value = json.loads(row[field])
            if not isinstance(value, list):
                failures.append(f"{field} is not an array")
        except json.JSONDecodeError:
            failures.append(f"{field} is not valid JSON")

    try:
        budget = decimal.Decimal(str(request["budget_usd"]))
        allocations = json.loads(row["allocations_json"])
        total = sum(
            (
                decimal.Decimal(str(item["allocation_usd"]))
                for item in allocations
                if isinstance(item, dict)
            ),
            decimal.Decimal(0),
        )
        unallocated = decimal.Decimal(str(row["unallocated_budget_usd"]))
        if unallocated != budget - total:
            failures.append("unallocated budget does not reconcile")
    except (decimal.InvalidOperation, KeyError, TypeError, ValueError, json.JSONDecodeError):
        failures.append("budget reconciliation failed")

    eligible = set(trace["context"]["eligible_scope_ids"])
    excluded = set(trace["context"]["excluded_scope_ids"])
    try:
        for allocation in json.loads(row["allocations_json"]):
            scope_id = allocation["scope"]["scope_id"]
            if scope_id not in eligible or scope_id in excluded:
                failures.append(f"ineligible allocation scope {scope_id}")
    except (KeyError, TypeError, json.JSONDecodeError):
        failures.append("allocation scope structure invalid")

    for delivery in trace["deliveries"]:
        if delivery["delivery_date"] > request["as_of"]:
            failures.append(f"delivery after cutoff: {delivery['delivery_id']}")
    for report in trace["outcomes"]:
        if report["reported_on"] > request["as_of"]:
            failures.append(f"outcome report after cutoff: {report['report_id']}")
    for report in trace["secondary_reports"]:
        if report["reported_on"] > request["as_of"]:
            failures.append(f"secondary report after cutoff: {report['report_id']}")

    recheck_errors = trace.get("llm_usage", {}).get(
        "independent_recheck_errors",
        [],
    )
    failures.extend(recheck_errors)

    bundle = trace.get("evidence_bundle", {})
    evidence_sources = set(bundle.get("source_ids", []))
    evidence_sources.update(
        [case_id, trace["request"]["campaign_id"]]
        + [scope["scope_id"] for scope in trace["eligible_scopes"]]
        + [scope["scope_id"] for scope in trace["excluded_scopes"]]
        + [ad["ad_id"] for ad in trace["campaign_ads"]]
        + [delivery["delivery_id"] for delivery in trace["deliveries"]]
        + [
            segment["segment_report_id"]
            for segment in trace["video_segments"]
        ]
        + [
            comparison["comparison_id"]
            for comparison in trace["comparisons"]
        ]
    )
    try:
        refs = json.loads(row["evidence_refs_json"])
        unknown = [
            ref["source_id"]
            for ref in refs
            if isinstance(ref, dict)
            and ref.get("source_id") not in evidence_sources
        ]
        if unknown:
            failures.append("unknown evidence source IDs: " + ", ".join(sorted(unknown)))
    except (KeyError, json.JSONDecodeError):
        failures.append("evidence reference structure invalid")

    if failures:
        return "fail", "structured checks failed", failures
    return "pass", "structured checks passed", []


def semantic_verdict(
    case_id: str,
    trace: dict,
) -> tuple[str, str, str, list[str]]:
    failures = []
    evidence = []
    bundle = trace.get("evidence_bundle", {})
    context = trace["context"]

    if not trace["brief"]:
        failures.append("campaign brief missing")
    if not trace["eligible_scopes"]:
        failures.append("no eligible scopes")
    if not bundle:
        failures.append("compact evidence bundle missing")

    facts = trace.get("deterministic_facts", {})
    metric_records = facts.get("ad_scope_metrics", [])
    for record in metric_records:
        evidence.append(
            f"{record['ad_variant_id']}/{record['scope']['scope_id']}: "
            f"{record['primary']['status']} "
            f"{record['primary']['value']} "
            f"{record['secondary']['status']} "
            f"{record['secondary']['value']}"
        )

    comparison_count = len(trace["comparisons"])
    video_count = len(trace["video_segments"])
    test_facts = facts.get("test_facts", {})
    if comparison_count:
        evidence.append(f"{comparison_count} completed-comparison records")
    if video_count:
        evidence.append(f"{video_count} video-segment records")
    if test_facts.get("requested_test_pricing_present"):
        evidence.append("test pricing present")

    llm_usage = trace.get("llm_usage", {})
    if llm_usage.get("reason") and llm_usage["reason"] not in ("completed",):
        failures.append("LLM uncertainty/fallback: " + llm_usage["reason"])

    intent = context["request_intents"]
    if intent["completed_comparison"] and not comparison_count:
        failures.append("completed comparison requested but no comparison evidence")
    if intent["proposed_test"] and not llm_usage:
        failures.append("proposed test requested but model trace is missing")

    if failures:
        evidence_verdict = "partial"
        reasoning_verdict = "uncertain"
        decision_verdict = "uncertain"
    else:
        evidence_verdict = "pass"
        reasoning_verdict = "pass"
        decision_verdict = "pass"
    return evidence_verdict, reasoning_verdict, decision_verdict, failures or evidence[:5]


def evaluate(requests_path: Path, output_path: Path, trace_dir: Path, report_path: Path) -> int:
    with requests_path.open("r", encoding="utf-8", newline="") as handle:
        requests = {
            row["case_id"]: row
            for row in csv.DictReader(handle)
        }
    with output_path.open("r", encoding="utf-8", newline="") as handle:
        rows = {
            row["case_id"]: row
            for row in csv.DictReader(handle)
        }

    verdict_lines = [
        "# Evaluator Verdicts",
        "",
    ]
    failures_total = 0
    for case_id in sorted(requests):
        row = rows.get(case_id)
        trace_path = trace_dir / f"{case_id}.json"
        if row is None:
            verdict_lines.extend(
                [
                    f"## {case_id}",
                    "- Evidence verdict: fail",
                    "- Reasoning verdict: fail",
                    "- Decision verdict: fail",
                    "- Reason: output row missing",
                    "- Relevant source IDs: []",
                    "- Failure or uncertainty notes: missing scored allocation row",
                    "",
                ]
            )
            failures_total += 1
            continue
        if not trace_path.is_file():
            verdict_lines.extend(
                [
                    f"## {case_id}",
                    "- Evidence verdict: fail",
                    "- Reasoning verdict: fail",
                    "- Decision verdict: fail",
                    "- Reason: trace missing",
                    "- Relevant source IDs: []",
                    "- Failure or uncertainty notes: agent trace unavailable",
                    "",
                ]
            )
            failures_total += 1
            continue

        trace = json.loads(trace_path.read_text(encoding="utf-8"))
        structural_status, structural_reason, structural_failures = structural_verdict(
            case_id,
            row,
            requests[case_id],
            trace,
        )
        evidence, reasoning, decision, semantic_details = semantic_verdict(case_id, trace)
        source_ids = trace.get("evidence_bundle", {}).get("source_ids", [])
        all_failures = structural_failures + [
            detail for detail in semantic_details
            if isinstance(detail, str) and "pass" not in detail
        ]
        if structural_status == "fail":
            evidence = "fail"
            reasoning = "fail"
            decision = "fail"
        reason = "; ".join(
            [structural_reason]
            + (["semantic uncertainty"] if evidence != "pass" else [])
        )
        if all_failures:
            failures_total += 1
            reason = "; ".join(all_failures[:5])
        verdict_lines.extend(
            [
                f"## {case_id}",
                f"- Evidence verdict: {evidence}",
                f"- Reasoning verdict: {reasoning}",
                f"- Decision verdict: {decision}",
                f"- Reason: {reason}",
                f"- Relevant source IDs: {json.dumps(source_ids, separators=(',', ':'))}",
                f"- Failure or uncertainty notes: {json.dumps(all_failures, separators=(',', ':'))}",
                "",
            ]
        )

    verdict_lines.extend(
        [
            "## Summary",
            f"- Scored cases: {len(requests)}",
            f"- Cases with failures or uncertainty: {failures_total}",
        ]
    )
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(
        "\n".join(verdict_lines) + "\n",
        encoding="utf-8",
    )
    return failures_total


def parse_args() -> argparse.Namespace:
    repo_root = Path(__file__).resolve().parents[2]
    parser = argparse.ArgumentParser(description="Evaluate campaign recommendation output")
    parser.add_argument("--requests", type=Path, default=repo_root / "dataset" / "marketing_requests.csv")
    parser.add_argument("--output", type=Path, default=repo_root / "output.csv")
    parser.add_argument("--traces", type=Path, default=repo_root / "code" / "traces")
    parser.add_argument("--report", type=Path, default=repo_root / "code" / "evaluation" / "evaluation.md")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    failures = evaluate(args.requests, args.output, args.traces, args.report)
    print(f"Wrote evaluator verdicts; cases with failures or uncertainty: {failures}")


if __name__ == "__main__":
    main()

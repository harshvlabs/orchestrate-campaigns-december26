import json
from pathlib import Path

try:
    from .evidence import discover_case_context
    from .output import write_output, write_trace
    from .request_loader import load_requests
    from .metrics import (
        calculate_ad_scope_metrics,
        calculate_comparison_facts,
        calculate_test_facts,
    )
    from .evidence_bundle import prepare_evidence_bundle
    from .llm_client import synthesize_plan
    from .usage_report import write_usage_report
    from .output import finalize_output
    from .result_validator import validate_result
    from .cache import EvidenceCache
    from .prompt_builder import build_evidence_summary
except ImportError:
    from evidence import discover_case_context
    from output import write_output, write_trace
    from request_loader import load_requests
    from metrics import (
        calculate_ad_scope_metrics,
        calculate_comparison_facts,
        calculate_test_facts,
    )
    from evidence_bundle import prepare_evidence_bundle
    from llm_client import synthesize_plan
    from usage_report import write_usage_report
    from output import finalize_output
    from result_validator import validate_result
    from cache import EvidenceCache
    from prompt_builder import build_evidence_summary


def run(input_path: Path, output_path: Path, trace_dir: Path) -> int:
    repo_root = Path(__file__).resolve().parent.parent
    dataset_dir = repo_root / "dataset"
    requests = load_requests(input_path)
    output_rows: list[dict] = []
    usage_records = []
    cache = EvidenceCache()
    cache_reuse_count = 0

    for request in requests:
        evidence = cache.get("case", request.case_id, request.as_of)
        if evidence is None:
            evidence = discover_case_context(repo_root, dataset_dir, request)
            cache.set("case", request.case_id, request.as_of, evidence)
        else:
            cache_reuse_count += 1
        facts = calculate_ad_scope_metrics(evidence)
        facts["comparison_arms"] = calculate_comparison_facts(evidence)
        facts["test_facts"] = calculate_test_facts(evidence)
        bundle = prepare_evidence_bundle(evidence, facts)
        evidence["prompt_summary_bundle"] = build_evidence_summary(bundle)
        row, usage = synthesize_plan(bundle)
        usage_records.append(usage)
        evidence["deterministic_facts"] = facts
        evidence["evidence_bundle"] = bundle
        evidence["llm_usage"] = usage

        payload = {
            "allocations_json": json.loads(row["allocations_json"]),
            "unallocated_budget_usd": row["unallocated_budget_usd"],
            "decision_metrics_json": json.loads(row["decision_metrics_json"]),
            "creative_recommendations_json": json.loads(row["creative_recommendations_json"]),
            "comparisons_json": json.loads(row["comparisons_json"]),
            "evidence_refs_json": json.loads(row["evidence_refs_json"]),
            "rationale": row["rationale"],
        }
        recheck_errors = validate_result(payload, bundle)
        evidence["llm_usage"]["independent_recheck_errors"] = recheck_errors
        if recheck_errors:
            raise RuntimeError(
                f"Independent result recheck failed for {request.case_id}: "
                + "; ".join(recheck_errors)
            )
        write_trace(trace_dir, evidence)
        output_rows.append(row)

    finalize_output(
        output_path,
        output_rows,
        repo_root / "dataset" / "marketing_requests.csv"
        if input_path.name == "marketing_requests.csv"
        else input_path,
    )

    unique_cases = {row["case_id"] for row in output_rows}
    if len(output_rows) != len(requests) or len(unique_cases) != len(requests):
        raise RuntimeError("Output row coverage is incomplete")
    manifest = {
        "request_count": len(requests),
        "trace_count": len(requests),
        "trace_directory": str(trace_dir),
        "cache": cache.stats(),
        "cache_reuse_count": cache_reuse_count,
    }
    trace_dir.mkdir(parents=True, exist_ok=True)
    (trace_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    write_usage_report(
        repo_root / "code" / "evaluation" / "usage_report.md",
        usage_records,
        len(requests),
    )
    return len(output_rows)

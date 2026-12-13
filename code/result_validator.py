from decimal import Decimal, InvalidOperation
try:
    from .decision import deterministic_allocations
except ImportError:
    from decision import deterministic_allocations


def parse_json_response(content: str) -> dict:
    import json

    try:
        payload = json.loads(content)
    except json.JSONDecodeError as error:
        raise ValueError(f"Response is not valid JSON: {error}") from error
    if not isinstance(payload, dict):
        raise ValueError("LLM response must be a JSON object")
    return payload


def independently_recheck_metrics(bundle: dict) -> list[str]:
    errors = []
    metrics = bundle["deterministic_metrics"]["ad_scope_metrics"]
    for record in metrics:
        primary = record["primary"]
        spend = Decimal(str(record["spend_usd"]))
        outcomes = record["qualifying_outcomes"]
        if primary["status"] == "confirmed" and outcomes:
            objective = bundle["objective"]
            calculated = (
                spend / Decimal(outcomes)
                if objective == "cost_per_outcome"
                else Decimal(outcomes)
                if objective == "max_confirmed_outcomes"
                else None
            )
            if calculated is None:
                continue
            if primary["value"] is not None:
                try:
                    reported = Decimal(str(primary["value"]))
                    if abs(reported - calculated) > Decimal("0.01"):
                        errors.append(
                            f"Primary metric mismatch for {record['ad_variant_id']}/{record['scope']['scope_id']}"
                        )
                except (InvalidOperation, TypeError, ValueError):
                    errors.append("Primary metric value is not numeric")

        secondary = record["secondary"]
        value = secondary["value"]
        if value is not None:
            operator = secondary["operator"]
            limit = Decimal(str(secondary["limit"]))
            measured = Decimal(str(value))
            expected = (
                measured <= limit if operator == "<="
                else measured >= limit if operator == ">="
                else measured < limit if operator == "<"
                else measured > limit if operator == ">"
                else None
            )
            if expected is not None and secondary["meets_limit"] != expected:
                errors.append(
                    f"Secondary limit mismatch for {record['ad_variant_id']}/{record['scope']['scope_id']}"
                )
    return errors


def validate_result(payload: dict, bundle: dict) -> list[str]:
    errors = []
    allowed_fields = {
        "allocations_json",
        "unallocated_budget_usd",
        "decision_metrics_json",
        "creative_recommendations_json",
        "comparisons_json",
        "evidence_refs_json",
        "rationale",
    }
    if set(payload) - allowed_fields:
        errors.append("Unexpected fields")

    required = allowed_fields
    missing = required - set(payload)
    if missing:
        errors.append("Missing fields: " + ", ".join(sorted(missing)))

    for field in required - {"rationale", "unallocated_budget_usd"}:
        if field in payload and not isinstance(payload[field], list):
            errors.append(f"{field} must be an array")

    allocations = payload.get("allocations_json")
    if not isinstance(allocations, list):
        allocations = []
    expected_allocations = deterministic_allocations(bundle)
    normalized_allocations = []
    allocation_shape_valid = True
    for item in allocations:
        if not isinstance(item, dict):
            allocation_shape_valid = False
            continue
        try:
            amount = Decimal(str(item.get("allocation_usd", 0)))
        except (InvalidOperation, TypeError, ValueError):
            allocation_shape_valid = False
            continue
        normalized_allocations.append(
            (
                item.get("ad_variant_id"),
                item.get("scope", {}).get("scope_id")
                if isinstance(item.get("scope"), dict)
                else None,
                amount,
            )
        )
    normalized_expected = [
        (
            item["ad_variant_id"],
            item["scope"]["scope_id"],
            Decimal(str(item["allocation_usd"])),
        )
        for item in expected_allocations
    ]
    normalized_allocations.sort(key=lambda item: (str(item[0]), str(item[1]), item[2]))
    normalized_expected.sort(key=lambda item: (str(item[0]), str(item[1]), item[2]))
    if not allocation_shape_valid or normalized_allocations != normalized_expected:
        errors.append("Allocations differ from deterministic objective/limit result")

    eligible_ad_ids = set(bundle["eligible_ad_ids"])
    eligible_scope_ids = {
        scope["scope_id"] for scope in bundle["eligible_scopes"]
    }
    scope_limits = {
        limit["scope_id"]: Decimal(str(limit["max_spend_usd"]))
        for limit in bundle["scope_limits"]
        if limit.get("max_spend_usd") is not None
    }
    ad_limits = {
        (limit["scope_id"], limit["ad_id"]): Decimal(str(limit["max_spend_usd"]))
        for limit in bundle["ad_limits"]
        if limit.get("max_spend_usd") is not None
    }
    total = Decimal(0)
    scope_totals = {scope_id: Decimal(0) for scope_id in eligible_scope_ids}
    ad_totals = {}

    for allocation in allocations:
        if not isinstance(allocation, dict):
            errors.append("Allocation must be an object")
            continue
        ad_id = allocation.get("ad_variant_id")
        scope = allocation.get("scope")
        scope_id = scope.get("scope_id") if isinstance(scope, dict) else None
        if ad_id not in eligible_ad_ids:
            errors.append(f"Ineligible ad: {ad_id}")
        if scope_id not in eligible_scope_ids:
            errors.append(f"Ineligible scope: {scope_id}")
        try:
            amount = Decimal(str(allocation.get("allocation_usd")))
        except (InvalidOperation, TypeError, ValueError):
            errors.append("Allocation amount must be numeric")
            continue
        if not amount.is_finite() or amount < 0:
            errors.append("Allocation amount must be nonnegative")
            continue
        total += amount
        scope_totals[scope_id] = scope_totals.get(scope_id, Decimal(0)) + amount
        key = (scope_id, ad_id)
        ad_totals[key] = ad_totals.get(key, Decimal(0)) + amount
        if key in ad_limits and ad_totals[key] > ad_limits[key]:
            errors.append(f"Ad limit exceeded: {ad_id}/{scope_id}")

    budget = Decimal(str(bundle["budget_usd"]))
    if total > budget:
        errors.append("Allocations exceed budget")
    for scope_id, amount in scope_totals.items():
        if scope_id in scope_limits and amount > scope_limits[scope_id]:
            errors.append(f"Scope limit exceeded: {scope_id}")

    if "unallocated_budget_usd" in payload:
        try:
            reported_unallocated = Decimal(str(payload["unallocated_budget_usd"]))
            if reported_unallocated != budget - total:
                errors.append("unallocated_budget_usd does not equal budget minus allocations")
        except (InvalidOperation, TypeError, ValueError):
            errors.append("unallocated_budget_usd must be numeric")

    source_ids = set(bundle["source_ids"])
    source_ids.update(
        [bundle["request_id"], bundle["campaign_id"]]
        + [scope["scope_id"] for scope in bundle["eligible_scopes"]]
        + [scope["scope_id"] for scope in bundle["excluded_scopes"]]
        + [ad["ad_id"] for ad in bundle["campaign_ads"]]
        + [delivery["delivery_id"] for delivery in bundle["deliveries"]]
        + [
            delivery["delivery_id"]
            for delivery in bundle.get("excluded_deliveries", [])
        ]
        + [
            segment["segment_report_id"]
            for segment in bundle["video_segments"]
        ]
        + [
            comparison["comparison_id"]
            for comparison in bundle["comparisons"]
        ]
        + [
            limit["limit_id"]
            for limit in bundle["ad_limits"]
        ]
        + [
            report["report_id"]
            for report in bundle.get("outcome_reports", [])
        ]
        + [
            report["report_id"]
            for report in bundle.get("secondary_reports", [])
        ]
    )
    for field in (
        "evidence_refs_json",
        "creative_recommendations_json",
        "comparisons_json",
        "decision_metrics_json",
    ):
        entries = payload.get(field, [])
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            source_id = entry.get("source_id")
            if source_id is not None and source_id not in source_ids:
                errors.append(f"Unknown source ID: {source_id}")

    comparisons = payload.get("comparisons_json", [])
    if isinstance(comparisons, list):
        for comparison in comparisons:
            if not isinstance(comparison, dict):
                errors.append("Comparison must be an object")
                continue
            status = comparison.get("status")
            if status == "analyzed":
                if not comparison.get("comparison_id"):
                    errors.append("Analyzed comparison requires comparison_id")
                if not isinstance(comparison.get("arms"), list):
                    errors.append("Analyzed comparison arms must be an array")
                if not isinstance(comparison.get("varied"), list):
                    errors.append("Analyzed comparison varied must be an array")
                if not isinstance(comparison.get("held_fixed"), list):
                    errors.append("Analyzed comparison held_fixed must be an array")
            elif status == "proposed":
                if comparison.get("comparison_id") is not None:
                    errors.append("Proposed comparison comparison_id must be null")
                if not comparison.get("decision_rule"):
                    errors.append("Proposed comparison requires decision_rule")
                if not isinstance(comparison.get("arms"), list):
                    errors.append("Proposed comparison arms must be an array")
            elif status is not None:
                errors.append(f"Unknown comparison status: {status}")

    test_facts = bundle["deterministic_metrics"].get("test_facts", {})
    if test_facts.get("requested_test_pricing_present"):
        for comparison in payload.get("comparisons_json", []):
            if (
                isinstance(comparison, dict)
                and comparison.get("status") == "proposed"
                and (
                    "estimated_cost_usd" not in comparison
                    or "available_for_test_usd" not in comparison
                    or "fits_budget" not in comparison
                )
            ):
                errors.append("Proposed test missing cost and budget feasibility fields")
    if test_facts.get("result_deadline_present"):
        for comparison in payload.get("comparisons_json", []):
            if (
                isinstance(comparison, dict)
                and comparison.get("status") == "proposed"
                and "fits_deadline" not in comparison
            ):
                errors.append("Proposed test missing deadline feasibility")

    errors.extend(independently_recheck_metrics(bundle))
    return errors

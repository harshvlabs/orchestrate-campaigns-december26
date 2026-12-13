from pathlib import Path


try:
    from .source_retrieval import get_deliveries
except ImportError:
    from source_retrieval import get_deliveries


def prepare_evidence_bundle(evidence: dict, deterministic_facts: dict) -> dict:
    request = evidence["request"]
    context = evidence["context"]
    intents = context["request_intents"]
    call_reasons = ["plan_synthesis"]
    if intents["completed_comparison"] or evidence["comparisons"]:
        call_reasons.append("completed_comparison_interpretation")
    if intents["proposed_test"]:
        call_reasons.append("proposed_test_design")
    if intents["creative_edit"] or intents["new_creative"]:
        call_reasons.append("creative_reasoning")
    if evidence["video_segments"]:
        call_reasons.append("video_segment_reasoning")

    media_assets = []
    for ad in evidence["campaign_ads"]:
        media_path = ad["media_path"]
        if media_path:
            media_assets.append(
                {
                    "ad_id": ad["ad_id"],
                    "ad_source": ad["ad_source"],
                    "media_path": media_path,
                }
            )

    eligible_ad_ids = [
        ad["ad_id"]
        for ad in evidence["campaign_ads"]
        if ad["ad_source"] == "campaign"
    ]
    excluded_scope_ids = [
        scope["scope_id"] for scope in evidence["excluded_scopes"]
    ]
    excluded_deliveries = get_deliveries(
        Path(__file__).resolve().parent.parent / "dataset",
        excluded_scope_ids,
        eligible_ad_ids,
        evidence["request"]["as_of"],
    )
    call_policy = {
        "call_llm": bool(evidence["eligible_scopes"]) and bool(deterministic_facts["ad_scope_metrics"]),
        "call_reasons": sorted(set(call_reasons)),
        "allow_no_call_for": [
            "no eligible scope",
            "no usable case evidence",
        ],
    }
    return {
        "request_id": request["case_id"],
        "campaign_id": request["campaign_id"],
        "question": request["question"],
        "brief": evidence["brief"]["text"],
        "as_of": request["as_of"],
        "decision_deadline": request["decision_deadline"],
        "budget_usd": request["budget_usd"],
        "objective": request["objective"],
        "success_event": request["success_event"],
        "outcome_value_usd": request["outcome_value_usd"],
        "incentive_cost_usd": request["incentive_cost_usd"],
        "secondary_metric": request["secondary_metric"],
        "secondary_operator": request["secondary_operator"],
        "secondary_limit_pct": request["secondary_limit_pct"],
        "eligible_scopes": evidence["eligible_scopes"],
        "excluded_scopes": [
            {"scope_id": scope["scope_id"], "reason": "eligible != 1"}
            for scope in evidence["excluded_scopes"]
        ],
        "excluded_deliveries": excluded_deliveries,
        "scope_limits": deterministic_facts["scope_limits"],
        "ad_limits": deterministic_facts["ad_limits"],
        "campaign_ads": [
            {
                "ad_id": ad["ad_id"],
                "ad_copy": ad["ad_copy"],
                "cta": ad["cta"],
                "media_path": ad["media_path"],
                "ad_source": ad["ad_source"],
            }
            for ad in evidence["campaign_ads"]
        ],
        "eligible_ad_ids": eligible_ad_ids,
        "deterministic_metrics": {
            "ad_scope_metrics": deterministic_facts["ad_scope_metrics"],
            "comparison_arms": deterministic_facts.get("comparison_arms", []),
            "test_facts": deterministic_facts.get("test_facts", {}),
        },
        "deliveries": [
            {
                "delivery_id": delivery["delivery_id"],
                "scope_id": delivery["scope_id"],
                "ad_id": delivery["ad_id"],
                "delivery_date": delivery["delivery_date"],
                "spend_usd": delivery["spend_usd"],
                "impressions": delivery["impressions"],
                "clicks": delivery["clicks"],
                "interactions": delivery["interactions"],
                "video_starts": delivery["video_starts"],
            }
            for delivery in evidence["deliveries"]
        ],
        "outcome_reports": evidence["outcomes"],
        "secondary_reports": evidence["secondary_reports"],
        "comparisons": deterministic_facts.get("comparison_arms", []),
        "video_segments": evidence["video_segments"],
        "media_assets": media_assets,
        "request_intents": context["request_intents"],
        "test_inputs": {
            "pricing_present": context["request_intents"]["test_pricing_present"],
            "result_deadline_present": context["request_intents"]["result_deadline_present"],
        },
        "source_ids": deterministic_facts["source_ids"],
        "call_policy": call_policy,
        "permitted_json_shape": {
            "allocations_json": [
                {
                    "ad_variant_id": "eligible campaign ad ID",
                    "scope": {"scope_id": "eligible scope ID"},
                    "allocation_usd": "USD number",
                }
            ],
            "unallocated_budget_usd": "budget minus allocation total",
            "decision_metrics_json": "array of deterministic metric objects",
            "creative_recommendations_json": "array",
            "comparisons_json": "array",
            "evidence_refs_json": [
                {"source_id": "exact supplied source ID", "detail": "supported claim"}
            ],
            "rationale": "brief string",
        },
    }

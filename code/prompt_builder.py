def build_evidence_summary(bundle: dict) -> dict:
    deterministic = bundle["deterministic_metrics"]
    return {
        "request_id": bundle["request_id"],
        "campaign_id": bundle["campaign_id"],
        "as_of": bundle["as_of"],
        "decision_deadline": bundle["decision_deadline"],
        "budget_usd": bundle["budget_usd"],
        "objective": bundle["objective"],
        "success_event": bundle["success_event"],
        "secondary": {
            "name": bundle["secondary_metric"],
            "operator": bundle["secondary_operator"],
            "limit": bundle["secondary_limit_pct"],
        },
        "eligible_scope_ids": [
            scope["scope_id"] for scope in bundle["eligible_scopes"]
        ],
        "excluded_scope_ids": [
            scope["scope_id"] for scope in bundle["excluded_scopes"]
        ],
        "scope_limits": bundle["scope_limits"],
        "ad_limits": bundle["ad_limits"],
        "eligible_ad_ids": bundle["eligible_ad_ids"],
        "ad_scope_metrics": deterministic["ad_scope_metrics"],
        "comparison_arms": deterministic["comparison_arms"],
        "test_facts": deterministic["test_facts"],
        "creative_media": [
            {
                "ad_id": asset["ad_id"],
                "media_path": asset["media_path"],
            }
            for asset in bundle["media_assets"]
        ],
        "video_segments": bundle["video_segments"],
        "call_reasons": bundle["call_policy"]["call_reasons"],
        "permitted_json_shape": bundle["permitted_json_shape"],
        "source_ids": bundle["source_ids"],
    }

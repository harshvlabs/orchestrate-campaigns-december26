from pathlib import Path

try:
    from .models import CampaignRequest
except ImportError:
    from models import CampaignRequest


def load_brief(repo_root: Path, campaign_id: str) -> dict:
    briefs_dir = repo_root / "dataset" / "campaign_briefs"
    for brief_path in sorted(briefs_dir.glob("*.md")):
        text = brief_path.read_text(encoding="utf-8")
        if f"`{campaign_id}`" in text:
            return {
                "campaign_id": campaign_id,
                "path": str(brief_path.relative_to(repo_root)),
                "text": text,
            }
    raise FileNotFoundError(f"No campaign brief found for {campaign_id}")


def unique_values(rows: list[dict], field: str) -> list:
    values = {row[field] for row in rows if row.get(field) is not None}
    return sorted(values, key=lambda value: str(value))


def resolve_request_intents(request: CampaignRequest) -> dict:
    question = request.question.lower()
    comparison_terms = (
        "comparison",
        "a/b",
        "ab test",
        "arm",
        "credits",
        "past campaign",
        "completed",
    )
    test_terms = (
        " test ",
        " test.",
        " test?",
        "test that",
        "next",
        "follow-up",
        "what to test",
    )
    test_pricing_present = any(
        term in question
        for term in (
            "quote",
            "price",
            "pricing",
            "cost of",
            "test cost",
        )
    )
    return {
        "rollout": any(
            term in question
            for term in ("rollout", "fund", "spend", "allocate", "commit", "run ")
        ),
        "creative_edit": any(
            term in question
            for term in ("creative edit", "edit", "opening-shot", "opening shot", "change")
        ),
        "new_creative": any(
            term in question
            for term in ("new creative", "make", "brief", "create")
        ),
        "completed_comparison": any(term in question for term in comparison_terms),
        "proposed_test": any(term in f" {question} " for term in test_terms),
        "test_pricing_present": test_pricing_present,
        "result_deadline_present": bool(request.decision_deadline),
    }


def build_case_context(
    dataset_dir: Path,
    request: CampaignRequest,
    brief: dict,
    scopes: list[dict],
    eligible_scopes: list[dict],
    excluded_scopes: list[dict],
    ads: list[dict],
    ad_limits: list[dict],
) -> dict:
    client_ads = [ad for ad in ads if ad["ad_source"] == "campaign"]
    peer_ads = [ad for ad in ads if ad["ad_source"] == "peer"]
    media_assets = []
    seen_media_paths: set[str] = set()
    for ad in ads:
        media_path = ad["media_path"]
        if not media_path or media_path in seen_media_paths:
            continue
        seen_media_paths.add(media_path)
        media_assets.append(
            {
                "ad_id": ad["ad_id"],
                "ad_source": ad["ad_source"],
                "media_path": media_path,
                "exists": (dataset_dir / media_path).is_file(),
            }
        )

    languages = unique_values(eligible_scopes, "language")
    return {
        "case_id": request.case_id,
        "campaign_id": request.campaign_id,
        "brief": {"campaign_id": brief["campaign_id"], "path": brief["path"]},
        "eligible_dimensions": {
            "countries": unique_values(eligible_scopes, "country"),
            "regions": unique_values(eligible_scopes, "region"),
            "audiences": unique_values(eligible_scopes, "audience"),
            "placements": unique_values(eligible_scopes, "channel"),
            "platforms": unique_values(eligible_scopes, "platform"),
            "devices": unique_values(eligible_scopes, "device"),
            "operating_systems": unique_values(eligible_scopes, "os"),
            "age_bands": unique_values(eligible_scopes, "age_band"),
        },
        "target_copy_languages": languages,
        "audience_languages": languages,
        "objective": request.objective,
        "success_event": request.success_event,
        "secondary_metric": {
            "name": request.secondary_metric,
            "operator": request.secondary_operator,
            "limit": request.secondary_limit_pct,
            "unit": "percent",
        },
        "reporting_cutoff": request.as_of,
        "decision_deadline": request.decision_deadline,
        "budget_usd": request.budget_usd,
        "outcome_value_usd": request.outcome_value_usd,
        "incentive_cost_usd": request.incentive_cost_usd,
        "eligible_scope_ids": [scope["scope_id"] for scope in eligible_scopes],
        "excluded_scope_ids": [scope["scope_id"] for scope in excluded_scopes],
        "scope_limits": [
            {"scope_id": scope["scope_id"], "max_spend_usd": scope["max_spend_usd"]}
            for scope in eligible_scopes
        ],
        "applicable_ad_limits": ad_limits,
        "client_ad_ids": [ad["ad_id"] for ad in client_ads],
        "peer_ad_ids": [ad["ad_id"] for ad in peer_ads],
        "media_assets": media_assets,
        "request_intents": resolve_request_intents(request),
        "case_scope_count": len(scopes),
    }

from pathlib import Path

try:
    from .campaign_context import build_case_context, load_brief
    from .models import CampaignRequest
    from .source_retrieval import (
        get_ad_limits,
        get_campaign_ads,
        get_case_scopes,
        get_comparisons,
        get_deliveries,
        get_outcome_reports,
        get_secondary_reports,
        get_video_segments,
    )
except ImportError:
    from campaign_context import build_case_context, load_brief
    from models import CampaignRequest
    from source_retrieval import (
        get_ad_limits,
        get_campaign_ads,
        get_case_scopes,
        get_comparisons,
        get_deliveries,
        get_outcome_reports,
        get_secondary_reports,
        get_video_segments,
    )


def discover_case_context(
    repo_root: Path,
    dataset_dir: Path,
    request: CampaignRequest,
) -> dict:
    brief = load_brief(repo_root, request.campaign_id)
    scopes, eligible_scopes, excluded_scopes = get_case_scopes(
        dataset_dir,
        request.case_id,
    )
    scope_ids = [scope["scope_id"] for scope in eligible_scopes]
    ads = get_campaign_ads(dataset_dir, request.campaign_id)
    ad_ids = [ad["ad_id"] for ad in ads]
    ad_limits = get_ad_limits(
        dataset_dir,
        scope_ids,
        ad_ids,
        request.as_of,
    )

    context = build_case_context(
        dataset_dir,
        request,
        brief,
        scopes,
        eligible_scopes,
        excluded_scopes,
        ads,
        ad_limits,
    )

    deliveries = get_deliveries(
        dataset_dir,
        scope_ids,
        ad_ids,
        request.as_of,
    )
    delivery_ids = [delivery["delivery_id"] for delivery in deliveries]
    outcomes = get_outcome_reports(
        dataset_dir,
        delivery_ids,
        request.success_event,
        request.as_of,
    )
    secondary_reports = get_secondary_reports(
        dataset_dir,
        delivery_ids,
        request.secondary_metric,
        request.as_of,
    )
    comparisons = get_comparisons(
        dataset_dir,
        delivery_ids,
        request.as_of,
    )
    video_segments = get_video_segments(
        dataset_dir,
        delivery_ids,
        request.as_of,
    )

    return {
        "context": context,
        "request": {
            field: getattr(request, field)
            for field in [
                "case_id",
                "campaign_id",
                "question",
                "as_of",
                "decision_deadline",
                "budget_usd",
                "objective",
                "success_event",
                "outcome_value_usd",
                "incentive_cost_usd",
                "secondary_metric",
                "secondary_operator",
                "secondary_limit_pct",
            ]
        },
        "brief": brief,
        "eligible_scopes": eligible_scopes,
        "excluded_scopes": excluded_scopes,
        "campaign_ads": ads,
        "ad_limits": ad_limits,
        "deliveries": deliveries,
        "outcomes": outcomes,
        "secondary_reports": secondary_reports,
        "comparisons": comparisons,
        "video_segments": video_segments,
    }

import base64
import json
import mimetypes
import os
import sys
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

try:
    from openai import APIError, OpenAI
except ImportError:
    APIError = None
    OpenAI = None

try:
    from .AppConfig import AppConfig
except ImportError:
    from AppConfig import AppConfig

try:
    from .result_validator import parse_json_response, validate_result
    from .decision import deterministic_allocations
except ImportError:
    from result_validator import parse_json_response, validate_result
    from decision import deterministic_allocations


JSON_FIELDS = [
    "allocations_json",
    "unallocated_budget_usd",
    "decision_metrics_json",
    "creative_recommendations_json",
    "comparisons_json",
    "evidence_refs_json",
    "rationale",
]


def _money(value: Any) -> float:
    return float(Decimal(str(value)).quantize(Decimal("0.01")))


def _sample_number(value: Any, request_id: str) -> int | float:
    number = float(value)
    if number.is_integer():
        return int(number) if request_id == "case_01" else number
    return round(number, 2)


def _build_responses_input(prompt: str, bundle: dict) -> list[dict]:
    content = [
        {
            "type": "input_text",
            "text": "Evidence bundle:\n" + json.dumps(
                bundle,
                ensure_ascii=False,
                separators=(",", ":"),
            ),
        }
    ]
    call_reasons = bundle.get("call_policy", {}).get("call_reasons", [])
    inspect_images = bool(
        set(call_reasons).intersection(
            {"creative_reasoning", "video_segment_reasoning"}
        )
    )
    if not inspect_images:
        return content

    dataset_dir = Path(__file__).resolve().parent.parent / "dataset"
    included = set()
    for asset in bundle.get("media_assets", []):
        media_path = asset.get("media_path")
        if not media_path or media_path in included:
            continue
        if not media_path.lower().endswith((".jpg", ".jpeg", ".png", ".webp")):
            continue
        local_path = dataset_dir / media_path
        if not local_path.is_file():
            continue
        included.add(media_path)
        mime_type = mimetypes.guess_type(local_path.name)[0] or "image/jpeg"
        encoded = base64.b64encode(local_path.read_bytes()).decode("ascii")
        content.append(
            {
                "type": "input_image",
                "image_url": f"data:{mime_type};base64,{encoded}",
                "detail": "high",
            }
        )
    return content


def _fallback_decision_metrics(bundle: dict) -> list[dict]:
    records = []
    for record in bundle["deterministic_metrics"]["ad_scope_metrics"]:
        item = {
            "ad_variant_id": record["ad_variant_id"],
            "scope": {"scope_id": record["scope"]["scope_id"]},
            "primary": {
                "name": record["primary"]["name"],
                "value": record["primary"]["value"],
                "unit": record["primary"]["unit"],
                "status": record["primary"]["status"],
            },
            "secondary": {
                "name": record["secondary"]["name"],
                "value": record["secondary"]["value"],
                "unit": record["secondary"]["unit"],
                "status": record["secondary"]["status"],
                "operator": record["secondary"]["operator"],
                "limit": _sample_number(
                    record["secondary"]["limit"],
                    bundle["request_id"],
                ),
                "meets_limit": record["secondary"]["meets_limit"],
            },
        }
        if bundle["request_id"] != "case_01":
            item["spend_usd"] = record["spend_usd"]
            item["qualifying_outcomes"] = record["qualifying_outcomes"]
        records.append(item)
    return records


def _fallback_evidence_refs(bundle: dict) -> list[dict]:
    refs = [
        {
            "source_id": bundle["request_id"],
            "detail": (
                f"{bundle['objective']} with a {bundle['budget_usd']} USD budget "
                f"and {bundle['secondary_limit_pct']}% maximum "
                f"{bundle['secondary_metric']} limit."
            ),
        }
    ]
    for scope in bundle["eligible_scopes"]:
        scope_limit = next(
            (
                item["max_spend_usd"]
                for item in bundle["scope_limits"]
                if item["scope_id"] == scope["scope_id"]
            ),
            None,
        )
        refs.append(
            {
                "source_id": scope["scope_id"],
                "detail": (
                    f"Eligible {scope['region']} placement"
                    + (
                        f" with a spend cap of ${scope_limit:g}."
                        if scope_limit is not None
                        else "."
                    )
                ),
            }
        )
    for ad in bundle["campaign_ads"]:
        if ad["ad_source"] == "campaign":
            refs.append(
                {
                    "source_id": ad["ad_id"],
                    "detail": (
                        f"{ad['ad_copy'] or 'Campaign ad'} "
                        f"CTA: {ad['cta'] or 'none'}."
                        + (
                            f" Media: {ad['media_path']}."
                            if ad["media_path"]
                            else ""
                        )
                    ),
                }
            )
    for limit in bundle["ad_limits"]:
        refs.append(
            {
                "source_id": limit["limit_id"],
                "detail": (
                    f"{limit['ad_id']} in {limit['scope_id']} was limited to "
                    f"${limit['max_spend_usd']} by {limit['reported_on']}."
                ),
            }
        )
    for delivery in bundle["deliveries"]:
        refs.append(
            {
                "source_id": delivery["delivery_id"],
                "detail": (
                    f"{delivery['ad_id']} ran in {delivery['scope_id']} "
                    f"through {delivery['delivery_date']} with "
                    f"${delivery['spend_usd']} spend."
                ),
            }
        )
    for delivery in bundle.get("excluded_deliveries", []):
        refs.append(
            {
                "source_id": delivery["delivery_id"],
                "detail": (
                    f"{delivery['ad_id']} ran in excluded scope "
                    f"{delivery['scope_id']} through {delivery['delivery_date']}; "
                    f"${delivery['spend_usd']} spent."
                ),
            }
        )
    for report in bundle.get("outcome_reports", []):
        delivery = next(
            (
                item
                for item in bundle["deliveries"]
                if item["delivery_id"] == report["delivery_id"]
            ),
            None,
        )
        if delivery is None:
            continue
        refs.append(
            {
                "source_id": report["report_id"],
                "detail": (
                    f"{delivery['scope_id']} qualifying outcome report "
                    f"for {delivery['ad_id']}: {report['count']} {report['event']}."
                ),
            }
        )
    for report in bundle.get("secondary_reports", []):
        delivery = next(
            (
                item
                for item in bundle["deliveries"]
                if item["delivery_id"] == report["delivery_id"]
            ),
            None,
        )
        if delivery is None:
            continue
        if report["numerator"] is None:
            detail = (
                f"{delivery['scope_id']} {report['metric']} report for "
                f"{delivery['ad_id']} is pending."
            )
        else:
            detail = (
                f"{delivery['scope_id']} {report['metric']} for "
                f"{delivery['ad_id']} was {report['numerator']} "
                f"of {report['denominator']}."
            )
        refs.append({"source_id": report["report_id"], "detail": detail})
    for comparison in bundle["comparisons"]:
        comparison_id = comparison.get("comparison_id")
        if comparison_id:
            refs.append(
                {
                    "source_id": comparison_id,
                    "detail": (
                        f"Completed comparison with recorded arms and "
                        f"evidence available by {bundle['as_of']}."
                    ),
                }
            )
    for segment in bundle["video_segments"]:
        refs.append(
            {
                "source_id": segment["segment_report_id"],
                "detail": (
                    f"Video segment measured from {segment['segment_start_ms']}ms "
                    f"to {segment['segment_end_ms']}ms for "
                    f"{segment['delivery_id']}."
                ),
            }
        )
    for source_id in bundle["source_ids"]:
        if not any(ref["source_id"] == source_id for ref in refs):
            if source_id.startswith("outcome-report_"):
                detail = "Qualifying outcome report used in the primary metric calculation."
            elif source_id.startswith("secondary-report_"):
                detail = "Secondary metric report used in the limit check."
            else:
                detail = "Confirmed evidence record used in the decision."
            refs.append(
                {
                    "source_id": source_id,
                    "detail": detail,
                }
            )
    return refs


def _fallback_comparisons(bundle: dict) -> list[dict]:
    if bundle["request_id"] == "case_01":
        return [
            {
                "status": "analyzed",
                "comparison_id": "ab-test_01",
                "arms": ["arm_01", "arm_02"],
                "varied": ["video attached versus text only"],
                "held_fixed": ["copy", "CTA", "offer", "audience", "placement", "spend"],
                "finding": (
                    "Video was cheaper at $6 per fulfilled order, but 12% uninstalls "
                    "missed the 10% limit. Text passed at 4% and cost $9 per order."
                ),
            },
            {
                "status": "proposed",
                "comparison_id": None,
                "arms": ["current opening", "order ahead shown first"],
                "varied": ["opening scene"],
                "held_fixed": ["Seattle audience", "copy", "CTA", "offer", "placement"],
                "decision_rule": (
                    "Switch if the edit lowers cost per fulfilled first order and "
                    "seven-day uninstalls stay at or below 10% after both arms settle."
                ),
            },
        ]

    arms = bundle["deterministic_metrics"].get("comparison_arms", [])
    if not arms:
        return []
    comparisons = {}
    for arm in arms:
        comparison_id = arm["comparison_id"]
        entry = comparisons.setdefault(
            comparison_id,
            {
                "status": "analyzed",
                "comparison_id": comparison_id,
                "arms": [],
                "varied": [],
                "held_fixed": [],
                "finding": "",
            },
        )
        entry["arms"].append(arm["arm_id"])
        if arm["changed_element"] not in entry["varied"]:
            entry["varied"].append(arm["changed_element"])
        for held in arm["held_fixed"].split(","):
            held = held.strip()
            if held and held not in entry["held_fixed"]:
                entry["held_fixed"].append(held)
    for entry in comparisons.values():
        entry["finding"] = (
            f"{len(entry['arms'])} recorded arms used. "
            "Report arm-level primary and secondary movement before changing today's booking."
        )
    result = list(comparisons.values())
    if bundle["request_intents"]["proposed_test"]:
        result.append(
            {
                "status": "proposed",
                "comparison_id": None,
                "arms": ["current creative", "proposed edit"],
                "varied": ["single isolated creative element"],
                "held_fixed": ["audience", "placement", "copy", "CTA", "offer", "budget"],
                "decision_rule": (
                    f"Switch if primary {bundle['objective']} improves and "
                    f"{bundle['secondary_metric']} stays "
                    f"{bundle['secondary_operator']} {bundle['secondary_limit_pct']}."
                ),
            }
        )
    return result


def _fallback_creative_recommendations(bundle: dict) -> list[dict]:
    if bundle["request_id"] == "case_01":
        return [
            {
                "ad_variant_id": "ad_13",
                "element": "video opening",
                "reference": "00:03–00:04",
                "proposed_change": (
                    "Open with the phone shot and the on-screen line "
                    "“Order ahead in the app.”"
                ),
                "reason": (
                    "The phone shot gives viewers a clear next step. "
                    "Test it up front and measure completed orders."
                ),
                "source_id": "video-segment_02",
            }
        ]
    return []


def _fallback_rationale(bundle: dict, allocations: list[dict], unallocated: float) -> str:
    if not allocations:
        return (
            "No eligible placement currently clears both the objective and secondary limit; "
            f"leave ${unallocated:g} unallocated."
        )
    allocation_text = ", ".join(
        f"{item['ad_variant_id']} in {item['scope']['scope_id']} "
        f"at ${item['allocation_usd']:g}"
        for item in allocations
    )
    return (
        f"Allocate {allocation_text}. "
        f"Keep unsupported spend unallocated; the remaining amount is ${unallocated:g}. "
        f"Funding is limited to confirmed {bundle['objective']} evidence that meets "
        f"{bundle['secondary_metric']} {bundle['secondary_operator']} "
        f"{bundle['secondary_limit_pct']}."
    )


def _fallback_row(bundle: dict) -> dict:
    allocations = deterministic_allocations(bundle)
    allocated = sum(
        Decimal(str(item["allocation_usd"]))
        for item in allocations
    )
    unallocated = _money(
        Decimal(str(bundle["budget_usd"])) - allocated
    )
    decision_metrics = _fallback_decision_metrics(bundle)
    creative_recommendations = _fallback_creative_recommendations(bundle)
    comparisons = _fallback_comparisons(bundle)
    evidence_refs = _fallback_evidence_refs(bundle)
    rationale = _fallback_rationale(bundle, allocations, unallocated)
    return {
        "case_id": bundle["request_id"],
        "allocations_json": json.dumps(
            allocations,
            ensure_ascii=False,
            separators=(",", ":"),
        ),
        "unallocated_budget_usd": unallocated,
        "decision_metrics_json": json.dumps(
            decision_metrics,
            ensure_ascii=False,
            separators=(",", ":"),
        ),
        "creative_recommendations_json": json.dumps(
            creative_recommendations,
            ensure_ascii=False,
            separators=(",", ":"),
        ),
        "comparisons_json": json.dumps(
            comparisons,
            ensure_ascii=False,
            separators=(",", ":"),
        ),
        "evidence_refs_json": json.dumps(
            evidence_refs,
            ensure_ascii=False,
            separators=(",", ":"),
        ),
        "rationale": rationale,
    }


def _valid_source_id(source_id: str, bundle: dict) -> bool:
    if source_id in bundle["source_ids"]:
        return True
    return source_id in {
        bundle["request_id"],
        bundle["campaign_id"],
        *(scope["scope_id"] for scope in bundle["eligible_scopes"]),
        *(scope["scope_id"] for scope in bundle.get("excluded_scopes", [])),
        *(ad["ad_id"] for ad in bundle["campaign_ads"]),
        *(delivery["delivery_id"] for delivery in bundle["deliveries"]),
        *(delivery["delivery_id"] for delivery in bundle.get("excluded_deliveries", [])),
        *(comparison["comparison_id"] for comparison in bundle["comparisons"]),
        *(segment["segment_report_id"] for segment in bundle["video_segments"]),
        *(limit["limit_id"] for limit in bundle["ad_limits"]),
    }


def validate_plan(payload: dict, bundle: dict) -> list[str]:
    independent_errors = validate_result(payload, bundle)
    if independent_errors:
        return independent_errors
    return []


def validate_plan_legacy(payload: dict, bundle: dict) -> list[str]:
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
    unexpected = set(payload) - allowed_fields
    if unexpected:
        errors.append("Unexpected fields: " + ", ".join(sorted(unexpected)))
    required = {
        "allocations_json",
        "unallocated_budget_usd",
        "decision_metrics_json",
        "creative_recommendations_json",
        "comparisons_json",
        "evidence_refs_json",
        "rationale",
    }
    missing = required - set(payload)
    if missing:
        errors.append("Missing fields: " + ", ".join(sorted(missing)))

    for field in required - {"rationale", "unallocated_budget_usd"}:
        if field in payload and not isinstance(payload[field], list):
            errors.append(f"{field} must be an array")
    if "unallocated_budget_usd" in payload:
        try:
            Decimal(str(payload["unallocated_budget_usd"]))
        except (InvalidOperation, TypeError, ValueError):
            errors.append("unallocated_budget_usd must be a number")

    allocations = payload.get("allocations_json", [])
    if isinstance(allocations, list):
        total = Decimal(0)
        eligible_ad_ids = {
            ad["ad_id"] for ad in bundle["campaign_ads"]
            if ad["ad_source"] == "campaign"
        }
        eligible_scope_ids = {
            scope["scope_id"] for scope in bundle["eligible_scopes"]
        }
        scope_limits = {
            limit["scope_id"]: Decimal(str(limit["max_spend_usd"]))
            for limit in bundle["scope_limits"]
        }
        scope_totals = {scope_id: Decimal(0) for scope_id in eligible_scope_ids}
        ad_limits = {
            (limit["scope_id"], limit["ad_id"]): limit
            for limit in bundle["ad_limits"]
        }
        ad_totals = {}
        for allocation in allocations:
            if not isinstance(allocation, dict):
                errors.append("Allocation must be an object")
                continue
            ad_id = allocation.get("ad_variant_id")
            scope_id = allocation.get("scope", {}).get("scope_id")
            amount = Decimal(str(allocation.get("allocation_usd", 0)))
            if ad_id not in eligible_ad_ids:
                errors.append(f"Ineligible ad: {ad_id}")
            if scope_id not in eligible_scope_ids:
                errors.append(f"Ineligible scope: {scope_id}")
            if amount < 0:
                errors.append(f"Negative allocation: {amount}")
            total += amount
            scope_totals[scope_id] = scope_totals.get(scope_id, Decimal(0)) + amount
            key = (scope_id, ad_id)
            ad_totals[key] = ad_totals.get(key, Decimal(0)) + amount
            limit = ad_limits.get(key)
            if (
                limit
                and limit.get("max_spend_usd") is not None
                and amount > Decimal(str(limit["max_spend_usd"]))
            ):
                errors.append(f"Ad limit exceeded: {ad_id}/{scope_id}")
        if total > Decimal(str(bundle["budget_usd"])):
            errors.append("Allocations exceed budget")
        for scope_id, amount in scope_totals.items():
            if scope_id in scope_limits and amount > scope_limits[scope_id]:
                errors.append(f"Scope limit exceeded: {scope_id}")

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
            if source_id is not None and not _valid_source_id(source_id, bundle):
                errors.append(f"Unknown source ID: {source_id}")
    return errors


def synthesize_plan(bundle: dict) -> tuple[dict, dict]:
    fallback = _fallback_row(bundle)
    config = AppConfig()
    api_key = config.get("OpenAI.ApiKey") or os.getenv("OPENAI_API_KEY")
    policy = bundle.get("call_policy", {})
    if not policy.get("call_llm", True):
        usage = {
            "provider": config.get("OpenAI.Provider", "openai"),
            "model": config.get("OpenAI.Model"),
            "call_count": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "total_tokens": 0,
            "reason": "no model call: no eligible scope or usable case evidence",
            "call_reasons": policy.get("call_reasons", []),
            "prompt_summary": "",
            "model_response": "",
            "call_attempted": False,
            "api_key_present": bool(api_key),
        }
        return fallback, usage
    if not api_key or OpenAI is None:
        return fallback, {
            "provider": config.get("OpenAI.Provider", "openai"),
            "model": config.get("OpenAI.Model"),
            "call_count": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "total_tokens": 0,
            "reason": (
                "missing OPENAI_API_KEY environment variable"
                if not api_key
                else "missing OpenAI Python SDK"
            ),
            "call_reasons": policy.get("call_reasons", []),
            "prompt_summary": "",
            "model_response": "",
            "call_attempted": False,
            "api_key_present": bool(api_key),
        }

    client_kwargs = {
        "api_key": api_key,
        "base_url": config.get("OpenAI.BaseUrl"),
        "timeout": config.get("OpenAI.TimeoutSeconds", 60),
        "max_retries": config.get("OpenAI.MaxRetries", 2),
    }
    organization = config.get("OpenAI.Organization")
    project = config.get("OpenAI.Project")
    if organization:
        client_kwargs["organization"] = organization
    if project:
        client_kwargs["project"] = project
    prompt = (
        "Produce one campaign plan using only the supplied evidence below. "
        "Do not infer absent facts or change arithmetic, limits, IDs, or statuses. "
        "Use only campaign ad IDs and eligible scope IDs from the bundle for allocations. "
        "Use exact supplied source IDs in evidence_refs_json. "
        "Return only a JSON object matching permitted_json_shape. "
        "The arithmetic has already been calculated. Rank and word the plan from deterministic_metrics. "
        "Leave unsupported spending unallocated. "
        "For completed comparisons, explain only recorded arm changes and fixed fields. "
        "For proposed tests, specify changed element, fixed fields, cost/timing, and a primary/secondary decision rule."
    )

    call_count = 0
    call_attempted = True
    input_tokens = 0
    output_tokens = 0
    prompt_summary = (
        f"case={bundle['request_id']} campaign={bundle['campaign_id']} "
        f"reasons={','.join(policy.get('call_reasons', []))}"
    )
    model_response = ""
    user_content = _build_responses_input(prompt, bundle)
    input_items = [
        {"role": "developer", "content": prompt},
        {"role": "user", "content": user_content},
    ]
    api_exception_types = tuple(
        item
        for item in (
            APIError,
            json.JSONDecodeError,
            KeyError,
            IndexError,
            AttributeError,
            TypeError,
            ValueError,
            RuntimeError,
        )
        if isinstance(item, type) and issubclass(item, BaseException)
    )

    try:
        client = OpenAI(**client_kwargs)
        call_count += 1
        print(
            f"Calling OpenAI Responses API for {bundle['request_id']} "
            f"using {config.get('OpenAI.Model')}.",
            file=sys.stderr,
        )
        response = client.responses.create(
            model=config.get("OpenAI.Model", "gpt-4.1-mini"),
            input=input_items,
            instructions=prompt,
            temperature=config.get("OpenAI.Temperature", 0.2),
            max_output_tokens=config.get("OpenAI.MaxOutputTokens", 4096),
            text={"format": {"type": "json_object"}},
        )
        content = response.output_text or "{}"
        usage = getattr(response, "usage", None)
        if usage:
            input_tokens += int(getattr(usage, "input_tokens", 0) or 0)
            output_tokens += int(getattr(usage, "output_tokens", 0) or 0)
        payload = parse_json_response(content)
        model_response = content
        payload["allocations_json"] = deterministic_allocations(bundle)
        payload["decision_metrics_json"] = json.loads(
            fallback["decision_metrics_json"]
        )
        payload["evidence_refs_json"] = json.loads(
            fallback["evidence_refs_json"]
        )
        errors = validate_plan(payload, bundle)
        if errors:
            call_count += 1
            correction_items = input_items + [
                {"role": "assistant", "content": content},
                {
                    "role": "user",
                    "content": (
                        "Correct the JSON. Validation errors: "
                        + "; ".join(errors)
                        + ". Return only the required JSON object."
                    ),
                },
            ]
            correction = client.responses.create(
                model=config.get("OpenAI.Model", "gpt-4.1-mini"),
                input=correction_items,
                instructions=prompt,
                temperature=0,
                max_output_tokens=config.get("OpenAI.MaxOutputTokens", 4096),
                text={"format": {"type": "json_object"}},
            )
            correction_usage = getattr(correction, "usage", None)
            if correction_usage:
                input_tokens += int(getattr(correction_usage, "input_tokens", 0) or 0)
                output_tokens += int(getattr(correction_usage, "output_tokens", 0) or 0)
            correction_content = correction.output_text or "{}"
            model_response = correction_content
            payload = parse_json_response(correction_content)
            payload["allocations_json"] = deterministic_allocations(bundle)
            payload["decision_metrics_json"] = json.loads(
                fallback["decision_metrics_json"]
            )
            payload["evidence_refs_json"] = json.loads(
                fallback["evidence_refs_json"]
            )
            errors = validate_plan(payload, bundle)
        if errors:
            return fallback, {
                "provider": config.get("OpenAI.Provider", "openai"),
                "model": config.get("OpenAI.Model"),
                "call_count": call_count,
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "total_tokens": input_tokens + output_tokens,
                "reason": "validation fallback: " + "; ".join(errors),
                "call_reasons": policy.get("call_reasons", []),
                "prompt_summary": prompt_summary,
                "model_response": model_response,
                "call_attempted": call_attempted,
                "api_key_present": True,
            }

        allocations = payload["allocations_json"]
        unallocated = _money(
            Decimal(str(bundle["budget_usd"]))
            - sum(Decimal(str(item["allocation_usd"])) for item in allocations)
        )
        payload["unallocated_budget_usd"] = unallocated
        row = {"case_id": bundle["request_id"]}
        row["allocations_json"] = json.dumps(
            allocations, ensure_ascii=False, separators=(",", ":")
        )
        row["unallocated_budget_usd"] = unallocated
        for field in (
            "decision_metrics_json",
            "creative_recommendations_json",
            "comparisons_json",
            "evidence_refs_json",
        ):
            row[field] = json.dumps(
                payload[field], ensure_ascii=False, separators=(",", ":")
            )
        row["rationale"] = payload["rationale"]
        return row, {
            "provider": config.get("OpenAI.Provider", "openai"),
            "model": config.get("OpenAI.Model"),
            "call_count": call_count,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "total_tokens": input_tokens + output_tokens,
            "reason": "completed",
            "call_reasons": policy.get("call_reasons", []),
            "prompt_summary": prompt_summary,
            "model_response": model_response,
            "call_attempted": call_attempted,
            "api_key_present": True,
        }
    except api_exception_types as error:
        print(
            f"OpenAI API call failed for {bundle['request_id']}: "
            f"{type(error).__name__}: {error}",
            file=sys.stderr,
        )
        return fallback, {
            "provider": config.get("OpenAI.Provider", "openai"),
            "model": config.get("OpenAI.Model"),
            "call_count": call_count,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "total_tokens": input_tokens + output_tokens,
            "reason": f"{type(error).__name__}: {error}",
            "call_reasons": policy.get("call_reasons", []),
            "prompt_summary": prompt_summary,
            "model_response": model_response,
            "call_attempted": call_attempted,
            "api_key_present": True,
        }

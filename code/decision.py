from decimal import Decimal
import re


def _number(value) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def ad_variant_sort_key(ad_variant_id: str) -> tuple:
    parts = re.split(r"(\d+)", str(ad_variant_id))
    return tuple(
        int(part) if part.isdigit() else part.lower()
        for part in parts
        if part
    )


def deterministic_allocations(bundle: dict) -> list[dict]:
    metrics = bundle["deterministic_metrics"]["ad_scope_metrics"]
    objective = bundle["objective"]
    budget = Decimal(str(bundle["budget_usd"]))
    remaining = budget

    scope_limits = {
        item["scope_id"]: item["max_spend_usd"]
        for item in bundle["scope_limits"]
        if item.get("max_spend_usd") is not None
    }
    ad_limits = {}
    for item in bundle["ad_limits"]:
        key = (item["scope_id"], item["ad_id"])
        if item.get("max_spend_usd") is not None:
            ad_limits[key] = Decimal(str(item["max_spend_usd"]))

    candidates = []
    for record in metrics:
        ad_id = record["ad_variant_id"]
        scope_id = record["scope"]["scope_id"]
        if ad_id not in bundle["eligible_ad_ids"] or scope_id not in scope_limits:
            continue

        secondary = record["secondary"]
        if secondary["meets_limit"] is not True:
            continue

        primary = record["primary"]
        value = _number(primary["value"])
        if primary["status"] not in ("confirmed", "partial_window"):
            continue

        if objective == "cost_per_outcome":
            rank = value if value is not None else float("inf")
            prefer_low = True
        elif objective == "net_value":
            spend = _number(record["spend_usd"])
            net_value = _number(record["primary"]["value"])
            rank = (
                net_value / spend
                if net_value is not None and spend not in (None, 0)
                else float("-inf")
            )
            prefer_low = False
        else:
            rank = _number(record.get("qualifying_outcomes"))
            rank = rank if rank is not None else float("-inf")
            prefer_low = False

        candidates.append(
            {
                "ad_id": ad_id,
                "scope_id": scope_id,
                "rank": rank,
                "prefer_low": prefer_low,
            }
        )

    if not candidates:
        return []

    candidates.sort(
        key=lambda item: (
            item["rank"] if item["prefer_low"] else -item["rank"]
        )
    )

    allocations = []
    scope_totals = {}
    ad_totals = {}
    for candidate in candidates:
        if remaining <= 0:
            break
        scope_id = candidate["scope_id"]
        ad_id = candidate["ad_id"]
        scope_total = scope_totals.get(scope_id, Decimal(0))
        scope_cap = Decimal(str(scope_limits[scope_id]))
        scope_room = scope_cap - scope_total

        ad_key = (scope_id, ad_id)
        ad_room = ad_limits.get(ad_key)
        if ad_room is None:
            ad_room = scope_room
        ad_used = ad_totals.get(ad_key, Decimal(0))
        ad_room -= ad_used

        amount = min(remaining, scope_room, ad_room)
        if amount <= 0:
            continue

        allocations.append(
            {
                "ad_variant_id": ad_id,
                "scope": {"scope_id": scope_id},
                "allocation_usd": float(amount),
            }
        )
        remaining -= amount
        scope_totals[scope_id] = scope_total + amount
        ad_totals[ad_key] = ad_used + amount

    allocations.sort(
        key=lambda item: (
            ad_variant_sort_key(item["ad_variant_id"]),
            item["scope"]["scope_id"],
        )
    )
    return allocations

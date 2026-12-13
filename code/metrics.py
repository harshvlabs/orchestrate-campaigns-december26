from decimal import Decimal, InvalidOperation, ROUND_HALF_EVEN
import re


def decimal(value) -> Decimal:
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal("0")


def money(value: Decimal) -> float:
    return float(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_EVEN))


def report_status(report: dict, as_of: str) -> str:
    settles_on = report.get("settles_on")
    reported_on = report.get("reported_on")
    if settles_on:
        return "confirmed" if settles_on <= as_of else "pending"
    if reported_on:
        return "confirmed" if reported_on <= as_of else "pending"
    return "pending"


def secondary_status(report: dict, as_of: str) -> str:
    denominator = report.get("denominator")
    if denominator is None:
        status = report_status(report, as_of)
        return "unavailable" if status == "confirmed" else "pending"
    if denominator == 0:
        return "unavailable"
    return report_status(report, as_of)


def calculate_outcome_metrics(evidence: dict) -> dict:
    request = evidence["request"]
    as_of = request["as_of"]
    outcomes_by_delivery = {
        delivery["delivery_id"]: []
        for delivery in evidence["deliveries"]
    }
    for report in evidence["outcomes"]:
        if report["delivery_id"] in outcomes_by_delivery:
            outcomes_by_delivery[report["delivery_id"]].append(report)

    records = []
    source_ids = []
    for delivery in evidence["deliveries"]:
        reports = outcomes_by_delivery[delivery["delivery_id"]]
        qualifying_count = 0
        statuses = []
        for report in reports:
            status = report_status(report, as_of)
            statuses.append(status)
            if status == "confirmed":
                qualifying_count += int(report.get("count") or 0)
                source_ids.append(report["report_id"])

        if not reports:
            status = "unavailable"
        elif "pending" in statuses:
            status = "partial_window" if "confirmed" in statuses else "pending"
        else:
            status = "confirmed"

        spend = decimal(delivery["spend_usd"])
        primary_value = None
        if request["objective"] == "cost_per_outcome":
            if status in ("confirmed", "partial_window") and qualifying_count > 0:
                primary_value = money(spend / qualifying_count)
        elif request["objective"] == "max_confirmed_outcomes":
            if status == "confirmed":
                primary_value = qualifying_count
        elif request["objective"] == "net_value":
            primary_value = None

        records.append(
            {
                "delivery_id": delivery["delivery_id"],
                "ad_variant_id": delivery["ad_id"],
                "scope_id": delivery["scope_id"],
                "spend_usd": money(spend),
                "qualifying_outcomes": (
                    qualifying_count if status != "pending" else None
                ),
                "primary": {
                    "name": request["objective"],
                    "value": primary_value,
                    "unit": (
                        "USD"
                        if request["objective"] == "cost_per_outcome"
                        else "count"
                        if request["objective"] in ("max_confirmed_outcomes", "net_value")
                        else "count"
                    ),
                    "status": status,
                },
            }
        )

    return {
        "delivery_records": records,
        "source_ids": sorted(set(source_ids)),
    }


def calculate_secondary_metrics(evidence: dict) -> dict:
    request = evidence["request"]
    as_of = request["as_of"]
    records = []
    source_ids = []

    for report in evidence["secondary_reports"]:
        status = report_status(report, as_of)
        numerator = report.get("numerator")
        denominator = report.get("denominator")
        if denominator is None:
            status = "unavailable" if status == "confirmed" else "pending"
        elif denominator == 0:
            status = "unavailable"

        value = None
        if status == "confirmed" and denominator and denominator > 0:
            value = money(decimal(numerator or 0) * Decimal("100") / decimal(denominator))

        meets_limit = None
        if value is not None:
            operator = request["secondary_operator"]
            limit = decimal(request["secondary_limit_pct"])
            measured = decimal(value)
            if operator == "<=":
                meets_limit = measured <= limit
            elif operator == ">=":
                meets_limit = measured >= limit
            elif operator == "<":
                meets_limit = measured < limit
            elif operator == ">":
                meets_limit = measured > limit

        source_ids.append(report["report_id"])
        records.append(
            {
                "report_id": report["report_id"],
                "delivery_id": report["delivery_id"],
                "name": report["metric"],
                "value": value,
                "unit": "percent",
                "status": status,
                "operator": request["secondary_operator"],
                "limit": request["secondary_limit_pct"],
                "meets_limit": meets_limit,
                "numerator": numerator if status == "confirmed" else None,
                "denominator": denominator,
                "window_days": report["window_days"],
                "settles_on": report.get("settles_on"),
            }
        )

    return {
        "secondary_records": records,
        "source_ids": sorted(set(source_ids)),
    }


def calculate_ad_scope_metrics(evidence: dict) -> dict:
    outcome_metrics = calculate_outcome_metrics(evidence)
    secondary_metrics = calculate_secondary_metrics(evidence)
    request = evidence["request"]
    secondary_by_delivery = {
        record["delivery_id"]: record
        for record in secondary_metrics["secondary_records"]
    }

    ad_scope_records = []
    for delivery_record in outcome_metrics["delivery_records"]:
        secondary = secondary_by_delivery.get(delivery_record["delivery_id"])
        if secondary is None:
            secondary = {
                "name": request["secondary_metric"],
                "value": None,
                "unit": "percent",
                "status": "unavailable",
                "operator": request["secondary_operator"],
                "limit": request["secondary_limit_pct"],
                "meets_limit": None,
            }
        record = {
                "ad_variant_id": delivery_record["ad_variant_id"],
                "scope": {"scope_id": delivery_record["scope_id"]},
                "spend_usd": delivery_record["spend_usd"],
                "qualifying_outcomes": delivery_record["qualifying_outcomes"],
                "primary": delivery_record["primary"],
                "secondary": secondary,
            }
        if request["objective"] == "net_value":
            question = request["question"]
            term_match = re.search(
                rf"\$\s*(\d+(?:\.\d+)?)"
                rf"(?:\s+per qualifying unit)?"
                rf"(?:\s+for)?\s+"
                rf"{re.escape(delivery_record['ad_variant_id'])}\b",
                question,
                re.IGNORECASE,
            )
            signed_value = decimal(
                term_match.group(1) if term_match else request.get("outcome_value_usd")
            )
            qualifying = delivery_record["qualifying_outcomes"]
            record["net_contribution"] = (
                money(signed_value * qualifying)
                if qualifying is not None
                else None
            )
            net_value = (
                money(
                    decimal(record["net_contribution"])
                    - decimal(delivery_record["spend_usd"])
                )
                if record["net_contribution"] is not None
                else None
            )
            record["signed_contribution_per_unit"] = (
                float(signed_value) if term_match or request.get("outcome_value_usd") is not None else None
            )
            record["primary"] = {
                "name": "net_value",
                "value": net_value,
                "unit": "USD",
                "status": delivery_record["primary"]["status"],
            }
        ad_scope_records.append(record)

    return {
        "ad_scope_metrics": ad_scope_records,
        "delivery_metrics": outcome_metrics["delivery_records"],
        "secondary_metrics": secondary_metrics["secondary_records"],
        "scope_limits": evidence["context"]["scope_limits"],
        "ad_limits": evidence["ad_limits"],
        "source_ids": sorted(
            set(outcome_metrics["source_ids"] + secondary_metrics["source_ids"])
        ),
    }


def calculate_comparison_facts(evidence: dict) -> list[dict]:
    request = evidence["request"]
    as_of = request["as_of"]
    deliveries_by_id = {
        delivery["delivery_id"]: delivery
        for delivery in evidence["deliveries"]
    }
    outcomes_by_delivery = {
        report["delivery_id"]: report
        for report in evidence["outcomes"]
        if report["delivery_id"] in deliveries_by_id
    }
    secondary_by_delivery = {
        report["delivery_id"]: report
        for report in evidence["secondary_reports"]
        if report["delivery_id"] in deliveries_by_id
    }
    arm_deliveries = {}
    arm_metadata = {}
    for comparison in evidence["comparisons"]:
        comparison_id = comparison["comparison_id"]
        arm_id = comparison["arm_id"]
        key = (comparison_id, arm_id)
        arm_deliveries.setdefault(key, set()).add(comparison["delivery_id"])
        arm_metadata[key] = {
            "comparison_id": comparison_id,
            "arm_id": arm_id,
            "changed_element": comparison["changed_element"],
            "held_fixed": comparison["held_fixed"],
            "reported_on": comparison["reported_on"],
        }

    records = []
    for key, delivery_ids in sorted(arm_deliveries.items()):
        spend = Decimal("0")
        outcome_count = 0
        outcome_statuses = []
        secondary_values = []
        source_ids = []
        for delivery_id in delivery_ids:
            delivery = deliveries_by_id.get(delivery_id)
            if delivery:
                spend += decimal(delivery["spend_usd"])
            outcome = outcomes_by_delivery.get(delivery_id)
            if outcome:
                status = report_status(outcome, as_of)
                outcome_statuses.append(status)
                if status == "confirmed":
                    outcome_count += int(outcome.get("count") or 0)
                    source_ids.append(outcome["report_id"])
            secondary = secondary_by_delivery.get(delivery_id)
            if secondary:
                status = secondary_status(secondary, as_of)
                denominator = secondary.get("denominator")
                numerator = secondary.get("numerator")
                if status == "confirmed" and denominator:
                    secondary_values.append(
                        decimal(numerator or 0) * Decimal("100") / decimal(denominator)
                    )
                source_ids.append(secondary["report_id"])

        if not outcome_statuses:
            primary_status = "unavailable"
        elif "pending" in outcome_statuses:
            primary_status = "partial_window" if "confirmed" in outcome_statuses else "pending"
        else:
            primary_status = "confirmed"
        primary_value = (
            money(spend / outcome_count)
            if primary_status in ("confirmed", "partial_window") and outcome_count > 0
            else None
        )
        secondary_value = (
            money(sum(secondary_values) / Decimal(len(secondary_values)))
            if secondary_values
            else None
        )
        records.append(
            {
                **arm_metadata[key],
                "delivery_ids": sorted(delivery_ids),
                "spend_usd": money(spend),
                "qualifying_outcomes": outcome_count if outcome_statuses else None,
                "primary": {
                    "name": request["objective"],
                    "value": primary_value,
                    "unit": "USD" if request["objective"] == "cost_per_outcome" else "count",
                    "status": primary_status,
                },
                "secondary": {
                    "name": request["secondary_metric"],
                    "value": secondary_value,
                    "unit": "percent",
                    "status": "confirmed" if secondary_value is not None else "unavailable",
                },
                "source_ids": sorted(set(source_ids)),
            }
        )
    return records


def calculate_test_facts(evidence: dict) -> dict:
    question = evidence["request"]["question"]
    dollar_values = [
        decimal(value)
        for value in re.findall(r"\$(\d+(?:\.\d+)?)", question)
    ]
    result_deadline_present = any(
        term in question.lower()
        for term in (
            "result deadline",
            "report by",
            "settle",
            "settlement",
            "both arms can report",
            "both arms can settle",
            "result can report",
            "deadline for the test",
        )
    )
    return {
        "requested_test_pricing_present": evidence["context"]["request_intents"]["test_pricing_present"],
        "result_deadline_present": result_deadline_present,
        "decision_deadline": evidence["request"]["decision_deadline"],
        "as_of": evidence["request"]["as_of"],
        "dollar_values_mentioned": [money(value) for value in dollar_values],
        "estimated_cost_usd": money(sum(dollar_values, Decimal("0"))) if dollar_values else None,
    }

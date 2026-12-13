from pathlib import Path

try:
    from .db import connect_database, rows_to_dicts
except ImportError:
    from db import connect_database, rows_to_dicts


def placeholders(values: list[str]) -> str:
    return ",".join("?" for _ in values)


def get_case_scopes(dataset_dir: Path, case_id: str) -> tuple[list[dict], list[dict], list[dict]]:
    with connect_database(dataset_dir, "case_scopes.sqlite") as database:
        rows = database.execute(
            "SELECT * FROM case_scopes WHERE case_id = ? ORDER BY scope_id",
            (case_id,),
        ).fetchall()
    scopes = rows_to_dicts(rows)
    eligible = [scope for scope in scopes if scope["eligible"] == 1]
    excluded = [scope for scope in scopes if scope["eligible"] != 1]
    return scopes, eligible, excluded


def get_campaign_ads(dataset_dir: Path, campaign_id: str) -> list[dict]:
    with connect_database(dataset_dir, "ads.sqlite") as database:
        rows = database.execute(
            "SELECT * FROM ads WHERE campaign_id = ? ORDER BY ad_id",
            (campaign_id,),
        ).fetchall()
    return rows_to_dicts(rows)


def get_ad_limits(
    dataset_dir: Path,
    scope_ids: list[str],
    ad_ids: list[str],
    as_of: str,
) -> list[dict]:
    limits: list[dict] = []
    for scope_id in scope_ids:
        with connect_database(dataset_dir, "ad_limits.sqlite") as database:
            rows = database.execute(
                """
                SELECT * FROM ad_limits
                WHERE scope_id = ?
                  AND effective_on <= ?
                  AND reported_on <= ?
                ORDER BY limit_id
                """,
                (scope_id, as_of, as_of),
            ).fetchall()
        limits.extend(rows_to_dicts(rows))
    ad_id_set = set(ad_ids)
    return [limit for limit in limits if limit["ad_id"] in ad_id_set]


def get_deliveries(
    dataset_dir: Path,
    scope_ids: list[str],
    ad_ids: list[str],
    as_of: str,
) -> list[dict]:
    deliveries: list[dict] = []
    ad_id_set = set(ad_ids)
    for scope_id in scope_ids:
        with connect_database(dataset_dir, "delivery_report.sqlite") as database:
            rows = database.execute(
                """
                SELECT * FROM delivery_report
                WHERE scope_id = ? AND delivery_date <= ?
                ORDER BY delivery_id
                """,
                (scope_id, as_of),
            ).fetchall()
        deliveries.extend(
            delivery
            for delivery in rows_to_dicts(rows)
            if delivery["ad_id"] in ad_id_set
        )
    return deliveries


def get_outcome_reports(
    dataset_dir: Path,
    delivery_ids: list[str],
    success_event: str,
    as_of: str,
) -> list[dict]:
    if not delivery_ids:
        return []
    with connect_database(dataset_dir, "outcome_reports.sqlite") as database:
        rows = database.execute(
            f"""
            SELECT * FROM outcome_reports
            WHERE delivery_id IN ({placeholders(delivery_ids)})
              AND event = ?
              AND reported_on <= ?
            ORDER BY report_id
            """,
            (*delivery_ids, success_event, as_of),
        ).fetchall()
    return rows_to_dicts(rows)


def get_secondary_reports(
    dataset_dir: Path,
    delivery_ids: list[str],
    metric: str,
    as_of: str,
) -> list[dict]:
    if not delivery_ids:
        return []
    with connect_database(dataset_dir, "secondary_reports.sqlite") as database:
        rows = database.execute(
            f"""
            SELECT * FROM secondary_reports
            WHERE delivery_id IN ({placeholders(delivery_ids)})
              AND metric = ?
              AND reported_on <= ?
            ORDER BY report_id
            """,
            (*delivery_ids, metric, as_of),
        ).fetchall()
    return rows_to_dicts(rows)


def get_comparisons(
    dataset_dir: Path,
    delivery_ids: list[str],
    as_of: str,
) -> list[dict]:
    if not delivery_ids:
        return []
    with connect_database(dataset_dir, "ab_tests.sqlite") as database:
        rows = database.execute(
            f"""
            SELECT * FROM ab_tests
            WHERE delivery_id IN ({placeholders(delivery_ids)})
              AND reported_on <= ?
            ORDER BY comparison_id, arm_id, delivery_id
            """,
            (*delivery_ids, as_of),
        ).fetchall()
    return rows_to_dicts(rows)


def get_video_segments(
    dataset_dir: Path,
    delivery_ids: list[str],
    as_of: str,
) -> list[dict]:
    if not delivery_ids:
        return []
    with connect_database(dataset_dir, "video_segment_metrics.sqlite") as database:
        rows = database.execute(
            f"""
            SELECT * FROM video_segment_metrics
            WHERE delivery_id IN ({placeholders(delivery_ids)})
              AND reported_on <= ?
            ORDER BY segment_report_id
            """,
            (*delivery_ids, as_of),
        ).fetchall()
    return rows_to_dicts(rows)

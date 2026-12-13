import csv
from pathlib import Path

try:
    from .models import CampaignRequest
except ImportError:
    from models import CampaignRequest


REQUEST_FIELDS = [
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


def optional_float(value: str | None) -> float | None:
    if value is None or not value.strip():
        return None
    return float(value)


def load_requests(input_path: Path) -> list[CampaignRequest]:
    with input_path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        missing = [field for field in REQUEST_FIELDS if field not in (reader.fieldnames or [])]
        if missing:
            raise ValueError(f"Missing request columns: {', '.join(missing)}")

        requests: list[CampaignRequest] = []
        seen_case_ids: set[str] = set()
        for row_index, row in enumerate(reader, start=1):
            case_id = row["case_id"].strip()
            if not case_id:
                raise ValueError("A request has an empty case_id")
            if case_id in seen_case_ids:
                raise ValueError(f"Duplicate case_id: {case_id}")
            seen_case_ids.add(case_id)
            requests.append(
                CampaignRequest(
                    case_id=case_id,
                    campaign_id=row["campaign_id"].strip(),
                    question=row["question"].strip(),
                    as_of=row["as_of"].strip(),
                    decision_deadline=row["decision_deadline"].strip(),
                    budget_usd=float(row["budget_usd"]),
                    objective=row["objective"].strip(),
                    success_event=row["success_event"].strip(),
                    outcome_value_usd=optional_float(row["outcome_value_usd"]),
                    incentive_cost_usd=optional_float(row["incentive_cost_usd"]),
                    secondary_metric=row["secondary_metric"].strip(),
                    secondary_operator=row["secondary_operator"].strip(),
                    secondary_limit_pct=optional_float(row["secondary_limit_pct"]),
                    row_index=row_index,
                )
            )
    return requests

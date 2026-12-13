import argparse
import importlib.util
import os
import sys
from pathlib import Path

try:
    from .AppConfig import AppConfig
    from .campaign_context import resolve_request_intents
    from .evidence import discover_case_context
    from .models import CampaignRequest
    from .pipeline import run
    from .request_loader import load_requests
except ImportError:
    from AppConfig import AppConfig
    from campaign_context import resolve_request_intents
    from evidence import discover_case_context
    from models import CampaignRequest
    from pipeline import run
    from request_loader import load_requests

__all__ = [
    "CampaignRequest",
    "discover_case_context",
    "load_requests",
    "resolve_request_intents",
    "run",
]


def parse_args() -> argparse.Namespace:
    repo_root = Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser(description="Run the campaign evidence pipeline")
    parser.add_argument(
        "--input",
        type=Path,
        default=repo_root / "dataset" / "marketing_requests.csv",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=repo_root / "output.csv",
    )
    parser.add_argument(
        "--trace-dir",
        type=Path,
        default=repo_root / "code" / "traces",
    )
    parser.add_argument(
        "--max-concurrency",
        type=int,
        default=8,
        help="Maximum concurrent LLM/evidence workers (1-8)",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    api_key = AppConfig().get("OpenAI.ApiKey") or os.getenv("OPENAI_API_KEY")
    if not isinstance(api_key, str) or not api_key.strip():
        print(
            "Error: OPENAI_API_KEY is not set. "
            "Set OPENAI_API_KEY before running the agent.",
            file=sys.stderr,
        )
        return 1
    try:
        if importlib.util.find_spec("openai") is None:
            raise ImportError
    except ImportError:
        print(
            "Error: the OpenAI Python SDK is not installed in this interpreter. "
            "Run: cd code && poetry install && poetry run python main.py",
            file=sys.stderr,
        )
        return 1
    print("OpenAI API key loaded; starting campaign pipeline.", file=sys.stderr)
    row_count = run(
        args.input,
        args.output,
        args.trace_dir,
        args.max_concurrency,
    )
    print(f"Wrote {row_count} case rows to {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

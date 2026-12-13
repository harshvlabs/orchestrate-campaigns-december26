from collections import defaultdict
from pathlib import Path


def write_usage_report(
    path: Path,
    usage_records: list[dict],
    request_count: int,
    cache_stats: dict | None = None,
    cache_reuse_count: int = 0,
) -> None:
    models = defaultdict(lambda: {
        "call_count": 0,
        "input_tokens": 0,
        "output_tokens": 0,
    })
    for record in usage_records:
        key = f"{record['provider']}/{record['model']}"
        models[key]["call_count"] += record["call_count"]
        models[key]["input_tokens"] += record["input_tokens"]
        models[key]["output_tokens"] += record["output_tokens"]

    input_tokens = sum(record["input_tokens"] for record in usage_records)
    output_tokens = sum(record["output_tokens"] for record in usage_records)
    total_tokens = input_tokens + output_tokens
    lines = [
        "# Model Usage and Cost Report",
        "",
        f"- Requests in run: {request_count}",
        f"- Total model calls: {sum(record['call_count'] for record in usage_records)}",
        f"- Input tokens: {input_tokens}",
        f"- Output tokens: {output_tokens}",
        f"- Total tokens: {total_tokens}",
        f"- Average tokens per request: {round(total_tokens / request_count, 2) if request_count else 0}",
        "- Estimated cost: unavailable (no provider pricing supplied)",
        "- Estimated cost per request: unavailable",
        "- Provider pricing source: not supplied in AppConfig",
        "",
        "## Per-model breakdown",
        "",
    ]
    if not models:
        lines.append("- No model calls.")
    else:
        for name, values in sorted(models.items()):
            model_total = values["input_tokens"] + values["output_tokens"]
            lines.extend(
                [
                    f"### {name}",
                    f"- Model calls: {values['call_count']}",
                    f"- Input tokens: {values['input_tokens']}",
                    f"- Output tokens: {values['output_tokens']}",
                    f"- Total tokens: {model_total}",
                    f"- Average input tokens per request: {round(values['input_tokens'] / request_count, 2) if request_count else 0}",
                    f"- Average output tokens per request: {round(values['output_tokens'] / request_count, 2) if request_count else 0}",
                    "",
                ]
            )
    lines.extend(
        [
            "## Cache and fallback behavior",
            f"- Cache entries: {cache_stats['entries'] if cache_stats else 0}",
            f"- Cache hits: {cache_stats['hits'] if cache_stats else 0}",
            f"- Cache misses: {cache_stats['misses'] if cache_stats else 0}",
            f"- Reused case contexts: {cache_reuse_count}",
            f"- Fallback/no-call requests: {sum(record['call_count'] == 0 for record in usage_records)}",
            "",
        ]
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")

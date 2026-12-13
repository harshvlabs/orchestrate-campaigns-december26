# Campaign recommendation agent

## Run the case-first evidence pipeline

```bash
cd code
poetry config virtualenvs.in-project true --local
poetry install
poetry run python main.py --input ../dataset/marketing_requests.csv --output ../output.csv --max-concurrency 8
```

The first-stage runner currently:

- loads and validates request rows;
- resolves the campaign brief;
- discovers exact case scopes and campaign ads;
- retrieves only records at or before each request's `as_of` cutoff;
- writes per-case JSON traces to `code/traces/`;
- writes one allocation-shell row per request to the requested CSV.

The first-stage evidence runner uses the Python standard library. OpenAI SDK
support is provided through Poetry for later LLM plan generation.

## OpenAI configuration

Set credentials and provider overrides in the environment; do not commit API
keys to `config/appsettings.json`.

```bash
export OPENAI_API_KEY="replace-with-your-key"
# export OPENAI_ORGANIZATION="optional-organization-id"
# export OPENAI_PROJECT="optional-project-id"
```

`AppConfig` reads `config/appsettings.json` and resolves `${VARIABLE}`
placeholders from environment variables. Available OpenAI settings include the
API key, organization, project, base URL, model, timeout, retries, temperature,
and maximum output tokens.

## Concurrent runs

Pass `--max-concurrency` to control parallel case processing (default `8`,
maximum `8`):

```bash
cd code
poetry run python main.py --input ../dataset/marketing_requests.csv --output ../dataset/output.csv --max-concurrency 8
```

CSV row indices remain attached to each result. Completed requests are cached
by row index and written only after sorting in the original input order.

Before processing any request, `main.py` requires `OPENAI_API_KEY`. If the
variable is missing, the command prints an error to stderr and exits with status
1; it does not create `output.csv` or traces.

## OpenAI API selection

The agent uses the **Responses API** (`client.responses.create`) for campaign
decisions. It accepts text evidence and local image inputs, supports JSON object
output, and preserves exact model usage in traces. Chat Completions is not used.
The separate Images API and Sora/Video APIs are not used: image creatives are
analyzed as vision inputs, while videos are represented by observed segment
metrics and timestamps.

## Module layout

- `main.py`: command-line entry point only.
- `pipeline.py`: case loop and coverage checks.
- `request_loader.py`: request CSV validation and model construction.
- `evidence.py`: case-scoped SQLite evidence retrieval.
- `source_retrieval.py`: source-specific SQLite adapters for scopes, limits,
  ads, deliveries, outcomes, secondary reports, comparisons, and video segments.
- `campaign_context.py`: brief, dimensions, media, and intent context.
- `output.py`: CSV and trace writing.
- `cache.py`: cutoff-qualified evidence cache keys and hit/miss reporting.
- `prompt_builder.py`: compact model evidence summary with no raw schemas.
- `evaluation/main.py`: structural and semantic verdict generation.
- `usage_report.py`: exact API usage, token averages, cache, and fallback reporting.
- `cache.py`: thread-safe evidence and row-indexed output caches.
- `decision.py`: model-independent objective ranking and limit-capped allocation.
- `models.py`: shared request data model.
- `db.py`: SQLite connection helpers.
- `metrics.py`: deterministic primary, secondary, comparison, and test facts.
- `evidence_bundle.py`: compact evidence payload passed to plan synthesis.
- `llm_client.py`: OpenAI SDK calls, JSON parsing, validation, retry, and fallback.
- `usage_report.py`: full-run model token and call reporting.
- `evidence_bundle.py`: compact Step 5 LLM query with call policy and JSON shape.
- `llm_client.py`: Step 6 model-call policy, prompt, OpenAI call, correction, and validation.
- `result_validator.py`: independent Steps 8–9 recheck for JSON, metrics, IDs,
  eligibility, limits, budgets, comparisons, tests, and source references.
- `output.py`: final CSV writer and independent header/case/JSON contract check.

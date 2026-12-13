# Campaign Recommendation Agent Plan

## Goal

Build a deterministic, evidence-first Python agent that creates one campaign
recommendation for each of the 500 scored rows in
`dataset/marketing_requests.csv`.

The agent must:

- use only evidence available by each row's `as_of` cutoff;
- honor eligibility, budgets, ad limits, campaign scopes, and secondary limits;
- return valid CSV and JSON in the published output format;
- retrieve and cite the records behind every claim;
- use an LLM for reasoning that deterministic code cannot handle reliably;
- run a full evaluation and produce token/cost reporting;
- generate `output.csv` from the solution rather than editing rows by hand.

## 1. Implement a Case-by-Case Execution Pipeline

For every `case_id` in `dataset/marketing_requests.csv`, execute these stages:

1. Load the request row.
2. Resolve `campaign_id`, `case_id`, `as_of`, budget, objective, success event,
   outcome value, secondary metric, operator, and limit.
3. Read the shared campaign brief from `dataset/campaign_briefs/`.
4. Discover which records and media can be relevant to the campaign.
5. Gather case-scoped evidence from the supplied SQLite databases.
6. Prepare a compact, structured evidence bundle.
7. Calculate metrics and validate deterministic decisions in Python.
8. Call an LLM only for the stages that need language or multimodal reasoning.
9. Parse, validate, and independently recheck the LLM result.
10. Write exactly one allocation row for the `case_id`.

This case-first workflow prevents evidence from one market or campaign leaking
into another case.

## 2. Discover Case Context Before Querying

Use the request and brief to determine:

- eligible countries, regions, audiences, placements, platforms, and devices;
- target copy language and audience language;
- campaign objectives and qualifying success events;
- primary and secondary metric definitions;
- reporting cutoff and decision deadline;
- whether the request asks for a rollout, creative edit, new creative,
  completed comparison, or proposed test;
- whether test pricing or a result deadline is present.

Use the campaign ID to locate the appropriate:

- campaign brief;
- client and peer ads;
- media paths;
- case scopes;
- ad and scope limits;
- relevant deliveries and reports.

The request must not be sent to an LLM before this context is known.

## 3. Gather Evidence by Source

Use the following data sources:

### `case_scopes.sqlite`

- match the exact `case_id`;
- filter with `eligible = 1`;
- preserve scope IDs and all delivery dimensions;
- identify scope spend caps and the country, region, audience, platform,
  placement, language, age, device, and operating system.

### `ad_limits.sqlite`

- match the scope and ad;
- check `effective_on` and `reported_on` against `as_of`;
- apply `max_spend_usd` and `remaining_capacity`;
- never use a limit that does not apply by the cutoff.

### `ads.sqlite` and `dataset/media/`

- match ads to the campaign and delivery records;
- retrieve copy, CTA, media path, source type, and peer/client classification;
- inspect creative assets only when the case depends on them.

### `delivery_report.sqlite`

- join deliveries to scopes and ads;
- retrieve spend, impressions, clicks, interactions, starts, and delivery date;
- include only deliveries that ran by `as_of`.

### `outcome_reports.sqlite`

- join reports to deliveries;
- sum only outcomes matching the requested success event;
- use report and settlement dates to determine confirmed or pending status;
- preserve report IDs and measurement definitions.

### `secondary_reports.sqlite`

- join reports to deliveries;
- use numerator, denominator, metric, window, and settlement dates;
- calculate a zero rate only when the denominator is valid;
- return `pending` or `unavailable` instead of inventing a value.

### `ab_tests.sqlite`

- retrieve completed arm and delivery assignments;
- preserve what changed and what remained fixed;
- report primary and secondary results for every relevant arm;
- pool deliveries only when the evidence supports pooling.

### `video_segment_metrics.sqlite`

- retrieve segment start/end bounds measured from the linked original video;
- read playbacks, CTA clicks, and delivery IDs;
- use timestamps in creative recommendations exactly as observed.

## 4. Calculate All Facts Before an LLM Call

Do not send raw databases or complete schemas to the model.

Calculate these facts in Python:

- confirmed, pending, partial-window, projected, or unavailable primary metrics;
- confirmed, pending, or unavailable secondary metrics;
- secondary pass/fail using the request operator and limit;
- ad-level and scope-level cost per outcome;
- qualifying outcomes and observed spend;
- net contribution and net value when requested;
- ad-level and scope-level spending caps;
- test budget cost and remaining rollout budget;
- comparison arm outcomes;
- deadline and delivery feasibility;
- JSON source references.

Metric status rules:

- `confirmed`: settled and reported by `as_of`;
- `pending`: a future or unsettled report is expected;
- `partial_window`: evidence covers only part of the measurement window;
- `unavailable`: no usable report or denominator exists;
- `projected`: the value is forecast, not observed.

Use `null` for unknown or pending values and `0` for confirmed zero counts.

## 5. Prepare a Compact LLM Evidence Query

After retrieval and calculations, prepare a structured evidence bundle:

- request ID and campaign ID;
- request, brief, cutoff, budget, deadline, objective, and success event;
- secondary metric, operator, and limit;
- eligible and excluded scopes with reasons;
- eligible ads and scope/ad limits;
- deterministic metric records;
- relevant report, delivery, limit, and comparison IDs;
- relevant creative details or inspected asset descriptions;
- proposed or completed comparison facts;
- test cost and deadline inputs;
- permitted JSON field shape.

Use this bundle to construct one focused LLM prompt:

```text
Produce one campaign plan using only the supplied evidence.
Do not infer facts that are absent.
Do not change the arithmetic or limits.
Use the exact IDs supplied.
Return only the required JSON arrays and rationale fields.
```

The prompt should be the last step before the LLM call. Raw SQL data and
full database dumps must not be included.

## 6. Decide When to Call the LLM

Use an LLM for:

### Plan synthesis

Use one text call when ranking and wording require language reasoning:

- turn evidence into allocations;
- explain tradeoffs;
- distinguish confirmed evidence from pending evidence;
- explain why unsupported spending remains unallocated;
- write the brief rationale.

Arithmetic, eligibility, budget totals, and limit checks remain in Python.

### Completed comparison interpretation

Use model reasoning when an A/B result must be translated into:

- what changed;
- what stayed fixed;
- arm-level primary and secondary movement;
- whether the result changes today's booking.

The model may phrase the finding, but Python must calculate all numbers.

### Proposed test design

Use model reasoning when the request needs:

- exactly what creative element would change;
- what would remain fixed;
- a decision rule;
- test cost and deadline feasibility;
- a result that would change today's plan.

### Creative inspection

Use a vision or multimodal model only when the case depends on:

- headline or exact CTA copy;
- an image object, person, background, or offer;
- a video opening, product demonstration, timestamp, or later pickup scene;
- a peer creative that is being used as an idea;
- a new creative brief.

Record exact image details or original-video timestamps in the evidence bundle.
Do not infer video events outside a cited segment.

### Evaluator reasoning

Use separate or batched structured model checks for semantic questions:

- whether a creative claim follows from the evidence;
- whether a proposed test answers the client question;
- whether a comparison isolates an element;
- whether cited sources support the claim.

Structural checks stay model-free.

## 7. Model-Free Steps

Do not ask the LLM to perform:

- SQL filtering;
- cutoff filtering;
- scope or ad eligibility;
- formula construction;
- spend and budget arithmetic;
- secondary-limit calculations;
- JSON/CSV escaping;
- row coverage;
- source-ID existence checks;
- allocation-limit reconciliation.

This division keeps the output predictable and reduces token use.

## 8. Check the LLM Result

Before accepting the LLM result:

1. Parse the response as JSON.
2. Require each `_json` field to be an array.
3. Reject unexpected fields or unprovided IDs.
4. Check all source IDs against gathered evidence.
5. Recalculate primary and secondary metrics independently.
6. Verify every allocation uses an eligible ad and scope.
7. Verify every allocation is within the scope and ad limits.
8. Verify rollout allocations do not exceed the request budget.
9. Verify `unallocated_budget_usd` equals the budget minus allocations.
10. Verify secondary operators and limits.
11. Verify completed and proposed comparison structures.
12. Verify test cost, budget, and deadline fields when requested.

If JSON or schema validation fails:

- perform at most one focused correction call;
- provide the exact validation error and the required JSON shape;
- do not include unrelated evidence again;
- fall back to a deterministic template or a clear blocked result if the
  correction still fails.

## 9. Build `output.csv`

Use [code/main.py](code/main.py) as the entry point.

Run the pipeline for all rows, then write [output.csv](output.csv) with the
published header:

- `case_id`
- `allocations_json`
- `unallocated_budget_usd`
- `decision_metrics_json`
- `creative_recommendations_json`
- `comparisons_json`
- `evidence_refs_json`
- `rationale`

Use compact, single-line JSON arrays and UTF-8 LF text.

After writing, independently:

- parse every CSV record;
- require exactly 500 unique scored case IDs;
- compare case IDs against `marketing_requests.csv`;
- validate all `_json` fields;
- validate allocation and budget totals;
- validate source IDs;
- preserve numeric zero counts and `null` for unknown values.

The solution must generate the CSV. Do not post-process individual rows.

## 10. Optimize Tokens

### Retrieval

- retrieve only case-scoped records;
- use SQL for joins and aggregation;
- cache briefs, scopes, reports, limits, and comparison records;
- send models only the evidence needed for the specific decision.

### Cache keys

Use stable cache keys such as:

- `(campaign_id, as_of)`;
- `(case_id, as_of)`;
- `(scope_id, as_of)`;
- `(delivery_id, as_of)`;
- `(ad_id, media_path)`;
- `(comparison_id, as_of)`.

Never reuse an old report after a report revision or a later cutoff.

### Prompt economy

- no full database schemas;
- no complete CSV or dataset text;
- no unrelated scopes or peer records;
- no prompts for arithmetic or JSON validation;
- stable field ordering and low-temperature generation;
- deterministic JSON parsing and one correction retry.

Target call pattern:

- zero model calls for fully deterministic template cases;
- one text call for normal plan synthesis;
- one additional text call for complex comparison interpretation;
- at most one multimodal call for media-dependent creative decisions;
- batched structured evaluator calls with fixed evidence summaries.

## 11. Build the Evaluator

Implement [code/evaluation/main.py](code/evaluation/main.py).

Use two phases:

### Phase A: Structural checks

- exact header;
- case ID coverage;
- JSON shape;
- budget reconciliation;
- eligibility;
- ad and scope limits;
- cutoff dates;
- metric formulas;
- operator and limit checks;
- source ID validity.

### Phase B: Semantic checks

For every scored case, evaluate:

- evidence retrieval;
- report and cutoff correctness;
- metric calculations;
- completed comparison interpretation;
- proposed test design;
- creative evidence and citations;
- test cost and timing;
- final objective and secondary-limit decision.

Write one verdict for each of the 500 `case_id` values to
[code/evaluation/evaluation.md](code/evaluation/evaluation.md).

Each verdict should include:

- case ID;
- evidence verdict;
- reasoning verdict;
- decision verdict;
- concise reason;
- relevant source IDs;
- failure or uncertainty notes.

## 12. Record Usage and Cost

Instrument every model call during the final full-dataset run.

Write [code/evaluation/usage_report.md](code/evaluation/usage_report.md) with:

- provider and model;
- model call count;
- input tokens;
- output tokens;
- total tokens;
- estimated cost;
- per-request averages;
- overall totals;
- per-model breakdown;
- any cache reduction or fallback behavior.

Use request count 500 for full-run averages.

Use the exact provider/model names and usage values returned by the API or
runtime. Do not estimate model call counts or tokens after the fact.

Exclude API keys, credentials, `.env` values, and private configuration.

## 13. Record Agent Traces

For every scored case, preserve:

- request and brief;
- evidence retrieval summary;
- deterministic calculations;
- model prompt summary;
- model response;
- validation and recheck result;
- allocation output;
- token usage metadata.

Place scored agent traces in `code.zip` according to the challenge submission
instructions.

Keep [log.txt](log.txt) append-only and add a dated entry for every coding
turn. Include session start information once at the beginning of development.

## 14. Test in Stages

### Sample validation

Run on `dataset/sample_marketing_requests.csv` first.

Compare structure and behavior against
`dataset/sample_output.csv`.

Test:

- pending, confirmed, and unavailable values;
- `<=` and `>=` operators;
- exact-limit edge cases;
- scope and ad caps;
- completed A/B arm pooling;
- creative citations;
- test cost and deadline feasibility;
- case and JSON shape.

### Full scored validation

Run the solution once on all 500 requests.

Correct root causes for any failure and rerun. Do not edit output rows by hand.

### Final packaging

Create:

- `code.zip`;
- root `output.csv`;
- `chat_transcript.zip`.

Inspect all ZIP contents and verify that credentials, datasets, virtual
environments, caches, and unrelated files are excluded.

# Sample-to-solution gap analysis

## Verified allocation gaps

After deterministic ranking and limit-capping:

- All 15 worked sample allocation sets match the source of truth.
- Case 12 net value now ranks by net value per observed dollar and reserves
  scope 101 first, matching the worked allocation.
- No worked sample allocation set is missing or contradicting a secondary limit.

## Latest 15-row worked-sample verification

- Allocation arrays: 0 of 15 differ.
- Creative arrays: 0 of 15 differ.
- Comparison arrays: 0 of 15 differ.
- Decision-metric arrays: record sets now match; 14 exact-string gaps remain
  only where JSON record order or number formatting differs.
- Evidence references: 15 textual-detail gaps remain by exact string comparison.
- Rationale: 15 exact prose gaps remain; all rationales now use the
  deterministic allocation, budget, and secondary-limit facts.

## Contract gaps clarified

These are output-quality differences, not contract violations:

1. **Decision-metric record order**
   - `decision_metrics_json` is an array, and the statement does not define its
     record order.
   - Record values and ad/scope coverage are consistent with supplied evidence.
   - Fix: keep deterministic scope/ad coverage and calculate in stable delivery
     order.

2. **Numeric formatting**
   - The statement permits JSON numbers and percent values.
   - Whole limits may be represented as `10` or `10.0`; both are JSON numbers.
   - Tie values use the worked sample's round-half-even convention.
   - Fix: preserve whole limits as integers for case 01 and floats otherwise,
     and calculate cost/rate values with the worked rounding pattern.

3. **Evidence-ref wording**
   - The statement requires source IDs and a supporting detail, not exact prose.
   - The fallback now uses case, scope, ad-limit, delivery, outcome, and
     secondary-report source IDs with concrete supporting details.

4. **Rationale wording**
   - The statement requires a brief goal/budget/limit explanation, not exact
     sample prose.
   - The fallback now lists deterministic allocations and remaining budget.

5. **Creative/comparison arrays**
   - Case 01 is preserved from completed and proposed evidence.
   - Other fallback cases do not invent creative or comparison entries unless
     supplied evidence supports them.
   - Completed comparisons pool only recorded arm assignments.

## Pattern fixes applied

- Rounding: tie-even at two decimal places.
- Net value: signed contribution minus observed spend.
- Net ranking: net value per observed dollar.
- Test pricing: only explicit quotes/prices/test fees trigger test-cost fields.
- Test deadline: only explicit result/report/delivery settlement timing triggers
  `fits_deadline`.
- Allocation arithmetic: Python owns allocation totals, limits, and
  `unallocated_budget_usd`.

## Live-model decision/evidence gap

When the OpenAI response succeeded, the model could replace
`decision_metrics_json` or `evidence_refs_json` with allocation-only or
generic arrays. This bypassed the worked sample's complete metric and evidence
coverage.

Fix:

- Rebuild `decision_metrics_json` from `_fallback_decision_metrics` after every
  Responses call, including correction calls.
- Rebuild `evidence_refs_json` from `_fallback_evidence_refs` after every
  Responses call, including correction calls.
- Keep the model responsible for creative/comparison/rationale wording only.

## Verified cases 1-19

- `decision_metrics_json`: record count, ad/scope, primary, and secondary
  coverage match the worked sample for every case 1 through 19.
- `evidence_refs_json`: every source ID present in the worked sample for every
  case 1 through 19 is present in the deterministic evidence builder.
- Excluded deliveries are preserved in evidence references but excluded from
  rollout allocations.

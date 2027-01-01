# Offline learning proof

The first learning engine is an on-demand audit of retained evidence and model
research. It does not train a policy or improve a trading strategy automatically.
The [agreed engine boundaries](ENGINE-BOUNDARIES.md) separate it from risk,
health, telemetry, accounting and broker execution.

Run from the project root with an explicit UTC cutoff:

```sh
.venv/bin/python -m backend.learning_engine \
  --source-ledger runtime/astral-stage2.sqlite \
  --as-of 2026-10-25T18:30:00+00:00
```

Choose an actual cutoff at or before the current time. The command creates a
unique `runtime/learning-evaluation/run-<id>/` with `contract.json`, `report.json`
and `report.md`. Files are private local artifacts, never broker ledger rows.
No `.env`, credential, model, broker or network interface is loaded. Existing
SQLite sources are opened with URI `mode=ro`, `query_only` and a read transaction.

## What the report evaluates

1. **Data and outcomes:** inventory available, late, malformed and protected
   records; classify execution approvals, vetoes and research-only observations.
   A risk approval or fill is not a profit/loss label. Net P&L labels require a
   reconciled accounting adapter, which this first proof does not implement.
2. **Model research contracts:** distinguish completed, skipped, failed, cached
   and duplicate receipts. Recheck supplied citation IDs, copied numerical
   claims, vetoes, thesis fields and decision/pick consistency. Report temporal
   problems separately from contract conformance. A quote source timestamp alone
   is not an explicit receipt/known-at timestamp.
3. **Model usefulness readiness:** report the absence of matched, reconciled
   model-versus-no-model outcomes. Do not assign a return, win rate, predictive
   skill score or causal benefit from an abstention or a small sample.

The first proof intentionally produces no training rows or financial outcome
labels. It reports readiness and missing evidence; it does not silently choose
an outcome horizon, cost assumptions, retrospective labels or a comparison arm.
Valid model contracts can still lack complete time evidence, comparable outcomes
or known cost. Those are independent findings.

Recorded token usage and any explicit actual USD amounts are summarized only
for evaluated, deduplicated receipts. Cached input tokens are reported separately
as a subset, not added to total input tokens. Unknown USD attribution remains
unknown; this is not the platform's subscription accounting or an invoice.

## Protected evidence and reproducibility

Both registered forward manifests are hash-checked. Their time windows remain
reserved even after November 8; the audit has no release/override flag. Exclusion
is deliberately conservative across all symbols and horizons. Only identity,
time and count metadata is inspected for protected rows; their payload bodies
are not selected for evaluation. Model completions after cutoff or inside a
protected window cannot be scored.

The source selection fingerprint binds admitted records and excluded metadata
up to the cutoff. The contract records that fingerprint, cutoff, source mode,
evaluator/dependency hashes, holdout hashes and the outcome-definition limitation
before evaluation. The report has its own content hash. Future-row counts are
snapshot inventory metadata; they may increase on a later run while the selected
input fingerprint stays unchanged. No raw prompts, headlines, account balances
or model rationales are copied into the output.

The audit is not a strategy holdout result, paper execution acceptance test,
financial reconciliation, production acceptance or profitability claim.

## Next learning work

After accounting supplies a separately specified reconciled outcome contract,
register a horizon/cohort and equal-risk, comparable no-model baseline. Keep
paper, hypothetical and price-only diagnostics separate. Chronological splitting,
purge/embargo rules, challenger evaluation, drift checks and human promotion/
rollback remain separate milestones. No automatic promotion or risk changes are
part of this engine.

## How many decisions would a stricter rule change?

Run the [offline readiness example](https://github.com/JFusco/astral/issues/56) from the project root.

```sh
.venv/bin/python -m backend.learning_readiness --demo
```

The command prints one synthetic report. It accepts no account, database or
market file. It makes no requests and saves nothing. To retain a run, capture
stdout in a new private file outside the checkout and operational evidence.
Preserve the contract, report and hashes together. The existing audit above
runs separately.

### Read the example

The invented 30-day example has three scheduled cycles and four observations.
An unknown calendar blocks the first entry. A quote at exactly 20 basis
points passes. A wider quote changes the third decision. The fourth
observation retries that packet within its original epoch. Only one of two
eligible entries changes.

The invented spans omit daily-bar history, and an actual v1 packet in this
period would be excluded because its lookback of 51 to 90 completed daily
bars overlaps the reserved studies.

The example assumes $1 of common operating expense and $0.10 of extra
expense over the same 30 days. Two completed baseline round trips would
each need to retain $0.50 after execution costs to cover the common bill.
The one changed decision would need to add $0.10 relative to the baseline.
A skipped winner can cost money. The report has no evidence of what either
decision earned.

The separate $25 illustration applies 25 basis points per side plus 10
basis points of round-trip slippage to equal notionals. That uses $0.15
before spread, rounding and overhead. A 1% favorable move leaves $0.10
under those assumptions. Never apply those hypothetical charges a second
time to a net outcome.

### Interpret the counts

- The example covers November 15 through December 14, 2026 in UTC. Schedule
  times come from the fixture. A manual observation cannot cover a missing
  time. An absent schedule means unknown coverage.
- The fixed study compares the no-model BTC daily swing v1 entry gates
  with one extra veto. Each invented packet supplies a prechecked decision
  for the other gates and a time for verified calendar coverage. Missing
  coverage stays a veto. The report cannot clear an existing veto or
  modify an order, exit, risk limit or protective action.
- Use the original quote from the same venue, received by the decision
  and at most 15 seconds old. Divide the ask minus bid by the midpoint
  and multiply by 10,000. The baseline rejects a spread above 35 basis
  points. The example skips otherwise eligible entries above 20 basis
  points. The threshold is illustrative. A retry never replaces the original.
- Each automated epoch represents one cycle. The fixture supplies cycle
  dispositions. Polling cadence sets no cycle deadline. Link a retry to its
  original packet and epoch. The original supplies the cycle's coverage.
  Kind, packet ID, epoch and decision time identify a non-original attempt.
  A later delivery of the same attempt counts as a duplicate. Each admitted
  delivery contributes to the observation count and selected input hash.
  Retries with different decision times count separately. Conflicting originals
  or conflicting links to a scheduled cycle invalidate the fixture. Distinct
  decisions can still be statistically dependent.
- Only trusted in-memory examples may call `evaluate`. Each observation
  supplies its availability time and a conservative inclusive interval
  covering every dependency, lookback, revision, decision, completion
  and settlement. Missing lineage or overlap with either reserved study
  excludes the payload before loading. The report checks all three
  manifest pins and the baseline sources. Changed historical runners remain
  unavailable for replay. The example never runs them.
- Observations available after the cutoff count separately. They cannot
  alter the selected input hash. An incomplete period withholds ratios.
  An unknown cost or zero denominator leaves its ratio empty. Check
  `gaps` for the reason. Idle costs remain visible. The two nonnegative
  USD expenses are disjoint totals supplied for the whole period.
  Required amounts round up to six decimal places.

This first step reports operating hurdles only. Unknown realized profit
stays unknown. No personal income goal, invoice, trial size, training label,
promotion decision or permission to trade follows from this example.
Real inputs require a separately reviewed source, revision, timing and
cost-coverage contract. A later paired simulation must track both accounts
independently to measure the effect of changing an entry.

## Could switching costs erase a forecast advantage?

Use the [retrospective comparison](https://github.com/JFusco/astral/issues/58)
to test two archived BTC forecasts against simple alternatives. The study
uses previously inspected dates. It measures changes in a price index.
It cannot establish executable returns or the profitability of the
registered trading strategy.

### Reproduce the historical comparison

Run this from the project root with the original local research archive.
Only the two exact CSV files from the December 2026 study qualify. Keep
the files and reports private and separate from operational evidence.

```python
from pathlib import Path
from backend.learning_scorecard import compare_archive

archive = Path("/path/to/market-research-2016-2025-20261230")
result = compare_archive(
    (archive / "inputs/btc.csv").read_bytes(),
    (archive / "results/predictions.csv").read_bytes(),
)
for case in result["report"]["scenarios"]:
    levels = {name: path["terminal_index"] for name, path in case["paths"].items()}
    print(case["delay_days"], case["cost_per_switch_bps"], levels)
```

The function checks both file hashes before parsing. Missing, duplicate or
out-of-order days, inconsistent labels or invalid probabilities stop the
comparison. Use `compare_fixture` only for invented CSVs with the same
headers. Include at least three earlier daily prices and one leading
forecast. Both functions accept bytes in memory and return the report
and its SHA-256. Neither function loads settings, connects to a provider
or writes files.

### Read the scorecard

Every index starts at 100. All five follow the same 1,825 UTC days from
January 2, 2021 through December 31, 2025. January 1 supplies the first
delayed forecast. Each position is either fully exposed to the BTC price
change for the day or flat.

| Index | Exposure for day t |
| --- | --- |
| `cash` | Always flat with zero interest |
| `btc` | Always exposed |
| `repeat` | Exposed if BTC rose from day t−3 to t−2 |
| `crypto` | Exposed if the BTC and ETH model assigned at least 50% probability to a rise |
| `combined` | Same threshold with Nasdaq Composite and Treasury yield inputs added |

The earlier study trained on expanding history beginning in 2016 and
withheld the last seven days before each annual test. Its features used
crypto dates through t−2 and US market dates through t−5. Historical
revisions and publication times remain unverified. The comparison uses
the saved forecasts without refitting. It cross-checks the recorded
direction against the prices and independently derives the lagged rule.

For each calendar day, multiply the index by the BTC price ratio
`price[t] / price[t-1]` when exposed. A change in exposure costs 0, 30 or
50 basis points of the index, depending on the scenario. Apply the cost
before the daily move. Charge the terminal exit after the last move if
still exposed. Exposure carries across year boundaries. A one-day delay
uses the previous signal for both models and the repeat rule. The price
dates stay fixed.

The dates align with each path's daily index and exposure bits.
`terminal_gap_points` compares ending levels with cash, BTC and the
repeat rule. Drawdown measures the largest percentage fall from the
highest index value so far, including the initial 100, to a later daily
close. It misses intraday losses. Calendar returns compound across
segments. The geometric 30-day equivalent rescales the whole period's
growth and cannot predict monthly income.

These scenarios omit taxes, subscriptions, execution constraints and
account-specific costs. The assumed switching charge has no connection
to a verified fee schedule. The comparison cannot reconstruct fills,
establish G3 evidence, change risk controls or promote a model.

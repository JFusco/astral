# Agreed engine boundaries

User direction, October 25, 2026: combine offline data/outcome evaluation and
model-research evaluation, and agree on boundaries before implementation.
The original five boundaries date to October 25, 2026. This agreement does not enable a worker or authorize
model calls, orders, strategy promotion, subscriptions or tax filings.

## Responsibilities

| Engine | Owns | Does not own | Current implementation |
| --- | --- | --- | --- |
| Risk | Deterministic eligibility, sizing, exposure, loss limits and entry vetoes | Model judgment, automatic policy changes, a guarantee of fill/exit prices | Existing rules in `backend/risk.py`, with enforcement and broker guards in `backend/engine.py` |
| Health | Assess availability, freshness, incidents and recovery from observations; maintain its own heartbeat | Performance/cost accounting, order authority, enabling workers after recovery | Separate `backend/health_engine.py` process and ledger |
| Telemetry | Record operational measurements: worker activity, durations, attempts, tokens, usage, errors and data lineage | Decide profitability, infer invoices from token counts, change trading behavior | Existing events, worker observations and usage receipts; not yet a separate complete subsystem |
| Accounting | Reconcile fills, fees, custody and cash flows; calculate realized/unrealized P&L and platform costs; retain lot, invoice and export records. In the offline study, value remaining inventory using dated Research marks and supply Risk with marginal-cost evidence available at the decision cutoff. | Invent missing fees, declare expenses deductible, delay protective exits or alter risk rules | On-demand gross/custody/fee proof in `backend/accounting_engine.py` (see ACCOUNTING-ENGINE.md); no complete net P&L, basis completeness or tax-ready export |
| Learning | Offline outcome evaluation and model-research evaluation with explicit evidence limitations | Live strategy changes, risk overrides, automatic promotion, broker execution or unscheduled model calls | Decision/evidence recording plus the on-demand offline audit in `backend/learning_engine.py`; no training or promotion |

The `experiments/gate-data-adapters-v1.json` and `-v2.json` manifests record
adapter source hashes at registration only. No code enforces them, and they do
not describe later versions of those files.

## How one intraday decision works

On January 1, 2027 the owner agreed to ten responsibilities for the
[offline intraday study](ROADMAP.md#offline-intraday-study). The five existing
boundaries above still apply. The next five rows describe the proposed division
of work. Keep the current Python services, independent Health process and
single paper writer. Each agent is a deterministic function with named inputs,
outputs and refusal reasons. No model call belongs in a trade decision.

| Engine | Proposed output and readers | Current boundary |
| --- | --- | --- |
| Research | Point-in-time market and session facts for Scanner, Strategy and Risk. Supply Execution with later executable quotes that include depth and size units, and Accounting with dated marks for remaining inventory. Send news separately to Reporting and required evidence checks. | The existing research cycle combines more inputs, including article evidence. |
| Scanner | Rank and update the market-only watchlist for Strategy and Reporting. Explain changes, expiry and coverage. Execution reads the current version for entry revalidation. | This offline list is separate from the current reviewed research picks. It grants no eligibility. |
| Strategy | Propose an entry, exit or new re-entry to Risk, or record a wait. Monitor held inventory after list removal. | The current intraday entry path supplies a hold and no signal bar. Held positions can still generate exits. |
| Execution | Track reservations with Risk, report status to Strategy and send confirmed fills and corrections to Accounting. Reconcile uncertainty before retrying. | The simulator has no broker authority. The existing writer retains locks, verification and durable intent. |
| Reporting | Present decisions, exceptions, Health and dated Accounting statements. Retain the original evidence for offline evaluation. | The dashboard reads saved audits. It cannot recalculate money or authorize actions. |

The arrows show who reads each result. Telemetry observes work across engines.
Health assesses allowlisted observations independently. A heartbeat never
authorizes an entry. Risk checks current inputs at the decision itself.

```mermaid
flowchart LR
  Research -->|market only| Scanner
  Research -->|bars and quotes| Strategy
  Research -->|required evidence| Risk
  Research -->|news context| Reporting
  Research -->|later executable quotes with depth and size units| Execution
  Research -->|dated valuation marks| Accounting
  Scanner -->|watchlist| Strategy
  Scanner -->|coverage| Reporting
  Scanner -->|current watchlist version for entries| Execution
  Strategy -->|proposal| Risk
  Strategy -->|wait| Reporting
  Risk -->|bounded decision| Execution
  Risk -->|veto| Reporting
  Execution -->|exposure| Risk
  Execution -->|inventory| Strategy
  Execution -->|fills and fees| Accounting
  Execution -.->|attempts| Telemetry
  Telemetry -->|usage| Accounting
  Telemetry -->|observations| Health
  Telemetry -->|timing| Reporting
  Health -->|incidents| Reporting
  Accounting -->|marginal-cost evidence at decision cutoff| Risk
  Accounting -->|statement| Reporting
  Reporting -->|evidence| Learning
  Learning -.->|offline findings| Reporting
```

### Offline engine modules

These modules use invented records. They have no role in service startup,
paper orders or access to historical data.

| Owner | Module under `backend/engines/` | Public behavior |
| --- | --- | --- |
| Scanner | [scanner/watchlist.py](../backend/engines/scanner/watchlist.py) | Rank a market-only watchlist and explain gaps and expiry. |
| Telemetry | [telemetry/usage.py](../backend/engines/telemetry/usage.py) | Measure attempts and delays without double-counting deliveries. |
| Health | [health/observations.py](../backend/engines/health/observations.py) | Check receipt freshness and the independent heartbeat without disclosing account data. |
| Accounting | [accounting/trades.py](../backend/engines/accounting/trades.py) | Reconcile fills, fees and marks for each book. |
| Research | [research/archive_eligibility.py](../backend/engines/research/archive_eligibility.py) | Check market and news inventories separately before reading any payload. |

[Operating expenses](ACCOUNTING-ENGINE.md) belong to Accounting. Health
turns receipts into [observations](HEALTH-ENGINE.md#offline-receipt-health)
without publishing charge amounts or account details.

### Replay a market slot

The P10 [Research adapter](../backend/engines/research/market_inputs.py)
uses the P05 market preflight and the P02 Scanner. Use invented records
only. It has no archive client and grants no trading permission.

1. Register three instruments from one dataset, source, feed and venue.
   Use the New York session date in ISO format. The shared input span must
   cover every five-minute interval, including the first historical bar.
2. For a slot ending at T, set the inclusive archive input end and decision
   to one microsecond before T + 5 seconds. This fixture seals the whole
   collection then. Keep original event, receipt and usable times inside
   it. Scanner decides from T + 5 seconds up to but excluding T + 7 seconds.
   The outcome starts at or after that decision.
3. Call `replay_slot` with the market inventory and a separate, later
   evaluation cutoff. Preflight checks all three cases, including outcome
   coverage and rights, before the first payload read. The reader receives
   only selected input manifests. Keep headlines in a separate inventory.
4. Return a `Window` for each requested manifest or `None` for a gap.
   Echo the manifest and common calendar, universe and clock. Include
   instrument status, raw five-minute bars, linked corrections, metadata
   and bid and ask prices in USD with sizes in shares. Keep original
   records for replay. The invented manifest identifies a revision but
   cannot authenticate its contents.
5. Pass each result as `previous` for the next slot, including a wait.
   Check Research issues for archive gaps. A missing input supplies no
   calendar to Scanner. The resulting wait replaces any overlapping list.
   Scanner owns the watchlist version, ranking, exclusions and expiry.
   Reject an invalid schedule or changed series and stop that replay.

Run `.venv/bin/python -m pytest -q tests/test_market_inputs.py` to check
admission, late corrections, gaps, recovery and headline independence.

### Records and corrections

Each producer publishes a typed, versioned result. Readers reject unknown
versions and conflicting duplicates. Preserve the evidence behind each decision.

- Identify the producer and schema version, run, mode, book, session, instrument,
  venue, source and feed where applicable. Link each result to its input IDs,
  versions and decision cutoff. Keep replay and paper books separate.
- Distinguish the logical event, action attempt, delivery and economic charge.
  A retry gets a new attempt ID. Redelivery cannot multiply usage or charges.
  A correction links to the prior revision and retains its economic identity.
- Record event time, first usable time and expiry in UTC. Apply only revisions
  available at the cutoff. Preserve earlier views. Keep local monotonic timing
  outside deterministic decision inputs and fingerprints.
- Use exact decimals and explicit units, currency, quantity increments and
  price ticks. Distinguish zero, unknown, estimated and confirmed values.
  Withhold dependent totals when evidence expires or reconciliation fails.
- Match usage to a service, plan version and covered interval. Telemetry records
  measurements and delays without private payloads. Accounting reconciles
  charges, including bundled usage. Learning receives classified evidence
  for human review only. It cannot change any engine.

The separately reviewed P02 Scanner contract takes precedence for its inputs,
output, identity and clock. P10 adapts those records to this common vocabulary.

### Trace a fill, a veto and an outage

1. Research supplies a sealed market window. Scanner ranks A ahead of B.
   Strategy proposes A on a fresh quote. Risk validates costs and reserves
   exposure. Execution records a simulated partial fill on a later quote.
   Accounting books only the filled quantity. Telemetry records each attempt.
2. A later halt blocks a fresh entry in A even if Health last reported success.
   Risk records the veto. Scanner never substitutes B. Strategy keeps evaluating
   stop, target, time and trend exits for held inventory after list removal.
   Execution tracks working and uncertain orders and reservations through final
   reconciliation.
3. A missing acknowledgment leaves the remaining reservation in place.
   Reconcile before retrying. Health reports stale observations. Reporting
   shows uncertainty and withholds stale amounts. A later fee correction
   produces a new [statement revision](ROADMAP.md#first-combined-statement).
   Learning keeps unresolved outcomes separate from comparable results.

### Entry and exit contract for P11 and P12

For all baselines and challengers in P11–P16, preserve the current entry cost
  test. Any change requires a separate owner decision.

* When flat, Strategy calls unchanged `risk.propose` with `horizon="intraday"`,
  validated point-in-time bars, a fresh subsequent executable reference, fixed
  instrument and fee settings, cutoff and fictional equity and cash. Give
  unchanged `timing.decide` the same horizon and only the planner’s filtered
  signal. Raw `price_signal` never authorizes an entry. Wait if planning fails.
  A proposed size has no authority.
* Bind the planner version, input digest, symbol, feed, cutoff, settings, entry,
  stop and target to the proposal. Require current matching evidence and finite
  tick-valid prices with 0 < stop < entry < target. Preserve the planner’s 1.5
  ATR stop distance rounded down to the tick on the stop price and target of
  entry plus twice the resulting distance. These are fixed planning references,
  never protective orders. Missing or inconsistent inputs mean no entry,
  reservation or submission.
* Risk independently reproduces the planner result against the same inputs
  before reserving. Require a matching entry candidate and cost pass. Net target
  reward must be positive and at least the stressed loss after the planner’s
  round-trip fees, 10 bp slippage and instrument-specific loss gap. Also enforce
  separate marginal costs, exposure and server vetoes. Accounting records actual
  charges once.
* On each confirmed partial fill, attach those original references to the
  inventory. Use the earliest confirmed fill time of the open position until
  flat. While held, call `timing.decide` in intraday mode with the raw intraday
  `price_signal` from validated bars, independently of entry planning. If that
  signal is unavailable, use `hold` and still evaluate stop, target and time
  exits. Never gate exits, cancellations or recovery on entry checks or
  watchlist membership. Preserve existing waits for pending orders, invalid
  quotes and closed ETF sessions.
* Replay otherwise eligible cases below, at and above the cost boundary. Include
  a breakout filtered to hold, missing target, invalid stop and tampered
  references. Verify zero denied-entry reservations and submissions. A failed
  planner with held inventory and valid `exit_review` still yields
  `sell_candidate` when timing permits. Later partials cannot reset the one-hour
  clock. Test all exits after removal from the list.

### Compare a reservation in offline replay

P12 consumes the [Strategy decision](ROADMAP.md#replay-one-strategy-decision)
and an independent current request at the same UTC cutoff. Use an invented
intraday book, the ETF identifiers understood by the simulator and fictional
share prices. Keep each book in one process with one writer.

1. Supply the complete current account readback, including holdings, marks,
   outstanding orders, quantity increments and the fee assumption. Include
   any partial amount still missing from reconciled holdings in the working
   quantity. Missing or conflicting records cannot create a reservation.
2. Give [Accounting](../backend/engines/accounting/marginal.py) the study's
   declared ceiling for all requests over entry, retries and exit that day.
   The proof covers one dedicated USD plan with a single request meter. It
   uses the P08 book and plan inventory and a P06 rate known at the cutoff.
   The ceiling and plan must cover the rest of the UTC day. The book pins
   the first valid schedule once a buy reaches simulator comparison, even
   if the simulator or incremental cost check vetoes the entry.
   A closed-day statement alone cannot prove a current bound. Assume every
   request is billable and no allowance remains. Bound the change between
   rounded daily bills, including half-cent ties. Subscription spend remains
   in the daily statement. The planner already accounts for trading fees.
3. Call `ReservationBook.assess` in the
   [offline comparison](../backend/engines/risk/shadow.py). The proposed
   share quantity must be exact. A temporary simulator ledger reproduces the
   readback and becomes read-only before the unchanged server evaluates
   `risk_payload(shadow=True, as_of=...)`. A buy uses the patient bid limit,
   with the ask reserved for valuation. An exit uses the bounded sell limit.
   A veto or different quantity ends the comparison.
4. For entries [Risk](../backend/engines/risk/reservations.py) reruns the
   original planner, checks the proposed size, then applies a separate test
   to the whole quantity. Subtract the incremental cost ceiling from net
   reward and add it to stress loss. Reward must still be positive and at
   least that loss. Reserve full value, including outstanding buys, the
   larger of the cash buffer or entry fee, and incremental costs. A missing
   price blocks entry. An exit needs reconciled holdings and valid current
   execution evidence, independent of the entry cost checks.
5. Retain the same reservation book and all inputs. There is no submission,
   acknowledgement or assumed fill. An outstanding local reservation blocks
   another buy until reconciliation. No timer releases it. P13 owns the
   later execution and reconciliation work.

Run `.venv/bin/python -m pytest -q tests/test_intraday_risk.py tests/test_marginal_costs.py`
to compare actual simulator vetoes, tighter cost decisions and held exits.
These checks confer no broker authority or evidence of investment performance.

The [paper account ownership guard](EXECUTOR-OWNERSHIP.md) protects the common
broker write path across different local databases. It coordinates one verified
paper account for the same OS user and host; read-only observers remain allowed.

## Learning: two separate evaluations

### 1. Data and outcomes

- Read retained source data through SQLite `mode=ro` and a consistent read
  transaction. Write only to a separate local evaluation directory/ledger.
- Register the dataset identity, venue, strategy/horizon, explicit evaluation
  cutoff, evaluator/source hashes and outcome definition before evaluating.
- Keep intraday and swing cohorts separate. Compare only the same venue and
  compatible decision/execution assumptions. Preserve rejects, nonfills,
  abstentions, missing observations and unresolved inventory.
- Respect known-at times and require a resolved outcome to exist by the cutoff.
  Approval is an execution/risk decision, not a profitable outcome. A later
  price change is a diagnostic markout, not an actual trade return.
- Broker-backed paper outcomes, hypothetical replay results and price-only
  diagnostics must stay in separate cohorts. Use accounting-backed reconciled
  records for net P&L labels. Missing costs mean unknown net results.
- Protect both registered November 8 forward windows from learning/tuning.
  Report only their registration/count metadata, not evaluation outcomes. Window
  completion alone does not release the holdout or permit reuse as training data.
- Missing labels or too little comparable evidence produce an explicit
  insufficient-evidence result. Do not create synthetic wins/losses to fill gaps.

### 2. Model research quality

- Evaluate existing model receipts only. Disabled, skipped, failed, cached and
  completed runs have distinct counts; cache reuse is not an independent trial.
- Start with deterministic checks: citations refer to supplied evidence;
  numerical claims match; picks respect vetoes; decision and picks agree; a
  rationale, counter-case and invalidation are present; evidence existed at the
  decision time. Passing those checks does not prove the factual truth or
  predictive value of the narrative.
- Separately assess usefulness using matched no-model decisions, comparable
  horizons, equal risk/cost assumptions and resolved outcomes. Do not compare
  different exposure or retrospective evidence as though it measured model skill.
- Report abstentions, unavailable outcomes and costs alongside completed picks.
  Do not manufacture a benefit score or causal claim from a small sample.
- Keep subjective reasoning review and any additional model-based judging out
  of the first proof. Those would need a separately specified rubric and budget.

## Authority and first acceptance check

The first implementation should be an on-demand offline report, not training
or an autonomous decision loop. It cannot write to trading/intelligence ledgers,
change frozen files, fetch new market data, launch a model, call a broker, loosen
limits or deploy/promote a strategy. This first proof needs no QuantConnect or
LEAN entitlement. It does not clear research-driven paper execution gates.

Acceptance: a reproducible report shows input identity/cutoff, protected windows,
usable and excluded evidence with reason counts, data/outcome readiness, model
contract quality and model-usefulness readiness. Tests should prove look-ahead
and holdout exclusion, cache/skip handling, rejected false labels and source
read-only behavior. A report with no evaluable model/outcome pairs is a valid
readiness finding, not a learning-success or profitability claim.

The eventual training/evaluation split, purge/embargo rules, challenger search,
drift criteria and human promotion/rollback process are separate milestones.
No self-promotion or numerical risk-limit changes will be delegated to learning.

## Non-LEAN work after agreement

1. Build the bounded offline learning report described above.
2. Define accounting inputs and a small reconciliation/cost proof; keep the
   existing 0.000001555 BTC difference unresolved until authoritative evidence
   explains it. Preserve all existing ledgers and cost assumptions.
3. Complete BLS/scheduled-protocol coverage and validate research dispatch/exit
   supervision before applicable paper execution is enabled.
4. Continue the existing prospective windows; resolve fee/custody and liquidity
   gates independently. Do not retune the frozen strategy to create eligibility.
5. Retain health release/deprecation surveillance, external alerting and local
   recovery as follow-ups. Production cleanup, broad performance optimization
   and wiki setup stay deferred as requested.

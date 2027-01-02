# ASTRAL delivery and experiment roadmap

This is the working follow-up list, reconciled with the architecture, risk,
crypto, AI-failure and tax reports. The project is local and paper-first. A
successful execution experiment is not strategy or profitability validation.

| Order | Work | Current state | Acceptance evidence |
| --- | --- | --- | --- |
| 1 | One $25 BTC execution experiment | Completed one confirmed $24.9863 entry and exit; flat, equity change -$0.17; fees unclassified | One capped entry, short timed hold, confirmed exit/flat custody, order IDs, latency, costs and recovery receipts |
| 2 | Verified execution history | Connected and verified: BTC 93,735 / ETH 34,350 / SOL 25,611 executed trades, 100 completed daily bars each | Fully paginated same-venue trades, immutable raw batches, source/known-at timestamps, no midpoint candles or fabricated missing bars |
| 3 | Accounting and research eligibility | Fee evidence still pending; fresh same-venue quote/book units validated; FOMC/BEA scoped coverage added; liquidity and complete calendar gates remain closed | Confirmed fee/asset adjustments, verified quote units/depth, venue liquidity, scoped event calendars and usable point-in-time news |
| 4 | Freeze ONE strategy and its experiment | BTC daily swing v1 frozen with code/manifest hashes, $25 proposal cap, no-model baseline and acceptance contract; not forward-validated | Register exact code/data/model versions, symbol universe, fees, sizing, entry/exit rules, window and pass/fail thresholds before evaluation |
| 5 | Backtest and prospective shadow for that frozen strategy | 50 price-only prefixes; isolated portfolio execution model and 16 synthetic stress scenarios implemented; fixed future window collecting. Real queue/impact/fee validity and sufficient forward evidence remain outstanding | Chronological train/validation/untouched holdout, next-observable-quote fills, retained nonfills and rejects, realistic costs and sample/regime coverage |
| 6 | First research-driven PAPER trade | Explicit user objective after execution proof; not enabled | Fresh qualified evidence and sizing explanation, all risk gates, bounded single-position pilot and confirmed exits |
| 7 | Compare decision and execution quality | Comparison contract below; no causal/profitability claim yet | Equal-risk no-model baseline and model-assisted arm; same evidence timestamps and costs; pre-registered analysis |
| 8 | Add the second horizon | Swing and intraday calculators exist separately; connected intraday collection and validation are incomplete | Independent strategy budget, synchronized portfolio accounting, no cross-sleeve liquidation or double spending |
| 9 | Learning layer | On-demand offline outcome-readiness and model-contract audit implemented and independently reviewed; no training, reconciled labels or promotion | Resolved-outcome labels, point-in-time cutoff, purged/embargoed splits, offline challenger evaluation, drift checks and reviewed promotion/rollback |
| 10 | Reliable local unattended operation | Live dashboard/feeds work while Mac is awake; durable order state exists | Login/startup service, bounded process recovery, external missed-heartbeat alert, tested disconnect/reboot recovery, backups and restore drill |
| 11 | Tax and cost accounting | On-demand read-only accounting proof: gross book-level FIFO diagnostics, custody/fee issues, private cost budgets and source CSVs; net P&L remains unknown | Tax-lot and fee adapters, cash-flow-adjusted P&L, explicit hypothetical tax assumptions, worker token/time/cost budgets and unavailable-cost labels |
| 12 | Broader assets/venues and real money | Discovery catalog exists; no new automatic authorization | Verified token/contract identity, unlock/security and on-chain data, exit feasibility, venue-specific adapters, Georgia/account eligibility and separately authorized capital deployment |

## First frozen strategy

Use the existing daily swing hypothesis as the first reproducible baseline:
ATR14 Wilder, SMA20/SMA50, prior-20-bar breakout, with the existing fee/slippage/gap
hurdle and capped sizing. Do not tune it after seeing a favorable paper result.
Its conservative maximum holding period is ten days; this is a swing experiment,
not a long-term investment claim. Define a shorter pilot holding contract
separately if needed; do not call a 20-second execution test a daily swing test.

The second experiment can use five-minute intraday data and SMA10/SMA30 with
independent registration and validation. The crypto report also proposes 15-minute
and four-hour hypotheses. Those remain separate future experiments, not silent
parameter replacements or a search for whichever chart looks profitable.

## Comparing execution-only and research-driven runs

The user selected the execution test FIRST, then a research-driven paper trade.
The first asks whether the machinery submits once, respects the amount/price
bounds, reconciles partial fills, survives uncertainty and returns flat. The
second additionally asks why this ticker, time and amount qualified and what
would invalidate the thesis.

Record symbol, strategy/experiment version, decision and quote timestamps,
spread/depth and volume scope, evidence revisions, candidate and veto reasons,
requested/filled quantity, order status history, partials/nonfills, submission and
fill latency, exit trigger, realized/unknown fees, cash flows, equity change,
model version/effort/usage and worker time/cost.

Use repeated comparable sessions and an equal-risk deterministic no-model arm to
assess the incremental research layer. Account for market exposure, time of day,
volatility, liquidity, turnover and costs. Comparing one 20-second BTC test with
a later swing trade cannot isolate research skill. Neither a few wins nor a
fixed number of days establishes an edge. Retain abstentions and failed trials.

## Stress work still outstanding

- Portfolio cash/reservation/partial/cancel mechanics now have an isolated replay.
  Venue queue priority, actual replenishment, impact, hidden outage fills and
  verified fee semantics still need validation; independent risk probes are not
  a portfolio experiment.
- Repeated connected recovery exercises, not just synthetic crash/unknown-order
  tests; no live stop-price execution guarantee.
- Liquidity shocks, maker-to-taker conversion, 2x/3x spreads, adverse fees,
  partial fills, gaps, 5/30/120-second delays, rate limits, outages and correlated
  selloffs, with equal-risk baselines and chronological holdouts.
- Evidence/strategy/model drift, forged news, stale/revised calendar notices,
  unsupported symbols, delistings, ambiguous token identities and prompt injection.
- A learning policy may not change numerical risk limits, authorize a ticker,
  promote itself, or delay a protective exit for a tax or narrative preference.

## Additional data follow-ups

The 21 public sources provide bounded metadata and operational context. They are
not comprehensive financial statements, ETF holdings, on-chain analytics,
verified protocol/unlock calendars. Scoped context is now attached to research
packets; remaining adapters and their coverage/freshness contracts remain explicit
work. The broad research reports remain dated evidence, not current provider
acceptance.

## October 25 follow-up: frozen baseline is recording

`experiments/btc-daily-swing-v1.json` fixes the BTC hypothesis, $25 research
proposal cap, code hashes, no-model baseline, assumptions and acceptance
conditions. It was frozen before this diagnostic, but the price dataset had
already been inspected during adapter development. It is development data,
not an untouched holdout. Changing the registered strategy code produces a
visible drift veto; replacing the experiment registration in the same ledger
is rejected. Existing historical packets cannot be enrolled as new prospective
observations.

The first diagnostic covered 100 daily bars with 50 chronological prefixes:
46 holds, one raw entry candidate, three exit-review signals. It uses the same
price-indicator function as live planning. No fills, fees, cash balances,
returns or historical news availability are inferred. This is an implementation
and signal-frequency diagnostic, not the realistic backtest in row 5.

The first connected research journal entry was recorded at 11:09:59 UTC
(07:09:59 Eastern). BTC had an exit-review signal and five vetoes. There were
zero new orders/fills. The fresh fee readback returned zero CFEE/FEE records;
the gross BTC ledger residual is 0.000001555 BTC while the broker is flat.
It remains unresolved. Public context now includes the next FOMC meeting dates,
with source arrival/revision evidence. BLS calendar access returned HTTP 403;
no bypass was attempted. That calendar and remaining event categories remain
unknown.

The local dashboard now enables deterministic read-only research on a 15-minute
interval. Orders, model calls, exits and the old continuous shadow probes remain
disabled. The first 14 days is a minimum observation window, not a profitability
pass or automatic promotion. Only observed decisions are enrolled; no restart
backfill. Running requires this process and Mac to stay awake and online.

### Historical implementation sequence (October 25, 2026, before the replay)

1. Obtain authoritative fee/asset-debit evidence and verify quote depth units;
   preserve unresolved differences until then. Confirm venue-appropriate
   executable liquidity without importing another venue's volume to pass a gate.
2. Complete scoped event adapters and retain coverage failures. FOMC dates alone
   do not establish BLS/BEA/Treasury/protocol/unlock/issuer coverage.
3. Add a standalone portfolio replay using retained executable quotes/trades,
   cash reservations, partial/nonfill rules and fee/spread/latency stress. Keep
   it distinct from this no-fill prospective journal and synthetic harness.
4. Review chronological holdout and prospective evidence; only then permit one
   qualified research PAPER position with validated exit supervision.
5. Compare the equal-risk model-assisted arm, add five-minute intraday separately,
   then implement offline learning/challenger review. Learning cannot promote
   itself, change risk limits or delay exits. Reliability, tax lots, worker
   costs and broader-venue work remain rows 10–12 above.

See [FROZEN-STRATEGY.md](FROZEN-STRATEGY.md) for operations and evidence.

## Portfolio replay follow-up

The offline execution model now covers cash reservation, partial/nonfills,
IOC/GTC outcomes, fee-in-cash/base scenarios, bounded entry/exit retries,
price collars, delays and cancel/fill races. Sixteen synthetic mechanics scenarios
run separately from observed-market replay. The initial recorded-data report
had 224 quote arrivals, two research packets, zero hypothetical orders/fills,
one 55.236-second quote-arrival gap and retained timing/boundary exclusions.
These are infrastructure observations, not profitability evidence.

The forward evaluation window is registered from October 25 at 11:30:31.730361
UTC through November 8 at the same UTC time. Its strategy/model code, baseline
sequence and cutoff cannot slide on restart. Reports refresh locally on startup
and every 15 minutes. Source inputs remain read-only, and modeled trades never
enter the actual fill ledger or animations. See [PORTFOLIO-REPLAY.md](PORTFOLIO-REPLAY.md).

Next acceptance work is authoritative fee and depth evidence, event coverage,
validated venue execution assumptions and adequate prospective/holdout samples.
Current zero-eligibility data cannot establish timing or selection skill. The
[offline intraday study](#offline-intraday-study) can proceed separately.
Connected second-horizon work still requires first-strategy acceptance.
Automatic promotion remains prohibited.

## Gate implementation follow-up

See [READINESS-GATES.md](READINESS-GATES.md) for the connected evidence and exact path to the first research PAPER trade. Fee retrieval now preserves old unresolved fills and confirmed-record revisions. New quote/book validation clears the size-unit veto only for fresh matching snapshots. BEA adds GDP/PCE schedule context and retained scoped category proofs alongside FOMC. The original liquidity thresholds are unchanged and still reject current BTC conditions; the top-level cap also falls below the venue minimum, producing a zero-sized proposal. Fees, missing calendar categories, no qualifying entry and research exit supervision remain explicit gates. No orders or model calls were enabled.

## Event sources and separate liquidity hypothesis

See [LIQUIDITY-EXPERIMENT.md](LIQUIDITY-EXPERIMENT.md). NY Fed key BLS releases,
Alpaca upcoming/active maintenance and official protocol documents now have
explicit adapters. Maintenance can clear its published-list category; scoped BLS
and protocol watches cannot certify complete calendars. The separate BTC
liquidity experiment compares the unchanged baseline with a $25 two-sided-depth
and turnover model, retains seven cost/depth shocks, and records only future
quote observations in its own database. It cannot remove an original veto.

## Remaining gates and next steps

- Obtain authoritative fee/custody evidence and reconcile the residual without
  synthetic adjustments or relaxed tolerances.
- Complete full BLS and scheduled-protocol coverage; maintain fresh paired venue
  maintenance evidence. Partial sources cannot certify complete categories.
- Retain the original-liquidity failure and absent buy signal as PAPER NO-GO
  gates. The separate liquidity hypothesis cannot clear the original thresholds.
- Follow up with a separately registered v2 calendar screen consuming
  `readiness.calendar_coverage`, new source/manifest hashes and a new prospective
  window. It is neither implemented nor approved; v1 results remain v1.
- Profile full-window replay and SSE/REST state paths on a synthetic temporary
  ledger at the expected window size (about 240,000 quote events): record wall
  time, peak RSS, event-loop/quote-worker delay and state response latency during
  replay. Measure before any cadence or architecture change; scheduling stays
  unchanged in this repair.
- Plan a separate LEAN benchmark of the frozen signal and execution assumptions,
  with matched inputs, costs and chronological cutoffs. No installation or
  benchmark result is claimed here.
- Complete independent repair recheck and then review sufficient prospective
  evidence and validated exit supervision before a bounded research PAPER pilot.

These follow-ups clear no product gate and authorize no trades or promotion.

## Connected-service health and provider updates

User requirement added October 25, 2026: check the health of every service ASTRAL
depends on and stay current with provider changes, including QuantConnect,
OpenAI/Codex and Alpaca. This section is planned work, not a claim that new
monitoring, alerts or scheduled checks have been implemented.

Acceptance requirements:

- Maintain an inventory of actual dependencies and the features they support:
  broker/account reconciliation, market data, news/calendars, local services,
  LEAN/Docker, QuantConnect entitlement and optional model research. Distinguish
  connected, not configured and intentionally disabled features. A disabled
  model worker is not an availability failure or a successful connection test.
- Combine official component-level incident/maintenance reports with bounded
  read-only checks of the connection and data ASTRAL actually uses. Display
  provider status and local observations separately, with checked-at and
  last-success times, freshness limits, latency and actionable errors. Missing,
  stale or unavailable status evidence means unknown, never implicitly healthy.
- Start with [QuantConnect status](https://status.quantconnect.com/),
  [OpenAI status](https://status.openai.com/) and
  [Alpaca status](https://status.alpaca.markets/), reusing the existing Alpaca
  status/maintenance collection and worker/source freshness checks. Add new
  dependencies as they are connected; avoid duplicate polling. Respect each
  provider's rate limits and use bounded timeouts/backoff.
- A green aggregate status page cannot overrule a failing local operation.
  QuantConnect's October 25 payment-configuration error is an unresolved user
  checkout failure even while its public status page reports services online;
  that page does not list payment processing separately. A rendered payment
  form alone does not verify payment processing, entitlement or CLI access.
- Surface incidents, maintenance, local failures, stale feeds and recovery in
  the dashboard. Notify for new actionable changes and recovery; deduplicate
  repeated errors and avoid no-change alerts. Clearly label stale retained
  results and collection gaps, including when the Mac sleeps or loses network.
- Track official release notes, API/schema changes, deprecations, model/CLI
  compatibility and pricing/entitlement changes with source links and dates.
  Review their impact on our pinned versions and actual usage. Do not silently
  upgrade software, change providers, purchase extras or alter frozen sources
  and manifests in response to a vendor update.
- Health probes must not place test trades, submit payments, enable disabled
  workers, run paid model calls or expose credentials. Failures must preserve
  existing entry vetoes and inventory/order uncertainty; recovery must not
  automatically enable orders, relax risk limits or promote a strategy. Verify
  exit/reconciliation behavior separately before unattended paper execution.

Define and verify monitoring/notification cadence as part of implementation.
No background monitoring or external notifications were enabled by this note.

Implementation follow-up: [HEALTH-ENGINE.md](HEALTH-ENGINE.md) describes the
independent health process/ledger, bounded read-only checks and live 3D health
universe. It separates provider reports from local connectivity and model state.
Release/deprecation surveillance and external notifications remain follow-ups;
this health engine grants no execution or promotion authority.

## Offline learning and accounting proofs

The user approved the boundaries in [ENGINE-BOUNDARIES.md](ENGINE-BOUNDARIES.md).
The [learning audit](LEARNING-ENGINE.md) is implemented and its scoped independent
review completed after two accepted counting fixes and independent recheck.
The reviewed target passed 16 focused and 321 full-suite tests. The private review
handoff is `runtime/learning-review-20261025/run/handoff.md`. It evaluates existing
research contracts and outcome readiness; it does not train, call models or
consume either reserved forward window's outcomes. No reconciled net labels or
matched model/baseline outcome pairs are currently available.

The subsequent [accounting proof](ACCOUNTING-ENGINE.md) now provides separate
read-only custody/fee diagnostics, gross FIFO matches by book, source CSVs and
explicit operating-cost inputs. This supersedes the accounting implementation
status recorded when the boundary document was approved. The combined current
suite passes 355 tests, including 30 accounting/report-view cases and four learning-page summary cases. Accounting has local test
verification; it was not included in the earlier independent learning review.

The actual local reports preserve four fills, no fee activity rows and the
unresolved 0.000001555 BTC residual. Net P&L and tax-ready basis remain unknown.
Private subscription inputs support employer coverage and personal allocation;
no invoice or reimbursement transaction is inferred from a budget.
Health, Accounting and Learning are child pages in the application with shared
branding, main navigation, local fonts and Tailwind 4.3.3 token-based utilities. Accounting displays a verified saved report rather than
running an evaluation from the browser. QuantConnect remains unverified pending
support. These proofs clear no trading
gate, release no protected data and enable no background learning or accounting
worker. Complete fee/cash-flow/basis adapters and a separately validated learning
outcome contract remain follow-ups.

## Offline intraday study

On January 1, 2027 the owner approved the
[ten responsibilities](ENGINE-BOUNDARIES.md#how-one-intraday-decision-works)
and starting P01–P05. Offline intraday experiments and learning readiness may
proceed alongside swing acceptance. This narrow exception to the October
deferrals leaves connected intraday work and swing acceptance unchanged.
After P01–P05 merged, the owner approved the offline P06 and P07 work in
parallel. The owner subsequently approved the offline P08 combined
statement, then approved P09 Reporting and P10 market inputs in parallel.
The owner approved P11 Strategy and P12 Risk for offline replay. P12 uses
the reviewed P11 interface. The owner then approved P13 for synthetic
execution replay, P14 for an invented session and P15 for the offline
coverage audit. The owner approved P16 for offline evaluation and starting
public source qualification. Archive access remains a separate decision.

Use invented records and controlled business clocks through P14. The only
performance exceptions in this plan are P09 and P14 measurements on fixed local
fixtures with monotonic clocks. Separate source age and simulated delays from
local elapsed time. Keep proofs outside startup, workers, operational storage,
networks and broker paths. Preserve frozen sources, experiment hashes, both
protected forward windows and existing server vetoes.

### Sequence and acceptance

P02–P05 followed P01 in parallel. The separately approved
[domain move](ENGINE-BOUNDARIES.md#offline-engine-modules) supersedes the
original Scanner file location. It preserves all four contracts and the
test paths in `tests/`. P06 prices the usage measured in P03. P07 consumes
the same evidence to assess freshness independently. The first combined
statement needs P03, P04, P06 and P08. It can proceed independently of
market selection.

| PR | Requires | What the proof must show |
| --- | --- | --- |
| P01 Boundaries | Owner decision | Map decisions and corrections to ten owners. Document the shared record and the offline limits. |
| P02 Scanner | P01 | Apply the separately reviewed watchlist contract and keep `tests/test_scanner.py` as its public checks. Rank three invented IDs by relative volume, spread then ID. Test strict cutoffs, ordering, replacement, linked revisions, expiry, valid emptiness and gaps. Reject news and eligibility inputs. |
| P03 Telemetry | P01 | Count retries and redeliveries correctly. Preserve usage, units, scope, delays, provenance and unknowns. Leave all five producers pinned by `activity_gap_report.py` and their hashes unchanged. |
| P04 Trade accounting | P01 | Reuse v3 per-book first-in, first-out conventions. Reconcile partial fills, transfers, opening basis, fees and fresh marks. Count asset debits, cash charges and embedded costs once. Leave the saved audit unchanged. |
| P05 Archive eligibility | P01 | Check synthetic market and separate news inventories before payload access. Require registration, rights, coverage, publication, availability and revision history. Exclude uncertain or protected lookbacks and outcome spans. |
| P06 Operating expenses | P03 | Match attempts to rates, bundles, overages, credits and invoices in the [offline expense check](ACCOUNTING-ENGINE.md#offline-operating-expenses). Allocate recurring charges once across service dates including idle days. Keep budgets separate. Withhold unsupported conversions and incomplete totals. |
| P07 Health | P03 | Translate receipts into allowlisted observations. Prove replay cannot refresh stale data or disclose account details. Exercise heartbeat loss, inactivity and recovery. |
| P08 Combined statement | P04, P06 | Join by interval and knowledge cutoff. Replay corrections, duplicates and reordered events. Preserve prior statements. |
| P09 Reporting | P07, P08 | Display a local read-only statement with cutoff, mark age, costs and revisions. Show invalidation, unknown Health and recovery. Target local receipt-to-display p95 below one second. |
| P10 Market inputs | P02, P05 | Adapt invented windows to Scanner. Supply closed bars, calendars, quotes, size units and revisions. Test early closes, missing windows, ranking changes and independence from headlines. |
| P11 Strategy | P10 | Apply the [entry and exit contract](ENGINE-BOUNDARIES.md#entry-and-exit-contract-for-p11-and-p12). Only in offline replay, substitute current list membership and expiry for reviewed picks. Require a fresh quote after bar close. Check session cutoff, expiry and fresh re-entry at least five minutes after confirmed flatness. |
| P12 Risk | P11, P08 | Compare with unchanged `Engine.risk_payload` in shadow at an explicit cutoff on a disposable simulator ledger. Match or tighten sizing, full-value and sleeve caps, cash buffer, minimums and halts. Reject stale quotes and duplicate reservations. For entries, reject failed planner checks or marginal costs that cannot be bounded using Accounting evidence available at the decision cutoff. |
| P13 Execution simulation | P12, P04 | At dispatch and before filling, revalidate the proposal and applicable quote, session, inventory and order-state safeguards. For entries, also revalidate the current watchlist version and entry eligibility at both points. Model later executable quotes, one-use depth, limits, gaps and partials. Unknown size units prevent fills. Reconcile cancellation races and late fills without overselling or releasing reserves early. |
| P14 Invented session | P09, P13 | Replay a halt, early close, skipped setup, second opportunity and failed flattening. Prove exit priority, supervision, conserved cash and units and deterministic results apart from timing. Measure decision time before setting a target. |
| P15 Historical replay | P05, P14 | Freeze the baseline. With separate access approval, audit 40 prespecified sessions toward 2015–2025 coverage. Retain delistings, halts, skips and nonfills. Distinguish unknown depth from observed nonfills. Keep news out of selection, training populations and labels. |
| P16 Evaluation | P15 | Preregister cash, a frozen rule, matched controls and one challenger in independent books. Use equal constraints and accounting outcomes after all costs. Specify the success rule, time splits, embargoes and unseen confirmation. Retain every trial, idle days, drawdown, missed exits and latency stress. Show a cost reversal and an inconclusive result. |

### Replay one Strategy decision

Use [Strategy](../backend/engines/strategy/intraday.py) with the invented
ETF windows from [P10](ENGINE-BOUNDARIES.md#replay-a-market-slot). These
are synthetic prices even when an instrument uses a familiar ticker.

1. Supply a replay book and UTC decision time, the latest exchange clock
   and quote, and the final revision of each five-minute bar from the
   session open. Keep this market evidence available for held positions
   even if Scanner returns a wait. Supply all confirmed fills from a flat
   opening. An empty tuple explicitly confirms no fills.
2. For entries pass the current Research result, all new invalidations,
   order and halt status, and fixed fictional funding, fees and minimums.
   An empty tuple confirms no new invalidations. A new bar or correction
   requires a new slot. A quote must follow the signal close and be at
   most 15 seconds old. Allow strictly more than one hour before the ETF
   close so the time exit could be evaluated during the session. This
   cannot ensure a fill or a flat close.
3. Call `decide(request)`. The unchanged planner filters breakouts before
   timing sees them. Retain the resulting plan with each confirmed buy
   delta. It binds the original quote, stop, target and planner inputs.
   The indicated quantity is for Risk to check. No reservation or order
   exists at this stage.
4. Keep the first fill time until completely flat. While held, invalid
   bars suppress only the trend signal. A working or uncertain order,
   closed session or unusable quote still means wait. The confirmation
   of the closing fill includes final reconciliation. Re-entry needs
   five minutes from that confirmation, a later signal bar and a fresh
   quote and plan.

Run `.venv/bin/python -m pytest -q tests/test_intraday_strategy.py`.
The tests use the real scanner and planner, including equality at the
cost boundary, revised inputs, pending orders and exits after removal.

### Replay a reserved order

Use one [ExecutionReplay](../backend/engines/execution/replay.py) per
invented intraday book and session. This is a single writer in memory.
Keep the input frames and emitted updates. The simulator has no restart
recovery, connection to a broker, or authority to place orders.

1. Pass a [Frame](../backend/engines/execution/checks.py), its Strategy
   decision and the proposed shares to `reserve`. Risk is the sole source
   of reservations. Use explicit UTC cutoffs in knowledge order. Supply
   the complete account and working orders, the latest Research and
   Scanner evidence and all confirmed Strategy history for that symbol.
2. Call `dispatch` with the reservation ID and current frame. No fill
   occurs here. For each `match`, set the pending flag and include the
   exact working remainder, ID, side, limit, book and venue status in
   the readback. Include all matches so far in venue holdings and cash,
   even if a fill report has yet to arrive. Never infer an acknowledgment.
3. Both checkpoints validate the original proposal, fresh executable
   quote, session, ownership, pending orders and server limits. Entries
   require the same current list version and a fresh qualifying plan.
   Keep the original stop, target and limit. For a partially filled buy,
   verify its position, cash debit and marked equity before replaying
   the full reservation once. Restore the proved purchase's effect on
   equity only for reproducing the funding terms. Use current equity
   for the server vetoes and exposure caps. Unexplained funding,
   equity or inventory changes end the entry as cancellations.
   A mark change in another holding also ends the entry if it changes
   funding equity, even when market value and equity move consistently.
   A buy in a symbol with manual shares stops at the next checkpoint
   after a partial fill because replay cannot isolate the purchase from
   the manual lot.
   Exits retain their original intent after list removal or an entry halt.
4. Only a quote observed strictly after dispatch can match. A buy needs
   an ask at or below the original bid limit. A sale needs a bid at or
   above its reserved sell limit. Model the resting limit price with no
   price improvement. Use each observation once. Assume no replenishment
   within the order. Subtract previously matched shares from displayed
   depth, round down to the quantity step and leave a tradable remainder. Missing
   units invalidate the order. A known gap leaves a buy resting and
   requests cancellation of a sale so it can be repriced after settlement.
5. `cancel` requests cancellation. A valid match can still race that
   request until the venue acknowledges it. Invalidated orders cannot
   match again. `acknowledge` requires a terminal status and the exact
   matched total. Supply the receipt cutoff separately for delayed venue
   reports. `confirm` accepts a matched ID once, even if delivered
   late. Pass the cumulative deliveries to P04 with the book's explicit
   opening and marks. The fixture applies the supplied per-side rate as
   a synthetic USD charge. An unknown exit fee stays unknown.
6. `reconcile` requires all confirmations, agreement with Accounting and a
   fresh post-terminal account observation with matching inventory and
   no working order in the name. An older observation cannot supersede a
   newer valid readback. Only then can Risk release its claim.
   An inventory reconciliation permits protective exits even if cash
   lags. Risk caps new buying power using settled cash changes from
   Accounting. Unknown sale proceeds add no buying power.
   Append the order's cumulative confirmations once to the prior Strategy
   history. Buys keep their original plan and fill time. Sales reach
   Strategy at reconciliation so the cooldown cannot start early.

Run `.venv/bin/python -m pytest -q tests/test_execution_replay.py`.
These cases exercise invented depth and delivery sequences. They cannot
establish real queue priority, latency, fill probability or returns.

### Replay a day with an unfinished exit

Run the [P14 session](../backend/engines/execution/session.py) from the
repository root. Both runs start flat with $10,000 of invented cash.
The first scan uses 36 completed five-minute bars and 20 prior sessions.
All times below are UTC on the fictional February 3, 2027 trading day.

```sh
.venv/bin/python -m backend.engines.reporting.session --measure
.venv/bin/python -m backend.engines.reporting.session --timely
```

| Time | What to check |
| --- | --- |
| 17:30 | A trading halt removes SPY from the watchlist. Skip the setup without substituting another symbol. |
| 17:35 | After trading resumes, reserve 0.08 share. Only a later executable quote can fill the order. |
| 17:40 | The bid reaches the target during a new breakout. Sell the holding even with new entries halted. |
| 17:45 | Skip the next breakout. Five minutes have yet to pass since reconciliation. |
| 17:50 | A fresh plan permits a second purchase of 0.08 share. |
| 17:55 | The exchange revises the close from 21:00 to 18:00. Scanner withdraws the list. The stop exit sells 0.04 share and cancels the remainder. |

The correction first becomes available at 17:55. Earlier decisions retain
the original calendar. Scanner still excludes a day known to close early
from the start. The entry halt at 17:40 permits sales. A trading halt
has different consequences for available quotes.

Compare the last two checks in the text report.

- **Delayed receipt.** At 18:00 the venue holds 0.04 share. Accounting
  still records 0.08 share and Risk retains the full reservation.
  The receipt arrives at 18:00:10. Reconciliation releases the claim.
  The remaining 0.04 share still needs supervision. The closed session
  prevents another sale.
- **Timely receipt.** With `--timely`, the same receipt arrives at
  17:58. After reconciliation a new order sells only the residual
  0.04 share. The session ends flat.

Add `--statement` to print the standalone daily HTML report. At midnight,
Accounting applies the simulated two-basis-point fee per fill and a $1
daily service charge. The last bid has expired. The open position therefore
has no after-cost total. Health also lacks a current heartbeat.
Neither example measures investment performance.

`--measure` writes local monotonic samples in nanoseconds to standard error.
Decision time covers Strategy through the optional Risk reservation,
including the disposable simulator comparison. Dispatch and match have
separate samples. Market preparation, statement generation, network delays
and broker processing fall outside those measurements. The text report
shows quote age and simulated receipt delay separately. P14 sets no target.

Run `.venv/bin/python -m pytest -q tests/test_intraday_session.py` to check
both endings, including the cash and share differences while a fill is in transit.

### Audit the frozen intraday baseline

Run [P15](../backend/engines/reporting/history.py) from the repository
root. Open the resulting standalone page and expand any date to inspect
the pick, reasons and simulated order. The report uses invented inputs.
It cannot establish historical coverage, returns or permission to trade.

```sh
report=$(mktemp -d)
.venv/bin/python -m backend.engines.reporting.history > "$report/pilot.html"
printf '%s\n' "$report/pilot.html"
.venv/bin/python -m pytest -q tests/test_historical_replay.py
```

The [registration](../backend/engines/research/pilot.py) fixes 40 distinct
candidate dates before inspecting results. Keep all 40, including closed
dates, delistings, unresolved orders and gaps. No substitutions. These
are development cases and cannot serve as untouched confirmation.

| Group | Ten dates per group |
| --- | --- |
| Early | Second Wednesday of February and August, 2015–2019 |
| Late | Second Wednesday of February and August, 2021–2025 |
| Calendar | Friday after the fourth Thursday of November, 2015–2024 |
| Ordinary | Second Wednesday of May, 2016–2025 |

The fixture treats the calendar group as short sessions and uses 20
preceding weekdays for warm-up. All dates, session hours, SPY, QQQ and
IWM prices, halts, delistings and fees need independent verification
before any historical use. The fixed basket cannot establish results
for a wider universe. The pilot checks a source and schedule digest
against [the saved baseline](../backend/engines/research/pilot.sha256)
before reading inventory. If it changes, stop and review the differences.
Preserve the original version for comparisons. A local digest cannot
authenticate a vendor or establish when someone selected a rule.

1. Screen the complete synthetic market inventory through January 1,
   2026 at 00:00 UTC. Check rights through that cutoff, including late
   withdrawals. Recheck each stage at its own cutoff. Keep later
   corrections in the audit. Missing market inputs withhold the whole
   list. A missing handoff affects only the corresponding attempt.
2. Start each date flat with $10,000. Use the first five-minute scan
   ending at 12:30 p.m. New York time. Seal inputs one microsecond
   before the fifth second and decide at the sixth second. Evaluate
   only the leader under Scanner’s volume, spread and ID ordering.
   Never replace a rejected leader. Keep the existing planner, cost
   hurdle, admission limits and simulator vetoes.
3. For an approved 0.08 share buy, simulate dispatch at the seventh
   second and check one later quote at the eighth. Each handoff has
   its own registration. The fixture assumes immediate publication at
   these instants. Unknown share units, a late quote or missing evidence
   cannot establish a nonfill. An observed ask above the resting limit
   establishes a nonfill only at that instant.
4. Keep the reservation and any provisional match outstanding. Stop
   before cancellation, confirmation or exit. The fee assumption is
   two basis points per fill with a $1 daily plan and no per-request
   charge. P14 separately exercises settlement and supervision.
5. Audit synthetic media metadata separately for context. Check first
   publication, availability, revisions and withdrawals. No training
   rights are assumed. News cannot choose the dates, symbols, features,
   decisions, training population or labels.

A later archive request must specify sources, permissions, versions,
cost limits, the actual exchange calendar, point-in-time membership,
lookbacks and outcome spans. Recheck protected windows before any read.
No historical payload, model fitting or service integration is part of P15.

### Compare intraday outcomes after costs

Run the [P16 comparison](../backend/engines/learning/evaluation.py)
from the root. Open the report and expand a trial to inspect drawdown,
paired daily differences and all five books. The scenarios use invented
Accounting receipts. They cannot establish historical returns or qualify
a strategy for paper trading.

```sh
report=$(mktemp -d)
.venv/bin/python -m backend.engines.reporting.evaluation > "$report/comparison.html"
printf '%s\n' "$report/comparison.html"
.venv/bin/python -m pytest -q tests/test_intraday_evaluation.py
```

#### Fixed design

[Register](../backend/engines/learning/study.py) before creating any
outcomes. Check the P15 digest and bind the dates, evaluator, generator
and thresholds. A digest identifies the version. It cannot establish
when someone chose a rule. Run P05 across all three symbols from the
28-day lookback through the next UTC midnight. The empty inventory
provides no rights or market coverage. Any protected or invalid span
stops the exercise.

- Keep development and validation separate. Use Tuesday and Wednesday
  for four weeks starting March 5 in 2019 and 2024 respectively. Purge
  overlapping outcomes. Require more than 29 days from the last outcome
  cutoff to the next split’s lookback. Evaluate by January 1, 2026 UTC.
- Each day and timing has independent, flat $10,000 books. Cash stays
  out with zero yield and no subscription. The frozen P15 ordering picks
  the relative volume leader. The challenger prefers the tighter spread.
  Each control draws one of the same two names using the parity of the
  first SHA-256 byte of the version, control name and ISO date joined by
  slashes. No news, rerolls or substitutions.
- Assume the same eligible pair, verified liquidity and admission.
  Seal at 12:30:04.999999 New York time and decide at 12:30:06. Each
  active book buys 0.08 share at $100 at 12:30:08 and attempts to close
  at 12:50. The stress case delays both fills two seconds and reduces
  the sale price by $1 per share. One delayed sale lacks confirmation.
  These receipts isolate scoring. They do not run the entry, risk or
  exit path or turn a provisional P15 match into a closed trade.
- Use Accounting’s combined result at the next UTC midnight. Charge
  two basis points per fill and $1 per trading book every day, even
  after a rejection, idle decision or nonfill. No other costs apply
  in the fixture. Keep the dollar drawdown from the running peak of
  cumulative net changes, starting at zero without compounding.

#### Decision rule

All four trials must clear the same rule. Each needs eight matched days
and at least four closed positions per trading alternative. An open
position, unknown cost, missing label or unmatched exposure makes
the comparison inconclusive. Keep the affected day and withhold the
paired result. Reject incompatible books and cutoffs.

For each comparator, subtract its daily net from the challenger’s.
Resample four Tuesday–Wednesday pairs with replacement. Use all 256
ordered draws. Both the mean and the fifth percentile of resampled
daily means (13th smallest) must exceed zero against cash and $0.01
per day against every trading alternative. Drawdown must be no worse
than the frozen rule’s. These are engineering thresholds. Four blocks
cannot establish an edge. Inspect how the bill reverses a gross gain
and how a missed exit blocks validation under stress.

#### Untouched confirmation

Leave confirmation closed. Exclude P15, both existing protected
windows across all symbols and every previously inspected span.
For a future separately approved evaluation, freeze 252 consecutive
eligible sessions before access, with one look and no extensions.
Register the exact calendar, rights, source versions, rule, full cost
and loss limits, minimum useful improvement, block length and uncertainty
test first. Purge overlapping inputs and labels and embargo at least
the longest lookback, holding and settlement delay. Missing evidence
cannot earn a replacement date. Record every trial, including failures.
This report cannot train, promote, submit orders or open confirmation.

### First combined statement

The [P08 fixture](ACCOUNTING-ENGINE.md#offline-combined-statement)
buys ten units at $100 and sells four at $102. A mark of $101
on the other six gives $8 realized and $6 open before costs. Report trading net
separately from operating spend and external cash flows.

| Revision | Trading fees | Trading net including open gain | Plan allocation | Overage | Combined hypothetical result |
| --- | ---: | ---: | ---: | ---: | ---: |
| Estimated | $1.40 | $12.60 | $1.00 | $0.50 | $11.10 |
| Posted fees, estimated overage | $1.50 | $12.50 | $1.00 | $0.50 | $11.00 |
| Posted fees and overage | $1.50 | $12.50 | $1.00 | $0.65 | $10.85 |

Replace estimates by identity and retain any remaining estimate labels.
Never subtract spread or slippage already in fills. Missing basis, stale marks
or unbounded fees withhold affected amounts. Open gains can change. Keep paper
results separate from real cash and exclude deposits from earnings.

### Inspect a statement at different cutoffs

The offline [Reporting reader](../backend/engines/reporting/statement.py)
reads Accounting and Health at each cutoff. It uses the same receipts and
checks the monitor scope before Health removes private identifiers.
Accounting owns the amounts. Reporting never adds or subtracts money.

From the repository root, write the [invented example](../backend/engines/reporting/example.py)
to a new file outside the checkout. Open the file in a browser.

```sh
report_dir=$(mktemp -d)
.venv/bin/python -m backend.engines.reporting.example > "$report_dir/statement.html"
printf '%s\n' "$report_dir/statement.html"
```

The file needs no server or network. Select a revision with the mouse or
use Tab and the arrow keys. The service day is February 29, 2024. The
following UTC cutoffs fall on March 1.

| Cutoff | What changed | Result after costs |
| --- | --- | ---: |
| 00:00:00 | Fee and usage estimates | $11.10 |
| 00:00:10 | Posted trading fee | $11.00 |
| 00:00:20 | Posted overage | $10.85 |
| 00:01:00 | Health lost its heartbeat. The dated costs and mark still hold. | $10.85 |
| 00:02:00 | The heartbeat returned. The mark expired. | Unknown |
| 00:02:10 | A later observation from the same service day arrived. The open gain fell to $3. | $7.85 |

Each view preserves the amounts known at its cutoff. When the mark
expires, the $8 realized gain and the charges remain visible. The new
mark is already 131 seconds old when it arrives. A confirmed cost does
not turn an open gain into cash.

To replay the same day one update at a time, pass `--replay`. Send these
five JSON lines on standard input in order. End the input after any line.
Each output line contains the complete HTML so far as a JSON string.

```jsonl
[10, "fee_cents", 150]
[20, "usage_cents", 65]
[60, "clock", null]
[120, "heartbeat", true]
[130, "mark_cents", 10050]
```

The first number gives seconds after midnight. Only the amounts and
heartbeat flag can vary. Use invented integer cents up to 1,000,000.
Prices must be positive. Costs can be zero. Set the heartbeat flag to
false to keep Health unknown. A missing or rejected update cannot
advance the displayed cutoff.

To check the local display target without starting any services, run
this command from the root with Chrome installed.

```sh
node_modules/.bin/playwright test --config frontend/tests/browser reporting.spec.ts --workers=1 --retries=0 --repeat-each=5
```

Each pass measures four sessions of five updates. In a fresh page in an
open browser, a monotonic timer starts before Python launches for the
first update. Later updates use that process. Every sample includes the
receipt, both readers, HTML generation, transfer to Chrome, visible
amount, cutoff and Health checks, and two animation frames. The frames
allow a paint opportunity. The test keeps all 20 timings and checks their
nearest-rank p95 against one second. It logs time to receive the HTML
separately. Starting a new process per receipt missed the target in one
of the first five trials.

The measurement excludes browser launch, provider delay, order execution
and physical screen refresh. It cannot establish live feed latency or
capacity under market load.

### P17 paper reader comparison

Run `.venv/bin/python -m pytest -q tests/test_read_parity.py` to check the
[paper reader](../backend/broker.py) with invented HTTP responses. The
[Health comparison](../backend/engines/health/read_parity.py) has no network,
storage or order path. It cannot certify connected reads. Obtain approval
before capturing a real observation.

Supply the four ordered GET responses from one read (account, positions,
clock, stock quotes), their receipt times, and the reader's matching capture
ID, ordered body digests, snapshot, quotes and server controls. Compare the
same bytes. A second fetch could change prices. The caller must establish
origin, account binding and capture timing independently. Neither a digest
nor a matching projection proves those facts.

- Check the expected active USD paper account, restrictions, cash, equity,
  buying power and unique positions by symbol, side, quantity and value.
  Report reader disagreement, matching account restrictions or binding failures,
  and unavailable evidence separately.
  Age the snapshot from the first receipt. Allow at most 30 seconds.
- Supply today's New York session and the next trading session from an
  independent exchange calendar. Check regular hours, early closes, closed
  days and the next opening and closing times. Refresh if the first receipt
  or clock timestamp precedes a transition reached by the cutoff.
- [Research](../backend/engines/research/quote_parity.py) compares SPY,
  QQQ and IWM. Check source, bid, ask, sizes and timestamps through
  nanoseconds. Allow at most 15 seconds from quote time to cutoff.
  The reader's stamp records processing. Supply receipt time separately.
- The reader leaves stock units unverified. Equal sizes still block full
  agreement. Only an explicit shares declaration for SIP on or after
  [Alpaca’s November 3, 2025 change](https://docs.alpaca.markets/us/v1.1/changelog/marketdata-bid-and-ask-size-display-change)
  can match this convention. Never infer lot size, liquidity or a fill.
- Inspect the reasons and per-symbol ages. Missing quote fields can appear
  alongside observed differences and a known quote age. Missing evidence,
  a different read, unsafe server flags or a mismatch blocks agreement.
  The comparison expects default age limits, a connected paper state, orders
  and automatic stops off, and no halt or risk latch. It cannot clear a veto
  or authorize an action.

Connected validation still needs an independently bound capture, calendar,
timing and depth evidence. Keep recovery and the supervised rehearsal with
orders disabled separate from this comparison and from historical sampling.

### P18 recovery with entries halted

Run this drill from the repository root. It uses the invented P14 market
and venue, P13 Execution, Strategy, the existing Risk checks and Accounting.
No broker, worker or operational ledger participates.

```sh
.venv/bin/python -m backend.engines.execution.recovery_drill
.venv/bin/python -m pytest -q tests/test_execution_recovery.py
```

1. A purchase matches 0.06 share before the operator halts entries. Keep
   the whole claim while the terminal report or fill confirmation is
   missing. Count the duplicate report once. A newer, contradictory
   observation blocks an older one even after a restart.
2. The halt stays on. Strategy proposes an exit and Risk checks it. After
   a sale of 0.02 share, request cancellation. A further 0.02 share sells
   before acknowledgment. An empty order list and elapsed time cannot
   settle the order. Await both fills, fees and fresh matching custody.
3. Keep the remaining 0.02 share under supervision. Require a new decision,
   reservation and order ID for the residual. A zero venue balance alone
   cannot end supervision. After reconciliation, check that the halt still
   blocks an otherwise eligible entry.

Use [`rehearse(through='exit_cancel')`](../backend/engines/execution/recovery_drill.py)
to stop at cancellation. Keep its checkpoint separately from the journal.
`recover(journal, checkpoint)`
checks the supplied count and digest, replays the fixed named inputs into a
fresh simulator and compares every recorded result, including refusals.
It returns a read-only report at the witnessed step. Only a halted prefix
can recover. To continue the simulation, specify a later step such as
`through='residual'` or `through='entry_blocked'`. Reject a missing,
incomplete, altered or inconsistent prefix. Never use replay to resend an
order or clear a halt.

The checkpoint must come from a trusted, current witness. An older journal
and its own older witness can still agree. The drill cannot establish
durable recording, detect a broker write that preceded recording, recover
a connected writer or authorize a trade. Require a separate orders-disabled
rehearsal and independent connected evidence before any supervised order.

### P19 rehearse a supervised stop with orders disabled

Run the [operator rehearsal](../backend/engines/reporting/rehearsal.py)
from the repository root. It advances the fixed P18 simulation one checkpoint
at a time. It cannot read an account, change controls or send an order.

```sh
.venv/bin/python -m backend.engines.reporting.rehearsal
.venv/bin/python -m pytest -q tests/test_supervised_rehearsal.py
```

Read the balances at each pause. Type the word in brackets to simulate the
next action. To stop, type `stop`, press Enter or interrupt the prompt.
Any other answer or closed input also stops the exercise. Keep the last
exposure under supervision. Stopping the command never cancels an order or
settles a position. A new run starts from the invented opening balance.

| Word | What to check before continuing |
| --- | --- |
| `start` | The simulated buy settles. New entries stay halted. |
| `exit` | The venue holds 0.04 share. Accounting still shows 0.06. |
| `cancel` | The request leaves 0.04 working and 0.06 reserved. |
| `wait` | A second sale leaves 0.02 at the venue. Keep the reservation and avoid a retry. |
| `reconcile` | The cancellation, receipts and custody agree. Supervise the remaining 0.02 share. |
| `review` | Strategy and Risk check a fresh exit. Venue holdings reach zero before Accounting receives the fill. |
| `confirm` | Cash and fees agree. The final reservation still needs a fresh custody check. |
| `verify` | Both books show zero shares. No movements, orders or reservations remain outstanding. The next entry fails. |

The independent check figures assume 10,000 USD, one purchase of 0.06 SPY
at 99.99 and three sales of 0.02 at 104.40. At two basis points per fill,
trading fees total 0.00245268 USD. Both books must show 10000.26214732 USD
before operating expenses. A signed pending amount explains the difference
between venue and posted balances until the receipt arrives.

Exit code 1 means the operator stopped. Code 2 signals an unknown state
during replay. Retain supervision and investigate before continuing.
Code 0 on a completed exercise covers the synthetic procedure only.
P17 still lacks connected evidence and verified share units. Keep
[account qualification](ACCOUNTING-ROLLOUT.md#complete-g3-v2-before-requesting-g4),
the 24-hour orders-off observation, [acceptance checks](READINESS-GATES.md#remaining-acceptance-sequence)
and separate owner approval ahead of any paper order.

### Limits on migration

The existing paper path remains authoritative. Only the browser's accepted
`/api/state` read can meet its action prerequisite. Preserve current reviewed
picks, article, calendar and provider checks, including Alpaca strategy blocks.
The existing one-unit timing replay cannot establish funding, depth or partial
fills. Never substitute a fictional instrument for actual feasibility evidence.

- Keep G3-v1 unresolved. [G3-v2](ACCOUNTING-ROLLOUT.md#complete-g3-v2-before-requesting-g4)
  defines a separate qualification procedure. Preserve pinned checkouts and
  evidence bindings. Fixtures cannot establish current account results.
- Require separately approved migrations with parity and rollback evidence.
  Start with read-only consumers. Before any writer change resolve sell retry
  and residual inventory issues. Preserve identity, locks, reconciliation,
  protective handling and a single writer. Stop new risk before writer rollback.
- Archive access, paid calls, training, promotion and operational activation
  require separate decisions. No live trading. Revert isolated proofs in
  reverse dependency order and retain the original evidence.

## Deferred until the current proofs are useful

User direction, October 25, 2026: this phase is for proving the behavior and
platform choices. The January offline study carves out two local timing tests.
The remaining work stays deferred.

- Clean up and harden the code for production readiness after the proof scope
  and retained evidence establish what should ship.
- Measure and improve agent and platform performance, including latency,
  resource usage, throughput and model/runtime cost. Keep measurements tied to
  actual workflows; avoid speculative optimization or architecture changes.
- Set up a project wiki once the implementation and operating contracts settle.

These are retained follow-ups, not production-readiness claims, approval to
deploy, or a request to begin a new review/refactoring/wiki cycle.

## Telemetry follow-up: operating costs, P&L and tax records

User requirement, October 25, 2026: the telemetry engine must account for what
the platform costs to run, alongside trading results and records needed for tax
preparation. Keep financial telemetry separate from the health engine. This is
recorded scope for a subsequent proof, not a completed accounting system.

- Track recurring subscriptions by provider, plan, billing period/currency,
  renewal date and confirmed invoice/payment; include QuantConnect, OpenAI and
  other actual platform dependencies. Separate subscription costs, metered model
  usage, market data/downloads, hosting and other operating charges. Distinguish
  budgeted/estimated amounts from confirmed charges; unknown cost is not zero.
- Separate cash-flow-adjusted trading P&L, realized/unrealized results, trading
  fees and platform operating costs. Show gross results and net economics without
  double counting bundled usage or treating deposits/withdrawals as profit.
  Paper/hypothetical figures remain separate from real-money/taxable activity.
- Retain transaction IDs, UTC timestamps, instrument/venue identity, quantities,
  USD values and valuation sources, actual fee currencies, acquisition/disposal
  links, cost-basis/lot records and transfers. Preserve unresolved custody/fee
  differences; never manufacture an adjustment to complete a tax export.
- Support reconciliable exports and invoice/receipt references for federal and
  Georgia tax preparation. Tax treatment, allowable expenses, lot-method rules
  and final filings require current authoritative guidance and professional
  review; collecting a platform cost does not establish its deductibility.

No subscription access, paid provider call, tax calculation, financial record
mutation, accounting repair or report delivery is authorized by this note alone.

## October 25 engine responsibilities

The requested non-LEAN next proof combines offline data/outcome evaluation and
model-research quality evaluation. The user also requested agreement on the
boundaries before learning implementation. See [ENGINE-BOUNDARIES.md](ENGINE-BOUNDARIES.md)
for the agreed responsibilities, authority limits and acceptance check.

Accounting is now a distinct requested responsibility: telemetry records raw
operational usage and receipts; accounting owns reconciled trading P&L, cash
flows, subscriptions/platform costs and tax-preparation records. This refines
the earlier telemetry financial follow-up without claiming a completed engine.

The offline evaluation foundation can be prepared independently of LEAN and
strategy profitability. Training/tuning, frozen-holdout reuse, automatic strategy
changes and promotion remain outside this first proof. The on-demand audit remains separate from training.

"""P12 runs the server's real vetoes at the same cutoff on invented readbacks."""
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal as D
from pathlib import Path

import pytest

from backend import risk
from backend.engine import Engine
from backend.engines.research.market_inputs import replay_slot
from backend.engines.risk.reservations import Account, Holding, Working
from backend.engines.risk.shadow import ReservationBook
from backend.engines.scanner.watchlist import Bar, Quote
from backend.engines.strategy.intraday import decide
from test_intraday_strategy import HOUR, NOW, S, SCOPE, TERMS, bought, held, observed, request
from test_marginal_costs import CARD, LIMIT, PRICE
from test_market_inputs import slot

ZERO = D(0)
QTY = D('0.5')
ACCOUNT = Account(scope=SCOPE, observed_at=NOW, known_at=NOW, metadata_at=NOW,
                  minimum=TERMS.minimum, fee_bps=TERMS.fee_bps, equity=TERMS.equity,
                  cash=TERMS.cash_cap, day_equity=TERMS.equity, highwater=TERMS.equity,
                  holdings=(), working=(), connected=True, active=True, session_open=True,
                  trading_blocked=False, account_blocked=False, trade_suspended_by_user=False,
                  tradable=True, halted=False, latched=False)
DAILY = replace(LIMIT.scope, day=NOW.date(), book=SCOPE)
END = (NOW+timedelta(days=1)).replace(hour=0, minute=0, second=0)
CEILING = replace(LIMIT, scope=DAILY, known_at=NOW, expires_at=END)
FREE = replace(CARD, rates=(replace(PRICE, per_unit=ZERO),), start=NOW.date(),
               end=END.date(), known_at=NOW, expires_at=END)
METERED = replace(FREE, rates=(replace(PRICE, per_unit=D('0.004')),))
PENDING = Working('other', 'IWM', 'buy', D(1), D(20), D(20), 'intraday', 'new')
SPY_SYMBOLS = ('SPY', 'SPY/', 'SP/Y', '/SPY')


def assess(book=None, *, case=None, proposal=None, **overrides):
    book = book or ReservationBook()
    case = case or request()
    proposed = decide(case) if proposal is None else proposal
    inputs = dict(cutoff=case.market.at, account=ACCOUNT, quantity=QTY, ceiling=CEILING, plans=(FREE,))
    result = book.assess(case, proposed, **(inputs | overrides))
    if not result.reservation:
        assert not book.reservations
    return result


def test_shadow_checks_the_proposed_shares_once_without_writing_or_submitting(monkeypatch):
    ledgers = []
    original = Engine.risk_payload

    def compare(engine, intent, *, shadow, as_of):
        assert shadow is True and as_of == NOW.isoformat()
        assert engine.settings.mode == 'simulator' and engine.settings.enable_orders is False
        ledgers.append(Path(engine.settings.db_path))
        assert engine.store.rows('SELECT * FROM orders') == []
        assert engine.store.db.execute('PRAGMA query_only').fetchone()[0]
        result = original(engine, intent, shadow=shadow, as_of=as_of)
        assert engine.store.rows('SELECT * FROM orders') == []
        return result

    monkeypatch.setattr(Engine, 'risk_payload', compare)
    book = ReservationBook()
    result = assess(book)
    assert result.shadow.allowed and result.reservation.quantity == result.shadow.quantity == QTY
    assert result.reservation.notional == 50 and result.reservation.limit == result.shadow.limit == D('99.99')
    assert result.reservation.bound.upper_cents == 0
    assert book.reservations == (result.reservation,)
    duplicate = book.assess(request(), decide(request()), cutoff=NOW, account=ACCOUNT,
                            quantity=D('0.1'), ceiling=CEILING, plans=(FREE,))
    assert duplicate.reservation is None and 'Duplicate' in duplicate.reason
    assert book.reservations == (result.reservation,)
    assert len(ledgers) == 1 and not ledgers[0].parent.exists()


def test_incremental_cost_can_only_tighten_the_planner_hurdle():
    at = assess(plans=(METERED,))
    assert at.shadow.allowed and not at.reservation and 'Incremental cost' in at.reason
    # At the next wider stop the original reward exceeds loss by 2 cents per share.
    # With a one-cent lifecycle bound, one share passes exactly and 0.999 fails.
    equity = D(100400)
    account = replace(ACCOUNT, equity=equity, day_equity=equity, highwater=equity)
    for qty, passed in [('0.999', False), ('1', True), ('1.001', False)]:
        case = replace(request('0.81'), terms=replace(TERMS, equity=equity))
        result = assess(case=case, account=account, quantity=D(qty), plans=(METERED,))
        assert bool(result.reservation) == passed
        if passed:
            assert result.reservation.bound.upper_cents == 1
        elif qty == '0.999':
            assert result.shadow.allowed and 'Incremental cost' in result.reason
        else:
            assert not result.shadow.allowed and 'Strategy unprotected' in result.reason


@pytest.mark.parametrize('changes', [
    dict(ceiling=None), dict(ceiling=replace(CEILING, expires_at=NOW)),
    dict(ceiling=replace(CEILING, scope=replace(DAILY, book=replace(SCOPE, run='other')))),
    dict(plans=()), dict(plans=(replace(FREE, known_at=NOW+S),)),
    dict(plans=(replace(FREE, rates=(replace(PRICE, per_unit=None),)),)),
    dict(account=replace(ACCOUNT, fee_bps=None)), dict(account=replace(ACCOUNT, fee_bps=D(5))),
], ids=['unknown', 'expired', 'another-run', 'absent', 'later-price', 'fixed-only', 'no-fee', 'other-fee'])
def test_unbounded_or_foreign_costs_block_even_a_server_accepted_entry(changes):
    result = assess(**changes)
    assert result.shadow.allowed and result.reservation is None


def holding(symbol='IWM', value='100', basis='100', sleeve='0'):
    return Holding(symbol, D(1), D(value), D(basis), D(100), D(sleeve))


@pytest.mark.parametrize('changes,quantity,reason', [
    (dict(halted=True), QTY, 'halted'),
    (dict(latched=True), QTY, 'latched'),
    (dict(connected=False), QTY, 'readback'),
    (dict(active=False), QTY, 'not enabled'),
    (dict(account_blocked=True), QTY, 'not enabled'),
    (dict(trading_blocked=True), QTY, 'not enabled'),
    (dict(trade_suspended_by_user=True), QTY, 'not enabled'),
    (dict(session_open=False), QTY, 'session is closed'),
    (dict(tradable=False), QTY, 'tradable'),
    (dict(metadata_at=NOW-HOUR-S), QTY, 'metadata'),
    (dict(observed_at=NOW-31*S), QTY, 'stale'),
    (dict(day_equity=D(102000)), QTY, 'UTC-day'),
    (dict(highwater=D(110000)), QTY, 'drawdown'),
    (dict(minimum=D('0.501')), QTY, 'minimum'),
    (dict(cash=D('50.149')), QTY, 'cash'),
    (dict(holdings=(holding(basis='450'),)), QTY, 'full-value'),
    (dict(holdings=(holding(sleeve='0.5'),)), QTY, 'Strategy unprotected'),
    (dict(holdings=(holding(value='50000'),)), QTY, 'Aggregate'),
    (dict(holdings=(holding(value='25000'),)), QTY, 'group cap'),
    (dict(holdings=(holding('SPY', '10000'),)), QTY, 'concentration'),
    (dict(working=(replace(PENDING, status='unknown'),)), QTY, 'Uncertain'),
    (dict(working=tuple(replace(PENDING, identifier=str(i)) for i in range(4))), QTY, 'Four working'),
    ({}, D('0.998'), 'Strategy unprotected'),
    ({}, D('10.001'), 'per-order'),
])
def test_real_simulator_veto_cannot_be_overridden(changes, quantity, reason):
    result = assess(account=replace(ACCOUNT, **changes), quantity=quantity)
    assert not result.shadow.allowed and reason in result.reason and result.reservation is None


def test_cash_and_exposure_include_working_buys_and_their_marked_value():
    assert assess(quantity=D('0.997')).reservation
    assert assess(account=replace(ACCOUNT, holdings=(holding(basis='440'),))).reservation
    assert assess(account=replace(ACCOUNT, working=(PENDING,))).reservation
    marked = replace(PENDING, ask=D(50), status='partially_filled')
    result = assess(account=replace(ACCOUNT, working=(marked,)))
    assert result.shadow.allowed and 'Intraday exposure' in result.reason and not result.reservation
    # At equality the cash buffer still fits, even with the outstanding buy.
    cash = D('70.210')
    case = replace(request(), terms=replace(TERMS, cash_cap=cash))
    account = replace(ACCOUNT, working=(PENDING,), cash=cash)
    assert assess(account=account, case=case).reservation
    assert not assess(account=replace(account, cash=cash-D('0.001')), case=case).shadow.allowed


@pytest.mark.parametrize('change', [
    dict(known_at=NOW+S), dict(holdings=(holding(), holding())),
    dict(working=(PENDING, PENDING)), dict(working=(replace(PENDING, limit=ZERO),)),
    dict(working=(replace(PENDING, symbol='SPY', ask=D(100)),)),
    dict(holdings=(holding('SPY', sleeve='0.1'),)), dict(holdings=(holding('unknown'),)),
], ids=['not-known', 'duplicate-position', 'duplicate-order', 'unpriced-order', 'already-working',
        'missing-fill', 'foreign-asset'])
def test_ambiguous_and_duplicate_exposure_cannot_reserve(change):
    assert not assess(account=replace(ACCOUNT, **change)).reservation


def test_risk_replans_with_the_original_cutoff_and_independently_checks_references(monkeypatch):
    case = request()
    proposal = decide(case)
    for change in (dict(stop=D('90')), dict(target=None), dict(entry=D('98')),
                   dict(input_sha256='other'), dict(quantity=D(20)), dict(watchlist='expired')):
        bad = replace(proposal, plan=replace(proposal.plan, **change))
        assert not assess(proposal=bad).reservation
    assert not assess(proposal=proposal, cutoff=NOW+S).reservation
    assert not assess(case=request('0.79'), proposal=proposal).reservation
    assert not assess(case=request(at=NOW+16*S), proposal=proposal).reservation
    assert not assess(case=request(current=None), proposal=proposal).reservation
    assert not assess(quantity=D('0.0001')).reservation

    original = risk.propose
    calls = []

    def inconsistent(**inputs):
        calls.append(inputs)
        plan = original(**inputs)
        return plan if len(calls) == 1 else dict(plan, target_reference='999')

    monkeypatch.setattr(risk, 'propose', inconsistent)
    result = assess(proposal=proposal)
    assert result.shadow.allowed and 'independent plan' in result.reason and not result.reservation
    assert calls[0] == calls[1]


def test_replanning_accepts_equivalent_account_decimals_but_refuses_changed_equity():
    scope = replace(SCOPE, quantity_step=D('0.0010'), price_tick=D('0.010'))
    account = replace(ACCOUNT, scope=scope, equity=D('100000.00'),
                      minimum=D('0.0010'), fee_bps=D('0.00'))
    result = assess(account=account)
    assert result.shadow.allowed and result.reservation.quantity == QTY

    changed = assess(account=replace(account, equity=D('100001')))
    assert changed.shadow.allowed and not changed.reservation
    assert 'Funding, minimum or fee changed' in changed.reason


def test_protective_exit_uses_only_reconciled_inventory_and_skips_entry_checks():
    case = held(bid='98', ask='98.01')
    case = replace(case, market=replace(case.market, current=None, bars=()))
    at = case.market.at
    position = Holding('SPY', D(1), D(98), D(100), D('98.01'), D('0.3'))
    account = replace(ACCOUNT, known_at=at, observed_at=at, holdings=(position,), halted=True,
                      latched=True, cash=ZERO, fee_bps=None)
    result = assess(case=case, account=account, quantity=D('0.3'), ceiling=None, plans=())
    assert result.shadow.allowed and result.reservation.side == 'sell'
    assert result.reservation.quantity == D('0.3') and result.reservation.bound is None
    assert not assess(case=case, account=account, quantity=D('0.301')).reservation
    assert not assess(case=case, account=replace(account, holdings=())).reservation
    assert not assess(case=case, account=replace(account, tradable=False)).reservation
    assert not assess(case=case, account=replace(account, session_open=False)).reservation
    pending = replace(PENDING, symbol='SPY', ask=position.ask, side='sell', quantity=D('0.1'))
    assert not assess(case=case, account=replace(account, working=(pending,)), quantity=D('0.3')).reservation


@pytest.fixture
def held_spy():
    case = held(bid='98', ask='98.01')
    at = case.market.at
    position = holding('SPY', value='98', sleeve='0.3')
    return case, replace(ACCOUNT, observed_at=at, known_at=at, holdings=(position,))


@pytest.mark.parametrize('symbol,matching', [
    *((symbol, True) for symbol in SPY_SYMBOLS),
    ('BTC', False), ('BTC/USD', False), ('IWM', False),
])
@pytest.mark.parametrize('side', ['buy', 'sell'])
def test_exit_waits_for_working_orders_matching_the_simulator_instrument(held_spy, symbol, matching, side):
    case, account = held_spy
    quantity = D('0.1')
    pending = replace(PENDING, symbol=symbol, side=side, quantity=quantity)
    readback = replace(account, working=(pending,))
    book = ReservationBook()
    result = assess(book, case=case, account=readback, quantity=quantity)
    assert result.shadow.allowed and result.shadow.quantity == quantity
    if matching:
        assert result.reason == 'Working order for this instrument' and result.reservation is None
        assert assess(book, case=case, account=readback, quantity=quantity) == result
    else:
        assert result.reservation.side == 'sell' and result.reservation.quantity == quantity


@pytest.mark.parametrize('symbol', SPY_SYMBOLS)
def test_exit_preserves_server_veto_when_working_sell_consumes_the_sleeve(held_spy, symbol):
    case, account = held_spy
    pending = replace(PENDING, symbol=symbol, side='sell', quantity=D('0.3'))
    result = assess(case=case, account=replace(account, working=(pending,)), quantity=D('0.1'))
    assert not result.shadow.allowed and result.reservation is None
    assert result.reason == result.shadow.reason == 'No unreserved position quantity to sell'


@pytest.mark.parametrize('exposure', [
    dict(holdings=(holding('BTC'),)),
    dict(working=(replace(PENDING, symbol='BTC'),)),
], ids=['holding', 'working-order'])
def test_unrelated_non_etf_exposure_blocks_entries_but_allows_protective_exits(exposure):
    account = replace(ACCOUNT, **exposure)
    assert not assess(account=account).reservation

    case = held(bid='98', ask='98.01')
    at = case.market.at
    quantity = D('0.3')
    position = Holding('SPY', D(1), D(98), D(100), D('98.01'), quantity)
    account = replace(account, observed_at=at, known_at=at, holdings=(position, *account.holdings))
    result = assess(case=case, account=account, quantity=quantity, ceiling=None, plans=())
    assert result.shadow.allowed and result.reservation.side == 'sell'
    assert result.reservation.quantity == quantity


def test_fresh_exit_uses_current_bid_independently_of_entry_exposure_marks():
    case = held(bid='98', ask='98.01')
    at = case.market.at
    older = holding('SPY', sleeve='0.3')
    unrelated = replace(holding('QQQ'), ask=None)
    order = replace(PENDING, ask=None, limit=None)
    account = replace(ACCOUNT, observed_at=at-S, known_at=at-S, holdings=(older, unrelated),
                      working=(order,))
    slices = [assess(case=case, account=account, quantity=D(qty), ceiling=None, plans=()).reservation
              for qty in ('0.1', '0.2')]
    assert all(r.side == 'sell' and r.limit == D('97.91') for r in slices)
    assert slices[0].identifier != slices[1].identifier
    assert not assess(account=replace(ACCOUNT, working=(order,))).reservation


def test_retry_cannot_shrink_the_budget_or_change_the_rate_after_a_veto():
    equity = D(100400)
    account = replace(ACCOUNT, equity=equity, day_equity=equity, highwater=equity)
    case = replace(request('0.81'), terms=replace(TERMS, equity=equity))
    book = ReservationBook()
    initial = replace(CEILING, max_requests=100)
    for ceiling, plan in ((initial, METERED), (CEILING, METERED), (initial, FREE)):
        result = assess(book, case=case, account=account, quantity=D(1), ceiling=ceiling, plans=(plan,))
        assert result.shadow.allowed and not result.reservation
    assert assess(case=case, account=account, quantity=D(1), plans=(METERED,)).reservation


@pytest.mark.parametrize('plans, changed', [
    ((METERED,), True), ((FREE,), False), ((replace(FREE, rates=()),), False), ((), False),
], ids=['changed-price', 'same-price', 'invalid-initial-price', 'unpriced'])
def test_simulator_veto_preserves_valid_cost_registration_for_a_smaller_retry(plans, changed):
    book = ReservationBook()
    initial = assess(book, quantity=D('0.998'), plans=plans)
    assert not initial.shadow.allowed and initial.reason == initial.shadow.reason
    assert 'Strategy unprotected' in initial.reason
    assert not initial.reservation

    retry = assess(book)
    assert retry.shadow.allowed
    if changed:
        assert not retry.reservation and retry.reason == 'Changed cost registration'
        assert assess().reservation.quantity == QTY
    else:
        assert retry.reservation.quantity == QTY


@pytest.mark.parametrize('missing', ['cash', 'equity', 'day_equity', 'highwater'])
@pytest.mark.parametrize('plan', [
    pytest.param(METERED, id='metered'),
    pytest.param(FREE, id='free'),
    pytest.param(replace(FREE, rates=()), id='invalid-price'),
])
def test_interrupted_simulator_comparison_preserves_valid_cost_registration(missing, plan):
    book = ReservationBook()
    initial = assess(book, account=replace(ACCOUNT, **{missing: None}), plans=(plan,))
    assert initial.reason == 'Invalid risk inputs' and initial.reservation is None

    retry = assess(book)
    assert retry.shadow.allowed
    if plan is METERED:
        assert retry.reason == 'Changed cost registration' and retry.reservation is None
        same_price = assess(book, plans=(METERED,))
        assert same_price.shadow.allowed and same_price.reservation is None
        assert same_price.reason == 'Incremental cost exceeds reward or stress budget'
    else:
        assert retry.reservation.quantity == QTY


def second_instrument():
    """Replay the same breakout for QQQ with independent instrument identities."""
    market = request().market
    original = {w.manifest.identity.instrument: w for w in market.current.inputs}
    args = slot()
    registrations = market.current.registrations
    manifests = [replace(m, identity=next(c.identity for c in registrations if c.case_id == m.case_id))
                 for m in args['manifests']]

    def read(manifest):
        symbol = manifest.identity.instrument
        if symbol != 'QQQ':
            return original[symbol]
        rows = tuple(replace(r, instrument=symbol, source_id='second.' + r.source_id)
                     for r in original['SPY'].records)
        return replace(original[symbol], records=rows)

    replay = replay_slot(**(args | dict(book=SCOPE.book, registrations=registrations,
                                        manifests=manifests, read=read)))
    records, = (w.records for w in replay.inputs if w.manifest.identity.instrument == 'QQQ')
    quote, = (r for r in records if type(r) is Quote)
    bars = tuple(r for r in records if type(r) is Bar and r.event_at.date() == NOW.date())
    return replace(market, scope=replace(SCOPE, symbol='QQQ'), current=replay, quote=quote, bars=bars)


def test_unconfirmed_reservation_blocks_new_buys_but_another_symbols_exit_survives():
    market = second_instrument()
    entry = replace(request(), market=market)
    planned = decide(entry)
    at = NOW+10*S
    book = ReservationBook()
    first = assess(book, case=request(at=at)).reservation
    assert first.side == 'buy'
    later = replace(entry, market=observed(market, at))
    account = replace(ACCOUNT, scope=market.scope, observed_at=at, known_at=at)
    denied = book.assess(later, decide(later), cutoff=at, quantity=QTY, account=account,
                         ceiling=replace(CEILING, scope=replace(DAILY, book=market.scope)), plans=(FREE,))
    assert denied.shadow.allowed and not denied.reservation and book.reservations == (first,)
    confirmed = replace(bought(planned.plan, NOW+S), scope=market.scope)
    drop = replace(observed(market, at, '98', '98.01'), current=None, bars=())
    closing = replace(entry, market=drop, entries_halted=True, terms=None, fills=(confirmed,))
    readback = replace(account, holdings=(holding('QQQ', sleeve='0.1'),), halted=True, latched=True)
    result = book.assess(closing, decide(closing), cutoff=at, quantity=D('0.1'), account=readback)
    assert result.reservation.side == 'sell' and book.reservations == (first, result.reservation)

"""Synthetic P10 market windows through Strategy, Risk, Execution and Accounting."""
from dataclasses import replace
from decimal import Decimal as D

import pytest

from backend.engines.accounting import trades
from backend.engines.execution.checks import Frame
from backend.engines.execution.replay import ExecutionReplay
from backend.engines.risk.reservations import Holding, Terminal, Working
from backend.engines.strategy.intraday import decide
from backend.engines.strategy.inventory import position
from test_intraday_risk import ACCOUNT, CEILING, FREE, METERED, PENDING, second_instrument
from test_intraday_strategy import NOW, S, SCOPE, TERMS, held, observed, request, window

CAPITAL = D('300000')
ENTRY = replace(ACCOUNT, equity=CAPITAL, highwater=CAPITAL, day_equity=CAPITAL)
BUY = Frame(replace(request(), terms=replace(TERMS, equity=CAPITAL)), ENTRY, CEILING, (FREE,))
STOP = replace(held(bid='98', ask='98.01'), entries_halted=True, terms=None)
EXIT_AT = STOP.market.at
POSITION = Holding('SPY', D('0.3'), D('29.4'), D(30), D('98.01'), D('0.3'))
SELL = Frame(replace(STOP, market=replace(STOP.market, current=None, bars=())),
             replace(ACCOUNT, observed_at=EXIT_AT, known_at=EXIT_AT, halted=True, latched=True,
                     holdings=(POSITION,), fee_bps=None))


def reserve(frame=BUY, quantity='2', book=None):
    book = book or ExecutionReplay()
    result = book.reserve(frame, decide(frame.request), D(quantity))
    assert result.reservation, result.reason
    return book, result.reservation


def seen(frame, at, *, order=None, bid='99.98', ask='99.99', bids='5', asks='5',
         matched='0', status=None, confirmed=()):
    market = observed(frame.request.market, at, bid, ask)
    quote = replace(market.quote, bid_size=bids, ask_size=asks)
    req = replace(frame.request, market=replace(market, quote=quote),
                  fills=frame.request.fills + confirmed, pending_order=bool(order))
    account = replace(frame.account, observed_at=at, known_at=at)
    if order:
        units = D(matched)
        state = status or ('partially_filled' if units else 'new')
        own = Working(order.identifier, market.scope.symbol, order.side, order.quantity - units,
                      order.limit, D(ask), 'intraday', state)
        account = replace(account, working=(own,))
        if units and order.side == 'buy':
            spent = units * order.limit
            holding = Holding(market.scope.symbol, units, spent, spent, D(ask), units)
            account = replace(account, holdings=account.holdings + (holding,), cash=account.cash - spent)
        if units and order.side == 'sell':
            left = POSITION.quantity - units
            account = replace(account, holdings=(replace(POSITION, quantity=left, intraday=left),))
    return replace(frame, request=req, account=account)


def sent(frame=BUY, quantity='2'):
    book, order = reserve(frame, quantity)
    market = frame.request.market
    receipt = book.dispatch(order.identifier, seen(frame, market.at + S,
                            bid=market.quote.bid, ask=market.quote.ask))
    assert receipt.phase == 'working', receipt.reason
    return book, order


def statement(opening, deliveries, cutoff):
    start = trades.Event(SCOPE, 'Accounting', 'open', 'open', 'original', NOW, NOW, opening)
    result, = trades.trade_statements((trades.Delivery('initial', start), *deliveries), cutoff=cutoff)
    return result


def test_partial_entry_matches_once_per_later_quote_and_releases_only_on_final_readback():
    book, order = sent()
    key = order.identifier
    assert order.limit == D('99.99')
    flat = trades.Opening(D(0), None)
    first = book.match(key, seen(BUY, NOW + 2*S, order=order, asks='1.0005'))
    assert first.match and first.match.quantity == first.remaining == 1, first.reason
    assert not first.deliveries and not first.confirmed
    at = NOW + 3*S
    evidence = seen(BUY, at, order=order, matched='1', asks='1.0005')
    quote = replace(first.match.quote, source_id='repeat', received_at=at, usable_at=at)
    redelivery = replace(evidence, request=replace(evidence.request,
                         market=replace(evidence.request.market, quote=quote)))
    repeat = book.match(key, redelivery)
    assert not repeat.match and repeat.remaining == 1 and repeat.reason == 'Need a later quote'
    reported = book.confirm(key, first.match.identifier, at=at)
    assert reported.confirmed[0].plan == order.proposal.plan
    assert len(book.confirm(key, first.match.identifier, at=at).deliveries) == 2
    assert statement(flat, reported.deliveries, at-S).open_quantity == 0
    assert statement(flat, reported.deliveries, at).cash_change_usd == D('-99.99')
    final = book.match(key, seen(BUY, at+S, order=order, matched='1', confirmed=reported.confirmed,
                                 bid='99.96', ask='99.97'))
    assert final.phase == 'matched' and final.remaining == 0, final.reason
    assert final.match.price == order.limit
    assert book.reservations == (order,)
    book.acknowledge(Terminal(key, 'filled', at+2*S, D(2)))
    position_at_end = Holding('SPY', D(2), D(199), D('199.98'), D(100), D(2))
    readback = replace(ENTRY, observed_at=at+2*S, known_at=at+2*S,
                       holdings=(position_at_end,), cash=ENTRY.cash-D('199.98'))
    with pytest.raises(ValueError):
        book.reconcile(key, account=readback, at=at+2*S)
    late = book.confirm(key, final.match.identifier, at=at+3*S)
    assert late.confirmed[-1].plan == reported.confirmed[0].plan
    assert position(SCOPE, late.confirmed, at+3*S).opened_at == first.match.at
    assert statement(flat, late.deliveries*2, at+3*S).cash_change_usd == D('-199.98')
    for bad in (replace(readback, holdings=()), replace(readback, observed_at=at),
                replace(readback, working=evidence.account.working)):
        with pytest.raises(ValueError):
            book.reconcile(key, account=bad, at=at+3*S)
        assert book.reservations == (order,)
    assert book.reconcile(key, account=readback, at=at+3*S).phase == 'reconciled'
    assert not book.reservations and first.remaining == 1 and not first.confirmed
    stale = seen(BUY, at+4*S)
    assert not book.reserve(stale, decide(stale.request), D(1)).reservation


@pytest.mark.parametrize('when', ['dispatch', 'match'])
@pytest.mark.parametrize('fault', [
    'not-current', 'replaced', 'expired', 'fresh-plan-below-original-stop', 'closed',
    'wrong-units', 'stale-quote', 'stale-account', 'size-change', 'missing-order-evidence',
    'foreign-order', 'entry-halt', 'risk-halt', 'cost-change', 'changed-history',
])
def test_entry_rechecks_each_checkpoint_and_cannot_resume_after_invalidation(when, fault):
    dispatch = when == 'dispatch'
    book, order = reserve() if dispatch else sent()
    key = order.identifier
    at = NOW + 2*S
    if fault == 'expired':
        at = order.proposal.plan.expires_at
    if fault == 'replaced':
        at = window(later=True).at
    frame = seen(BUY, at, order=None if dispatch else order)
    req, account = frame.request, frame.account
    market = req.market
    if fault == 'not-current':
        market = replace(market, current=None)
    elif fault == 'replaced':
        market = observed(window(later=True), at, '99.98', '99.99')
        new = decide(replace(req, market=market, pending_order=False))
        assert new.action == 'buy_candidate' and new.plan.watchlist != order.proposal.plan.watchlist
    elif fault == 'fresh-plan-below-original-stop':
        market = observed(market, at, '98.79', '98.80')
        account = replace(account, working=tuple(replace(w, ask=D('98.80')) for w in account.working))
        assert decide(replace(req, market=market, pending_order=False)).action == 'buy_candidate'
    elif fault == 'closed':
        market = replace(market, clock=replace(market.clock, is_open=False))
    elif fault == 'wrong-units':
        market = replace(market, quote=replace(market.quote, size_unit='lots'))
    elif fault == 'stale-quote':
        market = replace(market, at=at+16*S)
        account = replace(account, observed_at=market.at, known_at=market.at)
    elif fault == 'stale-account':
        account = replace(account, observed_at=at-16*S)
    elif fault == 'size-change':
        account = replace(account, minimum=D(3))
    elif fault == 'missing-order-evidence':
        req = replace(req, pending_order=None)
    elif fault == 'foreign-order':
        other = replace(PENDING, symbol='SPY', ask=D('99.99'))
        account = replace(account, working=account.working + (other,))
    elif fault == 'entry-halt':
        req = replace(req, entries_halted=True)
    elif fault == 'risk-halt':
        account = replace(account, halted=True)
    elif fault == 'cost-change':
        frame = replace(frame, plans=(METERED,))
    elif fault == 'changed-history':
        req = replace(req, fills=STOP.fills)
    stage = book.dispatch if dispatch else book.match
    result = stage(key, replace(frame, request=replace(req, market=market), account=account))
    assert result.phase == 'cancel_pending' and not result.match and not result.deliveries
    assert book.reservations == (order,)
    if fault == 'replaced':
        assert result.reason == 'Watchlist version changed'
    if fault == 'fresh-plan-below-original-stop':
        assert result.reason == 'Original entry terms, stop or expiry failed'
    if fault == 'risk-halt':
        assert result.reason == 'New entries are halted'
    with pytest.raises(ValueError):
        book.match(key, seen(BUY, market.at+S, order=order, status='pending_cancel'))


def test_no_price_from_the_signal_or_dispatch_and_no_depth_reuse_under_a_new_timestamp():
    book, order = reserve()
    key = order.identifier
    dispatch = seen(BUY, NOW+S)
    assert book.dispatch(key, dispatch).phase == 'working'
    same = seen(BUY, NOW+S, order=order)
    assert book.match(key, same).reason == 'Need a later quote'
    outside = seen(BUY, NOW+2*S, order=order, bid='99.99', ask='100')
    nonfill = book.match(key, outside)
    assert nonfill.reason == 'Outside limit' and nonfill.remaining == order.quantity
    later = seen(BUY, NOW+3*S, order=order)
    recycled = replace(later.request.market.quote, source_id=outside.request.market.quote.source_id)
    market = replace(later.request.market, quote=recycled)
    blocked = book.match(key, replace(later, request=replace(later.request, market=market)))
    assert not blocked.match and blocked.reason == 'Conflicting quote identity'
    assert book.reservations == (order,)


def test_cancel_in_flight_can_race_a_fill_but_no_timeout_or_receipt_alone_releases():
    book, order = sent()
    key = order.identifier
    assert book.cancel(key, at=NOW+2*S).phase == 'cancel_pending'
    crossing = seen(BUY, NOW+3*S, order=order, status='pending_cancel', asks='1')
    late = book.match(key, crossing)
    assert late.phase == 'cancel_pending' and late.remaining == late.match.quantity == 1
    at = NOW+4*S
    with pytest.raises(ValueError):
        book.acknowledge(Terminal(key, 'cancelled', at, D(0)))
    book.acknowledge(Terminal(key, 'cancelled', at, D(1)))
    with pytest.raises(ValueError):
        book.match(key, seen(BUY, at+S, order=order, matched='1', status='pending_cancel'))
    holding = Holding('SPY', D(1), D(99), order.limit, D('99.98'), D(1))
    readback = replace(ENTRY, holdings=(holding,), cash=ENTRY.cash-order.limit,
                       observed_at=at, known_at=at)
    with pytest.raises(ValueError):
        book.reconcile(key, account=readback, at=at+S)
    assert book.reservations == (order,)
    with pytest.raises(ValueError):
        book.confirm(key, 'invented', at=at+S)
    delta = book.confirm(key, late.match.identifier, at=at+2*S)
    assert delta.confirmed[0].at == NOW+3*S and delta.confirmed[0].known_at == at+2*S
    book.reconcile(key, account=readback, at=at+2*S)
    assert not book.reservations
    assert book.confirm(key, late.match.identifier, at=at+3*S).deliveries == delta.deliveries


def test_removed_halted_exit_with_unknown_fee_survives_partials_and_cools_down_from_reconciliation():
    book, order = sent(SELL, '0.3')
    key = order.identifier
    assert order.limit == D('97.91')
    first = book.match(key, seen(SELL, EXIT_AT+2*S, order=order, bid='98', ask='98.01',
                                 bids='0.1019', asks=0))
    assert first.match.quantity == D('0.101') and first.remaining == D('0.199')
    final = book.match(key, seen(SELL, EXIT_AT+3*S, order=order, bid='97.91', ask='97.92',
                                 matched='0.101'))
    assert final.match.quantity == D('0.199') and final.remaining == 0
    at = EXIT_AT+4*S
    assert not book.confirm(key, final.match.identifier, at=at).confirmed
    both = book.confirm(key, first.match.identifier, at=at+S)
    ledger = statement(trades.Opening(D('0.3'), D(100)), both.deliveries, at+S)
    assert ledger.open_quantity == 0 and ledger.fees.status == 'unknown'
    assert ledger.cash_change_usd is None and ledger.trading_net_usd is None
    assert book.reservations == (order,)
    book.acknowledge(Terminal(key, 'filled', at+2*S, order.quantity))
    closed = at+4*S
    readback = replace(SELL.account, observed_at=closed, known_at=closed, holdings=())
    settled = book.reconcile(key, account=readback, at=closed)
    fills = SELL.request.fills + settled.confirmed
    assert position(SCOPE, fills, closed).flat_at == closed
    assert not book.reservations
    for elapsed, admitted in [(299, False), (300, True)]:
        when = closed + elapsed*S
        market = observed(window(later=True), when)
        req = replace(BUY.request, market=market, fills=fills)
        entry = replace(BUY, request=req, account=replace(ENTRY, observed_at=when, known_at=when))
        assert bool(book.reserve(entry, decide(req), D(1)).reservation) == admitted


@pytest.mark.parametrize('stage', ['dispatch', 'match'])
@pytest.mark.parametrize('problem', ['oversell', 'alias', 'disconnected', 'closed', 'invalid-depth'])
def test_exit_still_honors_execution_safeguards(stage, problem):
    dispatch = stage == 'dispatch'
    book, order = reserve(SELL, '0.3') if dispatch else sent(SELL, '0.3')
    frame = seen(SELL, EXIT_AT+2*S, order=None if dispatch else order, bid='98', ask='98.01')
    account = frame.account
    if problem == 'oversell':
        account = replace(account, holdings=(replace(POSITION, intraday=D('0.2')),))
    elif problem == 'alias':
        account = replace(account, working=account.working+(replace(PENDING, symbol='SPY/'),))
    elif problem == 'disconnected':
        account = replace(account, connected=False)
    elif problem == 'closed':
        account = replace(account, session_open=False)
    else:
        quote = replace(frame.request.market.quote, size_unit=None)
        frame = replace(frame, request=replace(frame.request, market=replace(frame.request.market, quote=quote)))
    action = book.dispatch if dispatch else book.match
    update = action(order.identifier, replace(frame, account=account))
    assert update.phase == 'cancel_pending' and not update.match and not update.deliveries
    assert book.reservations == (order,)


def test_exit_gap_never_fills_through_limit_and_retry_requires_a_new_observation():
    book, order = sent(SELL, '0.3')
    key = order.identifier
    at = EXIT_AT+2*S
    gap = seen(SELL, at, order=order, bid='97.90', ask='97.91')
    result = book.match(key, gap)
    assert result.phase == 'cancel_pending' and result.reason == 'Outside limit'
    assert not result.match and result.remaining == order.quantity
    retry = seen(SELL, at+S, bid='97.90', ask='97.91')
    assert not book.reserve(retry, decide(retry.request), order.quantity).reservation
    book.acknowledge(Terminal(key, 'cancelled', at+2*S, D(0)))
    current = replace(SELL.account, observed_at=at+2*S, known_at=at+2*S)
    book.reconcile(key, account=current, at=at+2*S)
    fresh = seen(SELL, at+3*S, bid='97.90', ask='97.91')
    old = replace(fresh, account=retry.account)
    assert not book.reserve(old, decide(old.request), D('0.3')).reservation
    new = book.reserve(fresh, decide(fresh.request), D('0.3')).reservation
    assert new.identifier != key and new.limit < order.limit


def test_exact_fee_is_recorded_once_and_changes_cash_without_recharging_the_spread():
    terms = replace(BUY.request.terms, fee_bps=D(2))
    frame = replace(BUY, request=replace(request('1.00'), terms=terms),
                    account=replace(ENTRY, fee_bps=D(2)))
    book, order = sent(frame, '1')
    receipt = book.match(order.identifier, seen(frame, NOW+2*S, order=order))
    final = book.confirm(order.identifier, receipt.match.identifier, at=NOW+3*S)
    result = statement(trades.Opening(D(0), None), final.deliveries * 2, NOW+3*S)
    assert result.fees.additional_cost_usd == D('0.019998')
    assert result.cash_change_usd == D('-100.009998')
    assert result.open_quantity == 1 and result.open_basis_usd == D('99.99')


@pytest.mark.parametrize('stage', ['dispatch', 'match'])
def test_a_second_entry_cannot_spend_a_settled_purchase_or_drop_its_exposure(stage):
    book, order = sent(quantity='1')
    fill = book.match(order.identifier, seen(BUY, NOW+2*S, order=order)).match
    at = NOW + 3*S
    book.confirm(order.identifier, fill.identifier, at=at)
    book.acknowledge(Terminal(order.identifier, 'filled', at, D(1)))
    holding = Holding('SPY', D(1), order.limit, order.limit, order.limit, D(1))
    lagging = replace(ENTRY, observed_at=at, known_at=at, holdings=(holding,))
    # A quantity reconciliation permits a protective exit. The stale cash
    # figure cannot increase buying power for another instrument.
    book.reconcile(order.identifier, account=lagging, at=at)
    market = second_instrument()
    case = replace(BUY.request, market=observed(market, at+S),
                   terms=replace(BUY.request.terms, cash_cap=D(90000)))
    account = replace(lagging, scope=market.scope, observed_at=at+S, known_at=at+S)
    ceiling = replace(CEILING, scope=replace(CEILING.scope, book=market.scope))
    denied = book.reserve(Frame(case, account, ceiling, (FREE,)), decide(case), D(1))
    assert not denied.reservation and denied.reason == 'Cash exceeds reconciled funds'
    frame = Frame(case, replace(account, cash=ENTRY.cash-order.limit), ceiling, (FREE,))
    _, other = reserve(frame, '1', book)
    if stage == 'match':
        assert book.dispatch(other.identifier, seen(frame, at+2*S)).phase == 'working'
    current = seen(frame, at+3*S, order=other if stage == 'match' else None)
    action = book.dispatch if stage == 'dispatch' else book.match
    dropped = action(other.identifier, replace(current, account=replace(current.account, holdings=())))
    assert not dropped.match and dropped.phase == 'cancel_pending'
    assert book.reservations == (other,)


def test_a_later_timestamp_does_not_replenish_used_shares_and_a_hidden_loss_stops_entry():
    book, order = sent()
    key = order.identifier
    first = book.match(key, seen(BUY, NOW+2*S, order=order, asks='1'))
    assert first.match.quantity == 1
    same = seen(BUY, NOW+3*S, order=order, asks='1', matched='1')
    waiting = book.match(key, same)
    assert waiting.reason == 'Insufficient executable depth' and not waiting.match
    larger = seen(BUY, NOW+4*S, order=order, asks='2', matched='1')
    marked = replace(larger.account.holdings[0], market_value=D('99.98'))
    inconsistent = replace(larger.account, holdings=(marked,))
    denied = book.match(key, replace(larger, account=inconsistent))
    assert denied.phase == 'cancel_pending' and not denied.match and denied.remaining == 1


def test_delayed_venue_cancel_preserves_event_time_without_backdating_knowledge():
    book, order = sent()
    key = order.identifier
    matched = book.match(key, seen(BUY, NOW+2*S, order=order, asks='1'))
    report = Terminal(key, 'cancelled', NOW+3*S, D(1))
    book.confirm(key, matched.match.identifier, at=NOW+4*S)
    with pytest.raises(ValueError):
        book.acknowledge(replace(report, at=NOW+S), at=NOW+4*S)
    update = book.acknowledge(report, at=NOW+5*S)
    assert update.terminal == report and update.at == NOW+5*S
    assert book.acknowledge(report, at=NOW+6*S).phase == 'terminal'
    assert book.reservations == (order,)
    with pytest.raises(ValueError):
        book.match(key, seen(BUY, NOW+7*S, order=order, matched='1'))

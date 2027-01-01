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
            debit = spent + spent * account.fee_bps / 10000
            value = units * D(ask)
            holding = Holding(market.scope.symbol, units, value, spent, D(ask), units)
            account = replace(account, holdings=account.holdings + (holding,),
                              cash=account.cash - debit, equity=account.equity - debit + value)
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
    opening_cash = D(120)
    frame = replace(SELL, account=replace(SELL.account, cash=opening_cash))
    book, order = sent(frame, '0.3')
    key = order.identifier
    assert order.limit == D('97.91')
    first = book.match(key, seen(frame, EXIT_AT+2*S, order=order, bid='98', ask='98.01',
                                 bids='0.1019', asks=0))
    assert first.match.quantity == D('0.101') and first.remaining == D('0.199')
    final = book.match(key, seen(frame, EXIT_AT+3*S, order=order, bid='97.91', ask='97.92',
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
    cash = opening_cash + order.quantity * order.limit - D('0.01')
    readback = replace(frame.account, observed_at=closed, known_at=closed, holdings=(), cash=cash)
    alias = replace(POSITION, symbol='SPY/')
    for holdings, reason in [
        ((alias,), 'Unreconciled fills or inventory'),
        ((replace(POSITION, intraday=D(0)), alias), 'Ambiguous settlement holdings'),
    ]:
        conflicting = replace(readback, observed_at=closed-S, known_at=closed-S, holdings=holdings)
        with pytest.raises(ValueError, match=reason):
            book.reconcile(key, account=conflicting, at=closed-S)
        assert book.reservations == (order,)
    settled = book.reconcile(key, account=readback, at=closed)
    fills = SELL.request.fills + settled.confirmed
    assert position(SCOPE, fills, closed).flat_at == closed
    assert not book.reservations
    terms = replace(BUY.request.terms, cash_cap=opening_cash)
    entry = replace(BUY, request=replace(BUY.request, market=window(later=True), fills=fills, terms=terms),
                    account=replace(ENTRY, cash=cash))
    early = seen(entry, closed+299*S)
    assert not book.reserve(early, decide(early.request), D(1)).reservation
    when = closed+300*S
    current = seen(entry, when, bid='99.98', ask='99.99')
    funded_by_sale = replace(current.request, terms=replace(terms, cash_cap=D(145)))
    denied = book.reserve(replace(current, request=funded_by_sale), decide(funded_by_sale), D('1.3'))
    assert not denied.reservation and denied.reason == 'Insufficient unreserved cash'
    _, buy = reserve(current, '1', book)
    assert book.dispatch(buy.identifier, seen(entry, when+S)).phase == 'working'
    crossing = seen(entry, when+2*S, order=buy, bid='99.97', ask='99.98')
    assert book.match(buy.identifier, crossing).phase == 'matched'


def test_buy_on_lagging_sale_cash_preserves_reconciled_funds_for_the_next_buy():
    opening_cash = D(120)
    sale = replace(SELL, account=replace(SELL.account, cash=opening_cash, fee_bps=D(2)))
    book, order = sent(sale, '0.3')
    sale_match = book.match(order.identifier, seen(sale, EXIT_AT+2*S, order=order,
                                                  bid='98', ask='98.01'))
    assert sale_match.phase == 'matched', sale_match.reason
    sale_fill = sale_match.match
    at = EXIT_AT+3*S
    book.confirm(order.identifier, sale_fill.identifier, at=at)
    book.acknowledge(Terminal(order.identifier, 'filled', at, order.quantity))
    lagging = replace(sale.account, observed_at=at, known_at=at, holdings=())
    settled = book.reconcile(order.identifier, account=lagging, at=at)
    fills = sale.request.fills + settled.confirmed
    proceeds = sale_fill.quantity * sale_fill.price - sale_fill.fee

    market = second_instrument()
    terms = replace(BUY.request.terms, cash_cap=opening_cash)
    ceiling = replace(CEILING, scope=replace(CEILING.scope, book=market.scope))
    other = Frame(replace(BUY.request, market=market, terms=terms),
                  replace(ENTRY, scope=market.scope, cash=opening_cash), ceiling, (FREE,))
    _, buy = reserve(seen(other, at+S, bid='99.99', ask='100'), '1', book)
    assert book.dispatch(buy.identifier, seen(other, at+2*S)).phase == 'working'
    buy_match = book.match(buy.identifier, seen(other, at+3*S, order=buy))
    assert buy_match.phase == 'matched', buy_match.reason
    buy_fill = buy_match.match
    paid = buy_fill.quantity * buy_fill.price + buy_fill.fee
    book.confirm(buy.identifier, buy_fill.identifier, at=at+4*S)
    book.acknowledge(Terminal(buy.identifier, 'filled', at+4*S, buy.quantity))
    holding = Holding(market.scope.symbol, D(1), buy.limit, buy.limit, D('100'), D(1))
    lagging = replace(other.account, observed_at=at+4*S, known_at=at+4*S,
                      cash=opening_cash-paid, holdings=(holding,))
    book.reconcile(buy.identifier, account=lagging, at=at+4*S)

    cash = opening_cash + proceeds - paid
    req = replace(BUY.request, market=window(later=True), fills=fills,
                  terms=replace(terms, cash_cap=D(45)))
    entry = replace(BUY, request=req, account=replace(ENTRY, cash=cash, holdings=(holding,)))
    current = seen(entry, at+300*S)
    excess = replace(current, account=replace(current.account, cash=cash+D('0.01')))
    denied = book.reserve(excess, decide(excess.request), D('0.4'))
    assert not denied.reservation and denied.reason == 'Cash exceeds reconciled funds'
    reserve(current, '0.4', book)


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


@pytest.mark.parametrize('loss_breaker', [False, True], ids=['completes', 'day-loss'])
def test_fee_bearing_partial_uses_current_equity_and_records_each_fee_once(loss_breaker):
    terms = replace(BUY.request.terms, fee_bps=D(2))
    day_equity = D('303030.30') if loss_breaker else CAPITAL
    frame = replace(BUY, request=replace(request('1.00'), terms=terms),
                    account=replace(ENTRY, fee_bps=D(2), day_equity=day_equity))
    book, order = sent(frame, '2')
    key = order.identifier
    receipt = book.match(key, seen(frame, NOW+2*S, order=order, asks='1'))
    assert receipt.match and receipt.match.quantity == receipt.remaining == 1, receipt.reason
    first = book.confirm(key, receipt.match.identifier, at=NOW+3*S)
    outside = seen(frame, NOW+3*S, order=order, matched='1', confirmed=first.confirmed,
                   bid='99.99', ask='100')
    waiting = book.match(key, outside)
    assert not waiting.match and waiting.remaining == 1
    if loss_breaker:
        assert waiting.phase == 'cancel_pending'
        assert waiting.reason == '1% UTC-day equity loss circuit breaker'
        return
    assert waiting.phase == 'working' and waiting.reason == 'Outside limit'
    crossing = seen(frame, NOW+4*S, order=order, matched='1', confirmed=first.confirmed,
                    bid='99.96', ask='99.97', asks='2')
    filled = book.match(key, crossing)
    assert filled.phase == 'matched' and filled.match.quantity == 1, filled.reason
    final = book.confirm(key, filled.match.identifier, at=NOW+5*S)
    result = statement(trades.Opening(D(0), None), final.deliveries * 2, NOW+5*S)
    assert result.fees.additional_cost_usd == D('0.039996')
    assert result.cash_change_usd == D('-200.019996')
    assert result.open_quantity == 2 and result.open_basis_usd == D('199.98')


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


def test_settlement_refuses_an_older_observation_after_a_conflicting_readback():
    book, order = sent()
    key = order.identifier
    book.cancel(key, at=NOW+2*S)
    book.acknowledge(Terminal(key, 'cancelled', NOW+3*S, D(0)))
    working = seen(BUY, NOW+5*S, order=order, status='pending_cancel').account
    with pytest.raises(ValueError, match='Order still working'):
        book.reconcile(key, account=working, at=NOW+5*S)
    assert book.reservations == (order,)
    older = replace(ENTRY, observed_at=NOW+4*S, known_at=NOW+6*S)
    with pytest.raises(ValueError, match='Settlement observation regressed'):
        book.reconcile(key, account=older, at=NOW+6*S)
    assert book.reservations == (order,)
    future = replace(ENTRY, observed_at=NOW+8*S, known_at=NOW+8*S)
    with pytest.raises(ValueError, match='Missing current account'):
        book.reconcile(key, account=future, at=NOW+6*S)
    clean = replace(ENTRY, observed_at=NOW+7*S, known_at=NOW+7*S)
    assert book.reconcile(key, account=clean, at=NOW+7*S).phase == 'reconciled'
    assert not book.reservations


@pytest.mark.parametrize(('refusal', 'reason'), [
    ('missing-watchlist', 'Missing current market replay'),
    ('missing-quote', 'Missing executable quote'),
    ('inventory-mismatch', 'Venue inventory differs from matches'),
    ('stopped-order', 'Order cannot execute in this state'),
    ('before-terminal', 'Awaiting terminal status or outstanding confirmations'),
    ('ambiguous-holdings', 'Ambiguous settlement holdings'),
])
def test_refused_readback_retains_reservation_against_older_settlement(refusal, reason):
    book, order = sent()
    key = order.identifier
    book.cancel(key, at=NOW+2*S)
    terminal = Terminal(key, 'cancelled', NOW+3*S, D(0))
    at = NOW+5*S
    frame = seen(BUY, at, order=order, status='pending_cancel')
    if refusal == 'ambiguous-holdings':
        book.acknowledge(terminal)
        account = replace(frame.account, working=(),
                          holdings=(POSITION, replace(POSITION, symbol='SPY/')))
        with pytest.raises(ValueError, match=reason):
            book.reconcile(key, account=account, at=at)
    elif refusal == 'before-terminal':
        with pytest.raises(ValueError, match=reason):
            book.reconcile(key, account=frame.account, at=at)
    elif refusal == 'stopped-order':
        earlier = seen(BUY, terminal.at, order=order, status='pending_cancel')
        request = replace(earlier.request, market=replace(earlier.request.market, quote=None))
        assert book.match(key, replace(earlier, request=request)).reason == 'Missing executable quote'
        with pytest.raises(ValueError, match=reason):
            book.match(key, frame)
    else:
        if refusal == 'missing-watchlist':
            market = replace(frame.request.market, current=None)
            frame = replace(frame, request=replace(frame.request, market=market))
        elif refusal == 'missing-quote':
            market = replace(frame.request.market, quote=None)
            frame = replace(frame, request=replace(frame.request, market=market))
        else:
            holding = replace(POSITION, ask=D(frame.request.market.quote.ask))
            frame = replace(frame, account=replace(frame.account, holdings=(holding,)))
        update = book.match(key, frame)
        assert update.phase == 'cancel_pending' and update.reason == reason and update.match is None

    cutoff = NOW+6*S
    if refusal != 'ambiguous-holdings':
        book.acknowledge(terminal, at=cutoff)
    older = replace(ENTRY, observed_at=NOW+4*S, known_at=cutoff)
    with pytest.raises(ValueError, match='Settlement observation regressed'):
        book.reconcile(key, account=older, at=cutoff)
    assert book.reservations == (order,)
    fresh = NOW+7*S
    clean = replace(ENTRY, observed_at=fresh, known_at=fresh)
    assert book.reconcile(key, account=clean, at=fresh).phase == 'reconciled'
    assert not book.reservations


@pytest.mark.parametrize('account_changes', [
    pytest.param({'scope': replace(SCOPE, symbol='QQQ')}, id='wrong-scope'),
    pytest.param({'holdings': (None,)}, id='malformed'),
    pytest.param({'connected': False}, id='disconnected'),
    pytest.param({'known_at': NOW+6*S}, id='known-after-cutoff'),
])
def test_untrusted_readback_does_not_block_valid_settlement(account_changes):
    book, order = sent()
    key = order.identifier
    book.cancel(key, at=NOW+2*S)
    book.acknowledge(Terminal(key, 'cancelled', NOW+3*S, D(0)))
    at = NOW+5*S
    account = replace(seen(BUY, at).account, **account_changes)
    with pytest.raises(ValueError):
        book.reconcile(key, account=account, at=at)
    assert book.reservations == (order,)
    cutoff = NOW+6*S
    older = replace(ENTRY, observed_at=NOW+4*S, known_at=cutoff)
    assert book.reconcile(key, account=older, at=cutoff).phase == 'reconciled'
    assert not book.reservations

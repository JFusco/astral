"""P10 to P11, using invented ETF prices and an explicit exchange clock."""
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal as D, localcontext
from functools import lru_cache

import pytest

from backend import risk
from backend.engines.accounting.trades import Scope
from backend.engines.research.market_inputs import replay_slot
from backend.engines.scanner import watchlist as scanner
from backend.engines.strategy.intraday import Request, decide
from backend.engines.strategy.inventory import Confirmed, Terms
from backend.engines.strategy.market import Market
from test_market_inputs import OPEN, S, STEP, T, payload, slot

SCOPE = Scope('study', T.date().isoformat(), 'intraday', 'SPY', 'XTST', 'fixture', 'prices',
              D('0.001'), D('0.01'))
TERMS = Terms(D(100000), D(100000), D(1000), D('0.001'), D(0))
NAMES = {'A': 'SPY', 'B': 'QQQ', 'C': 'IWM'}
NOW = T + 6*S
HOUR = timedelta(hours=1)


def named(identity):
    return replace(identity, instrument=NAMES[identity.instrument])


@lru_cache
def window(width='0.80', *, removed=False, later=False):
    """Preserve the real P10 registration, admission, lineage and ranking path."""
    previous = window(width).current if later else None
    args = slot(T + STEP if later else T, previous)
    originals = {m.case_id: m for m in args['manifests'] if m.part == 'inputs'}
    for key in ('registrations', 'manifests'):
        args[key] = [replace(row, identity=named(row.identity)) for row in args[key]]

    def read(manifest):
        old = payload(originals[manifest.case_id])
        symbol = manifest.identity.instrument
        records = []
        for row in old.records:
            row = replace(row, instrument=symbol)
            if type(row) is scanner.Quote:
                row = replace(row, bid='99.99', ask='100')
            if type(row) is scanner.Bar and row.event_at > OPEN and symbol == 'SPY':
                high = D('99.40') if row.event_at < T else D('99.80') if row.event_at == T else D('100.20')
                row = replace(row, high=str(high), low=str(high - D(width)),
                              open=str(high - D('0.3')), close=str(high - D('0.1')),
                              volume=1 if removed else 300)
            records.append(row)
        universe = replace(old.universe, ids=tuple(NAMES.values()))
        return replace(old, manifest=manifest, records=tuple(records), universe=universe)

    replay = replay_slot(**(args | dict(read=read, book=SCOPE.book)))
    assert not replay.issues
    source, = [w for w in replay.inputs if w.manifest.identity.instrument == SCOPE.symbol]
    bars = tuple(r for r in source.records if type(r) is scanner.Bar and r.event_at > OPEN)
    quote, = [r for r in source.records if type(r) is scanner.Quote]
    return Market(SCOPE, args['decision_at'], source.clock, quote, bars, replay, ())


def request(width='0.80', **changes):
    return Request(replace(window(width), **changes), (), False, False, TERMS)


def observed(market, at, bid='99.99', ask='100'):
    def fresh(row):
        return replace(row, source_id=f'{row.source_id}-{at:%H%M%S%f}',
                       event_at=at, received_at=at, usable_at=at)
    return replace(market, at=at, clock=fresh(market.clock),
                   quote=replace(fresh(market.quote), bid=bid, ask=ask))


def bought(plan, when, qty='0.1', key='fill'):
    return Confirmed(SCOPE, key, when, when, 'buy', D(qty), plan)


def test_exact_cost_boundary_uses_filtered_plan_and_binds_original_inputs():
    below = request('0.79')
    clean = [(D(b.high), D(b.low), D(b.close)) for b in below.market.bars]
    assert risk.price_signal(clean, horizon='intraday')['signal'] == 'entry_candidate'
    blocked = decide(below)
    assert blocked.action == 'wait' and blocked.plan is None
    assert blocked.reason == 'Frozen signal rules have no entry'
    result = decide(request())
    plan = result.plan
    assert result.action == 'buy_candidate' and plan.reward == plan.loss == D('2.30')
    assert (plan.stop, plan.entry, plan.target) == (D('98.80'), 100, D('102.40'))
    assert plan.watchlist == window().current.watchlist.version and plan.planner_version == risk.VERSION
    assert plan.terms == TERMS and plan.scope == SCOPE and plan.as_of == NOW
    larger = decide(request('0.81')).plan
    assert larger.stop == D('98.78') and larger.target == D('102.44') and larger.reward > larger.loss
    assert plan.input_sha256 != larger.input_sha256
    with localcontext() as ctx:
        ctx.prec = 5
        assert decide(request()) == result


@pytest.mark.parametrize('field,value', [
    ('stop_reference', '100'), ('stop_reference', '98.79'), ('target_reference', None),
    ('target_reference', '102.41'), ('target_reference', 'NaN'), ('entry_reference', '100.001'),
    ('input_sha256', 'wrong'), ('version', 'unknown'), ('feed', 'foreign'), ('cost_hurdle_passed', False),
])
def test_no_entry_with_inconsistent_planner_output(monkeypatch, field, value):
    planner = risk.propose

    def bad(**kw):
        result = planner(**kw)
        if value is None:
            result.pop(field)
        else:
            result[field] = value
        return result

    monkeypatch.setattr(risk, 'propose', bad)
    answer = decide(request())
    assert answer.action == 'wait' and answer.plan is None


@pytest.mark.parametrize('fault', [
    'removed', 'no-list', 'wrong-run', 'wrong-book', 'wrong-source', 'changed-bar', 'future-bar',
    'late-quote', 'wrong-feed', 'zero-depth', 'fractional-bid', 'bad-tick', 'before-close', 'stale', 'stale-clock',
    'unverified', 'pending', 'halt', 'flat-unknown', 'member-halt', 'revision', 'no-inventory',
    'invalid-clock', 'expiry', 'missing-terms', 'minimum', 'contradictory-quote',
])
def test_no_entry_without_current_matching_evidence(fault):
    m = window()
    q, b = m.quote, m.bars[-1]
    fresh = observed(m, NOW)
    reason = dict(
        removed=window(removed=True), expiry=observed(m, m.current.watchlist.expires_at),
        stale=replace(m, at=q.event_at+16*S),
        revision=replace(m, invalidations=(replace(b, source_id='revision', replaces=b.source_id),)),
        unverified=replace(m, quote=replace(q, verified=False)),
    )
    markets = {
        **reason, 'no-list': replace(m, current=None),
        'wrong-run': replace(m, current=replace(m.current, run='other')),
        'wrong-book': replace(m, scope=replace(SCOPE, book='wrong')),
        'wrong-source': replace(m, scope=replace(SCOPE, source='wrong')),
        'changed-bar': replace(m, bars=(*m.bars[:-1], replace(b, volume=301))),
        'future-bar': replace(m, bars=(*m.bars[:-1], replace(b, usable_at=NOW+S))),
        'late-quote': replace(m, quote=replace(q, usable_at=NOW+S)),
        'wrong-feed': replace(m, quote=replace(q, feed='uncertain')),
        'zero-depth': replace(fresh, quote=replace(fresh.quote, ask_size=0)),
        'fractional-bid': replace(fresh, quote=replace(fresh.quote, bid_size='0.5')),
        'bad-tick': replace(m, quote=replace(q, ask='100.001')),
        'contradictory-quote': replace(m, quote=replace(q, bid='99.98')),
        'before-close': replace(m, quote=replace(q, event_at=T)),
        'stale-clock': replace(m, clock=replace(m.clock, event_at=OPEN)),
        'invalid-clock': replace(m, clock=replace(m.clock, is_open=False)),
        'no-inventory': replace(m, invalidations=None),
        'member-halt': replace(m, invalidations=(replace(m.current.watchlist.rows[1].status, halted=True),)),
    }
    requests = {
        'pending': replace(request(), pending_order=True), 'halt': replace(request(), entries_halted=True),
        'missing-terms': replace(request(), terms=None), 'flat-unknown': replace(request(), fills=None),
        'minimum': replace(request(), terms=replace(TERMS, minimum=D(100))),
    }
    answer = decide(requests[fault] if fault in requests else replace(request(), market=markets[fault]))
    assert answer.action == 'wait' and answer.plan is None
    if fault == 'removed':
        assert answer.reason == 'Not a current watchlist member'


def test_entry_quote_source_id_must_identify_the_same_sealed_event():
    m = window()
    other_quote, = (item for w in m.current.inputs for item in w.records
                    if type(item) is scanner.Quote and item.instrument == 'QQQ')
    redelivered = replace(m.quote, received_at=NOW, usable_at=NOW, ask=100)
    for market in (replace(m, quote=redelivered), observed(m, NOW)):
        assert decide(replace(request(), market=market)).action == 'buy_candidate'
    for source_id in (m.bars[-1].source_id, other_quote.source_id, m.clock.source_id):
        answer = decide(request(quote=replace(m.quote, source_id=source_id)))
        assert answer.action == 'wait' and answer.plan is None


def held(at=NOW+30*S, bid='99.99', ask='100', *, tied=False):
    entry = decide(request()).plan
    first = bought(entry, NOW+S)
    last = bought(entry, first.at if tied else NOW+5*S, '0.2', 'later')
    m = observed(window(removed=True), at, bid, ask)
    assert SCOPE.symbol not in m.current.watchlist.members
    return Request(m, (last, first, first), False, True, None)


@pytest.mark.parametrize('price,delay,reason,tied', [
    ('98.80', 20*S, 'stop', False), ('102.40', 20*S, 'target', False),
    ('100', HOUR+S, 'holding time', False), ('98.80', 20*S, 'stop', True),
    ('100', HOUR+S, 'holding time', True),
])
def test_exits_survive_removal_unavailable_bars_and_entry_halts(price, delay, reason, tied):
    r = held(NOW+delay, price, price, tied=tied)
    decision = decide(replace(r, market=replace(r.market, bars=(), current=None)))
    assert decision.action == 'sell_candidate' and reason in decision.reason
    assert decision.inventory.opened_at == NOW+S and decision.inventory.quantity == D('0.3')
    assert decision.inventory.plan == r.fills[0].plan and decision.plan is None


@pytest.mark.parametrize('bid_size,ask_size', [
    pytest.param(8, 0, id='empty-ask'), pytest.param('0.5', 5, id='fractional-bid'),
])
def test_held_stop_uses_valid_bid_without_entry_depth_minimum(bid_size, ask_size):
    r = held(bid='98.80', ask='98.81')
    quote = replace(r.market.quote, bid_size=bid_size, ask_size=ask_size)
    answer = decide(replace(r, market=replace(r.market, quote=quote)))
    assert answer.action == 'sell_candidate' and 'stop' in answer.reason


@pytest.mark.parametrize('changes', [
    pytest.param({'event_at': NOW+14*S}, id='stale'),
    pytest.param({'ask': '98.79'}, id='crossed'),
    pytest.param({'feed': 'foreign'}, id='wrong-feed'),
    pytest.param({'ask_size': 'NaN'}, id='invalid-ask-depth'),
    pytest.param({'bid_size': 0}, id='empty-bid'),
    pytest.param({'bid_size': 'NaN'}, id='invalid-bid-depth'),
])
def test_held_stop_waits_for_invalid_quote(changes):
    r = held(bid='98.80', ask='98.81')
    quote = replace(r.market.quote, **changes)
    assert decide(replace(r, market=replace(r.market, quote=quote))).action == 'wait'


def test_intraday_trend_exit_after_removal_does_not_call_the_entry_planner(monkeypatch):
    r = held()
    bars = r.market.bars
    falling = replace(bars[-1], open=99, low=97, high=100, close=98)
    market = replace(r.market, bars=(*bars[:-1], falling))

    def fail(**kw):
        raise ValueError('Planner unavailable')

    monkeypatch.setattr(risk, 'propose', fail)
    assert decide(request()).action == 'wait'
    for current in (market.current, None):
        exit_decision = decide(replace(r, market=replace(market, current=current)))
        assert exit_decision.action == 'sell_candidate' and 'trend' in exit_decision.reason
    for bad in (replace(falling, feed='foreign'), replace(falling, usable_at=market.at+S)):
        assert decide(replace(r, market=replace(market, bars=(*bars[:-1], bad)))).action == 'hold'
    stale = observed(market, T + 601*S)
    assert decide(replace(r, market=stale)).action == 'hold'


def test_partial_confirmations_never_reset_the_clock_or_override_existing_waits():
    just_before = held(NOW + HOUR)
    assert decide(just_before).action == 'hold'
    r = held(NOW + HOUR + S)
    assert decide(r).action == 'sell_candidate'
    assert decide(replace(r, pending_order=True)).action == 'wait'
    assert decide(replace(r, market=replace(r.market, quote=None))).action == 'wait'
    assert decide(replace(r, market=observed(r.market, r.market.clock.session.closes_at))).action == 'wait'
    partial, first, _ = r.fills
    for bad in (replace(first, quantity=D(1)), replace(partial, plan=replace(partial.plan, stop=D(80)))):
        assert decide(replace(r, fills=(first, bad))).action == 'wait'
    sale = Confirmed(SCOPE, 'sale', first.at, first.known_at, 'sell', D('0.05'))
    tied = decide(replace(r, fills=(first, sale, partial)))
    assert tied.action == 'wait' and tied.reason == 'Ambiguous execution order'


def test_reentry_waits_for_confirmation_cooldown_new_slot_and_new_quote():
    plan = decide(request()).plan
    bought_first = bought(plan, NOW+S)
    flat = NOW + 10*S
    sale = Confirmed(SCOPE, 'close', NOW+2*S, flat, 'sell', bought_first.quantity)
    fills = (sale, bought_first)
    at = flat + STEP
    old = observed(window(), at)
    assert scanner.is_member(old.current.watchlist, plan.watchlist, SCOPE.symbol, at)
    assert decide(Request(old, fills, False, False, TERMS)).action == 'wait'
    later = window(later=True)
    for offset, expected in [(-timedelta(microseconds=1), 'wait'), (timedelta(0), 'buy_candidate')]:
        fresh = observed(later, at+offset)
        result = decide(Request(fresh, fills, False, False, TERMS))
        assert result.action == expected
        if result.plan:
            assert result.plan.watchlist != plan.watchlist
            assert result.plan.quote.source_id != plan.quote.source_id
            assert result.inventory.flat_at == flat


def test_one_hour_exit_must_be_possible_before_close_and_the_quote_must_follow_the_bar():
    # A fresh quote does not create room for the frozen holding period at the cutoff.
    m = window()
    at = m.clock.session.closes_at - HOUR
    answer = decide(request(at=at, quote=observed(m, at).quote))
    assert answer.action == 'wait' and 'one-hour' in answer.reason
    assert decide(request(quote=replace(m.quote, event_at=T))).action == 'wait'
    assert decide(request(at=m.quote.event_at + 15*S)).action == 'buy_candidate'
    assert decide(request(at=m.quote.event_at + 15*S + timedelta(microseconds=1))).action == 'wait'

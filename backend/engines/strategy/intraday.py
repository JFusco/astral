"""P11 synthetic intraday decisions. No order, reservation or connection path."""
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from decimal import Context, Decimal, localcontext
from hashlib import sha256
import json

from backend import risk, timing
from backend.engines.accounting.trades import Scope
from backend.engines.scanner.watchlist import Quote
from backend.engines.strategy.inventory import Confirmed, Plan, Position, Terms, position
from backend.engines.strategy.market import (
    Market, closed_bars, current_list, exact, executable, require, validate_scope,
)

VERSION = 'synthetic-strategy-v1'
_BAD_INPUT = (ValueError, TypeError, KeyError, AttributeError, ArithmeticError, IndexError)


@dataclass(frozen=True, slots=True)
class Request:
    market: Market
    fills: tuple[Confirmed, ...]
    pending_order: bool
    entries_halted: bool
    terms: Terms | None


@dataclass(frozen=True, slots=True)
class Decision:
    scope: Scope
    at: datetime
    action: str
    reason: str
    inventory: Position | None
    quote: Quote | None
    plan: Plan | None = None
    producer: str = 'Strategy'
    mode: str = 'synthetic'
    version: str = VERSION
    timing_version: str = timing.VERSION


def _inputs(market, terms, ask, bars):
    scope = market.scope
    require(type(terms) is Terms and exact(terms.equity) and exact(terms.minimum)
            and exact(terms.cash_cap, zero=True) and exact(terms.notional_cap, zero=True)
            and exact(terms.fee_bps, zero=True) and terms.fee_bps <= 200,
            'Missing or invalid planning terms')
    return dict(bars=bars, horizon='intraday', kind='etf', as_of=market.at.isoformat(),
                entry=ask, equity=terms.equity, cash_cap=terms.cash_cap,
                notional_cap=terms.notional_cap, increment=scope.quantity_step,
                minimum=terms.minimum, tick=scope.price_tick, fee_bps=terms.fee_bps)


def _references(market, terms, current, inputs, result):
    scope = market.scope
    canonical = json.dumps(inputs, sort_keys=True, separators=(',', ':'), default=str, allow_nan=False)
    digest = sha256(canonical.encode()).hexdigest()
    require(result['version'] == risk.VERSION and result['input_sha256'] == digest
            and result['execution_enabled'] is False and result['horizon'] == 'intraday'
            and result['as_of'] == inputs['as_of'] and result['symbol'] == scope.symbol
            and result['source'] == scope.source and result['feed'] == scope.feed
            and result['cost_hurdle_passed'] is True and result['signal'] == 'entry_candidate',
            'Inconsistent planner evidence')
    entry, stop, target, quantity, reward, loss, atr = (
        risk.number(result[k]) for k in ('entry_reference', 'stop_reference', 'target_reference',
                                        'quantity', 'net_target_reward_per_unit',
                                        'stress_loss_per_unit', 'atr14_wilder'))
    tick = scope.price_tick
    # The frozen planner rounds the stop price down in a 34-digit context.
    with localcontext(Context(prec=34)):
        expected = risk.floor_step(entry - Decimal('1.5') * atr, tick)
    require(0 < stop < entry < target and entry == inputs['entry'] and stop == expected
            and target == entry + 2 * (entry - stop) and all(not p % tick for p in (stop, entry, target))
            and quantity >= terms.minimum and not quantity % scope.quantity_step
            and reward >= loss > 0, 'Invalid planner references or size')
    plan = Plan(scope, terms, market.at, current.version, current.expires_at, market.quote,
                risk.VERSION, digest, entry, stop, target, quantity, reward, loss)
    return replace(plan, identity=plan.identifier())


def _trend(market):
    try:
        clean = [(b['high'], b['low'], b['close']) for b in closed_bars(market)]
        return risk.price_signal(clean, horizon='intraday')['signal']
    except _BAD_INPUT:
        return 'hold'


def _decide(request, inventory, bid, ask):
    market = request.market
    now = market.at
    plan = expiry = closed = None
    if inventory.quantity:
        signal = _trend(market)
    else:
        require(request.entries_halted is False, 'Entries halted or unknown')
        require(now + timedelta(hours=1) < market.clock.session.closes_at,
                'Insufficient session time for the one-hour exit')
        bars = closed_bars(market)
        current = current_list(market, bars)
        closed = current.slot.cutoff
        require(inventory.flat_at is None or (closed > inventory.flat_at
                and market.quote.source_id != inventory.last_quote_id),
                'Need a new signal bar after confirmed flatness')
        inputs = _inputs(market, request.terms, ask, bars)
        result = risk.propose(**inputs)
        signal = result['signal']
        if signal == 'entry_candidate':
            plan = _references(market, request.terms, current, inputs, result)
        expiry = current.expires_at

    original = inventory.plan
    result = timing.decide(
        as_of=now.isoformat(), horizon='intraday', kind='etf', session_open=True,
        quote=dict(at=market.quote.event_at.isoformat(), bid=bid, ask=ask), signal=signal,
        latest_closed_at=closed.isoformat() if closed else None,
        research_qualified=expiry is not None, research_expires_at=expiry.isoformat() if expiry else None,
        quantity=inventory.quantity, entry_at=inventory.opened_at.isoformat() if original else None,
        stop_price=original.stop if original else None, target_price=original.target if original else None,
        last_exit_at=inventory.flat_at.isoformat() if inventory.flat_at else None,
        pending_order=request.pending_order)
    action = result['action']
    require(result['version'] == timing.VERSION and result['execution_enabled'] is False
            and result['fill_assumed'] is False and result['as_of'] == now.isoformat()
            and (action in ('hold', 'sell_candidate') if original else action == 'wait'
                 or (action == 'buy_candidate' and plan is not None)), 'Inconsistent timing decision')
    reason = 'Current list and cost-filtered breakout' if action == 'buy_candidate' else result['reason']
    return Decision(market.scope, now, action, reason, inventory, market.quote,
                    plan if action == 'buy_candidate' else None)


def decide(request: Request) -> Decision:
    """Read an explicit observation. Never turn incomplete history into a flat account."""
    require(type(request) is Request and type(request.market) is Market, 'Expected a Strategy request')
    market = request.market
    validate_scope(market.scope, market.at)
    inventory = None
    with localcontext(Context(prec=60)):
        try:
            require(request.pending_order is False, 'Existing or uncertain order needs reconciliation')
            inventory = position(market.scope, request.fills, market.at)
            bid, ask = executable(market, held=bool(inventory.quantity))
            return _decide(request, inventory, bid, ask)
        except _BAD_INPUT as error:
            reason = str(error) if type(error) is ValueError else 'Incomplete or invalid evidence'
            return Decision(market.scope, market.at, 'wait', reason, inventory, None)

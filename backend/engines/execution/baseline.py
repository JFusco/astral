"""One hypothetical P15 entry attempt per independent, flat synthetic book."""
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from decimal import Context, Decimal as D, localcontext
from typing import Callable

from backend.engines.accounting import expenses, marginal
from backend.engines.accounting.statement import StatementScope
from backend.engines.execution.checks import Frame
from backend.engines.execution.replay import ExecutionReplay
from backend.engines.risk.reservations import Account, Working
from backend.engines.scanner import watchlist as scan
from backend.engines.strategy.intraday import Request, decide
from backend.engines.strategy.inventory import Terms
from backend.engines.strategy.market import Market, executable
from backend.engines.telemetry import usage

CAPITAL = D('10000')
QUANTITY = D('0.08')
FEE_BPS = D('2')
SECOND = timedelta(seconds=1)


@dataclass(frozen=True, slots=True)
class Tick:
    clock: scan.Clock
    quote: scan.Quote
    invalidations: tuple[scan.Status | scan.Clock | scan.Calendar | scan.Bar, ...]


@dataclass(frozen=True, slots=True)
class Attempt:
    state: str
    reason: str
    plan: str = ''
    reserved: D = D(0)
    dispatched: bool = False
    matched: D | None = None
    limit: D | None = None
    ask: D | None = None
    fee: D | None = None
    version: str = 'synthetic-entry-v1'


def _frame(market, order=None):
    """An invented P14-style opening. No fill has occurred before this frame."""
    scope, at = market.scope, market.at
    start = at.replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + timedelta(days=1)
    book = StatementScope(start.date(), scope, usage.Scope(15, 1, 1), frozenset({1}))
    rate = expenses.Rate('requests', 0, D(0), frozenset(usage.OUTCOMES), frozenset())
    plan = expenses.Plan(1, 1, 1, 1, start.date(), end.date(), 'USD', 100, (rate,), start,
                         expires_at=end + timedelta(days=1))
    ceiling = marginal.Ceiling(book, usage.Counter(1, 1, 1, 1, 'requests'), 2, start, end)
    working = ()
    if order:
        working = (Working(order.identifier, scope.symbol, order.side, order.quantity, order.limit,
                           D(market.quote.ask), scope.book, 'new'),)
    account = Account(scope, at, at, at, scope.quantity_step, FEE_BPS, CAPITAL, CAPITAL,
                      CAPITAL, CAPITAL, (), working, connected=True, active=True,
                      session_open=market.clock.is_open, trading_blocked=False,
                      account_blocked=False, trade_suspended_by_user=False,
                      tradable=True, halted=False, latched=False)
    terms = Terms(CAPITAL, CAPITAL, D(100), account.minimum, FEE_BPS)
    return Frame(Request(market, (), bool(order), False, terms), account, ceiling, (plan,))


def attempt(market: Market, observe: Callable[[datetime], Tick | None]) -> Attempt:
    """Stop at the single registered match opportunity. Never infer cancellation or receipt."""
    with localcontext(Context(prec=80)):
        return _attempt(market, observe)


def _attempt(market, observe):
    first = _frame(market)
    proposal = decide(first.request)
    if proposal.action != 'buy_candidate':
        idle = proposal.reason == 'Frozen signal rules have no entry'
        return Attempt('Idle' if idle else 'Skipped', proposal.reason)
    book = ExecutionReplay()
    result = book.reserve(first, proposal, QUANTITY)
    plan = proposal.plan.identity
    order = result.reservation
    if order is None:
        return Attempt('Skipped', result.reason, plan)

    dispatched = False

    def unresolved(state, reason):
        return Attempt(state, reason, plan, order.quantity, dispatched, limit=order.limit)

    for delay in (1, 2):
        moment = market.at + delay * SECOND
        tick = observe(moment)
        if type(tick) is not Tick or type(tick.quote) is not scan.Quote:
            return unresolved('Unverified', 'Missing execution observation')
        if (type(tick.clock) is not scan.Clock or tick.clock.event_at != moment
                or tick.quote.event_at != moment):
            return unresolved('Unverified', 'Wrong execution instant')
        current = replace(market, at=moment, clock=tick.clock, quote=tick.quote,
                          invalidations=tick.invalidations)
        if tick.quote.size_unit != 'shares' or None in (tick.quote.bid_size, tick.quote.ask_size):
            return unresolved('Unknown depth', 'Share depth unavailable')
        try:
            executable(current, held=False)
        except (ArithmeticError, TypeError, ValueError, AttributeError):
            return unresolved('Unverified', 'Execution quote or clock unavailable')
        if delay == 1:
            sent = book.dispatch(order.identifier, _frame(current))
            if sent.phase != 'working':
                return unresolved('Skipped', sent.reason)
            dispatched = True
        else:
            update = book.match(order.identifier, _frame(current, order))

    if update.match:
        fill = update.match
        return Attempt('Matched', 'Provisional buy, awaiting reconciliation', plan,
                       order.quantity, True, fill.quantity, fill.price, D(tick.quote.ask), fill.fee)
    if update.phase == 'working' and update.reason == 'Outside limit':
        return Attempt('Nonfill', 'Observed ask above the limit', plan, order.quantity,
                       True, D(0), order.limit, D(tick.quote.ask))
    return unresolved('Unverified', update.reason)

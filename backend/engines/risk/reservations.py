"""Pure checks for one synthetic intraday book. No service or order writer."""
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

from backend import risk
from backend.config import SYMBOLS
from backend.engines.accounting import marginal
from backend.engines.accounting.trades import Scope
from backend.engines.strategy import intraday
from backend.engines.strategy.market import closed_bars, exact, require, utc, validate_scope

ZERO = Decimal(0)
VERSION = 'synthetic-risk-v1'


@dataclass(frozen=True, slots=True)
class Holding:
    symbol: str
    quantity: Decimal
    market_value: Decimal
    cost_basis: Decimal
    ask: Decimal | None
    intraday: Decimal  # Remainder is manual inventory.


@dataclass(frozen=True, slots=True)
class Working:
    """The unreleased quantity includes any partial not reflected in holdings."""
    identifier: str
    symbol: str
    side: str
    quantity: Decimal
    limit: Decimal | None
    ask: Decimal | None
    book: str
    status: str


@dataclass(frozen=True, slots=True)
class Account:
    """Complete fictional account readback with marks from one observation."""
    scope: Scope
    observed_at: datetime
    known_at: datetime
    metadata_at: datetime
    minimum: Decimal
    fee_bps: Decimal | None
    equity: Decimal
    cash: Decimal
    day_equity: Decimal
    highwater: Decimal
    holdings: tuple[Holding, ...]
    working: tuple[Working, ...]
    connected: bool
    active: bool
    session_open: bool
    trading_blocked: bool
    account_blocked: bool
    trade_suspended_by_user: bool
    tradable: bool
    halted: bool
    latched: bool


@dataclass(frozen=True, slots=True)
class Shadow:
    allowed: bool
    reason: str
    quantity: Decimal = ZERO
    limit: Decimal = ZERO


@dataclass(frozen=True, slots=True)
class Reservation:
    identifier: str
    proposal: intraday.Decision
    side: str
    quantity: Decimal
    limit: Decimal
    notional: Decimal
    bound: marginal.Bound | None


@dataclass(frozen=True, slots=True)
class Result:
    cutoff: datetime
    reason: str
    shadow: Shadow | None
    reservation: Reservation | None
    version: str = VERSION
    producer: str = 'Risk'
    mode: str = 'synthetic'


def _etf(symbol):
    return type(symbol) is str and symbol in SYMBOLS and SYMBOLS[symbol] == (symbol, 'etf')


def _exposure(account, symbol, ask, *, buying):
    require(type(account.holdings) is tuple and type(account.working) is tuple,
            'Missing exposure inventory')
    quotes = {symbol: ask}
    seen = set()
    held = ZERO
    for row in account.holdings:
        require(type(row) is Holding and type(row.symbol) is str and row.symbol.strip()
                and (not buying or _etf(row.symbol)) and row.symbol not in seen
                and exact(row.quantity) and exact(row.intraday, zero=True)
                and row.intraday <= row.quantity, 'Unreconciled holding')
        if buying:
            require(all(exact(v) for v in (row.ask, row.market_value, row.cost_basis))
                    and quotes.setdefault(row.symbol, row.ask) == row.ask, 'Unpriced holding')
        seen.add(row.symbol)
        if row.symbol == symbol:
            held = row.intraday
    identifiers = set()
    for order in account.working:
        require(type(order) is Working and type(order.symbol) is str and order.symbol.strip()
                and (not buying or _etf(order.symbol)) and order.side in ('buy', 'sell')
                and order.book in ('intraday', 'swing', 'manual')
                and order.status in ('new', 'partially_filled', 'pending_cancel', 'submitting', 'unknown')
                and type(order.identifier) is str and order.identifier.strip()
                and order.identifier not in identifiers and exact(order.quantity),
                'Unreconciled working order')
        if buying:
            require(exact(order.limit) and exact(order.ask)
                    and quotes.setdefault(order.symbol, order.ask) == order.ask, 'Unbounded order')
        identifiers.add(order.identifier)
    return held


def validate(request, proposal, account, cutoff, quantity):
    """Recompute Strategy from independent current records. Never refresh an old proposal."""
    require(type(account) is Account and type(proposal) is intraday.Decision
            and type(request) is intraday.Request and utc(cutoff)
            and request.market.at == cutoff == proposal.at and proposal.scope == account.scope
            and _etf(account.scope.symbol) and account.scope.book == 'intraday',
            'Wrong cutoff, instrument or replay book')
    validate_scope(account.scope, cutoff)
    actual = intraday.decide(request)
    require(actual == proposal and actual.action in ('buy_candidate', 'sell_candidate'),
            'Strategy withheld or changed the proposal')
    held = readback(account, cutoff, quantity, Decimal(actual.quote.ask),
                    buying=actual.action == 'buy_candidate')
    require(held == actual.inventory.quantity, 'Strategy inventory differs from the simulator')
    return actual


def readback(account, cutoff, quantity, ask, *, buying):
    """Check a complete synthetic exposure snapshot at a decision or handoff."""
    require(type(account) is Account and utc(cutoff), 'Missing account readback')
    require(utc(account.observed_at) and utc(account.known_at) and utc(account.metadata_at)
            and account.observed_at <= account.known_at <= cutoff
            and account.metadata_at <= account.known_at
            and all(type(flag) is bool for flag in (
                account.active, account.connected, account.session_open, account.tradable,
                account.trading_blocked, account.account_blocked, account.trade_suspended_by_user,
                account.halted, account.latched))
            and exact(account.minimum) and exact(quantity)
            and not quantity % account.scope.quantity_step, 'Missing current account or quantity evidence')
    return _exposure(account, account.scope.symbol, ask, buying=buying)


def account_observation_time(reserved, account, cutoff):
    """Validate an account for observation ordering without market evidence."""
    require(type(account) is Account and account.scope == reserved.proposal.scope
            and account.connected is True, 'Missing related connected account readback')
    readback(account, cutoff, reserved.quantity, None, buying=False)
    return account.observed_at


def _reproduce(request, decision, account, quantity, notional, equity_adjustment):
    plan = decision.plan
    scope, market, terms = account.scope, request.market, request.terms
    require(terms.equity == account.equity + equity_adjustment and terms.cash_cap <= account.cash
            and terms.minimum == account.minimum and exact(account.fee_bps, zero=True)
            and terms.fee_bps == account.fee_bps, 'Funding, minimum or fee changed')
    # Rerun the frozen calculator using the original input representations.
    # The matching account values can have a different Decimal scale.
    result = risk.propose(
        bars=closed_bars(market), horizon='intraday', kind='etf',
        as_of=decision.at.isoformat(), entry=Decimal(decision.quote.ask), equity=terms.equity,
        cash_cap=terms.cash_cap, notional_cap=terms.notional_cap, increment=market.scope.quantity_step,
        minimum=terms.minimum, tick=market.scope.price_tick, fee_bps=terms.fee_bps)
    require(result['version'] == plan.planner_version == risk.VERSION
            and result['input_sha256'] == plan.input_sha256
            and result['signal'] == 'entry_candidate' and result['cost_hurdle_passed'] is True
            and result['execution_enabled'] is False and result['symbol'] == scope.symbol
            and result['feed'] == scope.feed and result['source'] == scope.source
            and result['as_of'] == decision.at.isoformat() and result['horizon'] == 'intraday'
            and plan.entry == risk.number(result['entry_reference']) == Decimal(decision.quote.ask)
            and plan.stop == risk.number(result['stop_reference'])
            and plan.target == risk.number(result['target_reference'])
            and 0 < plan.stop < plan.entry < plan.target
            and quantity <= plan.quantity == risk.number(result['quantity'])
            and notional <= terms.notional_cap, 'Failed independent plan or size check')
    drag = plan.entry * (2 * account.fee_bps / 10000 + Decimal('0.001'))
    loss = plan.entry - plan.stop + drag + plan.entry * Decimal('0.01')
    reward = plan.target - plan.entry - drag
    require(reward == plan.reward == risk.number(result['net_target_reward_per_unit'])
            and loss == plan.loss == risk.number(result['stress_loss_per_unit'])
            and reward >= loss > 0, 'Failed net reward hurdle')
    return reward * quantity, loss * quantity


def current_cost(decision, ceiling, plans):
    bound = marginal.marginal_bound(ceiling, plans, cutoff=decision.at)
    require(type(bound) is marginal.Bound and bound.producer == 'Accounting'
            and bound.version == marginal.VERSION and bound.mode == 'synthetic'
            and bound.ceiling == ceiling and ceiling.scope.book == decision.scope
            and bound.cutoff == decision.at and type(bound.upper_cents) is int
            and bound.upper_cents >= 0, 'Unbound Accounting evidence')
    return bound


def entry_bound(request, decision, account, quantity, notional, bound, *, equity_adjustment=ZERO):
    """Add conservative checks to the unchanged server vetoes for entries only."""
    require(all(exact(v) for v in (account.equity, account.highwater, account.day_equity))
            and exact(account.cash, zero=True), 'Missing capital or loss marks')
    reward, loss = _reproduce(request, decision, account, quantity, notional, equity_adjustment)
    cost = Decimal(bound.upper_cents) / 100
    budget = account.equity * Decimal('0.001')
    require(reward - cost >= loss + cost and reward - cost > 0 and loss + cost <= budget,
            'Incremental cost exceeds reward or stress budget')

    require(not (account.holdings or account.working)
            or decision.at - account.observed_at <= timedelta(seconds=15), 'Stale exposure marks')
    buffer = max(Decimal('1.003'), 1 + account.fee_bps / 10000)
    pending = sleeve = full = ZERO
    for order in account.working:
        if order.side == 'buy':
            amount = order.quantity * max(order.ask, order.limit)
            pending += amount
            if order.book == 'intraday':
                sleeve += amount
    for h in account.holdings:
        full += max(h.market_value, h.cost_basis, h.quantity * h.ask)
        sleeve += max(h.intraday * h.ask, h.intraday * h.cost_basis / h.quantity,
                      h.intraday * h.market_value / h.quantity)
    require((pending + notional) * buffer + cost <= account.cash, 'Cash including incremental costs')
    require((full + pending + notional) * buffer + cost <= account.equity * Decimal('0.005'),
            'Full-value exposure including incremental costs')
    require((sleeve + notional) * buffer + cost <= budget, 'Intraday exposure including incremental costs')


@dataclass(frozen=True, slots=True)
class Terminal:
    """Final venue total, independent of when individual deltas are confirmed."""
    identifier: str
    status: str
    at: datetime
    quantity: Decimal


def settlement_readback(reserved, terminal, account, cutoff):
    """Validate the venue observation before comparing it with Accounting."""
    from backend.inventory import canonical_symbol

    decision = reserved.proposal
    scope = decision.scope
    require(type(terminal) is Terminal and terminal.identifier == reserved.identifier
            and utc(terminal.at) and utc(cutoff) and decision.at <= terminal.at <= cutoff
            and exact(terminal.quantity, zero=True) and terminal.quantity <= reserved.quantity
            and terminal.status == ('filled' if terminal.quantity == reserved.quantity else 'cancelled'),
            'Missing or inconsistent terminal total')
    require(type(account) is Account and account.scope == scope and account.connected is True
            and utc(account.observed_at) and account.observed_at >= terminal.at
            and cutoff - account.observed_at <= timedelta(seconds=15),
            'Need a current post-terminal readback')
    readback(account, cutoff, reserved.quantity, None, buying=False)
    holdings = tuple(h for h in account.holdings if canonical_symbol(h.symbol) == scope.symbol)
    require(len(holdings) <= 1, 'Ambiguous settlement holdings')
    return holdings[0].intraday if holdings else ZERO


def verify_settlement(reserved, terminal, deliveries, account, cutoff):
    """Require independent inventory and a P04 replay of this order from its opening."""
    from backend.engines.accounting import trades

    decision = reserved.proposal
    scope = decision.scope
    held = settlement_readback(reserved, terminal, account, cutoff)
    require(type(deliveries) is tuple
            and all(type(d) is trades.Delivery and d.event.scope == scope
                    and decision.at < d.event.at <= terminal.at and d.event.known_at <= cutoff
                    and (type(d.event.data) is trades.Fee or
                         (type(d.event.data) is trades.Fill
                          and d.event.data.order_id == reserved.identifier
                          and d.event.data.side == reserved.side
                          and d.event.data.price_usd == reserved.limit))
                    for d in deliveries), 'Unrelated or premature execution evidence')
    key = 'opening-' + reserved.identifier
    opening = trades.Event(scope, 'Accounting', key, key, key, decision.at, decision.at,
                           trades.Opening(decision.inventory.quantity, None))
    statement, = trades.trade_statements((trades.Delivery(key, opening), *deliveries), cutoff=cutoff)
    executed = sum((e.data.quantity for e in statement.inputs if type(e.data) is trades.Fill), ZERO)
    expected = decision.inventory.quantity + (executed if reserved.side == 'buy' else -executed)
    require(executed == terminal.quantity and statement.open_quantity == expected == held,
            'Unreconciled fills or inventory')
    return statement

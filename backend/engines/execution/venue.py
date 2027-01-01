"""The P14 fixture's independent venue readback and cash/share conservation checks."""
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal as D

from backend.engines.accounting import expenses, marginal, trades
from backend.engines.accounting.statement import StatementScope
from backend.engines.execution.checks import Frame
from backend.engines.research.session import OPEN, SCOPE
from backend.engines.risk.reservations import Account, Holding, Working
from backend.engines.strategy.intraday import Request
from backend.engines.strategy.inventory import Terms
from backend.engines.telemetry import usage

START = OPEN.replace(hour=0, minute=0)
END = START + timedelta(days=1)
CAPITAL = D('10000')
FEE_BPS = D('2')
BOOK = StatementScope(START.date(), SCOPE, usage.Scope(14, 1, 1), frozenset({1}))
COUNTER = usage.Counter(1, 1, 1, 1, 'requests')
# The invented plan covers every dispatch and cancel at no incremental charge.
RATE = expenses.Rate('requests', 0, D(0), frozenset(usage.OUTCOMES), frozenset())
PLAN = expenses.Plan(1, 1, 1, 1, START.date(), END.date(), 'USD', 100, (RATE,), START,
                     expires_at=END + timedelta(days=1))
BOUND = marginal.Ceiling(BOOK, COUNTER, 6, START, END)


@dataclass(frozen=True, slots=True)
class Balance:
    at: datetime
    event: str
    shares: D
    cash: D
    accounted_shares: D
    accounted_cash: D
    pending_shares: D  # Signed matched deltas awaiting delivery.
    pending_cash: D
    working: D
    reserved: D

    @property
    def supervised(self):
        return bool(self.shares or self.working or self.reserved or self.pending_shares)


class Venue:
    """One flat opening, one position at a time and a single price per purchase."""

    def __init__(self):
        self.cash = self.highwater = CAPITAL
        self.shares = self.cost = D(0)
        self.working = D(0)
        self.confirmed = ()
        opening = trades.Event(SCOPE, 'Accounting', 'open', 'open', 'open', START, START,
                               trades.Opening(D(0), None))
        self.deliveries = (trades.Delivery('opening', opening),)
        self.balances = []
        self._unreported = {}

    def frame(self, market, *, pending, entry_halt, order=None):
        at, quote = market.at, market.quote
        ask, value = D(quote.ask), self.shares * D(quote.bid)
        equity = self.cash + value
        self.highwater = max(self.highwater, equity)
        holdings = ()
        if self.shares:
            holdings = (Holding(SCOPE.symbol, self.shares, value, self.cost, ask, self.shares),)
        working = (Working(order.identifier, SCOPE.symbol, order.side, self.working, order.limit,
                           ask, SCOPE.book, 'new'),) if order else ()
        account = Account(
            SCOPE, at, at, at, SCOPE.quantity_step, FEE_BPS, equity, self.cash, CAPITAL,
            self.highwater, holdings, working, connected=True, active=True,
            session_open=market.clock.is_open, trading_blocked=False, account_blocked=False,
            trade_suspended_by_user=False, tradable=True, halted=entry_halt, latched=False)
        terms = Terms(equity, self.cash, D(100), account.minimum, FEE_BPS)
        request = Request(market, self.confirmed, pending, entry_halt, terms)
        return Frame(request, account, BOUND, (PLAN,))

    def apply(self, update):
        """Matches change custody first. Only a confirmation can change Accounting."""
        if update.match:
            match = update.match
            sign = 1 if update.reservation.side == 'buy' else -1
            delta = sign * match.quantity
            fee = match.quantity * match.price * FEE_BPS / 10000
            if fee != match.fee or self.shares + delta < 0 or self.cash - delta * match.price < fee:
                raise ValueError('Unexpected fee or insufficient assets')
            net = -delta * match.price - fee
            self._unreported[match.identifier] = delta, net
            if sign > 0:
                self.cost += delta * match.price
            else:
                self.cost += delta * self.cost / self.shares
            self.shares += delta
            self.cash += net
        self.working = update.remaining if update.phase in ('working', 'cancel_pending') else D(0)
        # Updates contain cumulative deliveries and confirmations for just this order.
        for delivery in update.deliveries:
            if delivery in self.deliveries:
                continue
            if type(delivery.event.data) is trades.Fill:
                self._unreported.pop(delivery.event.event_id)
            self.deliveries += (delivery,)
        if update.phase == 'reconciled':
            self.confirmed += update.confirmed

    def check(self, at, event, reservations):
        statement, = trades.trade_statements(self.deliveries, cutoff=at)
        shares = sum((q for q, _ in self._unreported.values()), D(0))
        cash = sum((c for _, c in self._unreported.values()), D(0))
        if (statement.open_quantity is None or statement.cash_change_usd is None
                or (self.balances and at < self.balances[-1].at)
                or statement.open_quantity + shares != self.shares
                or CAPITAL + statement.cash_change_usd + cash != self.cash
                or ((self._unreported or self.working) and not reservations)):
            raise ValueError('Unreconciled replay cash, shares or reservation')
        reserved = sum((row.quantity for row in reservations), D(0))
        self.balances.append(Balance(at, event, self.shares, self.cash, statement.open_quantity,
                                     CAPITAL + statement.cash_change_usd, shares, cash,
                                     self.working, reserved))

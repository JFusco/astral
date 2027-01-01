"""P13 single-writer simulated venue. No worker, persistence or broker client."""
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Context, Decimal, localcontext

from backend.engines.accounting.trades import Delivery
from backend.engines.execution.checks import Frame, history, revalidate
from backend.engines.execution.fills import Match, cross
from backend.engines.risk import reservations as risk
from backend.engines.risk.shadow import ReservationBook
from backend.engines.strategy.inventory import Confirmed, position
from backend.engines.strategy.market import exact, require, utc

VERSION = 'synthetic-execution-v1'
_BAD = (TypeError, AttributeError, ArithmeticError, KeyError, IndexError, ValueError, StopIteration)


@dataclass(frozen=True, slots=True)
class Update:
    """Venue matches are provisional. Only deliveries and confirmations may leave replay."""
    reservation: risk.Reservation
    at: datetime
    phase: str
    reason: str
    remaining: Decimal
    match: Match | None
    deliveries: tuple[Delivery, ...]
    confirmed: tuple[Confirmed, ...]
    frame: Frame | None
    terminal: risk.Terminal | None
    producer: str = 'Execution'
    version: str = VERSION
    mode: str = 'synthetic'


@dataclass(slots=True)
class _Order:
    reserved: risk.Reservation
    initial: Frame
    last_clock: datetime
    last_quote: datetime
    last_observed: datetime
    phase: str = 'reserved'
    dispatched_at: datetime | None = None
    cancel_at: datetime | None = None
    stopped: bool = False
    terminal: risk.Terminal | None = None
    matches: list[Match] = field(default_factory=list)
    delivered: dict[str, datetime] = field(default_factory=dict)
    deliveries: tuple[Delivery, ...] = ()
    confirmed: tuple[Confirmed, ...] = ()

    @property
    def matched(self):
        with localcontext(Context(prec=80)):
            return sum((m.quantity for m in self.matches), Decimal(0))

    @property
    def remaining(self):
        with localcontext(Context(prec=80)):
            return self.reserved.quantity - self.matched


class ExecutionReplay:
    """Retain one instance for a run, book and session. Each call has a UTC cutoff."""

    def __init__(self):
        self._risk = ReservationBook()
        self._orders = {}
        self._history = {}
        self._quotes = {}
        self._last = None
        self._updates = []

    @property
    def reservations(self):
        return self._risk.reservations

    @property
    def updates(self):
        return tuple(self._updates)

    def _advance(self, at):
        require(utc(at) and (not self._last or self._last <= at), 'Invalid or decreasing cutoff')
        self._last = at

    def _observe_account(self, order, account, at):
        try:
            with localcontext(Context(prec=80)):
                observed_at = risk.account_observation_time(order.reserved, account, at)
        except _BAD:
            return
        order.last_observed = max(order.last_observed, observed_at)

    def _record(self, order, reason, match=None, frame=None):
        update = Update(order.reserved, self._last, order.phase, reason, order.remaining, match,
                        order.deliveries, order.confirmed, frame, order.terminal)
        self._updates.append(update)
        return update

    def _observe(self, quote):
        # One immutable observation per feed time. Neither a renamed duplicate
        # nor resending a source ID with a later timestamp replenishes shares.
        key = (quote.venue, quote.feed, quote.instrument, quote.event_at)
        prices = tuple(Decimal(v) for v in (quote.bid, quote.ask, quote.bid_size, quote.ask_size))
        require(self._quotes.get(quote.source_id, key) == key
                and self._quotes.get(key, prices) == prices, 'Conflicting quote identity')
        self._quotes[quote.source_id] = key
        self._quotes[key] = prices

    def _exposure(self, account, at, *, pending=None):
        for symbol, (scope, fills) in self._history.items():
            if symbol == pending:  # revalidate includes all this order's undelivered matches
                continue
            held = sum(h.intraday for h in account.holdings if h.symbol == symbol)
            require(held == position(scope, tuple(fills.values()), at).quantity,
                    'Account omitted reconciled exposure')

    def reserve(self, frame: Frame, proposal, quantity):
        """Only the retained Risk book can originate an order."""
        req, account = frame.request, frame.account
        market = req.market
        self._advance(market.at)
        with localcontext(Context(prec=80)):
            try:
                current = history(req.fills, market.at)
                prior = self._history.get(market.scope.symbol)
                if prior:
                    require(prior == (market.scope, current), 'Stale confirmed inventory')
                if proposal.action == 'buy_candidate':
                    self._exposure(account, market.at)
                if proposal.quote is not None and proposal.quote == market.quote:
                    self._observe(market.quote)
            except _BAD:
                return risk.Result(market.at, 'Invalid history or quote identity', None, None)
            result = self._risk.assess(req, proposal, cutoff=market.at, account=account,
                                       quantity=quantity, ceiling=frame.ceiling, plans=frame.plans)
            if result.reservation:
                reserved = result.reservation
                order = _Order(reserved, frame, market.clock.event_at, market.quote.event_at,
                               account.observed_at)
                self._orders[reserved.identifier] = order
                self._record(order, result.reason, frame=frame)
            return result

    def dispatch(self, identifier, frame: Frame):
        return self._evaluate(identifier, frame, dispatch=True)

    def match(self, identifier, frame: Frame):
        return self._evaluate(identifier, frame, dispatch=False)

    def _evaluate(self, identifier, frame, *, dispatch):
        order = self._orders[identifier]
        market = frame.request.market
        self._advance(market.at)
        # After terminal acknowledgment, account evidence enters through reconciliation.
        if order.terminal is None:
            self._observe_account(order, getattr(frame, 'account', None), market.at)
        allowed = ('reserved',) if dispatch else ('working', 'cancel_pending')
        require(order.phase in allowed and not order.stopped and (dispatch or order.dispatched_at),
                'Order cannot execute in this state')
        with localcontext(Context(prec=80)):
            try:
                revalidate(order, frame, self._risk)
                if order.reserved.side == 'buy':
                    require(len(self.reservations) == 1, 'Other unsettled order')
                    self._exposure(frame.account, market.at, pending=market.scope.symbol)
                self._observe(market.quote)
                order.last_clock = market.clock.event_at
                if dispatch:
                    order.dispatched_at = market.at
                    order.last_quote = market.quote.event_at
                    order.phase = 'working'
                    return self._record(order, 'Dispatched in replay', frame=frame)
                # The cutoff and quote event must both follow dispatch. Consume
                # even a non-crossing observation, regardless of delivery ID.
                if market.quote.event_at <= max(order.dispatched_at, order.last_quote):
                    return self._record(order, 'Need a later quote', frame=frame)
                order.last_quote = market.quote.event_at
                match, reason = cross(order.reserved, market, order.remaining,
                                      frame.account, len(order.matches) + 1)
            except _BAD as error:
                order.stopped = True
                reason = str(error) if type(error) is ValueError else 'Invalid execution evidence'
                return self._cancel(order, reason, frame)
            if match:
                order.matches.append(match)
                if not order.remaining:
                    order.phase = 'matched'
            elif order.reserved.side == 'sell':
                return self._cancel(order, reason, frame)
            return self._record(order, reason, match, frame)

    def _cancel(self, order, reason, frame=None):
        order.cancel_at = order.cancel_at or self._last
        order.phase = 'cancel_pending'
        return self._record(order, reason, frame=frame)

    def cancel(self, identifier, *, at):
        """A request can race a match. Only a terminal acknowledgment ends matching."""
        order = self._orders[identifier]
        self._advance(at)
        require(order.phase in ('reserved', 'working', 'cancel_pending'), 'No cancellable remainder')
        return self._cancel(order, 'Cancellation requested')

    def acknowledge(self, terminal: risk.Terminal, *, at=None):
        """The venue reports its cumulative total, possibly ahead of fill delivery."""
        order = self._orders[terminal.identifier]
        self._advance(terminal.at if at is None else at)
        require(type(terminal) is risk.Terminal and utc(terminal.at) and terminal.at <= self._last
                and exact(terminal.quantity, zero=True), 'Invalid terminal report')
        if order.terminal == terminal:
            return self._record(order, 'Already acknowledged')
        order.stopped = True
        earliest = order.matches[-1].at if order.matches else order.dispatched_at or order.cancel_at
        require(earliest and earliest <= terminal.at and terminal.quantity == order.matched
                and order.terminal is None
                and ((terminal.status == 'filled' and order.phase == 'matched')
                     or (terminal.status == 'cancelled' and order.phase in ('working', 'cancel_pending'))),
                'Conflicting venue total or status')
        order.terminal = terminal
        order.phase = 'terminal'
        return self._record(order, 'Awaiting final reconciliation')

    def confirm(self, identifier, fill_id, *, at):
        """Deliver a previously matched delta once, even after a cancel acknowledgment."""
        order = self._orders[identifier]
        self._advance(at)
        if fill_id in order.delivered:
            return self._record(order, 'Already confirmed')
        match = next((m for m in order.matches if m.identifier == fill_id), None)
        require(match is not None and at >= match.at, 'Unknown execution delta')
        order.delivered[fill_id] = at
        order.deliveries += match.deliveries(order.reserved, at)
        if order.reserved.side == 'buy':
            order.confirmed += (match.confirmation(order.reserved, at),)
        return self._record(order, 'Confirmed execution')

    def reconcile(self, identifier, *, account, at):
        """Keep the whole claim until the venue, Accounting and inventory agree."""
        order = self._orders[identifier]
        self._advance(at)
        self._observe_account(order, account, at)
        require(order.phase == 'terminal', 'Awaiting terminal status or outstanding confirmations')
        with localcontext(Context(prec=80)):
            risk.settlement_readback(order.reserved, order.terminal, account, at)
            require(account.observed_at >= order.last_observed, 'Settlement observation regressed')
            require(len(order.delivered) == len(order.matches),
                    'Awaiting terminal status or outstanding confirmations')
            confirmed = order.confirmed
            # A closing delta cannot start Strategy's cooldown until reconciliation.
            if order.reserved.side == 'sell':
                confirmed = tuple(m.confirmation(order.reserved, at) for m in order.matches)
            scope = order.reserved.proposal.scope
            fills = order.initial.request.fills + confirmed
            position(scope, fills, at)
            current = history(fills, at)
            self._risk.reconcile(order.reserved, order.terminal, order.deliveries,
                                 account=account, cutoff=at)
            self._history[scope.symbol] = scope, current
            order.confirmed = confirmed
            order.phase = 'reconciled'
            return self._record(order, 'Reservation reconciled')

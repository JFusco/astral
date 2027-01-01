"""P14. Replay the same invented session with an early or late fill receipt."""
from dataclasses import dataclass
from decimal import Context, Decimal, localcontext

from backend.engines.accounting.trades import Delivery
from backend.engines.execution.checks import Frame
from backend.engines.execution.replay import ExecutionReplay, Update
from backend.engines.execution.venue import Balance, Venue
from backend.engines.research.session import BAR, CLOSE, FIRST, SECOND, observe, slots
from backend.engines.risk.reservations import Result, Terminal
from backend.engines.strategy.intraday import Decision, decide
from backend.engines.telemetry.decision_time import Sample, measure


@dataclass(frozen=True, slots=True)
class Review:
    frame: Frame
    decision: Decision
    risk: Result | None


@dataclass(frozen=True, slots=True)
class Session:
    late: bool
    reviews: tuple[Review, ...]
    updates: tuple[Update, ...]
    balances: tuple[Balance, ...]
    deliveries: tuple[Delivery, ...]
    producer: str = 'Execution'
    version: str = 'invented-session-v1'
    mode: str = 'synthetic'

    @property
    def at_close(self):
        return next(row for row in self.balances if row.at == CLOSE)


class _Replay:
    def __init__(self, samples):
        self.samples = samples
        self.venue = Venue()
        self.book = ExecutionReplay()
        self.reviews = []

    def record(self, update):
        self.venue.apply(update)
        self.venue.check(update.at, update.phase, self.book.reservations)
        return update

    def review(self, market, *, halt=False):
        pending = bool(self.book.reservations)
        frame = self.venue.frame(market, pending=pending, entry_halt=halt)
        result = None
        with measure(self.samples, 'decision', market.at):
            proposal = decide(frame.request)
            if proposal.action in ('buy_candidate', 'sell_candidate'):
                quantity = (Decimal('0.08') if proposal.action == 'buy_candidate'
                            else proposal.inventory.quantity)
                result = self.book.reserve(frame, proposal, quantity)
        self.reviews.append(Review(frame, proposal, result))
        self.venue.check(market.at, proposal.action, self.book.reservations)
        return result.reservation if result else None

    def execute(self, order, market, *, partial=False, halt=False):
        """One later executable quote per attempt. A short fill cancels the rest."""
        key, at = order.identifier, market.at
        dispatch = self.venue.frame(observe(market, at + SECOND), pending=False, entry_halt=halt)
        with measure(self.samples, 'dispatch', at + SECOND):
            sent = self.book.dispatch(key, dispatch)
        if self.record(sent).phase != 'working':
            raise ValueError(f'Fixture dispatch refused: {sent.reason}')
        bid = str(order.limit - market.scope.price_tick) if order.side == 'buy' else market.quote.bid
        later = observe(market, at + 2 * SECOND, bid=bid, depth='0.04' if partial else '5')
        frame = self.venue.frame(later, pending=True, entry_halt=halt, order=order)
        with measure(self.samples, 'match', later.at):
            outcome = self.book.match(key, frame)
        if not self.record(outcome).match:
            raise ValueError(f'Fixture did not cross: {outcome.reason}')
        if outcome.remaining:
            self.record(self.book.cancel(key, at=at + 3 * SECOND))
        status = 'cancelled' if outcome.remaining else 'filled'
        terminal = Terminal(key, status, at + 4 * SECOND, outcome.match.quantity)
        self.record(self.book.acknowledge(terminal))
        return outcome.match

    def settle(self, order, match, market, received, *, halt):
        key = order.identifier
        self.record(self.book.confirm(key, match.identifier, at=received))
        at = received + SECOND
        current = self.venue.frame(observe(market, at), pending=True, entry_halt=halt)
        self.record(self.book.reconcile(key, account=current.account, at=at))

    def run(self, late):
        pending = None
        for market in slots():
            # Operator entry control during the first target exit. The last
            # window instead loses the whole list on a calendar correction.
            shortened = market.clock.session.early_close
            halt = shortened or market.current.watchlist.slot.cutoff == FIRST + 2 * BAR
            order = self.review(market, halt=halt)
            if order:
                match = self.execute(order, market, partial=shortened, halt=halt)
                if shortened:
                    pending = order, match, market
                else:
                    self.settle(order, match, market, market.at + 5 * SECOND, halt=halt)

        if pending is None or not self.book.reservations or pending[0].side != 'sell':
            raise ValueError('Expected an outstanding protective sale in this fixture')
        order, match, market = pending
        # A cancellation acknowledgment is not the fill receipt. Even without
        # an incoming message we supervise the unresolved order on clock ticks.
        self.review(observe(market, CLOSE - 180 * SECOND), halt=True)
        if not late:
            self.settle(order, match, market, CLOSE - 120 * SECOND, halt=True)
        retry_at = observe(market, CLOSE - 60 * SECOND)
        retry = self.review(retry_at, halt=True)
        if retry:
            if retry.side != 'sell' or retry.quantity != self.venue.shares:
                raise ValueError('Retry must cover only the residual position')
            delta = self.execute(retry, retry_at, halt=True)
            self.settle(retry, delta, retry_at, retry_at.at + 5 * SECOND, halt=True)
        last = observe(market, CLOSE - 10 * SECOND)
        self.review(last, halt=True)
        self.review(observe(last, CLOSE), halt=True)
        self.review(observe(last, CLOSE + 5 * SECOND), halt=True)
        if late:
            self.settle(order, match, last, CLOSE + 10 * SECOND, halt=True)
        self.review(observe(last, CLOSE + 15 * SECOND), halt=True)
        return Session(late, tuple(self.reviews), self.book.updates,
                       tuple(self.venue.balances), self.venue.deliveries)


def replay(*, late: bool = True, samples: list[Sample] | None = None) -> Session:
    """Run one fixed tape. Only the disputed receipt's arrival differs initially."""
    if type(late) is not bool:
        raise ValueError('Choose an early or late receipt')
    with localcontext(Context(prec=60)):
        return _Replay(samples).run(late)

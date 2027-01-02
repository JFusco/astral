"""P18. Replay a single invented halt, a cancellation race and a supervised exit."""
from dataclasses import replace
from decimal import Context, Decimal as D, localcontext

from backend.engines.accounting.trades import Fee
from backend.engines.execution.recovery import Checkpoint, Observation, Report, record
from backend.engines.execution.replay import ExecutionReplay
from backend.engines.execution.venue import Venue
from backend.engines.research.session import SECOND, observe, slots
from backend.engines.risk.reservations import Terminal
from backend.engines.strategy.intraday import decide


class _Drill:
    def __init__(self):
        self.book = ExecutionReplay()
        self.venue = Venue()
        self.halted = False

    def point(self, step, at, *, update=None, reason=None, account=None):
        if update is not None:
            self.venue.apply(update)
        self.venue.check(at, step, self.book.reservations)
        latest = self.book.updates[-1]
        order = latest.reservation
        fees = sum((d.event.data.amount for d in self.venue.deliveries
                    if type(d.event.data) is Fee), D(0))
        return Observation(
            step, self.halted, latest.phase, order.identifier, order.side, order.limit,
            reason or latest.reason, self.venue.balances[-1],
            tuple(x.fill_id for x in self.venue.confirmed),
            tuple(d.delivery_id for d in self.venue.deliveries), fees,
            account.observed_at if account is not None else None)

    def frame(self, market, *, working=None):
        return self.venue.frame(market, pending=working is not None, entry_halt=self.halted,
                                order=working)

    def reserve(self, market, side):
        frame = self.frame(market)
        proposal = decide(frame.request)
        if proposal.action != side + '_candidate' or self.book.reservations:
            raise ValueError('Expected a fresh proposal with no unsettled order')
        quantity = D('0.06') if side == 'buy' else proposal.inventory.quantity
        result = self.book.reserve(frame, proposal, quantity)
        if result.reservation is None or result.reservation.side != side:
            raise ValueError('Risk refused the simulated proposal')
        return result.reservation

    def dispatch(self, order, market):
        update = self.book.dispatch(order.identifier, self.frame(market))
        if update.phase != 'working':
            raise ValueError('Expected a verified dispatch')
        return update

    def match(self, order, market, *, cancelling=False):
        frame = self.frame(market, working=order)
        if cancelling:
            row, = frame.account.working
            account = replace(frame.account, working=(replace(row, status='pending_cancel'),))
            frame = replace(frame, account=account)
        update = self.book.match(order.identifier, frame)
        if not update.match:
            raise ValueError('Expected a later executable quote')
        return update

    def settle(self, step, key, at, account, *, refusal=None):
        try:
            update = self.book.reconcile(key, account=account, at=at)
        except ValueError as error:
            if not refusal or str(error) != refusal or not self.book.reservations:
                raise
            return self.point(step, at, reason=refusal, account=account)
        if refusal:
            raise ValueError('Unexpected release during recovery')
        return self.point(step, at, update=update, account=account)

    def history(self):
        markets = iter(slots())
        next(markets)  # Scanner rejects the halted leader.
        entry = next(markets)
        start = entry.at
        order = self.reserve(entry, 'buy')
        key = order.identifier
        yield self.point('entry_reserved', start)
        sent = self.dispatch(order, observe(entry, start + SECOND))
        yield self.point('entry_sent', sent.at, update=sent)
        later = observe(entry, start + 2 * SECOND, bid=str(order.limit - entry.scope.price_tick))
        bought = self.match(order, later)
        yield self.point('entry_matched', bought.at, update=bought)

        self.halted = True
        yield self.point('entry_halt', start + 3 * SECOND, reason='Operator halted entries')
        at = start + 30 * SECOND
        account = self.frame(observe(entry, at)).account
        yield self.settle('entry_unconfirmed', key, at, account,
                          refusal='Awaiting terminal status or outstanding confirmations')
        # The terminal occurred earlier. Its receipt and the fill report arrive separately.
        terminal = Terminal(key, 'filled', start + 4 * SECOND, D('0.06'))
        ack = self.book.acknowledge(terminal, at=at + SECOND)
        yield self.point('entry_terminal', ack.at, update=ack)
        at += 2 * SECOND
        yield self.settle('fill_outstanding', key, at, self.frame(observe(entry, at)).account,
                          refusal='Awaiting terminal status or outstanding confirmations')
        for offset, name in enumerate(('entry_report', 'duplicate_report'), 1):
            delivery = self.book.confirm(key, bought.match.identifier, at=at + offset * SECOND)
            yield self.point(name, delivery.at, update=delivery)

        # The first rejected account read updates the observation floor even though
        # it emits no Update. Rebuilding only accepted updates loses this guard.
        older = self.frame(observe(entry, at + 3 * SECOND)).account
        newer = self.frame(observe(entry, at + 4 * SECOND)).account
        yield self.settle('conflicting_custody', key, newer.observed_at, replace(newer, holdings=()),
                          refusal='Unreconciled fills or inventory')
        yield self.settle('stale_custody', key, at + 5 * SECOND, older,
                          refusal='Settlement observation regressed')
        at += 6 * SECOND
        yield self.settle('entry_settled', key, at, self.frame(observe(entry, at)).account)

        target = next(markets)
        start = target.at
        order = self.reserve(target, 'sell')
        key = order.identifier
        yield self.point('exit_reserved', start)
        sent = self.dispatch(order, observe(target, start + SECOND))
        yield self.point('exit_sent', sent.at, update=sent)
        first = self.match(order, observe(target, start + 2 * SECOND, depth='0.02'))
        yield self.point('exit_partial', first.at, update=first)
        cancel = self.book.cancel(key, at=start + 3 * SECOND)
        yield self.point('exit_cancel', cancel.at, update=cancel)
        race = self.match(order, observe(target, start + 4 * SECOND, depth='0.04'), cancelling=True)
        yield self.point('exit_race', race.at, update=race)
        # A missing order in a later account read cannot stand in for the terminal.
        at = start + 35 * SECOND
        yield self.settle('cancel_unknown', key, at, self.frame(observe(target, at)).account,
                          refusal='Awaiting terminal status or outstanding confirmations')
        terminal = Terminal(key, 'cancelled', start + 5 * SECOND, D('0.04'))
        ack = self.book.acknowledge(terminal, at=at + SECOND)
        yield self.point('exit_terminal', ack.at, update=ack)
        at = ack.at
        for name, match in (('race_report', race.match), ('first_report', first.match)):
            at += SECOND
            update = self.book.confirm(key, match.identifier, at=at)
            yield self.point(name, at, update=update)
        at += SECOND
        yield self.settle('residual', key, at, self.frame(observe(target, at)).account)

        # A new Strategy decision and Risk reservation may cover only the remainder.
        at += SECOND
        residual = self.reserve(observe(target, at), 'sell')
        if residual.identifier == key or residual.quantity != D('0.02'):
            raise ValueError('Unexpected residual exit')
        key = residual.identifier
        yield self.point('residual_reserved', at)
        sent = self.dispatch(residual, observe(target, at + SECOND))
        yield self.point('residual_sent', sent.at, update=sent)
        final = self.match(residual, observe(target, at + 2 * SECOND))
        yield self.point('exit_matched', final.at, update=final)
        ack = self.book.acknowledge(Terminal(key, 'filled', at + 3 * SECOND, D('0.02')))
        yield self.point('exit_filled', ack.at, update=ack)
        delivery = self.book.confirm(key, final.match.identifier, at=at + 4 * SECOND)
        yield self.point('exit_report', delivery.at, update=delivery)
        at += 5 * SECOND
        yield self.settle('flat', key, at, self.frame(observe(target, at)).account)

        next(markets)
        signal = next(markets)
        request = self.frame(signal).request
        if decide(replace(request, entries_halted=False)).action != 'buy_candidate':
            raise ValueError('Expected an otherwise eligible new entry')
        blocked = decide(request)
        if blocked.action != 'wait' or not self.halted:
            raise ValueError('Entry halt lost')
        yield self.point('entry_blocked', signal.at, reason=blocked.reason)


def rehearse(*, through='entry_blocked') -> Report:
    """Run the fixed tape, optionally stopping at a named cut."""
    with localcontext(Context(prec=60)):
        return record(_Drill().history(), through, journal=b'', expected=None)


def recover(journal: bytes, expected: Checkpoint, *, through=None) -> Report:
    """Rebuild only to the separately witnessed halt unless given a later drill step."""
    if type(expected) is not Checkpoint:
        raise ValueError('Missing independent checkpoint')
    with localcontext(Context(prec=60)):
        return record(_Drill().history(), expected.step if through is None else through,
                      journal=journal, expected=expected)


if __name__ == '__main__':
    print('Synthetic restart drill. No order authority.')
    prefix = rehearse(through='exit_cancel')
    report = recover(prefix.journal, prefix.checkpoint, through='entry_blocked')
    print('UTC       Step  Phase  Shares  Reserved  Accounted USD  Result')
    for row in report.observations:
        print(row.balance.at.time(), row.step, row.phase, row.balance.shares,
              row.balance.reserved, row.balance.accounted_cash, row.result)

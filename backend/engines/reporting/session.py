"""Inspect the fixed P14 session and its closed-day statement, without a service."""
import argparse
import sys
from decimal import Decimal

from backend.engines.accounting import expenses, trades
from backend.engines.execution.session import Session, replay
from backend.engines.execution.venue import BOOK, COUNTER, END, PLAN
from backend.engines.health.observations import Heartbeat, Monitor
from backend.engines.reporting.display import render
from backend.engines.reporting.statement import Evidence, History, history
from backend.engines.research.session import CLOSE, SCOPE, SECOND
from backend.engines.telemetry import usage


def _receipt(index, update):
    return dict(version=usage.VERSION, run_id=BOOK.usage.run_id, book_id=BOOK.usage.book_id,
                session_id=BOOK.usage.session_id, provider_id=COUNTER.provider_id,
                service_id=COUNTER.service_id, source_id=COUNTER.source_id,
                plan_version=COUNTER.plan_version, unit=COUNTER.unit, units=1, outcome='completed',
                event_id=index, attempt_id=index, delivery_id=index, event_at=update.at,
                started_at=update.at, finished_at=update.at, available_at=update.at, received_at=update.at)


def statement(session: Session) -> History:
    """The service day closes at midnight UTC. A stale bid cannot value an open lot."""
    if (type(session) is not Session or session.producer != 'Execution'
            or session.mode != 'synthetic' or session.version != 'invented-session-v1'):
        raise ValueError('Expected the invented intraday replay')
    last = max((r.frame.request.market.quote for r in session.reviews if r.decision.at < CLOSE),
               key=lambda q: q.event_at)
    event = trades.Event(SCOPE, 'Research', 'mark', 'mark', last.source_id, last.event_at,
                         last.usable_at, trades.Mark(Decimal(last.bid)),
                         expires_at=last.event_at + 15 * SECOND)
    # One metered request per dispatch or cancel, not per quote, match or confirmation.
    requests = (u for u in session.updates
                if u.phase in ('working', 'cancel_pending') and u.match is None)
    rows = tuple(_receipt(i, u) for i, u in enumerate(requests, 1))
    expected = frozenset((BOOK.usage, i) for i in range(1, 6 if session.late else 7))
    meter = expenses.Charge(PLAN.plan_id, PLAN.start, PLAN.end, COUNTER.unit)
    evidence = Evidence(
        scope=BOOK, deliveries=(*session.deliveries, trades.Delivery('last-bid', event)), rows=rows,
        plans=(PLAN,), coverage=(expenses.Coverage(BOOK.day, expected, END),),
        postings=(expenses.Posting(PLAN.fixed_charge, 1, 'USD', 100, frozenset(), END),
                  expenses.Posting(meter, 2, 'USD', 0, frozenset(), END)),
        monitors=(Monitor('reconciliation', BOOK.usage, COUNTER.provider_id, COUNTER.service_id,
                          COUNTER.source_id, 60 * SECOND, True),),
        heartbeats=(Heartbeat(CLOSE, CLOSE),))
    return history(evidence, cutoffs=(END,))


def summary(session: Session, report: History):
    yield f'P14 · {SCOPE.symbol} · invented session · {BOOK.day} UTC'
    for review in session.reviews:
        market = review.frame.request.market
        decision = review.decision
        age = (market.at - market.quote.event_at).total_seconds()
        detail = f' · {review.risk.reason}' if review.risk else ''
        if market.at == market.current.watchlist.slot.cutoff + 6 * SECOND:
            if market.clock.session.early_close:
                yield f'{market.at:%H:%M:%S}  Early close announced · Scanner withheld the list'
            elif any('halted' in row.reasons and row.instrument == SCOPE.symbol
                     for row in market.current.watchlist.rows):
                yield f'{market.at:%H:%M:%S}  {SCOPE.symbol} halted · Scanner removed this setup'
        yield f'{market.at:%H:%M:%S}  {decision.action} · {decision.reason}{detail} · quote age {age:g}s'
    yield 'Simulated fills · UTC · USD'
    for row in session.deliveries:
        event = row.event
        if type(event.data) is trades.Fill:
            delay = (event.known_at - event.at).total_seconds()
            fill = event.data
            yield (f'{event.at:%H:%M:%S}  {fill.side} {fill.quantity} at {fill.price_usd}'
                   f' · receipt delay {delay:g}s')
    for label, row in [('Early close', session.at_close), ('Last check', session.balances[-1])]:
        status = 'supervision required' if row.supervised else 'flat and reconciled'
        yield (f'{label} {row.at:%H:%M:%S} · {status} · venue {row.shares} shares · '
               f'Accounting {row.accounted_shares} shares · reserved {row.reserved} · '
               f'cash {row.cash:f} · posted cash {row.accounted_cash:f}')
    daily = report.revisions[-1].accounting
    net = 'unknown' if daily.combined_usd is None else f'{daily.combined_usd:f}'
    yield (f'Daily USD · trading fees {daily.trading.fees.additional_cost_usd} · '
           f'operating costs {daily.operating_cost_usd} · after costs {net}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--timely', action='store_true', help='receive the partial fill before close')
    parser.add_argument('--statement', action='store_true', help='print the standalone P09 HTML statement')
    parser.add_argument('--measure', action='store_true', help='write local timings to standard error')
    args = parser.parse_args()
    samples = [] if args.measure else None
    session = replay(late=not args.timely, samples=samples)
    report = statement(session)
    if args.statement:
        print(render(report))
    else:
        print(*summary(session, report), sep='\n')
    for sample in samples or ():
        print(f'{sample.cutoff:%H:%M:%S} {sample.stage} {sample.elapsed_ns} ns', file=sys.stderr)


if __name__ == '__main__':
    main()

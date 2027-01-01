"""Write a self-contained report for a fixed invented day to standard output."""
import argparse
import json
import sys
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

from backend.engines.accounting import expenses, statement, trades
from backend.engines.health.observations import Heartbeat, Monitor
from backend.engines.reporting.statement import Evidence, history
from backend.engines.telemetry import usage


def at(seconds):
    return datetime(2024, 3, 1, tzinfo=UTC) + timedelta(seconds=seconds)


# Cutoff offset, fixture input and value. All market and billing facts are invented.
UPDATES = ((10, 'fee_cents', 150), (20, 'usage_cents', 65), (60, 'clock', None),
           (120, 'heartbeat', True), (130, 'mark_cents', 10050))
CUTOFFS = (at(0), *(at(seconds) for seconds, _, _ in UPDATES))


def example(updates=UPDATES):
    values = {key: value for _, key, value in updates}
    book = trades.Scope('demo', 'session', 'book', 'A', 'test', 'simulation', 'feed',
                        D('0.0001'), D('0.01'))
    owner = usage.Scope(1, 2, 3)
    day, end = at(-1).date(), at(0).date()

    def trade(name, producer, time, data, *, known=None, expires=None, revision='initial', prior=None):
        event = trades.Event(book, producer, name, name, revision, at(time), known or at(time),
                             data, previous_revision_id=prior, expires_at=expires)
        return trades.Delivery(name + '-' + revision, event)

    events = (
        trade('open', 'Accounting', -86400, trades.Opening(D(0), None)),
        trade('buy', 'Execution', -300, trades.Fill('entry', 'buy', D(10), D(100), ('fee',))),
        trade('fee', 'Execution', -200, trades.Fee('fee', 'standalone-usd', D('1.40'), 'USD',
                                                 'estimated'), expires=at(90)),
        trade('sell', 'Execution', -60, trades.Fill('exit', 'sell', D(4), D(102), ())),
        trade('mark', 'Research', -5, trades.Mark(D(101)), expires=at(120)),
    )
    if 'fee_cents' in values:
        fee = trades.Fee('fee', 'standalone-usd', D(values['fee_cents']) / 100, 'USD', 'confirmed')
        events += (trade('fee', 'Execution', -200, fee, known=at(10), revision='posted', prior='initial'),)
    if 'mark_cents' in values:
        # Observed before midnight but only available at the last cutoff.
        mark = trades.Mark(D(values['mark_cents']) / 100)
        events += (trade('late', 'Research', -1, mark, known=at(130), expires=at(180)),)
    rate = expenses.Rate('requests', 10, D('0.05'), frozenset({'completed'}), frozenset())
    plan = expenses.Plan(11, 8, 9, 1, day, end, 'USD', 100, (rate,), at(-86400))
    plan_charge = expenses.Posting(plan.fixed_charge, 1, 'USD', 100, frozenset(), at(0))
    extra = expenses.Charge(11, day, end, 'requests')
    postings = (plan_charge,)
    if 'usage_cents' in values:
        postings += (expenses.Posting(extra, 2, 'USD', values['usage_cents'], frozenset(), at(20)),)
    beats = (Heartbeat(at(0), at(0)),)
    if values.get('heartbeat'):
        beats += (Heartbeat(at(115), at(115)),)
    row = dict(version=usage.VERSION, run_id=1, book_id=2, session_id=3, event_id=1,
               attempt_id=1, delivery_id=1, provider_id=8, service_id=9, plan_version=1,
               source_id=7, unit='requests', units=20, outcome='completed', event_at=at(-80),
               started_at=at(-80), finished_at=at(-79), available_at=at(-78), received_at=at(-76))
    return Evidence(
        scope=statement.StatementScope(day, book, owner, frozenset({11})),
        deliveries=events, rows=(row,), plans=(plan,), postings=postings,
        coverage=(expenses.Coverage(day, frozenset({(owner, 1)}), at(0)),),
        monitors=(Monitor('reconciliation', owner, 8, 9, 7, timedelta(minutes=4), True),),
        heartbeats=beats,
    )


def _page(updates):
    from backend.engines.reporting.display import render

    return render(history(example(updates), cutoffs=CUTOFFS[:len(updates) + 1]))


def _update(line, expected):
    # Bounded fixture values only. No account, paths or user-supplied markup.
    seconds, key, sample = expected
    try:
        record = json.loads(line)
    except (ValueError, RecursionError):
        raise ValueError('Invalid fixture update') from None
    if (type(record) is not list or len(record) != 3 or type(record[0]) is not int
            or record[:2] != [seconds, key] or type(record[2]) is not type(sample)):
        raise ValueError('Expected the next fixture update')
    minimum = 1 if key == 'mark_cents' else 0
    if type(sample) is int and not minimum <= record[2] <= 1_000_000:
        raise ValueError('Invalid fixture amount')
    return tuple(record)


def replay(source, output):
    """Read a single five-step example. Emit one complete HTML string per input."""
    updates = []
    while line := source.readline(257):
        if len(line) > 256 or len(updates) == len(UPDATES):
            raise ValueError('Unexpected fixture input')
        updates.append(_update(line, UPDATES[len(updates)]))
        print(json.dumps(_page(updates)), file=output, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--through', type=int, choices=range(1, len(CUTOFFS) + 1), default=len(CUTOFFS))
    group.add_argument('--replay', action='store_true', help='read one synthetic session from standard input')
    args = parser.parse_args()
    if args.replay:
        try:
            replay(sys.stdin, sys.stdout)
        except ValueError:
            parser.error('Expected the next synthetic receipt for this example')
    else:
        print(_page(UPDATES[:args.through - 1]))


if __name__ == '__main__':
    main()

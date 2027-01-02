"""Invented Accounting receipts, never a claim about P15 orders or observed fills."""
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal as D
from hashlib import sha256

from backend.engines.accounting import expenses, trades
from backend.engines.accounting.statement import CombinedStatement, StatementScope, combined_statement
from backend.engines.execution.baseline import CAPITAL, FEE_BPS, QUANTITY
from backend.engines.learning.study import ARMS, BILL_CENTS, DAY, Session, VERSION
from backend.engines.research.pilot import POLICY
from backend.engines.telemetry.usage import Scope

# Common opportunity set at the seal. Same fictional $100 execution price,
# verified depth, eligibility and admission for both names on active dates.
# IWM is outside the two-name list. No alternative on an inactive date.
@dataclass(frozen=True)
class Name:
    symbol: str
    relative_volume: int
    spread_bps: int


PAIR = (Name('SPY', 3, 2), Name('QQQ', 2, 1))


@dataclass(frozen=True)
class Receipt:
    session: Session
    delay: int
    arm: str
    state: str
    statement: CombinedStatement


def pick(arm, day):
    if arm == 'Cash':
        return 'Cash'
    if arm == 'Frozen rule':
        return min(PAIR, key=lambda x: (-x.relative_volume, x.spread_bps, x.symbol)).symbol
    if arm == 'Challenger':
        return min(PAIR, key=lambda x: (x.spread_bps, x.symbol)).symbol
    if arm in ('Control A', 'Control B'):
        seed = f'{VERSION}/{arm}/{day.isoformat()}'.encode()
        return PAIR[sha256(seed).digest()[0] % 2].symbol
    raise ValueError('Unregistered alternative')


def _sell(session, symbol, delay):
    # Independent invented receipts at the registered times. The last delayed
    # QQQ sale in validation has no confirmation. Never mark it flat.
    if (session.split, session.day.day, symbol, delay) == ('Validation', 27, 'QQQ', 2):
        return None
    prices = {5: (103, 106), 12: (98, 99), 19: (101, 105), 26: (102, 104), 27: (101, 103)}
    return D(prices[session.day.day][symbol == 'QQQ']) - D(delay) / 2


def scope_for(session: Session, delay: int, arm: str) -> StatementScope:
    day = session.day
    symbol = pick(arm, day)
    run = f'{VERSION}/{session.split}/{delay}/{day.isoformat()}/{arm}'
    book = trades.Scope(run, day.isoformat(), arm, symbol, POLICY.venue, 'fixture',
                        POLICY.feed, D('0.01'), D('0.01'))
    usage = Scope(160 + delay, ARMS.index(arm) + 1, day.toordinal())
    number = usage.session_id * 100 + delay * 10 + usage.book_id
    return StatementScope(day, book, usage, frozenset({number}))


def account(session: Session, delay: int, arm: str) -> Receipt:
    scope = scope_for(session, delay, arm)
    day, book = session.day, scope.book
    number, = scope.plan_ids
    start = session.cutoff - DAY
    records = []

    def record(key, at, data, owner='Accounting'):
        event = trades.Event(book, owner, key, key, 'original', at, at, data)
        records.append(trades.Delivery(key, event))

    def fill(side, at, price):
        charge = side + '-fee'
        amount = price * QUANTITY * FEE_BPS / 10000
        record(side, at, trades.Fill(side, side, QUANTITY, price, (charge,)), 'Execution')
        fee = trades.Fee(charge, 'standalone-usd', amount, 'USD', 'confirmed')
        record(charge, at, fee, 'Execution')

    record('open', start, trades.Opening(D(0), None))
    record('fund', start, trades.Transfer(CAPITAL, 'USD'))
    state = {6: 'Idle', 13: 'Rejected', 20: 'Nonfill'}.get(day.day, 'Closed')
    if arm == 'Cash':
        state = 'Cash'
    elif state == 'Closed':
        fill('buy', session.decision + timedelta(seconds=2 + delay), D(100))
        sale = _sell(session, book.symbol, delay)
        if sale is None:
            state = 'Missed exit'
        else:
            fill('sell', session.decision + timedelta(minutes=20, seconds=delay - 6), sale)

    cents = 0 if arm == 'Cash' else BILL_CENTS
    plan = expenses.Plan(number, 1, 1, 1, day, day + DAY, 'USD', cents, (), start)
    coverage = expenses.Coverage(day, frozenset(), session.cutoff)
    bill = expenses.Posting(plan.fixed_charge, 1, 'USD', cents, frozenset(), session.cutoff)
    report = combined_statement(records, (), scope=scope, cutoff=session.cutoff,
                                plans=(plan,), coverage=(coverage,), postings=(bill,))
    return Receipt(session, delay, arm, state, report)

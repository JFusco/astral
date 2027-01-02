"""Paired USD comparisons of closed synthetic Accounting books. No promotion path."""
from dataclasses import dataclass
from datetime import timedelta
from decimal import Context, Decimal as D, Inexact, localcontext
from itertools import product

from backend.engines.accounting.trades import Fill
from backend.engines.execution import baseline
from backend.engines.learning import examples, study
from backend.engines.learning.examples import Receipt


@dataclass(frozen=True)
class Result:
    arm: str
    days: tuple[Receipt, ...]
    gross: D | None
    fees: D | None
    spend: D | None
    net: D | None
    drawdown: D | None
    closed: int
    cumulative_net: tuple[D, ...]


@dataclass(frozen=True)
class Pair:
    comparator: str
    daily: tuple[D, ...]
    mean: D
    lower: D  # Fifth percentile of block means, diagnostic only.


@dataclass(frozen=True)
class Trial:
    split: str
    delay: int
    books: tuple[Result, ...]
    pairs: tuple[Pair, ...]
    verdict: str


@dataclass(frozen=True)
class Evaluation:
    registration: study.Registration
    trials: tuple[Trial, ...]
    evidence: str = 'Synthetic only'
    confirmation: str = 'Not run'
    qualifying: bool = False

    @property
    def verdict(self):
        outcomes = {trial.verdict for trial in self.trials}
        if 'Inconclusive' in outcomes:
            return 'Inconclusive'
        return 'Below threshold' if 'Below threshold' in outcomes else 'Threshold met'


def _check_receipt(row, session, delay, arm):
    bill = row.statement
    trade = bill.trading
    scope = examples.scope_for(session, delay, arm)
    if ((row.session, row.delay, row.arm) != (session, delay, arm)
            or bill.scope != scope or trade.scope != scope.book
            or bill.cutoff != session.cutoff or trade.cutoff != session.cutoff
            or bill.expenses.cutoff != session.cutoff or trade.external_cash_flow_usd != baseline.CAPITAL):
        raise ValueError('Evidence outside registered book or cutoff')

    # Independently check exposure and schedule. Do not compare two books
    # with different fills just because both happen to finish flat.
    states = ('Cash',) if arm == 'Cash' else ('Idle', 'Rejected', 'Nonfill', 'Closed', 'Missed exit')
    expected = []
    if row.state in ('Closed', 'Missed exit'):
        expected.append(('buy', session.decision + timedelta(seconds=2 + delay)))
    if row.state == 'Closed':
        expected.append(('sell', session.decision + timedelta(seconds=1194 + delay)))
    fills = [event for event in trade.inputs if isinstance(event.data, Fill)]
    if (row.state not in states or [(f.data.side, f.at) for f in fills] != expected
            or any(f.data.quantity != baseline.QUANTITY for f in fills)
            or (fills and fills[0].data.price_usd != 100)):
        raise ValueError('Incompatible exposure or execution timing')
    spend = D(0) if arm == 'Cash' else study.BILL_CENTS / D(100)
    fees = sum(f.data.quantity * f.data.price_usd * baseline.FEE_BPS / 10000 for f in fills)
    if (bill.operating_cost_usd not in (None, spend)
            or trade.fees.standalone_usd not in (None, fees)):
        raise ValueError('Incompatible fee or operating plan')


def _complete(row):
    report = row.statement
    return (row.state != 'Missed exit' and report.status == 'costs-confirmed'
            and not report.issues and report.trading.open_quantity == 0
            and report.operating_cost_usd is not None and report.trading.fees.standalone_usd is not None
            and report.combined_usd is not None)


def _score(arm, rows):
    closed = sum(row.state == 'Closed' and _complete(row) for row in rows)
    bills = [row.statement.operating_cost_usd for row in rows]
    spend = None if None in bills else sum(bills, D(0))
    if not all(map(_complete, rows)):
        return Result(arm, rows, None, None, spend, None, None, closed, ())
    gross = fees = total = high = loss = D(0)
    cumulative_net = [total]
    for row in rows:
        report = row.statement
        gross += report.trading.realized_usd
        fees += report.trading.fees.standalone_usd
        total += report.combined_usd
        cumulative_net.append(total)
        high = max(high, total)
        loss = max(loss, high - total)
    return Result(arm, rows, gross, fees, spend, total, loss, closed, tuple(cumulative_net))


def _compare(candidate, other):
    daily = tuple(a.statement.combined_usd - b.statement.combined_usd
                  for a, b in zip(candidate.days, other.days, strict=True))
    # Preserve within-week dependence. Enumerate all ordered samples with
    # replacement instead of selecting a favorable seed or treating fills as iid.
    blocks = tuple(a + b for a, b in zip(daily[::2], daily[1::2], strict=True))
    totals = sorted(sum(sample) for sample in product(blocks, repeat=4))
    lower = totals[(len(totals) - 1) // 20]  # nearest rank, one based
    return Pair(other.arm, daily, sum(daily) / 8, lower / 8)


def clears_hurdles(pairs: tuple[Pair, ...], *, drawdown: D, frozen_drawdown: D) -> bool:
    """Apply the prespecified thresholds to a full set of paired diagnostics."""
    if tuple(pair.comparator for pair in pairs) != study.ARMS[:-1]:
        raise ValueError('Missing or reordered comparator')
    return (drawdown <= frozen_drawdown
            and all(min(pair.mean, pair.lower) > (0 if pair.comparator == 'Cash' else study.HURDLE)
                    for pair in pairs))


def _trial(split, delay, sessions):
    if len(sessions) != 8:
        raise ValueError('Expected four paired weeks')
    books = []
    for arm in study.ARMS:
        rows = tuple(examples.account(session, delay, arm) for session in sessions)
        for session, row in zip(sessions, rows, strict=True):
            _check_receipt(row, session, delay, arm)
        books.append(_score(arm, rows))

    cash, frozen, a, b, candidate = books
    states = zip(*(book.days for book in books[1:]), strict=True)
    if (any(len({row.state for row in day}) != 1 for day in states)
            or any(book.net is None for book in books)
            or any(book.closed < 4 for book in books[1:])):
        return Trial(split, delay, tuple(books), (), 'Inconclusive')
    pairs = tuple(_compare(candidate, other) for other in (cash, frozen, a, b))
    passed = clears_hurdles(pairs, drawdown=candidate.drawdown, frozen_drawdown=frozen.drawdown)
    return Trial(split, delay, tuple(books), pairs, 'Threshold met' if passed else 'Below threshold')


def evaluate(registration: study.Registration) -> Evaluation:
    """Recheck the fixed design first. Only the built-in synthetic panel can run."""
    current = study.register()
    if type(registration) is not study.Registration or registration != current:
        raise ValueError('Study registration changed')
    with localcontext(Context(prec=50)) as context:
        context.traps[Inexact] = True
        trials = tuple(_trial(split, delay, tuple(s for s in current.sessions if s.split == split))
                       for split in study.SPLITS for delay in study.DELAYS)
    return Evaluation(current, trials)

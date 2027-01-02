"""Behavior of the fixed, synthetic P16 comparison. No market or account inputs."""
import re
from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal as D, localcontext
from itertools import pairwise
from unittest.mock import Mock

import pytest

from backend.engines.accounting.statement import combined_statement
from backend.engines.accounting.trades import Fill, Opening, Transfer
from backend.engines.learning import evaluation, examples, study
from backend.engines.reporting.evaluation import render
from backend.engines.research import archive_eligibility, pilot


@pytest.fixture(scope='module')
def result():
    return evaluation.evaluate(study.register())


def test_registration_rejects_reselection_or_rule_drift_before_any_receipt(monkeypatch):
    preflight = Mock(wraps=archive_eligibility.preflight)
    monkeypatch.setattr(archive_eligibility, 'preflight', preflight)
    registration = study.register()
    assert registration.baseline_hash == pilot.verify()
    assert {s.day for s in registration.sessions} == {
        date(year, 3, day) for year in (2019, 2024) for day in (5, 6, 12, 13, 19, 20, 26, 27)}
    assert registration.sessions[8].start > registration.sessions[7].cutoff + timedelta(days=29)

    assert registration.cutoff == preflight.call_args.kwargs['cutoff'] == datetime(2026, 1, 1, tzinfo=UTC)
    cases = {(case.identity.session, case.identity.instrument): case
             for case in preflight.call_args.args[0]}
    for session in registration.sessions:
        day = session.day
        # The March 5–6 pair precedes the New York offset change in both years.
        hour = 17 if day.day in (5, 6) else 16
        seal = datetime(day.year, 3, day.day, hour, 30, 4, 999999, tzinfo=UTC)
        decision = datetime(day.year, 3, day.day, hour, 30, 6, tzinfo=UTC)
        cutoff = datetime.combine(day + timedelta(days=1), time.min, UTC)
        assert (session.decision, session.cutoff) == (decision, cutoff)
        for symbol in pilot.SYMBOLS:
            case = cases[day.isoformat(), symbol]
            assert case.inputs[1] == seal
            assert case.decision == decision
            assert case.outcome == (decision, cutoff)

    monkeypatch.setattr(examples, 'account', lambda *args: pytest.fail('Outcome read'))
    for altered in (replace(registration, sessions=registration.sessions[1:]),
                    replace(registration, digest='changed'),
                    replace(registration, cutoff=registration.cutoff + timedelta(days=1))):
        with pytest.raises(ValueError, match='registration'):
            evaluation.evaluate(altered)
    monkeypatch.setattr(study, 'BILL_CENTS', 0)
    with pytest.raises(ValueError, match='registration'):
        evaluation.evaluate(registration)


def test_protection_includes_the_warmup_before_the_first_decision(monkeypatch):
    first = study.register().sessions[0]
    windows = archive_eligibility.protected_windows()
    windows[0].update(starts_at=(first.start - timedelta(hours=1)).isoformat(),
                      ends_at=first.start.isoformat())
    monkeypatch.setattr(archive_eligibility, 'protected_windows', lambda: windows)
    with pytest.raises(ValueError, match='Protected'):
        study.register()


def test_trading_beats_leader_but_loses_to_cash_after_idle_days_and_fees(result):
    trial = result.trials[0]
    cash, leader, _, _, candidate = trial.books
    assert cash.spend == cash.net == 0
    assert [r.state for r in candidate.days] == [
        'Closed', 'Idle', 'Closed', 'Rejected', 'Closed', 'Nonfill', 'Closed', 'Closed']
    assert [r.statement.combined_usd for r in candidate.days if r.state != 'Closed'] == [-1] * 3
    assert candidate.gross == D('1.36')
    assert candidate.fees == D('0.016272')
    assert candidate.spend == 8
    assert candidate.net == D('-6.656272')
    assert candidate.cumulative_net[0] == 0
    assert candidate.cumulative_net[-1] == candidate.net
    assert [end - start for start, end in pairwise(candidate.cumulative_net)] == [
        row.statement.combined_usd for row in candidate.days]
    assert leader.net < candidate.net < cash.net
    assert candidate.drawdown == -candidate.net
    assert trial.verdict == 'Below threshold'
    assert not result.qualifying and result.confirmation == 'Not run'


def test_comparisons_include_all_dates_and_preserve_two_day_blocks(result):
    trial = result.trials[0]
    assert [p.comparator for p in trial.pairs] == ['Cash', 'Frozen rule', 'Control A', 'Control B']
    pair = trial.pairs[1]
    assert pair.daily == (D('.239952'), 0, D('.079984'), 0, D('.319936'), 0, D('.159968'), D('.159968'))
    assert pair.mean == D('.119976')
    # The thirteenth ordered block sum is .559888. Treating days as
    # independent or ignoring the idle dates gives a different lower bound.
    assert pair.lower == D('.069986')
    assert trial.pairs[-1].mean > 0 and trial.pairs[-1].lower == 0
    assert result.trials[2].pairs[2].daily != trial.pairs[2].daily


def test_each_comparator_and_the_drawdown_limit_can_block_a_favorable_mean():
    comparisons = tuple(evaluation.Pair(name, (D('.02'),) * 8, D('.02'), D('.02'))
                        for name in ('Cash', 'Frozen rule', 'Control A', 'Control B'))
    limits = dict(drawdown=D('1'), frozen_drawdown=D('1'))
    assert evaluation.clears_hurdles(comparisons, **limits)
    assert not evaluation.clears_hurdles(comparisons, drawdown=D('1.01'), frozen_drawdown=D('1'))
    for i, pair in enumerate(comparisons):
        tied = replace(pair, lower=D('.01') if i else D(0))
        assert not evaluation.clears_hurdles(comparisons[:i] + (tied,) + comparisons[i+1:], **limits)
    with pytest.raises(ValueError, match='comparator'):
        evaluation.clears_hurdles(comparisons[:-1], **limits)


def test_delay_preserves_picks_and_exposure_but_changes_execution_and_profit(result):
    assert [(t.split, t.delay) for t in result.trials] == [
        ('Development', 0), ('Development', 2), ('Validation', 0), ('Validation', 2)]
    owners, runs, usage = set(), set(), set()
    for trial in result.trials:
        for book in trial.books:
            assert len(book.days) == 8
            for row in book.days:
                bill = row.statement
                owners.add(bill.scope.book)
                runs.add(bill.scope.book.run)
                usage.add(bill.scope.usage)
                assert bill.cutoff == row.session.cutoff
                assert bill.trading.external_cash_flow_usd == 10000
    assert len(owners) == len(runs) == len(usage) == 160
    regular, slow = result.trials[:2]
    for before, delayed in zip(regular.books, slow.books, strict=True):
        if before.arm != 'Cash':
            assert before.net > delayed.net
        for left, right in zip(before.days, delayed.days, strict=True):
            assert left.statement.scope.book.symbol == right.statement.scope.book.symbol
            for row in (left, right):
                fills = [e for e in row.statement.trading.inputs if isinstance(e.data, Fill)]
                if row.state == 'Closed':
                    buy, sell = fills
                    assert buy.data.price_usd == 100
                    assert buy.data.quantity == sell.data.quantity == D('.08')
                    assert buy.at == row.session.decision + timedelta(seconds=2 + row.delay)
                    assert sell.at == row.session.decision + timedelta(seconds=1194 + row.delay)
                else:
                    assert not fills


def test_missed_exit_keeps_the_day_and_blocks_the_entire_paired_result(result):
    delayed = result.trials[-1]
    blocked = delayed.books[-1]
    assert blocked.closed == 4 and blocked.spend == 8
    assert blocked.days[-1].state == 'Missed exit'
    assert blocked.days[-1].statement.trading.open_quantity == D('.08')
    assert blocked.net is blocked.drawdown is None
    assert blocked.cumulative_net == ()
    assert delayed.books[1].net is not None
    assert delayed.pairs == ()
    assert result.verdict == delayed.verdict == 'Inconclusive'
    with localcontext() as context:
        context.prec = 3
        assert evaluation.evaluate(result.registration) == result


@pytest.mark.parametrize(('problem', 'message'), [
    ('wrong day', 'Evidence outside registered book or cutoff'),
    ('wrong book', 'Evidence outside registered book or cutoff'),
    ('wrong schedule', 'Incompatible exposure or execution timing'),
    ('wrong bill', 'Incompatible fee or operating plan'),
])
def test_incompatible_accounting_receipts_never_enter_a_comparison(monkeypatch, problem, message):
    account = examples.account

    def mismatch(session, delay, arm):
        row = account(session, delay, arm)
        if arm != 'Challenger':
            return row
        if problem == 'wrong bill':
            return replace(row, statement=replace(row.statement, operating_cost_usd=D(0)))
        if problem == 'wrong day':
            return replace(row, statement=replace(row.statement, cutoff=session.cutoff + study.DAY))
        if problem == 'wrong book':
            return replace(row, statement=account(session, delay, 'Control A').statement)
        trade = row.statement.trading
        shift = timedelta(seconds=2)
        inputs = tuple(
            replace(event, at=event.at + shift, known_at=event.known_at + shift)
            if isinstance(event.data, Fill) else event
            for event in trade.inputs
        )
        return replace(row, statement=replace(row.statement, trading=replace(trade, inputs=inputs)))

    monkeypatch.setattr(examples, 'account', mismatch)
    with pytest.raises(ValueError, match=message):
        evaluation.evaluate(study.register())


def test_unmatched_nonfill_blocks_comparison_even_with_complete_books(monkeypatch):
    account = examples.account

    def without_execution(deliveries, rows, **kwargs):
        opening_and_funding = [delivery for delivery in deliveries
                               if isinstance(delivery.event.data, (Opening, Transfer))]
        return combined_statement(opening_and_funding, rows, **kwargs)

    def unmatched(session, delay, arm):
        if (session.day, delay, arm) == (date(2019, 3, 5), 0, 'Challenger'):
            with monkeypatch.context() as patch:
                patch.setattr(examples, 'combined_statement', without_execution)
                return replace(account(session, delay, arm), state='Nonfill')
        return account(session, delay, arm)

    monkeypatch.setattr(examples, 'account', unmatched)
    trial = evaluation.evaluate(study.register()).trials[0]
    trading_books = trial.books[1:]
    assert [book.days[0].state for book in trading_books] == ['Closed'] * 3 + ['Nonfill']
    nonfill = trading_books[-1].days[0].statement
    assert nonfill.trading.open_quantity == nonfill.trading.fees.standalone_usd == 0
    assert nonfill.operating_cost_usd == 1 and nonfill.combined_usd == -1
    assert all(book.net is not None for book in trial.books)
    assert all(book.closed >= 4 for book in trading_books)
    assert trial.verdict == 'Inconclusive' and trial.pairs == ()


def test_missing_cost_is_unknown_even_when_the_exit_is_flat(monkeypatch):
    account = examples.account

    def incomplete(session, delay, arm):
        row = account(session, delay, arm)
        if arm == 'Frozen rule' and session.day == date(2019, 3, 5):
            return replace(row, statement=replace(row.statement, status='unknown',
                           issues=('missing_plan',), combined_usd=None, operating_cost_usd=None))
        return row

    monkeypatch.setattr(examples, 'account', incomplete)
    trial = evaluation.evaluate(study.register()).trials[0]
    assert trial.books[1].spend is trial.books[1].net is None
    assert trial.verdict == 'Inconclusive' and not trial.pairs


def test_report_shows_cost_reversal_and_withholds_delayed_validation_comparison():
    page = ' '.join(re.sub(r'<[^>]+>', ' ', render()).split())
    development = page.split('Challenger · Development', 1)[1].split('All four trials', 1)[0]
    assert 'Before costs $1.36' in development
    assert 'After costs −$6.66' in development

    delayed = page.split('Validation · +2 seconds', 1)[1].split('Study rules and registration', 1)[0]
    assert delayed.startswith(' Challenger Unknown Inconclusive ')
    assert 'Comparison withheld. Check unresolved exits' in delayed
    assert 'Challenger advantage per day' not in delayed
    assert '5th percentile' not in delayed
    challenger = delayed.split('Challenger Gross', 1)[1].split('Drawdown', 1)[0]
    assert challenger.split(' Net ', 1)[1].strip() == 'Unknown'

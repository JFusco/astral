"""Synthetic whole-day replay. Clocks are offsets from the end of the service day."""
from dataclasses import FrozenInstanceError, replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D, localcontext

import pytest

from backend.engines.accounting import expenses as costs
from backend.engines.accounting import trades
from backend.engines.accounting.statement import StatementScope, combined_statement
from backend.engines.telemetry import usage


def at(seconds):
    return datetime(2024, 3, 1, tzinfo=timezone.utc) + timedelta(seconds=seconds)


DAY = at(-1).date()
END = at(0).date()
BOOK = trades.Scope('run', 'session', 'book', 'A', 'venue', 'simulation', 'feed',
                    D('0.0001'), D('0.01'))
USAGE = usage.Scope(1, 2, 3)
SCOPE = StatementScope(DAY, BOOK, USAGE, frozenset({11}))


def record(name, second, data, *, book=BOOK, expires=None):
    owner = {trades.Opening: 'Accounting', trades.Transfer: 'Accounting',
             trades.Fill: 'Execution', trades.Fee: 'Execution', trades.Mark: 'Research'}
    return trades.Delivery(name, trades.Event(
        book, owner[type(data)], name, 'attempt-' + name, 'original',
        at(second), at(second), data, expires_at=expires))


OPEN = record('open', -86400, trades.Opening(D(0), None))
BUY = record('buy', -300, trades.Fill('entry', 'buy', D(10), D(100), ('commission',)))
SELL = record('sell', -60, trades.Fill('exit', 'sell', D(4), D(102), ()))
MARK = record('mark', -5, trades.Mark(D(101)), expires=at(120))
FEE = record('commission', -200, trades.Fee('commission', 'standalone-usd',
             D('1.40'), 'USD', 'estimated'), expires=at(90))
POSTED = trades.Delivery('posted', replace(
    FEE.event, revision_id='posted', previous_revision_id='original', known_at=at(10),
    data=replace(FEE.event.data, amount=D('1.50'), status='confirmed'), expires_at=None))
TRADES = (OPEN, BUY, FEE, SELL, MARK)
RATE = costs.Rate('requests', 10, D('0.05'), frozenset({'completed'}), frozenset())
PLAN = costs.Plan(11, 8, 9, 1, DAY, END, 'USD', 100, (RATE,), at(-86400))
INVENTORY = costs.Coverage(DAY, frozenset({(USAGE, 1)}), at(0))
ROW = dict(version=usage.VERSION, run_id=1, book_id=2, session_id=3, event_id=1,
           attempt_id=1, delivery_id=1, provider_id=8, service_id=9, plan_version=1,
           source_id=7, unit='requests', units=20, outcome='completed',
           event_at=at(-80), started_at=at(-80), finished_at=at(-79),
           available_at=at(-78), received_at=at(-76))
FIXED = costs.Posting(PLAN.fixed_charge, 1, 'USD', 100, frozenset(), at(0))
INVOICE = costs.Posting(costs.Charge(11, DAY, END, 'requests'), 2, 'USD', 65,
                        frozenset(), at(20))


def replay(deliveries=TRADES, rows=(ROW,), *, scope=SCOPE, cutoff=at(0),
           plans=(PLAN,), coverage=(INVENTORY,), postings=(FIXED, INVOICE), **options):
    return combined_statement(deliveries, rows, scope=scope, cutoff=cutoff, plans=plans,
                              coverage=coverage, postings=postings, **options)


def test_late_fees_and_invoice_replace_only_their_own_estimates_and_preserve_prior_views():
    original = replay(postings=[FIXED])
    assert original.scope == SCOPE and original.cutoff == at(0)
    assert (original.trading.realized_usd, original.trading.unrealized_usd) == (8, 6)
    assert original.trading.fees.additional_cost_usd == D('1.40')
    assert original.trading.trading_net_usd == D('12.60')
    assert [(line.amount_cents, line.status) for line in original.daily_lines] == [
        (100, 'confirmed'), (50, 'estimated')]
    assert original.operating_cost_usd == D('1.50')
    assert original.combined_usd == D('11.10') and original.status == 'estimated'

    log = (POSTED, *TRADES, POSTED, replace(BUY, delivery_id='retry'))
    mid = replay(log, cutoff=at(10))
    assert mid.combined_usd == D('11.00') and mid.status == 'estimated'
    assert mid.trading.fees.status == 'confirmed'
    final = replay(log, cutoff=at(20))
    assert final.trading.fees.additional_cost_usd == D('1.50')
    assert final.trading.trading_net_usd == D('12.50')
    assert final.operating_cost_usd == D('1.65')
    assert final.combined_usd == D('10.85') and final.status == 'costs-confirmed'
    assert final.mode == 'synthetic' and final.issues == ()
    assert POSTED.event in final.trading.inputs and final.daily_lines[1].posting == INVOICE
    assert replay(log, cutoff=at(20), postings=[INVOICE]).status == 'estimated'
    assert replay(reversed(log), [dict(ROW, delivery_id=2, received_at=at(1)), ROW, ROW],
                  cutoff=at(20), postings=[INVOICE, INVOICE, FIXED]) == final
    assert replay(log) == original
    with pytest.raises(FrozenInstanceError):
        original.combined_usd = D(0)


def test_estimated_trading_fee_keeps_combined_result_estimated_after_operating_charges_post():
    result = replay(cutoff=at(20))
    assert [line.status for line in result.daily_lines] == ['confirmed', 'confirmed']
    assert result.trading.fees.status == 'estimated'
    assert result.combined_usd == D('10.95') and result.status == 'estimated'


def test_multiday_allowance_uses_prior_attempts_but_only_this_day_enters_the_statement():
    start, end = at(-90000).date(), at(86400).date()
    plan = replace(PLAN, start=start, end=end, fixed_cents=301, known_at=at(-172800))
    prior = dict(ROW, attempt_id=2, event_id=2, delivery_id=2, units=7,
                 event_at=at(-90000), started_at=at(-90000), finished_at=at(-90000),
                 available_at=at(-90000), received_at=at(-90000))
    coverage = [costs.Coverage(start, frozenset({(USAGE, 2)}), at(-86400)),
                INVENTORY, costs.Coverage(END, frozenset(), at(86400))]
    result = replay([OPEN], [ROW, prior], cutoff=at(86400), plans=[plan], coverage=coverage,
                    postings=[], budgets=[costs.Budget(11, 'USD', 5000, at(0))])
    assert result.expenses.total_cents == 386
    assert [line.amount_cents for line in result.daily_lines] == [100, 85]
    assert result.trading.trading_net_usd == 0
    assert result.combined_usd == D('-1.85') and result.status == 'estimated'


def test_idle_day_with_a_real_fixed_cost_and_external_cash_flows_is_a_loss():
    deposit = record('cash-in', -100, trades.Transfer(D(5000), 'USD'))
    withdrawal = record('cash-out', -50, trades.Transfer(D(-1000), 'USD'))
    result = replay([OPEN, deposit, withdrawal], [], coverage=[replace(INVENTORY, expected=frozenset())])
    assert result.trading.external_cash_flow_usd == 4000
    assert result.trading.cash_change_usd == 4000
    assert result.trading.trading_net_usd == 0 and result.combined_usd == -1
    assert result.status == 'costs-confirmed'


def test_embedded_costs_are_informational_and_subcent_execution_fees_remain_exact():
    entry = record('buy', -300, replace(BUY.event.data, charge_ids=('spread', 'tiny')))
    embedded = record('spread', -300, trades.Fee(
        'spread', 'embedded-usd', D(2), 'USD', 'confirmed'))
    tiny = record('tiny', -300, trades.Fee(
        'tiny', 'standalone-usd', D('0.0037'), 'USD', 'confirmed'))
    with localcontext() as context:
        context.prec = 2
        result = replay([OPEN, entry, embedded, tiny, SELL, MARK])
    assert result.trading.fees.embedded_usd == 2
    assert result.trading.trading_net_usd == D('13.9963')
    assert result.combined_usd == D('12.4963')


def test_unknown_embedded_fee_withholds_combined_result_with_both_source_amounts_known():
    embedded = record('commission', -200, trades.Fee(
        'commission', 'embedded-usd', None, 'USD', 'unknown'))
    result = replay((OPEN, BUY, embedded, SELL, MARK), cutoff=at(20))
    assert result.trading.trading_net_usd == D('14')
    assert result.operating_cost_usd == D('1.65')
    assert 'unknown_fee' in result.issues
    assert result.combined_usd is None and result.status == 'unknown'


def test_a_late_fill_updates_its_event_day_while_a_new_day_cannot_enter_that_statement():
    sale = replace(SELL, event=replace(SELL.event, known_at=at(4)))
    rows = [OPEN, BUY, FEE, MARK, sale]
    assert replay(rows).trading.open_quantity == 10
    assert replay(rows, cutoff=at(4)).trading.open_quantity == 6
    next_day = record('new', 0, trades.Fill('new', 'buy', D(1), D(101), ()))
    with pytest.raises(ValueError, match='service day'):
        replay([*rows, next_day])


@pytest.mark.parametrize('options,reason', [
    ({'deliveries': TRADES[1:]}, 'missing_opening'),
    ({'deliveries': (OPEN, BUY, SELL, MARK)}, 'missing_fee_coverage'),
    ({'deliveries': (OPEN, BUY, SELL, FEE)}, 'missing_mark'),
    ({'cutoff': at(90)}, 'expired_fee'),
    ({'cutoff': at(120), 'deliveries': (*TRADES, POSTED)}, 'expired_mark'),
], ids=['missing-basis', 'unbounded-fee', 'no-mark', 'expired-fee', 'expired-mark'])
def test_unavailable_trading_evidence_preserves_known_operating_costs(options, reason):
    result = replay(**options)
    assert reason in result.issues and result.combined_usd is None and result.status == 'unknown'
    assert result.operating_cost_usd is not None


@pytest.mark.parametrize('options,reason', [
    ({'coverage': []}, 'incomplete_coverage'),
    ({'rows': []}, 'incomplete_coverage'),
    ({'scope': replace(SCOPE, plan_ids=frozenset({11, 12}))}, 'missing_plan'),
    ({'plans': [replace(PLAN, currency='EUR')], 'postings': []}, 'unsupported_conversion'),
    ({'rows': [dict(ROW, units=None)]}, 'unknown_units'),
], ids=['missing-inventory', 'missing-attempt', 'omitted-subscription', 'currency', 'unmeasured'])
def test_incomplete_costs_withhold_combined_result_but_preserve_trading(options, reason):
    result = replay(**options)
    assert result.trading.trading_net_usd == D('12.60')
    assert reason in result.issues and result.operating_cost_usd is None
    assert result.combined_usd is None and result.status == 'unknown'


def test_expenses_from_other_days_cannot_imply_a_free_day_outside_the_only_plan():
    yesterday = at(-90000).date()
    prior = replace(PLAN, start=yesterday, end=DAY, known_at=at(-172800))
    idle = costs.Coverage(yesterday, frozenset(), at(-86400))
    result = replay([OPEN], [], plans=[prior], coverage=[idle], postings=[])
    assert result.expenses.total_cents == 100 and result.daily_lines == ()
    assert 'missing_plan' in result.issues and result.combined_usd is None


def test_visible_foreign_activity_in_the_allowance_history_cannot_subsidize_the_book():
    start = at(-90000).date()
    plan = replace(PLAN, start=start, known_at=at(-172800))
    foreign = replace(USAGE, book_id=99)
    prior = dict(ROW, book_id=99, event_at=at(-90000), started_at=at(-90000),
                 finished_at=at(-90000), available_at=at(-90000), received_at=at(-90000))
    inventory = costs.Coverage(start, frozenset({(foreign, 1)}), at(-86400))
    for rows in [[ROW], [prior, ROW]]:
        with pytest.raises(ValueError, match='Shared usage'):
            replay(rows=rows, plans=[plan], coverage=[inventory, INVENTORY], postings=[])


@pytest.mark.parametrize('options', [
    {'cutoff': at(-1)},
    {'cutoff': at(0).replace(tzinfo=None)},
    {'scope': replace(SCOPE, book=replace(BOOK, session='other'))},
    {'scope': replace(SCOPE, usage=replace(USAGE, session_id=4))},
    {'scope': replace(SCOPE, plan_ids=frozenset({22}))},
    {'deliveries': [OPEN, record('other', -86400, trades.Opening(D(0), None),
                                 book=replace(BOOK, book='other'))]},
    {'deliveries': [record('open', -86400, trades.Opening(D(1), None)), MARK]},
    {'deliveries': [record('open', -86399, trades.Opening(D(0), None))]},
    {'deliveries': [OPEN, record('in', -100, trades.Transfer(D(1), 'A', D(50))), MARK]},
    {'deliveries': [OPEN, record('prior', -86401, trades.Mark(D(100)), expires=at(55))]},
], ids=['open-day', 'naive-clock', 'wrong-session', 'other-usage', 'other-plan',
        'two-books', 'carry-in', 'late-opening', 'asset-transfer', 'prior-mark'])
def test_incompatible_intervals_and_owners_are_rejected(options):
    with pytest.raises(ValueError):
        replay(**options)


def test_conflicting_posting_cannot_rewrite_an_earlier_statement():
    invoices = [FIXED, INVOICE, replace(INVOICE, amount_cents=85)]
    assert replay(postings=invoices) == replay()
    with pytest.raises(ValueError, match='Conflicting'):
        replay(postings=invoices, cutoff=at(20))

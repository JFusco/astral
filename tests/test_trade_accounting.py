"""Invented replay records and controlled UTC clocks only."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D, localcontext

import pytest

from backend.trade_accounting import (
    Delivery, Event, Fee, Fill, Mark, Opening, Scope, Transfer, trade_statements,
)


BOOK = Scope('trial', 'day', 'baseline', 'A', 'venue', 'simulation', 'feed',
             D('0.00000001'), D('0.01'))


def at(second):
    return datetime(2027, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=second)


def record(name, second, data, *, book=BOOK, known=None, expires=None):
    producer = {Opening: 'Accounting', Transfer: 'Accounting', Fill: 'Execution',
                Fee: 'Execution', Mark: 'Research'}[type(data)]
    return Delivery(name, Event(book, producer, name, f'attempt-{name}', 'v1', at(second),
                                at(second if known is None else known), data,
                                expires_at=None if expires is None else at(expires)))


def revise(original, second, data, *, revision='v2', expires=None):
    return Delivery(f'{original.delivery_id}-{revision}', replace(
        original.event, revision_id=revision, previous_revision_id=original.event.revision_id,
        data=data, known_at=at(second), expires_at=None if expires is None else at(expires)))


def statement(*records, cutoff=10):
    result, = trade_statements(records, cutoff=at(cutoff))
    return result


OPEN = record('open', 0, Opening(D(0), None))
BUY = record('buy', 1, Fill('entry', 'buy', D('10'), D('100'), ()))
SELL = record('sell', 4, Fill('exit', 'sell', D('4'), D('102'), ()))
MARK = record('mark', 5, Mark(D('101')), expires=15)


def test_posted_commission_replaces_estimate_without_multiplying_partial_fills_or_redeliveries():
    first = record('first', 1, Fill('order', 'buy', D(3), D(100), ('commission',)))
    second = record('second', 2, Fill('order', 'buy', D(7), D(100), ('commission',)))
    estimate = record('cost', 3, Fee('commission', 'standalone-usd', D('1.40'), 'USD', 'estimated'),
                      expires=12)
    posted = revise(estimate, 9, replace(estimate.event.data, amount=D('1.50'), status='confirmed'))
    original = [OPEN, first, second, SELL, MARK, estimate]
    earlier = statement(*original, cutoff=8)
    deliveries = [*original, posted, posted, replace(first, delivery_id='copy'),
                  replace(posted, delivery_id='resend')]
    assert statement(*reversed(deliveries), cutoff=8) == earlier
    assert earlier.fees.status == 'estimated'
    assert earlier.trading_net_usd == D('12.60')
    revised = statement(*deliveries, cutoff=9)
    assert revised == statement(*reversed(deliveries), cutoff=9)
    assert revised.fees.status == 'confirmed'
    assert revised.fees.additional_cost_usd == D('1.50')
    assert (revised.realized_usd, revised.open_quantity, revised.unrealized_usd) == (8, 6, 6)
    assert revised.trading_net_usd == D('12.50')
    assert revised.cash_change_usd + revised.marked_value_usd == revised.trading_net_usd
    assert [(r.event_id, r.revision_id) for r in revised.inputs if isinstance(r.data, Fee)] == [('cost', 'v2')]


def test_cash_and_asset_fees_reconcile_without_recharging_included_or_price_embedded_costs():
    # The earlier lot survives the asset debit on the later acquisition.
    opening = record('open', 0, Opening(D('.1'), D(90)))
    buy = record('buy', 1, Fill('in', 'buy', D('1.5'), D(100), ('base', 'in', 'spread'), D('-151')))
    sell = record('sell', 3, Fill('out', 'sell', D(1), D(120), ('out',), D('119.50')))
    records = [
        opening, buy, sell, record('mark', 4, Mark(D(105)), expires=11),
        record('base', 2, Fee('base', 'asset-debit', D('.1'), 'A', 'confirmed')),
        record('in', 2, Fee('in', 'included-usd', D(1), 'USD', 'confirmed')),
        record('out', 3, Fee('out', 'included-usd', D('.50'), 'USD', 'confirmed')),
        record('spread', 2, Fee('spread', 'embedded-usd', D(2), 'USD', 'confirmed')),
        record('other', 4, Fee('other', 'standalone-usd', D('.25'), 'USD', 'confirmed')),
    ]
    result = statement(*records, replace(records[4], delivery_id='duplicate'))
    assert result.fees.asset_quantity == D('.1')
    assert result.fees.asset_cost_usd == 10
    assert result.fees.included_usd == D('1.50')
    assert result.fees.embedded_usd == 2
    assert result.fees.standalone_usd == D('.25')
    assert result.fees.additional_cost_usd == D('11.75')
    assert result.cash_change_usd == D('-31.75')
    assert (result.realized_usd, result.open_quantity, result.open_basis_usd) == (21, D('.5'), 50)
    assert result.trading_net_usd == D('11.75')
    assert result.trading_net_usd == result.cash_change_usd + result.marked_value_usd - 9


def test_a_late_execution_correction_keeps_the_first_usable_time_for_fifo_ties():
    first = record('z', 1, Fill('entry', 'buy', D(3), D(100), ()), known=2)
    second = record('a', 1, Fill('entry', 'buy', D(3), D(101), ()), known=3)
    correction = revise(first, 8, replace(first.event.data, quantity=D(2)))
    rows = [OPEN, second, first, SELL, MARK, correction]
    assert statement(*rows, cutoff=7).realized_usd == 7
    revised = statement(*rows)
    assert (revised.realized_usd, revised.open_quantity, revised.open_basis_usd) == (6, 1, 101)


def test_a_sale_cannot_borrow_lots_from_another_book_or_instrument():
    variants = [replace(BOOK, book='other'), replace(BOOK, symbol='B')]
    rows = [OPEN, BUY, MARK]
    for i, scope in enumerate(variants):
        rows.extend([record(f'open-{i}', 0, OPEN.event.data, book=scope),
                     record(f'sell-{i}', 2, SELL.event.data, book=scope)])
    results = {s.scope: s for s in trade_statements(reversed(rows), cutoff=at(10))}
    assert results[BOOK].open_quantity == 10
    assert results[BOOK].trading_net_usd == 10
    for scope in variants:
        result = results[scope]
        assert 'insufficient_same_book_inventory' in result.issues
        assert result.realized_usd is result.open_quantity is result.trading_net_usd is None


def test_deposits_withdrawals_and_transferred_lots_are_not_profit():
    result = statement(
        record('open', 0, Opening(D(1), D(10))),
        record('deposit', 1, Transfer(D(200), 'USD')),
        record('withdraw', 2, Transfer(D(-50), 'USD')),
        record('incoming', 3, Transfer(D(2), 'A', D(20))),
        record('outgoing', 4, Transfer(D('-1.25'), 'A')),
        record('sold', 5, Fill('order', 'sell', D(1), D(25), ())),
        record('quote', 6, Mark(D(30)), expires=11),
    )
    assert (result.external_cash_flow_usd, result.cash_change_usd) == (150, 175)
    assert (result.realized_usd, result.open_quantity, result.open_basis_usd) == (5, D('.75'), 15)
    assert result.trading_net_usd == D('12.50')


def test_missing_opening_or_unknown_basis_withholds_only_dependent_gains():
    unknown = record('open', 0, Opening(D(4), None))
    no_opening = statement(BUY, MARK)
    assert 'missing_opening' in no_opening.issues
    assert no_opening.open_quantity is no_opening.trading_net_usd is None
    held = statement(unknown, MARK)
    assert held.marked_value_usd == 404
    assert held.unrealized_usd is held.trading_net_usd is None
    disposed = statement(unknown, BUY, SELL, MARK)
    assert disposed.realized_usd is disposed.trading_net_usd is None
    assert disposed.unrealized_usd == 10
    restored = statement(unknown, BUY, SELL, MARK, revise(unknown, 9, Opening(D(4), D(0))))
    assert restored.trading_net_usd == 418


def test_latest_observation_expiry_and_availability_control_valuation_but_flat_needs_no_mark():
    stale = record('new', 7, Mark(D(999)), expires=10)
    later = record('late', 8, Mark(D(103)), known=11, expires=14)
    missing = statement(OPEN, BUY, SELL, later)
    assert 'missing_mark' in missing.issues
    assert missing.trading_net_usd is None
    rows = [OPEN, BUY, SELL, MARK, stale, later]
    expired = statement(*rows)
    assert expired.mark_at == at(7)
    assert expired.realized_usd == 8
    assert 'expired_mark' in expired.issues
    assert expired.marked_value_usd is expired.unrealized_usd is expired.trading_net_usd is None
    assert statement(*rows, cutoff=11).trading_net_usd == 26
    flat = statement(OPEN, BUY, SELL, stale, record('flat', 8, Fill('end', 'sell', D(6), D(98), ())))
    assert flat.trading_net_usd == -4


@pytest.mark.parametrize('status,amount,expiry,reason', [
    ('unknown', None, None, 'unknown_fee'),
    ('estimated', D('.50'), 10, 'expired_fee'),
])
def test_unbounded_cash_fees_do_not_erase_known_gross_results(status, amount, expiry, reason):
    fee = record('fee', 4, Fee('id', 'standalone-usd', amount, 'USD', status), expires=expiry)
    result = statement(OPEN, BUY, SELL, MARK, fee)
    assert reason in result.issues
    assert (result.realized_usd, result.unrealized_usd) == (8, 6)
    assert result.fees.status == 'unknown'
    assert result.fees.standalone_usd is result.cash_change_usd is result.trading_net_usd is None


def test_unknown_debit_and_missing_fee_evidence_cannot_create_spendable_units():
    buy = record('buy', 1, replace(BUY.event.data, charge_ids=('fee',)))
    fee = record('fee', 1, Fee('fee', 'asset-debit', None, 'A', 'unknown'))
    for records in [(buy,), (buy, fee), (record('x', 1, replace(BUY.event.data, charge_ids=None)),)]:
        result = statement(OPEN, *records, MARK)
        assert result.open_quantity is result.marked_value_usd is result.trading_net_usd is None
        assert result.fees.status == 'unknown'
        if 'missing_fee_coverage' in result.issues:
            assert result.fees.standalone_usd is result.fees.included_usd is None
            assert result.cash_change_usd is None
    corrected = revise(fee, 9, replace(fee.event.data, amount=D('.01'), status='confirmed'))
    result = statement(OPEN, buy, fee, corrected, MARK)
    assert result.open_quantity == D('9.99')
    assert result.trading_net_usd == D('8.99')


def test_offsetting_fill_cash_errors_cannot_reconcile_at_statement_level():
    buy = record('buy', 1, replace(BUY.event.data, net_cash_usd=D('-1001')))
    sell = record('sell', 2, replace(SELL.event.data, net_cash_usd=D('409')))
    result = statement(OPEN, buy, sell, MARK)
    assert 'unreconciled_fill_cash' in result.issues
    assert result.cash_change_usd is result.trading_net_usd is None


def test_decimal_arithmetic_is_exact_despite_the_callers_precision():
    buy = record('buy', 1, Fill('a', 'buy', D('.00000003'), D('987654.01'), ()))
    sell = record('sell', 2, Fill('b', 'sell', D('.00000001'), D('987654.02'), ()))
    mark = record('quote', 3, Mark(D('987654.03')), expires=11)
    with localcontext() as context:
        context.prec = 2
        result = statement(OPEN, buy, sell, mark)
    assert result.trading_net_usd == D('.0000000005')
    assert result.cash_change_usd == D('-.0197530801')


FEE = record('fee', 2, Fee('commission', 'standalone-usd', D(1), 'USD', 'confirmed'))


def test_only_shared_economic_ids_deduplicate_identical_looking_executions_and_charges():
    fill = Fill('same-order', 'buy', D(1), D(100), ('commission',))
    result = statement(OPEN, record('one', 1, fill), record('two', 1, fill), MARK, FEE,
                       record('alias', 2, FEE.event.data, known=4),
                       record('other', 2, replace(FEE.event.data, charge_id='other')))
    assert result.open_quantity == 2
    assert result.fees.standalone_usd == 2
    assert result.cash_change_usd == -202
    assert result.trading_net_usd == 0


def test_an_asset_debit_cannot_be_shared_across_fills_or_exceed_its_acquisition():
    fill = Fill('order', 'buy', D(1), D(100), ('base',))
    fee = Fee('base', 'asset-debit', D('.1'), 'A', 'confirmed')
    with pytest.raises(ValueError, match='Ambiguous fee'):
        statement(OPEN, record('a', 1, fill), record('b', 2, fill), record('c', 3, fee))
    with pytest.raises(ValueError, match='exceeds acquisition'):
        statement(OPEN, record('a', 1, fill), record('c', 3, replace(fee, amount=D('1.1'))))


def test_a_conflicting_future_delivery_cannot_invalidate_an_earlier_view():
    future = record('buy', 1, replace(BUY.event.data, quantity=D(20)), known=12)
    assert statement(OPEN, BUY, MARK, future) == statement(OPEN, BUY, MARK)
    with pytest.raises(ValueError, match='Conflicting duplicate'):
        statement(OPEN, BUY, MARK, future, cutoff=12)


@pytest.mark.parametrize('rows,reason', [
    ([replace(BUY, event=SELL.event)], 'Conflicting duplicate'),
    ([record('duplicate-opening', 1, OPEN.event.data)], 'single opening'),
    ([record('alias', 2, replace(FEE.event.data, amount=D(2)))], 'economic charge'),
    ([revise(FEE, 5, replace(FEE.event.data, charge_id='different'))], 'economic identity'),
    ([revise(FEE, 5, FEE.event.data), revise(FEE, 6, FEE.event.data, revision='fork')], 'revision chain'),
    ([revise(SELL, 6, SELL.event.data)], 'Missing original'),
    ([record('new', 4, Fee('new', 'included-usd', D(1), 'USD', 'confirmed'))], 'Unassigned charge'),
    ([record('new', 4, MARK.event.data, book=replace(BOOK, feed='other'), expires=12)], 'scope'),
    ([replace(MARK, event=replace(MARK.event, version='unsupported'))], 'version'),
    ([replace(MARK, event=replace(MARK.event, known_at=at(4)))], 'occurrence'),
    ([replace(MARK, event=replace(MARK.event, known_at=datetime(2027, 1, 1)))], 'UTC'),
])
def test_conflicting_or_untrusted_history_is_rejected(rows, reason):
    with pytest.raises(ValueError, match=reason):
        statement(OPEN, BUY, FEE, *rows)


@pytest.mark.parametrize('data,reason', [
    (replace(BUY.event.data, price_usd=D('100.001')), 'tick'),
    (replace(BUY.event.data, quantity=D('1e-9')), 'step'),
    (replace(BUY.event.data, quantity=D('NaN')), 'finite'),
    (replace(BUY.event.data, price_usd=100.0), 'finite'),
    (replace(BUY.event.data, quantity=True), 'finite'),
    (replace(FEE.event.data, unit='EUR'), 'unit'),
    (replace(FEE.event.data, amount=D('-1')), 'finite'),
    (Transfer(D(1), 'EUR'), 'unit'),
])
def test_non_decimal_off_increment_or_wrong_unit_evidence_is_rejected(data, reason):
    with pytest.raises(ValueError, match=reason):
        statement(OPEN, record('input', 1, data))

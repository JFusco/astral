"""Reporting reads the real offline producers at each controlled UTC cutoff."""
import json
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from io import StringIO

import pytest

from backend.engines.accounting import statement, trades
from backend.engines.health import observations as health
from backend.engines.reporting.display import render
from backend.engines.reporting.example import CUTOFFS, UPDATES, at, example, replay
from backend.engines.reporting.statement import history


def test_corrections_change_the_current_amount_and_leave_earlier_views_reproducible():
    data = example()
    report = history(data, cutoffs=CUTOFFS)
    initial, fee, both = report.revisions[:3]
    assert [r.accounting.combined_usd for r in (initial, fee, both)] == [
        Decimal('11.10'), Decimal('11.00'), Decimal('10.85')]
    assert [r.accounting.status for r in (initial, fee, both)] == [
        'estimated', 'estimated', 'costs-confirmed']
    assert both.mark_age == timedelta(seconds=25)
    assert initial == history(replace(data, postings=data.postings[:1], deliveries=data.deliveries[:5]),
                              cutoffs=(at(0),)).revisions[0]

    replay = replace(data, rows=data.rows * 2, postings=data.postings[::-1] * 2,
                     deliveries=data.deliveries[::-1] * 2, heartbeats=data.heartbeats[::-1] * 2)
    assert render(history(replay, cutoffs=CUTOFFS)) == render(report)


def test_heartbeat_and_mark_expire_and_recover_independently():
    before, silent, expired, recovered = history(
        example(), cutoffs=(at(30), at(31), at(120), at(130))).revisions
    assert before.observations[0].status == 'healthy'
    signal, = silent.observations
    assert (signal.status, signal.reason) == ('unknown', 'heartbeat')
    assert silent.accounting.combined_usd == Decimal('10.85')
    assert expired.observations[0].status == 'healthy'
    assert expired.accounting.issues == ('expired_mark',)
    assert expired.accounting.trading.realized_usd == 8
    assert expired.accounting.trading.unrealized_usd is None
    assert expired.accounting.trading.trading_net_usd is None
    assert expired.accounting.operating_cost_usd == Decimal('1.65')
    assert expired.accounting.combined_usd is None
    assert recovered.accounting.combined_usd == Decimal('7.85')
    assert recovered.mark_age == timedelta(seconds=131)


def test_only_a_visible_usable_mark_can_restore_the_total():
    data = example()
    original = data.deliveries[-1]
    conflicting = replace(original, event=replace(original.event, at=at(-5)))
    view = history(replace(data, deliveries=(*data.deliveries[:-1], conflicting)),
                   cutoffs=(at(130),)).revisions[0]
    assert 'conflicting_marks' in view.accounting.issues and view.accounting.combined_usd is None
    tomorrow = replace(original, event=replace(original.event, at=at(0)))
    with pytest.raises(ValueError, match='service day'):
        history(replace(data, deliveries=(*data.deliveries[:-1], tomorrow)), cutoffs=(at(130),))


def test_idle_loss_distinguishes_external_cash_zero_and_no_mark_from_earnings():
    data = example()
    opening = data.deliveries[0]
    deposit = replace(opening.event, at=at(-20), known_at=at(-20), event_id='deposit',
                      attempt_id='cash', data=trades.Transfer(Decimal(900), 'USD'))
    idle = replace(data, deliveries=(opening, trades.Delivery('cash', deposit)), rows=(),
                   postings=data.postings[:1], coverage=(replace(data.coverage[0], expected=frozenset()),))
    daily, = history(idle, cutoffs=(at(0),)).revisions
    assert daily.accounting.combined_usd == -1 and daily.mark_age is None
    html = render(history(idle, cutoffs=(at(0),)))
    assert '−$1.00' in html and '$900.00' in html and '$0.00' in html


def test_subcent_costs_are_not_rounded_and_private_strings_stay_out_of_html():
    data = example()
    buy, fee = data.deliveries[1:3]
    changed = replace(buy.event.data, order_id='<script>private</script>')
    tiny = replace(fee.event.data, amount=Decimal('0.0037'))
    logs = (data.deliveries[0], replace(buy, event=replace(buy.event, data=changed)),
            replace(fee, event=replace(fee.event, data=tiny)), *data.deliveries[3:5])
    html = render(history(replace(data, deliveries=logs), cutoffs=(at(0),)))
    assert '$0.0037' in html and '$12.4963' in html
    assert 'private' not in html and '<script' not in html


def test_missing_billing_evidence_preserves_trading_without_a_combined_result():
    data = replace(example(), coverage=())
    report = history(data, cutoffs=(at(20),))
    assert report.revisions[0].accounting.combined_usd is None
    html = render(report)
    assert 'Usage coverage is incomplete' in html and '$12.50' in html and '$10.85' not in html


@pytest.mark.parametrize('cutoffs', [(), (at(0), at(0)), (at(20), at(10))],
                         ids=['empty', 'duplicate', 'reversed'])
def test_rejects_ambiguous_revision_order(cutoffs):
    with pytest.raises(ValueError, match='cutoff'):
        history(example(), cutoffs=cutoffs)


def test_rejects_foreign_health_scope_before_observations_lose_their_identifiers():
    data = example()
    monitor = replace(data.monitors[0], scope=replace(data.scope.usage, book_id=99))
    with pytest.raises(ValueError, match='usage scope'):
        history(replace(data, monitors=(monitor,)), cutoffs=(at(0),))


@pytest.mark.parametrize('source,updates', [
    ('Health', {'version': 'future'}), ('Health', {'cutoff': at(10)}),
    ('Accounting', {'mode': 'paper'}), ('Accounting', {'version': 'future'}),
    ('Accounting', {'cutoff': at(10)}),
])
def test_incompatible_producer_output_cannot_label_a_different_statement_as_current(
        monkeypatch, source, updates):
    data = example()
    expected, = history(data, cutoffs=(at(0),)).revisions
    if source == 'Health':
        wrong = replace(expected.observations[0], **updates)
        monkeypatch.setattr(health, 'assess', lambda *a, **kw: (wrong,))
    else:
        wrong = replace(expected.accounting, **updates)
        monkeypatch.setattr(statement, 'combined_statement', lambda *a, **kw: wrong)
    with pytest.raises(ValueError, match=source):
        history(data, cutoffs=(at(0),))


def playback(updates):
    source = StringIO(''.join(json.dumps(row) + '\n' for row in updates))
    output = StringIO()
    replay(source, output)
    return [json.loads(line) for line in output.getvalue().splitlines()]


def test_replay_consumes_real_fixture_values_and_emits_only_received_revisions():
    frames = playback(UPDATES)
    assert frames == [render(history(example(), cutoffs=CUTOFFS[:i])) for i in range(2, 7)]
    changed = playback([(10, 'fee_cents', 175), *UPDATES[1:3], (120, 'heartbeat', False)])
    assert len(changed) == 4 and '$10.75' in changed[0] and '$11.00' not in changed[0]
    assert '$10.60' in changed[1] and '$7.85' not in changed[-1]
    assert '00:02:10 UTC' not in changed[-1]
    assert changed[-1].count('No current heartbeat') == 2


@pytest.mark.parametrize('bad', [
    [10, 'book', 3], [10, 'fee_cents', True], [10, 'fee_cents', -1],
    [10, 'fee_cents', 1.1], [10, 'fee_cents', 1, 'extra'], [20, 'usage_cents', 65],
    {'cutoff': 10}, 'x' * 257,
], ids=['scope', 'bool', 'negative', 'float', 'extra', 'skipped', 'object', 'oversize'])
def test_invalid_receipt_never_publishes_a_view(bad):
    output = StringIO()
    with pytest.raises(ValueError):
        replay(StringIO(json.dumps(bad)), output)
    assert output.getvalue() == ''


def test_duplicate_and_extra_updates_stop_before_another_result_is_shown():
    for rows in (UPDATES[:1], UPDATES):
        output = StringIO()
        with pytest.raises(ValueError):
            replay(StringIO(''.join(json.dumps(row) + '\n' for row in (*rows, rows[-1]))), output)
        assert len(output.getvalue().splitlines()) == len(rows)

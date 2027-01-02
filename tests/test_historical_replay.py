"""Guard the registered denominator and the information available at each decision."""
from collections import Counter
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from backend.engines.execution import baseline
from backend.engines.reporting.history import render
from backend.engines.research import history, history_fixture as fixture, pilot

CROSS = date(2016, 2, 10)


@pytest.fixture(scope='module')
def inventory():
    return tuple(fixture.market())


@pytest.fixture(scope='module')
def study(inventory):
    return history.audit_market(inventory)


def day(study, target):
    row, = (r for r in study.days if r.slot.day == target)
    return row


def one_date(inventory):
    return tuple(r for r in inventory if r.identity.session == CROSS.isoformat())


def report_row(page, target):
    return page.split(f'<time datetime="{target}">', 1)[1].split('</details>', 1)[0]


def test_frozen_dates_include_idle_days_halts_delistings_and_market_gaps(study):
    slots = [r.slot for r in study.days]
    assert len(slots) == len({s.day for s in slots}) == 40
    assert Counter(s.group for s in slots) == dict(Early=10, Late=10, Calendar=10, Ordinary=10)
    assert {s.day.year for s in slots} == set(range(2015, 2026))
    assert day(study, CROSS).slot.cutoff.hour == 17
    assert day(study, date(2016, 8, 10)).slot.cutoff.hour == 16
    assert {r.ranking[0] for r in study.days if r.ranking} == set(pilot.SYMBOLS)
    assert all(r.result.state == 'Skipped' and not r.ranking
               for r in study.days if r.slot.group == 'Calendar')
    halted = [r for r in study.days if 'IWM halted' in r.events]
    assert halted and all(not r.ranking and r.result.state == 'Skipped' for r in halted)
    delisted = [r for r in study.days if 'SPY delisted' in r.events]
    assert len(delisted) == 2 and all(r.coverage.issues and not r.ranking for r in delisted)
    assert any(r.result.state == 'Idle' and r.ranking and not r.result.reserved for r in study.days)
    assert any(r.result.state == 'Gap' and not r.ranking for r in study.days)
    page = render(study, history.audit_media(fixture.media()))
    for target in ('2015-08-12', '2017-02-08', '2024-05-08'):
        assert 'Market evidence incomplete for SPY.' in report_row(page, target)
    assert all(text not in page for text in ('SPY inputs', 'SPY outcome', 'unregistered_inventory'))


def test_observed_nonfills_require_a_real_comparison_and_no_assumed_settlement(study):
    by_state = {r.result.state: r.result for r in study.days}
    observed = by_state['Nonfill']
    assert observed.ask > observed.limit and observed.matched == 0
    for state in ('Unknown depth', 'Unverified'):
        missing = by_state[state]
        assert missing.matched is None and missing.ask is None
    fill = by_state['Matched']
    assert fill.ask <= fill.limit and fill.matched == Decimal('0.08')
    assert fill.fee == fill.matched * fill.limit * 2 / 10000
    for state in ('Nonfill', 'Matched', 'Unknown depth', 'Unverified'):
        assert by_state[state].dispatched and by_state[state].reserved == Decimal('0.08')


def test_later_corrections_and_duplicate_delivery_preserve_the_original_decision(inventory, study):
    rows = one_date(inventory)
    pick = day(study, CROSS)
    first, = (m for m in rows if m.part == 'inputs' and m.case_id == f'{CROSS}.{pick.ranking[0]}')
    later = first.available + timedelta(minutes=3)
    correction = replace(first, revision=2, replaces=1, available=later, published=later)
    actual = day(history.audit_market((correction, *reversed(rows), first, correction)), CROSS)
    assert len(actual.coverage.corrections) == 1
    assert actual.watchlist == pick.watchlist and actual.result == pick.result


def test_revision_at_the_seal_with_no_input_window_counts_as_one_market_gap(inventory):
    key = f'{CROSS}.SPY'
    first, = (m for m in inventory if m.case_id == key and m.part == 'inputs')
    revision = replace(first, revision=2, replaces=1, available=first.span[1])
    study = history.audit_market((*inventory, revision))
    row = day(study, CROSS)
    assert len(study.days) == 40
    assert not row.coverage.issues
    assert row.result.state == 'Gap' and row.result.reason == 'missing_window'
    assert not row.ranking and not row.result.plan and not row.result.reserved
    assert not row.result.dispatched
    assert all(r.result.state == 'Skipped' for r in study.days if r.slot.group == 'Calendar')
    page = render(study, history.audit_media(fixture.media()))
    assert 'Missing market input window' in report_row(page, CROSS)
    assert '<th scope="row">2016</th><td>4</td><td>1</td>' in page


def test_late_rights_withdrawal_blocks_all_reads_for_that_date(inventory, monkeypatch):
    rows = one_date(inventory)
    first = rows[0]
    denied = replace(first, rights='withdrawn', revision=2, replaces=1, available=pilot.EVALUATION)
    monkeypatch.setattr(fixture, 'window', lambda *_: pytest.fail('Read before checking all rights'))
    row = day(history.audit_market((*rows, denied)), CROSS)
    assert any('unsupported_rights' in reason for reason in row.coverage.issues)
    assert not row.ranking and row.result.state == 'Gap'


def test_market_permission_expiring_at_evaluation_blocks_reads_and_explains_the_gap(
    inventory, monkeypatch,
):
    key = f'{CROSS}.SPY'
    rows = tuple(replace(m, expires=pilot.EVALUATION) if m.case_id == key and m.part == 'inputs'
                 else m for m in one_date(inventory))
    monkeypatch.setattr(fixture, 'window', lambda *_: pytest.fail('Read with expired rights'))
    study = history.audit_market(rows)
    row = day(study, CROSS)
    assert len(study.days) == 40
    assert row.result.state == 'Gap' and not row.ranking
    assert f'{key} inputs.expired' in row.coverage.issues
    page = render(study, history.audit_media(fixture.media()))
    assert 'Market permission expired' in report_row(page, CROSS)


@pytest.mark.parametrize('stage,dispatched', [('dispatch', False), ('match', True)])
def test_missing_stage_cannot_borrow_a_later_quote_or_change_rank(inventory, study, monkeypatch,
                                                                 stage, dispatched):
    original = day(study, CROSS)
    key = f'{CROSS}.{original.ranking[0]}.{stage}'
    rows = [m for m in one_date(inventory) if m.case_id != key or m.part != 'outcome']
    reads = []
    tick = fixture.tick

    def observe(slot, manifest, at):
        assert manifest.available <= at
        reads.append(at)
        return tick(slot, manifest, at)

    monkeypatch.setattr(fixture, 'tick', observe)
    result = day(history.audit_market(rows), CROSS)
    assert result.ranking == original.ranking and result.result.plan == original.result.plan
    assert result.result.dispatched is dispatched
    assert result.result.matched is None and result.coverage.issues
    assert reads == ([original.slot.decision + pilot.SECOND] if dispatched else [])


def test_wrong_instant_cannot_fill_even_if_the_price_crosses(inventory, monkeypatch):
    tick = fixture.tick

    def reused(slot, manifest, at):
        event = tick(slot, manifest, at)
        if manifest.case_id.endswith('.match'):
            return replace(event, quote=replace(event.quote, event_at=slot.decision + pilot.SECOND))
        return event

    monkeypatch.setattr(fixture, 'tick', reused)
    row = day(history.audit_market(one_date(inventory)), CROSS)
    assert row.result.dispatched and row.result.state == 'Unverified'
    assert row.result.matched is None and row.result.reserved > 0


def test_media_rights_and_corrections_cannot_remove_a_market_result(study):
    full = history.audit_media(fixture.media())
    empty = history.audit_media(())
    denied = day(study, CROSS)
    assert any('unsupported_rights' in reason for reason in full[CROSS].issues)
    assert all(c.issues for c in empty.values())
    corrected = next(c for c in full.values() if c.corrections and not c.issues)
    assert corrected.selected[0].revision == 1
    assert denied.result.state == 'Matched'
    for context in (full, empty, history.audit_media((object(),))):
        page = render(study, context)
        assert all(slot.day.isoformat() in page for slot in pilot.schedule())
        assert f'Matched {denied.result.matched} share' in page


def test_changed_risk_source_stops_before_fixture_access(monkeypatch):
    read = Path.read_bytes

    def changed(path):
        source = read(path)
        return source + b'# different policy' if path.name == 'risk.py' else source

    monkeypatch.setattr(Path, 'read_bytes', changed)
    with pytest.raises(ValueError, match='baseline changed'):
        history.audit_market(iter(lambda: pytest.fail('Read after baseline drift'), None))


def test_a_rejected_leader_does_not_give_the_runner_up_an_attempt(inventory, study, monkeypatch):
    calls = []

    def denied(market, observe):
        calls.append(market.scope.symbol)
        return baseline.Attempt('Skipped', 'Entry denied')

    monkeypatch.setattr(baseline, 'attempt', denied)
    row = day(history.audit_market(one_date(inventory)), CROSS)
    assert row.ranking == day(study, CROSS).ranking and len(row.ranking) == 2
    assert calls == [row.ranking[0]] and row.result.reason == 'Entry denied'


def test_late_match_correction_cannot_rewrite_the_as_of_quote(inventory, study):
    original = day(study, CROSS)
    rows = one_date(inventory)
    key = f'{CROSS}.{original.ranking[0]}.match'
    first, = (r for r in rows if r.case_id == key and r.part == 'outcome')
    later = first.available + timedelta(microseconds=1)
    update = replace(first, available=later, published=later, revision=2, replaces=1)
    row = day(history.audit_market((*rows, update)), CROSS)
    assert row.coverage.corrections and row.result == original.result


def test_an_unregistered_case_at_the_end_of_the_batch_prevents_payload_access(inventory, monkeypatch):
    rows = one_date(inventory)
    extra = replace(rows[0], case_id='outside-the-registered-population')
    monkeypatch.setattr(fixture, 'window', lambda *_: pytest.fail('Unscreened inventory'))
    result = history.audit_market((*rows, extra))
    assert len(result.days) == 40 and all(r.result.state == 'Gap' for r in result.days)
    assert any('unregistered_inventory' in s for s in day(result, CROSS).coverage.issues)
    page = render(result, history.audit_media(fixture.media()))
    assert 'Unregistered case blocked the market inventory' in report_row(page, CROSS)
    assert 'unregistered_inventory' not in page

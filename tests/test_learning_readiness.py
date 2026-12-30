"""The readiness report must never turn missing evidence into a trading edge."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
import subprocess
import sys

import pytest

from backend import learning_readiness as r

ONE, TWO, THREE = (r.START + n * r.HOUR for n in (1, 2, 3))
SCHEDULE = (ONE, TWO, THREE)
COSTS = r.Costs('1.00', '0.10')


def original(name='a', at=ONE, **changes):
    screen = r.Screen('pass', at, at, at, '99.90', '100.11', resolution='closed', resolved_at=at + r.HOUR)
    screen = replace(screen, **changes)
    return r.Observation(name, at, at, at + r.HOUR, (at - r.HOUR, at + r.HOUR), lambda: screen)


def report(*rows, schedule=(ONE,), costs=COSTS):
    return r.evaluate(rows, schedule=schedule, costs=costs)['report']


def forbidden():
    pytest.fail('Untrusted or excluded payload was accessed')


def test_demo_accounts_for_veto_threshold_retry_and_period_overhead():
    result = r.demo()
    out = result['report']
    counts = out['counts']
    assert out['contract']['evidence'] == 'synthetic only'
    assert out['scheduled'] == 3 and counts['observed'] == 4 and out['missing'] == 0
    assert counts['duplicates'] == 0
    assert counts['distinct_packets'] == 3 and counts['retry'] == 1
    assert counts['veto'] == 1 and out['reasons'] == {'calendar': 1}
    assert counts['eligible'] == 2 and counts['changed'] == counts['kept'] == 1
    assert out['required_usd_per_closed_baseline_trip'] == '0.500000'
    assert out['required_extra_usd_per_change'] == '0.100000'
    assert (out['illustrative_friction_usd'], out['illustrative_one_percent_remainder_usd']) == ('0.15', '0.10')
    assert out['promotion'] is False and out['net_profit_usd'] is None
    assert result['report_sha256'] == r.digest(out)
    assert result == r.demo()


@pytest.mark.parametrize('bid,ask,changed', [
    ('100', '100', 0), ('99.90', '100.099999999999', 0), ('99.90', '100.10', 0),
    ('99.90', '100.100000000001', 1), ('99.825', '100.175', 1),
])
def test_full_spread_uses_the_original_midpoint_and_strict_threshold(bid, ask, changed):
    c = report(original(bid=bid, ask=ask))['counts']
    assert c['changed'] == changed and c['eligible'] == 1 and c['kept'] == 1 - changed


@pytest.mark.parametrize('changes,reason', [
    ({'gates': 'veto'}, 'baseline'),
    ({'calendar_known': None}, 'calendar'),
    ({'calendar_known': ONE + timedelta(microseconds=1)}, 'calendar'),
    ({'calendar_known': ONE - 7 * r.HOUR}, 'calendar'),
    ({'ask': '101'}, 'baseline_spread'),
    pytest.param({'quote_at': ONE - timedelta(seconds=16)}, 'baseline_quote', id='stale-quote'),
    pytest.param({'ask': '99.89'}, 'baseline_quote', id='crossed-quote'),
    pytest.param({'bid': '0'}, 'baseline_quote', id='zero-bid'),
])
def test_the_challenger_cannot_unlock_a_veto(changes, reason):
    row = original(**changes, resolution='unknown', resolved_at=None)
    out = report(replace(row, span=(ONE - 8 * r.HOUR, TWO)))
    assert out['counts']['veto'] == 1 and out['reasons'][reason] == 1
    assert out['counts']['eligible'] == out['counts']['changed'] == out['counts']['unknown'] == 0
    assert out['coverage_supported'] is True


@pytest.mark.parametrize('changes', [
    {'received': ONE + timedelta(microseconds=1)}, {'received': ONE - timedelta(seconds=1)},
    {'venue': 'other'}, {'bid': 'NaN'}, {'gates': 'unknown'}, {'ask': None},
])
def test_unusable_entry_is_unknown_and_blocks_cost_inference(changes):
    row = original(**changes, resolution='unknown', resolved_at=None)
    out = report(row, original('b', TWO), schedule=(ONE, TWO))
    assert out['counts']['unknown'] == 1 and out['decision'] == 'incomplete'
    assert out['required_usd_per_closed_baseline_trip'] is out['required_extra_usd_per_change'] is None


def test_retry_and_duplicates_cannot_rewrite_the_screen_or_add_a_trade():
    first = original()
    retry_at = ONE + timedelta(minutes=1)
    retry = r.Observation('a', ONE, retry_at, retry_at, (ONE, retry_at), forbidden, 'retry')
    later = original('b', TWO, ask='100.02')
    out = report(retry, first, first, later, schedule=(ONE, TWO))
    assert out == report(later, first, retry, first, schedule=(TWO, ONE))
    assert out['missing'] == 0 and out['coverage_supported'] is True
    assert out['counts']['duplicates'] == out['counts']['retry'] == 1
    assert out['counts']['changed'] == 1 and out['counts']['closed'] == 2
    assert out['counts']['kept'] == 1
    next_at = retry_at + timedelta(minutes=1)
    next_retry = replace(retry, decision=next_at, available=next_at, span=(ONE, next_at))
    assert report(first, retry, next_retry)['counts']['retry'] == 2
    with pytest.raises(ValueError, match='Conflicting original'):
        report(first, original(ask='100'))
    with pytest.raises(ValueError, match='Conflicting scheduled'):
        report(first, original('b'))


@pytest.mark.parametrize('epoch,at,schedule,missing', [
    pytest.param(TWO, TWO, (ONE, TWO), 1, id='different-epoch'),
    pytest.param(ONE, ONE - timedelta(seconds=1), (ONE,), 0, id='before-original-decision'),
    pytest.param(None, ONE, (ONE,), 0, id='absent-epoch'),
])
def test_retry_without_matching_original_cycle_cannot_support_coverage(epoch, at, schedule, missing):
    retry = r.Observation('a', epoch, at, at, (at, at), forbidden, 'retry')
    out = report(original(), retry, schedule=schedule)
    assert out['counts']['unlinked_retries'] == 1 and out['missing'] == missing
    assert out['coverage_supported'] is False
    assert out['required_usd_per_closed_baseline_trip'] is out['required_extra_usd_per_change'] is None


@pytest.mark.parametrize('kind,epoch', [
    pytest.param('occupied', ONE, id='occupied'),
    pytest.param('manual', None, id='manual'),
    pytest.param('retry', ONE, id='retry'),
])
def test_duplicate_cycle_deliveries_count_once(kind, epoch):
    at = ONE + timedelta(minutes=1) if kind == 'retry' else ONE
    row = r.Observation('a', epoch, at, at, (ONE, at), forbidden, kind)
    originals = (original(),) if kind == 'retry' else ()
    delayed = replace(row, available=row.available + timedelta(seconds=60))
    out = report(*originals, row, delayed)
    assert out['counts'][kind] == out['counts']['duplicates'] == 1
    assert out['counts']['observed'] == len(originals) + 2
    assert out == report(*originals, delayed, row)
    assert out['selected_sha256'] != report(*originals, row)['selected_sha256']

    exact = report(*originals, row, row)
    assert exact['counts'] == out['counts']
    assert exact['selected_sha256'] != out['selected_sha256']


@pytest.mark.parametrize('start', [
    '2026-10-25T11:30:31.730361+00:00', '2026-11-08T12:52:45.889976+00:00',
    '2026-10-01T00:00:00+00:00', None,
])
def test_protected_lookback_or_absent_lineage_never_loads_the_packet(start):
    span = (datetime.fromisoformat(start), TWO) if start else None
    out = report(replace(original(), span=span, load=forbidden))
    assert out['counts']['excluded'] == 1 and out['counts']['eligible'] == 0
    assert out['missing'] == 1 and not out['coverage_supported']


def test_adding_a_later_revision_cannot_change_the_historical_result():
    current = original()
    future = replace(current, available=r.CUTOFF + timedelta(microseconds=1), load=forbidden)
    result = r.evaluate([future, current], schedule=(ONE,))
    assert result['future_records'] == 1
    assert result['report'] == report(current, costs=r.Costs())
    assert report(original(ask='100.08'))['selected_sha256'] != report(current)['selected_sha256']


def test_missing_cycles_unlinked_retries_and_unknown_schedule_are_distinct():
    retry = r.Observation('other', TWO, TWO, TWO, (TWO, TWO), forbidden, 'retry')
    out = report(original(), retry, schedule=SCHEDULE)
    assert out['counts']['unlinked_retries'] == 1 and out['missing'] == 2
    out = report(original(), schedule=None)
    assert out['missing'] is out['scheduled'] is None and 'schedule unknown' in out['gaps']
    assert out['counts']['observed'] == 1 and out['required_extra_usd_per_change'] is None


def test_manual_decision_does_not_cover_missing_cycle_and_idle_costs_remain():
    rows = [r.Observation(kind, at, at, at, (at, at), forbidden, kind)
            for kind, at in [('occupied', ONE), ('empty', TWO), ('late', THREE)]]
    rows.append(r.Observation('m', None, ONE, ONE, (ONE, ONE), forbidden, 'manual'))
    out = report(*rows, schedule=SCHEDULE + (THREE + r.HOUR,))
    assert out['missing'] == 1 and out['decision'] == 'incomplete'
    assert all(out['counts'][kind] == 1 for kind in ('occupied', 'empty', 'late', 'manual'))
    assert out['contract']['costs_usd']['common'] == '1.00'
    assert out['required_usd_per_closed_baseline_trip'] is None


@pytest.mark.parametrize('kind,epoch,missing,late', [
    pytest.param('manual', None, 1, 0, id='missing-cycle'),
    pytest.param('late', TWO, 0, 1, id='late-cycle'),
])
def test_incomplete_coverage_withholds_both_requirements_despite_positive_denominators(kind, epoch, missing, late):
    row = r.Observation(kind, epoch, TWO, TWO, (TWO, TWO), forbidden, kind)
    out = report(original(), row, schedule=(ONE, TWO))
    assert out['missing'] == missing and out['counts']['late'] == late
    assert out['counts']['closed'] == out['counts']['changed'] == 1
    assert out['coverage_supported'] is False
    assert out['required_usd_per_closed_baseline_trip'] is out['required_extra_usd_per_change'] is None


def test_nonfill_zero_cost_and_missing_cost_have_different_meanings():
    out = report(original(resolution='nonfill'), costs=r.Costs('1', '0'))
    assert out['counts']['nonfill'] == 1 and out['counts']['closed'] == 0
    assert out['required_usd_per_closed_baseline_trip'] is None
    assert out['required_extra_usd_per_change'] == '0.000000'
    out = report(original(), costs=r.Costs('1', None))
    assert out['required_extra_usd_per_change'] is None and 'incremental cost unknown' in out['gaps']
    assert out['required_usd_per_closed_baseline_trip'] == '1.000000'
    assert report(original(ask='100.10'))['decision'] == 'no contrast'
    assert report(original(resolution='unknown', resolved_at=None))['required_extra_usd_per_change'] is None


@pytest.mark.parametrize('bad', ['-1', 'Infinity', '1e9', True, 0.1])
def test_malformed_overhead_cannot_be_charged_as_a_credit(bad):
    with pytest.raises(ValueError):
        report(original(), costs=r.Costs(bad, '0'))


def test_source_or_manifest_drift_blocks_before_payload_selection(tmp_path, monkeypatch):
    (tmp_path / 'experiments').mkdir()
    (tmp_path / 'backend').mkdir()
    manifest = (tmp_path / 'experiments' / (r.BASE + '.json'))
    original_bytes = (r.ROOT / 'experiments' / manifest.name).read_bytes()
    manifest.write_bytes(original_bytes + b' ')
    monkeypatch.setattr(r, 'ROOT', tmp_path)
    with pytest.raises(ValueError, match='Registration bytes'):
        report(replace(original(), load=forbidden))
    manifest.write_bytes(original_bytes)
    for name in json.loads(original_bytes)['source_sha256']:
        (tmp_path / name).write_text('changed')
    with pytest.raises(ValueError, match='baseline source'):
        report(replace(original(), load=forbidden))


def test_demo_cli_has_no_source_or_order_argument():
    cli = [sys.executable, '-m', 'backend.learning_readiness', '--demo']
    run = subprocess.run(cli, capture_output=True, check=True, timeout=15)
    assert json.loads(run.stdout) == r.demo()
    denied = subprocess.run([*cli, '--source-ledger', 'forbidden'], capture_output=True, timeout=15)
    assert denied.returncode == 2 and not denied.stdout

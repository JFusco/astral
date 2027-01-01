from dataclasses import FrozenInstanceError, asdict, replace
from datetime import datetime, timedelta, timezone
from itertools import permutations

import pytest

from backend.engines.health.observations import Heartbeat, Monitor, assess
from backend.engines.telemetry.usage import Scope, VERSION

NOW = datetime(2026, 2, 3, 15, tzinfo=timezone.utc)
TICK = timedelta(microseconds=1)
LIMIT = timedelta(seconds=10)
EVENT = NOW - LIMIT
BEAT = Heartbeat(NOW, NOW)
QUOTES = Monitor('quotes', Scope(90001, 90002, 90003), 90004, 90005, 90006, LIMIT, True)
NEWS = replace(QUOTES, label='news', source_id=90007, max_age=LIMIT - TICK)


def receipt(number=1, *, at=EVENT, finish=None, **changes):
    end = at if finish is None else finish
    return {
        'version': VERSION, 'run_id': 90001, 'book_id': 90002, 'session_id': 90003,
        'provider_id': 90004, 'service_id': 90005, 'source_id': 90006, 'plan_version': 90008,
        'event_id': 91000 + number, 'attempt_id': 92000 + number, 'delivery_id': 93000 + number,
        'outcome': 'completed', 'unit': 'input_tokens', 'units': 94000,
        'event_at': at, 'started_at': end, 'finished_at': end, 'available_at': end,
        'received_at': end, **changes,
    }


def observation(rows, *, monitor=QUOTES, heartbeats=(BEAT,), cutoff=NOW):
    result, = assess(rows, monitors=[monitor], heartbeats=heartbeats, cutoff=cutoff)
    return result


def test_only_allowlisted_fields_leave_health_and_later_edits_cannot_rewrite_a_result():
    row = receipt(received_at=NOW)
    result = observation([row])
    row['outcome'] = 'failed'
    assert asdict(result) == {
        'version': 'synthetic-health-v1', 'mode': 'synthetic', 'label': 'quotes',
        'cutoff': NOW, 'status': 'healthy', 'reason': 'ok', 'event_at': EVENT, 'heartbeat_at': NOW,
    }
    with pytest.raises(FrozenInstanceError):
        result.status = 'degraded'


def test_source_age_includes_the_limit_but_late_delivery_and_duplicates_cannot_extend_it():
    first = receipt(received_at=NOW)
    replay = dict(first, delivery_id=93002, received_at=NOW + TICK)
    before = observation([first], heartbeats=[Heartbeat(EVENT, EVENT)], cutoff=NOW - TICK)
    assert (before.status, before.reason, before.event_at) == ('degraded', 'missing', None)
    assert observation([first, replay]).status == 'healthy'
    stale = observation([replay], cutoff=NOW + TICK)
    assert (stale.status, stale.reason, stale.event_at) == ('degraded', 'stale', EVENT)
    for rows in permutations([first, replay, dict(first)]):
        assert observation(rows, cutoff=NOW + TICK) == stale


def test_a_conflict_matters_only_when_received_and_cannot_rewrite_an_earlier_assessment():
    first = receipt()
    conflict = dict(first, delivery_id=93002, units=42, received_at=NOW + TICK)
    before = observation([first, conflict])
    assert observation([first, conflict], cutoff=NOW + TICK).reason == 'invalid'
    assert before == observation([first])


def test_retry_recovers_a_failure_only_while_fresh_then_requires_new_source_evidence():
    failed = receipt(outcome='timeout')
    retry = receipt(2, event_id=failed['event_id'], finish=NOW - TICK, received_at=NOW)
    rows = [retry, failed]
    before = observation(rows, heartbeats=[Heartbeat(EVENT, EVENT)], cutoff=NOW - TICK)
    assert (before.status, before.reason, before.event_at) == ('degraded', 'failed', None)
    fresh = observation(rows)
    assert (fresh.status, fresh.event_at) == ('healthy', EVENT)
    late_retry = receipt(3, event_id=failed['event_id'], finish=NOW + TICK)
    assert observation([*rows, late_retry], cutoff=NOW + TICK).reason == 'stale'
    recovered = observation([*rows, late_retry, receipt(4, at=NOW)], cutoff=NOW + TICK)
    assert (recovered.status, recovered.event_at) == ('healthy', NOW)


def test_an_older_success_finishing_late_cannot_clear_a_newer_failure_in_any_order():
    success = receipt(at=EVENT + TICK, finish=NOW)
    failure = receipt(2, at=EVENT + 2*TICK, outcome='failed')
    replay = dict(success, delivery_id=93003, received_at=NOW + TICK)
    for rows in permutations([success, failure, replay]):
        result = observation(rows, cutoff=NOW + TICK)
        assert (result.status, result.reason, result.event_at) == ('degraded', 'failed', EVENT + TICK)


@pytest.mark.parametrize('success', [
    pytest.param(receipt(2, event_id=91001), id='same-event-tied-finish'),
    pytest.param(receipt(2, finish=NOW), id='different-event-same-source-time'),
])
def test_a_tie_or_a_different_event_at_the_same_instant_cannot_clear_a_failure(success):
    failure = receipt(outcome='failed')
    for rows in permutations([failure, success]):
        result = observation(rows)
        assert (result.status, result.reason) == ('degraded', 'failed')


@pytest.mark.parametrize('outcome', ['cached', 'skipped', 'cancelled'])
def test_neutral_work_neither_supplies_freshness_nor_clears_a_failure(outcome):
    neutral = receipt(2, at=NOW, outcome=outcome)
    assert observation([neutral]).reason == 'missing'
    assert observation([receipt(), neutral], cutoff=NOW + TICK).reason == 'stale'
    assert observation([receipt(outcome='failed'), neutral]).reason == 'failed'


@pytest.mark.parametrize('field', [
    'run_id', 'book_id', 'session_id', 'provider_id', 'service_id', 'source_id',
])
def test_another_target_cannot_mask_silence_or_override_a_completion(field):
    other = receipt(2, at=NOW, **{field: 99000})
    result = observation([other])
    assert (result.status, result.reason, result.event_at) == ('degraded', 'missing', None)
    assert observation([receipt(), dict(other, outcome='failed')]) == observation([receipt()])


def test_monitors_have_independent_age_limits_and_ignore_plan_and_usage_changes():
    rows = [
        receipt(),
        receipt(2, at=EVENT - TICK, source_id=NEWS.source_id, outcome='failed'),
        receipt(3, source_id=NEWS.source_id, plan_version=90009, unit='bytes', units=None),
    ]
    results = assess(rows, monitors=[QUOTES, NEWS], heartbeats=[BEAT], cutoff=NOW)
    assert [(r.label, r.status, r.reason) for r in results] == [
        ('news', 'degraded', 'stale'), ('quotes', 'healthy', 'ok')]
    assert assess(rows[::-1], monitors=[NEWS, QUOTES], heartbeats=[BEAT], cutoff=NOW) == results


def test_heartbeat_expires_after_thirty_seconds_even_with_replays_and_waits_for_delivery():
    emitted = NOW - timedelta(seconds=30)
    first = Heartbeat(emitted, emitted)
    replay = Heartbeat(emitted, NOW + TICK)
    returning = Heartbeat(NOW, NOW + 2*TICK)
    rows = [receipt(at=NOW)]
    for beats in permutations([first, replay, returning]):
        assert observation(rows, heartbeats=beats).status == 'healthy'
        lost = observation(rows, heartbeats=beats, cutoff=NOW + TICK)
        assert (lost.status, lost.reason, lost.heartbeat_at) == ('unknown', 'heartbeat', emitted)
        recovered = observation(rows, heartbeats=beats, cutoff=NOW + 2*TICK)
        assert (recovered.status, recovered.heartbeat_at) == ('healthy', NOW)
        assert observation([receipt()], heartbeats=beats, cutoff=NOW + 2*TICK).reason == 'stale'


def test_silence_requires_explicit_inactivity_and_a_current_heartbeat():
    inactive = replace(QUOTES, active=False)
    assert observation([]).reason == 'missing'
    for monitor in (QUOTES, inactive):
        lost = observation([receipt()], monitor=monitor, heartbeats=[])
        assert (lost.status, lost.reason, lost.heartbeat_at) == ('unknown', 'heartbeat', None)
    for rows in ([], [receipt(outcome='failed')], [receipt()]):
        result = observation(rows, monitor=inactive)
        assert (result.status, result.reason) == ('inactive', 'scheduled')
    assert observation([receipt()], cutoff=NOW + TICK).reason == 'stale'


@pytest.mark.parametrize('bad_input', [
    pytest.param({'rows': [receipt(account='private-value')]}, id='private-field'),
    pytest.param({'rows': [receipt(version='private-value')]}, id='unknown-version'),
    pytest.param({'rows': [receipt(event_at='private-value')]}, id='malformed-time'),
    pytest.param({'rows': [receipt(), receipt(outcome='failed')]}, id='delivery-conflict'),
    pytest.param({'rows': [receipt(), receipt(2, event_id=91001, at=NOW)]}, id='event-conflict'),
    pytest.param({'heartbeats': [BEAT, Heartbeat(NOW + TICK, NOW)]}, id='emitted-in-future'),
    pytest.param({'heartbeats': [Heartbeat(NOW.replace(tzinfo=None), NOW)]}, id='naive-emission'),
    pytest.param({'heartbeats': [Heartbeat(NOW, 'private-value')]}, id='malformed-receipt'),
    pytest.param({'heartbeats': [{'error': 'private-value'}]}, id='free-form-heartbeat'),
    pytest.param({'rows': None}, id='invalid-batch'),
])
def test_bad_evidence_withholds_the_batch_without_echoing_private_input(bad_input, capsys, caplog):
    batch = {'rows': [receipt()], 'heartbeats': [BEAT], **bad_input}
    results = assess(**batch, monitors=[QUOTES, NEWS], cutoff=NOW)
    assert len(results) == 2
    for result in results:
        assert (result.status, result.reason) == ('unknown', 'invalid')
        assert (result.event_at, result.heartbeat_at) == (None, None)
    assert 'private-value' not in repr(results)
    assert capsys.readouterr() == ('', '')
    assert not caplog.records


@pytest.mark.parametrize('monitors', [
    pytest.param([], id='empty'),
    pytest.param([replace(QUOTES, label='private-value')], id='private-label'),
    pytest.param([replace(QUOTES, scope=Scope(True, 2, 3))], id='invalid-scope'),
    pytest.param([replace(QUOTES, source_id=0)], id='invalid-source'),
    pytest.param([replace(QUOTES, active=1)], id='ambiguous-schedule'),
    pytest.param([replace(QUOTES, max_age=timedelta(0))], id='invalid-age'),
    pytest.param([QUOTES, replace(NEWS, label=QUOTES.label)], id='duplicate-label'),
    pytest.param([QUOTES, replace(QUOTES, label=NEWS.label)], id='duplicate-target'),
])
def test_invalid_or_ambiguous_targets_only_raise_a_fixed_error(monitors):
    with pytest.raises(ValueError) as exc:
        assess([], monitors=monitors, heartbeats=[], cutoff=NOW)
    assert str(exc.value) == 'Invalid monitor configuration'
    assert exc.value.__context__ is None


def test_uncontrolled_cutoff_cannot_produce_an_observation():
    with pytest.raises(ValueError, match='UTC cutoff'):
        observation([], cutoff=NOW.replace(tzinfo=None))

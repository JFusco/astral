from datetime import datetime, timedelta, timezone
from itertools import permutations

import pytest

from backend.engines.telemetry.usage import VERSION, summarize

START = datetime(2025, 2, 3, 15, tzinfo=timezone.utc)
TICK = timedelta(microseconds=1)
END = START + timedelta(seconds=1)


def receipt(**changes):
    return dict({
        'version': VERSION, 'run_id': 1, 'book_id': 2, 'session_id': 3,
        'event_id': 4, 'attempt_id': 5, 'delivery_id': 6, 'provider_id': 7,
        'service_id': 8, 'plan_version': 9, 'source_id': 10,
        'outcome': 'timeout', 'unit': 'input_tokens', 'units': 11,
        'event_at': START, 'started_at': START + TICK, 'finished_at': START + 3*TICK,
        'available_at': START + 6*TICK, 'received_at': START + 10*TICK,
    }, **changes)


def test_retries_count_once_each_and_redelivery_cannot_refresh_evidence():
    first = receipt()
    retry = receipt(attempt_id=12, delivery_id=13, outcome='completed', units=19,
                    started_at=START + 11*TICK, finished_at=START + 12*TICK,
                    available_at=START + 14*TICK, received_at=START + 15*TICK)
    later = receipt(delivery_id=14, received_at=END)
    report = summarize([first, retry, later], cutoff=END)
    for rows in permutations([first, retry, later]):
        assert summarize([*rows, dict(first)], cutoff=END) == report
    assert [d.delivery_id for d in report.deliveries] == [6, 13, 14]
    assert [d.attempt.outcome for d in report.first_deliveries] == ['timeout', 'completed']
    assert report.first_deliveries[0].received_at == first['received_at']
    usage, = report.usage
    assert (usage.attempts, usage.unknown_attempts, usage.units) == (2, 0, 30)
    attempt = report.first_deliveries[0].attempt
    assert attempt.event_to_start_delay == TICK
    assert report.first_deliveries[1].attempt.event_to_start_delay == 11*TICK
    assert (attempt.processing_time, attempt.publication_delay) == (2*TICK, 3*TICK)
    assert report.first_deliveries[0].delivery_delay == 4*TICK
    assert (attempt.counter.source_id, attempt.counter.plan_version, attempt.event_id) == (10, 9, 4)


def test_only_received_evidence_is_known_and_future_conflicts_cannot_change_it():
    first = receipt()
    before = first['received_at'] - TICK
    assert summarize([first], cutoff=before).usage == ()
    later = receipt(delivery_id=14, received_at=END, units=20)
    at_receipt = summarize([later, first], cutoff=first['received_at'])
    assert at_receipt == summarize([first], cutoff=first['received_at'])
    assert at_receipt.usage[0].units == 11
    assert summarize([first, dict(later, version='future')], cutoff=first['received_at']) == at_receipt
    with pytest.raises(ValueError) as exc:
        summarize([first, dict(later, account='private-value')], cutoff=first['received_at'])
    assert 'private-value' not in str(exc.value)
    with pytest.raises(ValueError, match='Conflicting'):
        summarize([first, later], cutoff=END)


@pytest.mark.parametrize('field', ['run_id', 'book_id', 'session_id'])
def test_distinct_scopes_can_reuse_all_local_ids_without_combining_usage(field):
    result = summarize([receipt(), receipt(**{field: 20}, units=0)], cutoff=END)
    assert [u.units for u in result.usage] == [11, 0]
    assert [getattr(u.scope, field) for u in result.usage][1] == 20


@pytest.mark.parametrize('change', [
    {'unit': 'output_tokens'}, {'service_id': 20}, {'provider_id': 20},
    {'source_id': 20}, {'plan_version': 20},
])
def test_unknown_usage_withholds_only_the_affected_total(change):
    absent = receipt()
    del absent['units']
    other = receipt(**change, attempt_id=12, delivery_id=13, units=0)
    known = receipt(attempt_id=15, delivery_id=16, units=42)
    result = summarize([absent, known, other], cutoff=END)
    assert {(u.attempts, u.unknown_attempts, u.units) for u in result.usage} == {
        (2, 1, None), (1, 0, 0)}
    assert result == summarize([receipt(units=None), known, other], cutoff=END)


@pytest.mark.parametrize('change', [
    {'attempt_id': 12},  # One delivery cannot belong to two attempts.
    {'delivery_id': 13, 'unit': 'bytes'},
    {'delivery_id': 13, 'event_id': 25},
    {'delivery_id': 13, 'plan_version': 20},
    {'delivery_id': 13, 'attempt_id': 12, 'event_at': START - TICK},
])
def test_identity_collisions_cannot_reassign_or_disguise_usage(change):
    with pytest.raises(ValueError, match='Conflicting'):
        summarize([receipt(), receipt(**change)], cutoff=END)


@pytest.mark.parametrize('change', [
    {'account': 'private-value'}, {'headers': {'private-value': 'example'}},
    {'source_id': 'private-value'}, {'outcome': 'private-value'},
    {'version': 'unsupported'}, {'unit': 'USD'}, {'units': '5'},
    {'units': True}, {'units': -1}, {'units': 0.5}, {'delivery_id': False},
    {'attempt_id': 0}, {'event_at': START.replace(tzinfo=None)},
    {'started_at': START - TICK}, {'finished_at': START},
    {'available_at': START + 2*TICK}, {'received_at': START + 5*TICK},
])
def test_invalid_or_private_fields_are_rejected_without_echoing_input(change):
    with pytest.raises(ValueError) as exc:
        summarize([receipt(**change)], cutoff=END)
    assert 'private-value' not in str(exc.value)


def test_naive_cutoff_cannot_establish_coverage_even_without_receipts():
    with pytest.raises(ValueError, match='UTC'):
        summarize([], cutoff=END.replace(tzinfo=None))

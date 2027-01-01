"""Offline Health for invented usage receipts and one independent engine heartbeat.

The fixture declares which sources should be active at the cutoff and uses
Telemetry event times as source times. No receipt is itself a heartbeat.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from backend.engines.telemetry.usage import Scope, summarize

VERSION = 'synthetic-health-v1'
LABELS = ('quotes', 'news', 'research', 'reconciliation')
_HEARTBEAT_LIMIT = timedelta(seconds=30)


@dataclass(frozen=True, slots=True)
class Monitor:
    label: str
    scope: Scope
    provider_id: int
    service_id: int
    source_id: int
    max_age: timedelta
    active: bool


@dataclass(frozen=True, slots=True)
class Heartbeat:
    emitted_at: datetime
    received_at: datetime


@dataclass(frozen=True, slots=True)
class Observation:
    label: str
    cutoff: datetime
    status: str
    reason: str
    event_at: datetime | None
    heartbeat_at: datetime | None
    version: str = VERSION
    mode: str = 'synthetic'


def _utc(value):
    return type(value) is datetime and value.tzinfo is timezone.utc


def _target(scope, source):
    return scope, source.provider_id, source.service_id, source.source_id


def _valid_monitor(monitor):
    if type(monitor) is not Monitor or type(monitor.scope) is not Scope:
        return False
    scope = monitor.scope
    ids = (scope.run_id, scope.book_id, scope.session_id,
           monitor.provider_id, monitor.service_id, monitor.source_id)
    return (all(type(value) is int and value > 0 for value in ids)
            and type(monitor.label) is str and monitor.label in LABELS
            and type(monitor.active) is bool
            and type(monitor.max_age) is timedelta and monitor.max_age > timedelta(0))


def _ordered(monitors):
    if (type(monitors) not in (list, tuple) or not 1 <= len(monitors) <= len(LABELS)
            or not all(map(_valid_monitor, monitors))
            or len({m.label for m in monitors}) != len(monitors)
            or len({_target(m.scope, m) for m in monitors}) != len(monitors)):
        raise ValueError('Invalid monitor configuration')
    return sorted(monitors, key=lambda m: m.label)


def _heartbeat(heartbeats, cutoff):
    latest = None
    for beat in heartbeats:
        if type(beat) is not Heartbeat or not _utc(beat.received_at):
            raise ValueError('Invalid heartbeat')
        if beat.received_at > cutoff:
            continue
        if not _utc(beat.emitted_at) or beat.emitted_at > beat.received_at:
            raise ValueError('Invalid heartbeat')
        if latest is None or beat.emitted_at > latest:
            latest = beat.emitted_at
    return latest


def _signals(attempts):
    """Only a later finish for the same event can resolve its failure.

    At the newest source time, any unresolved failure takes precedence,
    including a tie with a completion. Retain the latest completed source
    time separately, even when a newer attempt fails.
    """
    completed_at = max((a.event_at for a in attempts if a.outcome == 'completed'), default=None)
    newest = max((a.event_at for a in attempts), default=None)
    outcomes = {}
    for attempt in attempts:
        if attempt.event_at == newest:
            result = attempt.finished_at, attempt.outcome != 'completed'
            previous = outcomes.get(attempt.event_id)
            if previous is None or result > previous:
                outcomes[attempt.event_id] = result
    return completed_at, any(failed for _, failed in outcomes.values())


def _status(monitor, cutoff, heartbeat_at, event_at, failed):
    if heartbeat_at is None or cutoff - heartbeat_at > _HEARTBEAT_LIMIT:
        return 'unknown', 'heartbeat'
    if not monitor.active:
        return 'inactive', 'scheduled'
    if failed:
        return 'degraded', 'failed'
    if event_at is None:
        return 'degraded', 'missing'
    if cutoff - event_at > monitor.max_age:
        return 'degraded', 'stale'
    return 'healthy', 'ok'


def assess(rows, *, monitors, heartbeats, cutoff):
    """Assess a batch of lists or tuples at a controlled UTC cutoff.

    Invalid configuration raises a fixed error. Invalid evidence withholds
    both timestamps and makes the entire batch unknown.
    """
    if not _utc(cutoff):
        raise ValueError('Expected a controlled UTC cutoff')
    targets = _ordered(monitors)
    try:
        if type(rows) not in (list, tuple) or type(heartbeats) not in (list, tuple):
            raise ValueError('Invalid evidence')
        report = summarize(rows, cutoff=cutoff)
        heartbeat_at = _heartbeat(heartbeats, cutoff)
    except ValueError:
        return tuple(Observation(m.label, cutoff, 'unknown', 'invalid', None, None) for m in targets)

    groups = {_target(m.scope, m): [] for m in targets}
    for delivery in report.first_deliveries:
        attempt = delivery.attempt
        key = _target(attempt.scope, attempt.counter)
        if key in groups and attempt.outcome in ('completed', 'failed', 'timeout'):
            groups[key].append(attempt)

    results = []
    for monitor in targets:
        event_at, failed = _signals(groups[_target(monitor.scope, monitor)])
        status, reason = _status(monitor, cutoff, heartbeat_at, event_at, failed)
        results.append(Observation(monitor.label, cutoff, status, reason, event_at, heartbeat_at))
    return tuple(results)

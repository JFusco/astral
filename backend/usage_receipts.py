"""Synthetic, unbilled usage at a UTC cutoff. No clocks, storage or service calls.

Each terminal attempt measures one declared counter. Input rows are flat
dictionaries with the fields of Scope, Counter, Attempt and Delivery below,
plus version. All IDs are opaque fixture integers. Attempt and delivery IDs
are unique within a scope. A new delivery cannot revise an attempt.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

VERSION = 'synthetic-usage-v1'
UNITS = ('requests', 'input_tokens', 'output_tokens', 'bytes')
OUTCOMES = ('completed', 'failed', 'timeout', 'cancelled', 'cached', 'skipped')


@dataclass(frozen=True, order=True)
class Scope:
    run_id: int
    book_id: int
    session_id: int


@dataclass(frozen=True, order=True)
class Counter:
    provider_id: int
    service_id: int
    plan_version: int
    source_id: int
    unit: str


@dataclass(frozen=True)
class Attempt:
    scope: Scope
    counter: Counter
    event_id: int
    attempt_id: int
    outcome: str
    units: int | None
    event_at: datetime
    started_at: datetime
    finished_at: datetime
    available_at: datetime

    @property
    def event_to_start_delay(self) -> timedelta:
        """Elapsed time from the event to this attempt's start, including earlier attempts on a retry."""
        return self.started_at - self.event_at

    @property
    def processing_time(self) -> timedelta:
        return self.finished_at - self.started_at

    @property
    def publication_delay(self) -> timedelta:
        return self.available_at - self.finished_at


@dataclass(frozen=True)
class Delivery:
    attempt: Attempt
    delivery_id: int
    received_at: datetime

    @property
    def delivery_delay(self) -> timedelta:
        return self.received_at - self.attempt.available_at


@dataclass(frozen=True)
class Usage:
    scope: Scope
    counter: Counter
    attempts: int
    unknown_attempts: int
    units: int | None


@dataclass(frozen=True)
class Report:
    cutoff: datetime
    deliveries: tuple[Delivery, ...]
    first_deliveries: tuple[Delivery, ...]
    usage: tuple[Usage, ...]
    version: str = VERSION
    mode: str = 'synthetic'


_IDS = ('run_id', 'book_id', 'session_id', 'event_id', 'attempt_id', 'delivery_id',
        'provider_id', 'service_id', 'plan_version', 'source_id')
_TIMES = ('event_at', 'started_at', 'finished_at', 'available_at', 'received_at')
_REQUIRED = frozenset((*_IDS, *_TIMES, 'version', 'unit', 'outcome'))
_ALLOWED = _REQUIRED | {'units'}


def _utc(value):
    if type(value) is not datetime or value.tzinfo is not timezone.utc:
        raise ValueError('Expected a controlled UTC timestamp')
    return value


def _parse(row):
    if not _REQUIRED.issubset(row):
        raise ValueError('Unexpected usage receipt fields')
    if (type(row['version']) is not str or row['version'] != VERSION
            or type(row['unit']) is not str or row['unit'] not in UNITS
            or type(row['outcome']) is not str or row['outcome'] not in OUTCOMES):
        raise ValueError('Unsupported usage receipt')
    if any(type(row[k]) is not int or row[k] <= 0 for k in _IDS):
        raise ValueError('Invalid fixture identity')
    units = row.get('units')
    if units is not None and (type(units) is not int or units < 0):
        raise ValueError('Expected a nonnegative integer counter or unknown')
    times = [_utc(row[k]) for k in _TIMES]
    if times != sorted(times):
        raise ValueError('Inconsistent usage timing')

    scope = Scope(row['run_id'], row['book_id'], row['session_id'])
    counter = Counter(row['provider_id'], row['service_id'], row['plan_version'],
                      row['source_id'], row['unit'])
    attempt = Attempt(scope, counter, row['event_id'], row['attempt_id'],
                      row['outcome'], units, *times[:-1])
    return Delivery(attempt, row['delivery_id'], row['received_at'])


def _record(index, key, value):
    if index.setdefault(key, value) != value:
        raise ValueError('Conflicting usage evidence')


def summarize(rows, *, cutoff):
    """Count attempts once. Only the earliest delivery establishes local knowledge.

    Validate the receipt envelope before selection. Compare identities only
    among available records. A missing measurement withholds that counter's
    total, including on failed attempts. No rows imply no coverage claim.
    """
    _utc(cutoff)
    deliveries, events = {}, {}
    for row in rows:
        if type(row) is not dict or any(type(k) is not str for k in row):
            raise ValueError('Unexpected usage receipt envelope')
        if row.keys() - _ALLOWED:
            raise ValueError('Unexpected usage receipt fields')
        if _utc(row.get('received_at')) > cutoff:
            continue
        delivery = _parse(row)
        attempt = delivery.attempt
        _record(deliveries, (attempt.scope, delivery.delivery_id), delivery)
        _record(events, (attempt.scope, attempt.event_id), attempt.event_at)

    ordered = sorted(deliveries.values(), key=lambda d: (d.received_at, d.attempt.scope, d.delivery_id))
    first, groups = {}, {}
    for delivery in ordered:
        attempt = delivery.attempt
        key = (attempt.scope, attempt.attempt_id)
        if key in first:
            if first[key].attempt != attempt:
                raise ValueError('Conflicting attempt evidence')
            continue
        first[key] = delivery
        groups.setdefault((attempt.scope, attempt.counter), []).append(attempt.units)

    usage = tuple(Usage(scope, counter, len(values), values.count(None),
                        None if None in values else sum(values))
                  for (scope, counter), values in sorted(groups.items()))
    return Report(cutoff, tuple(ordered), tuple(first.values()), usage)

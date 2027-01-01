"""Deterministic, in-memory watchlists for the invented intraday study.

Pass complete deliveries and the most recent result for the same book and
session. Pass previous=None at that session's 12:30 New York slot. The caller
retains observations (including later corrections) and supplies the current
result and all known invalidations at each membership check. No list confers
permission to trade.
"""
from collections import defaultdict
from dataclasses import dataclass, fields, replace
from datetime import UTC, datetime, time, timedelta
from fractions import Fraction
from hashlib import sha256
import json
import re
from zoneinfo import ZoneInfo


_NY = ZoneInfo("America/New_York")
_STEP = timedelta(minutes=5)
_SEAL = timedelta(seconds=5)
_DEADLINE = timedelta(seconds=7)


@dataclass(frozen=True, slots=True)
class Policy:
    venue: str
    feed: str
    version: str = "synthetic-v1"

    @property
    def short_age(self):
        return timedelta(seconds=360 if self.version == "overlap-v1" else 90)

    @property
    def lifetime(self):
        return timedelta(seconds=360 if self.version == "overlap-v1" else 60)


@dataclass(frozen=True, slots=True)
class Session:
    opens_at: datetime
    closes_at: datetime
    early_close: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class Event:
    """Source IDs identify immutable events across deliveries, not attempts."""
    source_id: str
    venue: str
    event_at: datetime
    received_at: datetime
    usable_at: datetime
    verified: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class Calendar(Event):
    sessions: tuple[Session, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class Clock(Event):
    session: Session
    is_open: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class Universe(Event):
    feed: str
    ids: tuple[str, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class Metadata(Event):
    instrument: str
    feed: str
    adjustment: str
    price_unit: str
    size_unit: str


@dataclass(frozen=True, slots=True, kw_only=True)
class Status(Metadata):
    halted: bool
    tradable: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class Quote(Metadata):
    bid: int | str
    ask: int | str
    bid_size: int | str
    ask_size: int | str


@dataclass(frozen=True, slots=True, kw_only=True)
class Bar(Metadata):
    """event_at is the five-minute interval close, also on replacements."""
    open: int | str
    high: int | str
    low: int | str
    close: int | str
    volume: int | str
    replaces: str | None = None


Observation = Universe | Clock | Metadata | Status | Quote | Bar


@dataclass(frozen=True, slots=True)
class Retry:
    attempt: str
    retry_of: str
    started_at: datetime
    observations: tuple[Observation, ...]


@dataclass(frozen=True, slots=True)
class Revision:
    source_id: str
    received_at: datetime
    usable_at: datetime
    values: tuple[Fraction, ...]


@dataclass(frozen=True, slots=True)
class Lineage:
    instrument: str
    close_at: datetime
    # Original followed by each explicitly linked replacement.
    revisions: tuple[Revision, ...]


@dataclass(frozen=True, slots=True)
class Row:
    instrument: str
    volume: Fraction
    median_volume: Fraction
    relative_volume: Fraction | None
    spread_bps: Fraction | None
    movement: Fraction
    historical_high: Fraction
    historical_low: Fraction
    spread_per_share: Fraction
    quote_age: timedelta
    status: Status
    reasons: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Slot:
    book: str
    policy: Policy
    expected_ids: tuple[str, ...]
    cutoff: datetime
    universe: Universe | None = None


@dataclass(frozen=True, slots=True)
class Wait:
    reason: str
    slot: Slot | None
    # Preserve admitted history across gaps without exposing an old list.
    lineage: tuple[Lineage, ...]
    last_seal: datetime | None
    last_decision_at: datetime | None
    version: str = ""


@dataclass(frozen=True, slots=True)
class Snapshot:
    slot: Slot
    decision_at: datetime
    expires_at: datetime
    previous_version: str | None
    input_digest: str
    calendar: Calendar
    clock: Clock
    lineage: tuple[Lineage, ...]
    rows: tuple[Row, ...]
    members: tuple[str, ...]
    added: tuple[str, ...]
    removed: tuple[str, ...]
    version: str = ""

    @property
    def queue_delay(self):
        return self.decision_at - (self.slot.cutoff + _SEAL)


class _Missing(ValueError):
    """A required piece of market evidence or a control failed validation."""


def _require(ok, reason):
    if not ok:
        raise _Missing(reason)


def _id(value):
    return type(value) is str and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]*", value)


def _ids(values):
    _require(type(values) is tuple and len(values) == 3 and all(map(_id, values))
             and len(set(values)) == 3, "invalid_universe")
    return tuple(sorted(values))


def _utc(value):
    return type(value) is datetime and value.tzinfo is UTC and not value.fold


def _number(value):
    _require(type(value) is int or (type(value) is str and
             re.fullmatch(r"-?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)", value)), "invalid_number")
    return Fraction(value)


def _encode(value):
    if type(value) is datetime:
        return value.isoformat(timespec="microseconds")
    if type(value) is timedelta:
        return value // timedelta(microseconds=1)
    if type(value) is Fraction:
        return value.numerator, value.denominator
    return [type(value).__name__, *(getattr(value, f.name) for f in fields(value))]


def _digest(value):
    data = json.dumps(value, default=_encode, separators=(",", ":"), allow_nan=False)
    return sha256(data.encode()).hexdigest()


def _seal(result):
    return replace(result, version=_digest(result))


def _intact(result):
    if type(result) not in (Snapshot, Wait) or type(result.lineage) is not tuple:
        return False
    if type(result) is Snapshot and any(type(x) is not tuple for x in
                                        (result.rows, result.members, result.added, result.removed)):
        return False
    return _id(result.version) and result.version == _digest(replace(result, version=""))


def _event(item, policy):
    _require(_id(item.source_id) and _id(item.venue) and item.venue == policy.venue, "invalid_source")
    _require(_utc(item.event_at) and _utc(item.received_at) and _utc(item.usable_at)
             and item.event_at <= item.received_at <= item.usable_at, "invalid_event_time")
    _require(type(item.verified) is bool, "invalid_verification")


def _session(session):
    _require(type(session) is Session and _utc(session.opens_at) and _utc(session.closes_at)
             and type(session.early_close) is bool, "invalid_session")
    start, end = session.opens_at.astimezone(_NY), session.closes_at.astimezone(_NY)
    _require(start.date() == end.date() and start.weekday() < 5 and start.time() == time(9, 30)
             and start < end and (end.time() < time(16) if session.early_close else end.time() == time(16)),
             "invalid_session")


def _calendar(calendar, policy, cutoff):
    _require(type(calendar) is Calendar and type(calendar.sessions) is tuple, "invalid_calendar")
    _event(calendar, policy)
    _require(calendar.verified, "unverified_calendar")
    for session in calendar.sessions:
        _session(session)
    sessions = tuple(sorted(calendar.sessions, key=lambda s: s.opens_at))
    _require(len({s.opens_at.date() for s in sessions}) == len(sessions), "conflicting_sessions")
    today = next((s for s in sessions if s.opens_at.date() == cutoff.date()), None)
    _require(today is not None and not today.early_close, "no_normal_session")
    _require(calendar.usable_at < today.opens_at, "late_calendar")
    start = today.opens_at + 36 * _STEP
    _require(start <= cutoff < today.closes_at and (cutoff - start) % _STEP == timedelta(0),
             "invalid_slot")
    history = [s for s in sessions if s.opens_at < today.opens_at and not s.early_close][-20:]
    _require(len(history) == 20, "incomplete_calendar")
    windows = tuple(tuple(s.opens_at + i * _STEP for i in range(1, (cutoff - today.opens_at) // _STEP + 1))
                    for s in (*history, today))
    return replace(calendar, sessions=sessions), today, windows


def _normalize(item, policy, ids):
    _event(item, policy)
    if type(item) is Clock:
        _session(item.session)
        _require(type(item.is_open) is bool, "invalid_clock")
        return item
    _require(_id(item.feed) and item.feed == policy.feed, "mixed_feed")
    if type(item) is Universe:
        _require(_ids(item.ids) == ids, "universe_mismatch")
        return replace(item, ids=ids)
    _require(_id(item.instrument) and item.instrument in ids, "unexpected_instrument")
    _require(all(type(v) is str for v in (item.adjustment, item.price_unit, item.size_unit))
             and (item.adjustment, item.price_unit, item.size_unit) == ("raw", "USD", "shares"),
             "invalid_units")
    if type(item) is Status:
        _require(type(item.halted) is type(item.tradable) is bool, "invalid_status")
    if type(item) is Quote:
        return replace(item, bid=_number(item.bid), ask=_number(item.ask),
                       bid_size=_number(item.bid_size), ask_size=_number(item.ask_size))
    if type(item) is Bar:
        _require(item.replaces is None or _id(item.replaces), "invalid_revision")
        o, h, low, c = map(_number, (item.open, item.high, item.low, item.close))
        _require(low <= min(o, c) and max(o, c) <= h, "invalid_range")
        return replace(item, open=o, high=h, low=low, close=c, volume=_number(item.volume))
    return item


def _admit(observations, read_id, retry, cutoff, calendar, policy, ids, windows):
    seal = cutoff + _SEAL
    _require(_id(read_id) and type(observations) is tuple, "invalid_read")
    if retry is not None:
        _require(type(retry) is Retry and _id(retry.attempt) and _id(retry.retry_of)
                 and retry.retry_of == read_id and retry.attempt != read_id
                 and _utc(retry.started_at) and cutoff <= retry.started_at < seal
                 and type(retry.observations) is tuple, "invalid_retry")
        for item in retry.observations:
            _require(type(item) in (Clock, Universe, Metadata, Quote, Status, Bar)
                     and _utc(item.received_at) and item.received_at >= retry.started_at, "invalid_retry")
        observations += retry.observations

    closes = {close for window in windows for close in window}
    admitted = {}
    failures = set()
    for item in observations:
        try:
            _require(type(item) in (Clock, Universe, Metadata, Quote, Status, Bar), "unexpected_observation")
            _require(_utc(item.usable_at), "invalid_event_time")
            if item.usable_at >= seal:
                continue
            item = _normalize(item, policy, ids)
            if type(item) is Bar and item.event_at not in closes:
                continue
            _require(item.source_id != calendar.source_id, "conflicting_source")
            prior = admitted.get(item.source_id)
            if prior is not None:
                _require(replace(item, received_at=prior.received_at, usable_at=prior.usable_at) == prior,
                         "conflicting_source")
                if (item.usable_at, item.received_at) >= (prior.usable_at, prior.received_at):
                    continue
            admitted[item.source_id] = item
        except _Missing as exc:
            failures.add(str(exc))
        except (TypeError, ValueError, OverflowError):
            failures.add("malformed_evidence")
    # Choose a stable reason even when multiple observations fail admission.
    if failures:
        raise _Missing(min(failures))

    # Index once in stable order. A historical window never depends on delivery order.
    groups = defaultdict(list)
    evidence = tuple(admitted[key] for key in sorted(admitted))
    for item in evidence:
        groups[type(item), getattr(item, "instrument", None),
               item.event_at if type(item) is Bar else None].append(item)
    return groups, _digest(evidence)


def _latest(groups, kind, instrument=None):
    items = groups[kind, instrument, None]
    _require(items, "missing_" + kind.__name__.lower())
    newest = max(item.event_at for item in items)
    winners = [item for item in items if item.event_at == newest]
    winner = winners[0]
    for item in winners:
        _require(item.verified, "unverified_" + kind.__name__.lower())
        _require(replace(item, source_id=winner.source_id, received_at=winner.received_at,
                         usable_at=winner.usable_at) == winner, "conflicting_" + kind.__name__.lower())
    return winner


def _resolve(bars, lineage):
    _require(bars, "missing_bar")
    successors = {}
    for bar in bars:
        _require(bar.verified, "unverified_bar")
        _require(bar.replaces not in successors, "competing_revisions")
        successors[bar.replaces] = bar
    chain = []
    key = None
    while key in successors:
        bar = successors.pop(key)
        _require(not chain or chain[-1].usable_at <= bar.usable_at, "revision_out_of_order")
        chain.append(Revision(bar.source_id, bar.received_at, bar.usable_at,
                              (bar.open, bar.high, bar.low, bar.close, bar.volume)))
        key = bar.source_id
    _require(not successors, "unlinked_revision")
    lineage.append(Lineage(bar.instrument, bar.event_at, tuple(chain)))
    return bar


def _row(groups, instrument, windows, slot, decision_at, lineage, expiries):
    metadata = _latest(groups, Metadata, instrument)
    quote = _latest(groups, Quote, instrument)
    status = _latest(groups, Status, instrument)
    _require(quote.event_at > slot.cutoff, "no_subsequent_quote")
    expiries.extend((metadata.event_at + timedelta(hours=1), quote.event_at + slot.policy.short_age,
                     status.event_at + slot.policy.short_age))

    history = []
    volumes = []
    for window in windows[:-1]:
        bars = [_resolve(groups[Bar, instrument, end], lineage) for end in window]
        history.extend(bars)
        volumes.append(sum(b.volume for b in bars))
    today = [_resolve(groups[Bar, instrument, end], lineage) for end in windows[-1]]
    volumes.sort()
    median = (volumes[9] + volumes[10]) / 2
    volume = sum(b.volume for b in today)
    spread = quote.ask - quote.bid
    prices_ok = min(quote.ask, quote.bid) > 0
    bps = 20_000 * spread / (quote.ask + quote.bid) if prices_ok else None

    reasons = []
    if status.halted:
        reasons.append("halted")
    if not status.tradable:
        reasons.append("untradable")
    if not prices_ok or any(min(b.open, b.high, b.low, b.close) <= 0 for b in history + today):
        reasons.append("nonpositive_price")
    if any(b.volume <= 0 for b in history + today):
        reasons.append("nonpositive_volume")
    if median <= 0:
        reasons.append("nonpositive_median")
    if spread < 0:
        reasons.append("crossed_quote")
    if min(quote.bid_size, quote.ask_size) < 1:
        reasons.append("insufficient_size")
    if bps is not None and bps > 10:
        reasons.append("wide_spread")

    return Row(instrument, volume, median, volume / median if median > 0 else None, bps,
               today[-1].close - today[0].open, max(b.high for b in history),
               min(b.low for b in history), spread, decision_at - quote.event_at, status, tuple(reasons))


def _rank(rows):
    eligible = sorted((r for r in rows if not r.reasons),
                      key=lambda r: (-r.relative_volume, r.spread_bps, r.instrument))
    ranked = tuple(replace(row, reasons=("selected" if i < 2 else "below_cutoff",))
                   for i, row in enumerate(eligible))
    return ranked + tuple(r for r in rows if r.reasons), tuple(r.instrument for r in eligible[:2])


def scan(*, expected_ids: tuple[str, ...], observations: tuple[Observation, ...],
         calendar: Calendar, policy: Policy, book: str, previous: Snapshot | Wait | None,
         cutoff: datetime, decision_at: datetime, read_id: str = "initial",
         retry: Retry | None = None) -> Snapshot | Wait:
    """Seal a complete slot, or replace the entire list with a wait.

    First slot is 12:30 New York time. Later slots require the preceding
    result, including a wait. Replaying a sealed slot cannot rewrite it.
    """
    slot, prior, last_seal, last_decision_at = None, (), None, None
    old, prior_version = (), None
    try:
        # Load the predecessor before validating controls so a wait keeps sealed history.
        if previous is not None:
            _require(_intact(previous), "invalid_previous")
            slot, prior, prior_version = previous.slot, previous.lineage, previous.version
            if type(previous) is Snapshot:
                old, last_seal = previous.members, slot.cutoff + _SEAL
                last_decision_at = previous.decision_at
            else:
                last_seal, last_decision_at = previous.last_seal, previous.last_decision_at

        # A decision time can advance the clock even when its slot produces a wait.
        valid_decision_time = _utc(decision_at)
        if valid_decision_time:
            last_decision_at = decision_at if last_decision_at is None else max(last_decision_at, decision_at)

        _require(type(policy) is Policy and _id(policy.venue) and _id(policy.feed)
                 and _id(policy.version) and policy.version in ("synthetic-v1", "overlap-v1"), "invalid_policy")
        _require(_id(book), "invalid_book")
        ids = _ids(expected_ids)
        if previous is not None:
            _require(type(slot) is Slot and (slot.book, slot.policy, slot.expected_ids) == (book, policy, ids),
                     "different_series")

        _require(_utc(cutoff), "invalid_clock")
        if previous is None:
            slot = Slot(book, policy, ids, cutoff)
        else:
            _require(slot.cutoff <= cutoff, "superseded")
            slot = replace(slot, cutoff=cutoff)
            if not (type(previous) is Snapshot and previous.slot.cutoff == cutoff):
                _require(previous.slot.cutoff + _STEP == cutoff, "missed_slot")

        _require(valid_decision_time, "invalid_clock")
        _require(cutoff + _SEAL <= decision_at < cutoff + _DEADLINE, "outside_deadline")
        _require(decision_at == last_decision_at, "clock_reversed")
        calendar, session, windows = _calendar(calendar, policy, cutoff)
        _require(previous is not None or len(windows[-1]) == 36, "missed_slot")
        groups, input_digest = _admit(observations, read_id, retry, cutoff, calendar, policy, ids, windows)
        universe = _latest(groups, Universe)
        _require(len(groups[Universe, None, None]) == 1 and universe.usable_at < session.opens_at,
                 "unfrozen_universe")
        _require(slot.universe is None or slot.universe == universe, "universe_changed")
        slot = replace(slot, universe=universe)
        if type(previous) is Snapshot and previous.slot == slot:
            _require(previous.input_digest == input_digest and previous.calendar == calendar
                     and previous.decision_at == decision_at, "sealed_conflict")
            return previous

        clock = _latest(groups, Clock)
        _require(clock.session == session and clock.is_open and clock.event_at >= session.opens_at,
                 "session_changed")
        expiries = [session.closes_at, cutoff + policy.lifetime, clock.event_at + policy.short_age,
                    cutoff + policy.short_age, windows[0][0] + timedelta(days=45),
                    calendar.event_at + timedelta(days=1), universe.event_at + timedelta(days=1)]
        lineage = []
        rows = tuple(_row(groups, i, windows, slot, decision_at, lineage, expiries) for i in ids)
        if prior:
            # A replacement can extend a known chain, never change its prefix.
            current = {(line.instrument, line.close_at): line.revisions for line in lineage}
            for line in prior:
                revisions = current.get((line.instrument, line.close_at), ())
                known = len(line.revisions)
                _require(revisions[:known] == line.revisions, "changed_history")
                if len(revisions) > known:
                    _require(revisions[known].usable_at >= last_seal, "backdated_revision")
        expires_at = min(expiries)
        _require(decision_at < expires_at, "expired_evidence")
        rows, members = _rank(rows)
        snapshot = Snapshot(slot, decision_at, expires_at, prior_version, input_digest, calendar,
                            clock, tuple(lineage), rows, members,
                            tuple(i for i in members if i not in old),
                            tuple(i for i in old if i not in members))
        return _seal(snapshot)
    except _Missing as exc:
        return _seal(Wait(str(exc), slot, prior, last_seal, last_decision_at))
    except (TypeError, ValueError, OverflowError):
        return _seal(Wait("malformed_evidence", slot, prior, last_seal, last_decision_at))


def is_member(current: Snapshot | Wait, version: str, instrument: str, at: datetime,
              invalidations: tuple[Status | Clock | Calendar, ...] = ()) -> bool:
    """Check this version at handoff. An invalidation ends the whole list."""
    if type(invalidations) is not tuple or any(type(item) not in (Status, Clock, Calendar) for item in invalidations):
        raise TypeError("Only instrument status, exchange calendar and clock events are accepted")
    try:
        if not (type(current) is Snapshot and _utc(at) and _id(version) and _id(instrument) and _intact(current)
                and version == current.version and current.decision_at <= at < current.expires_at
                and instrument in current.members):
            return False
        slot = current.slot
        status_times = {r.instrument: r.status.event_at for r in current.rows if r.instrument in current.members}
        for item in invalidations:
            _event(item, slot.policy)
            if not item.verified or item.usable_at > at:
                continue
            if type(item) is Calendar:
                _require(type(item.sessions) is tuple, "invalid_calendar")
                for session in item.sessions:
                    _session(session)
                today = [s for s in item.sessions if s.opens_at.date() == slot.cutoff.date()]
                if item.event_at >= current.calendar.event_at and today != [current.clock.session]:
                    return False
            else:
                _normalize(item, slot.policy, slot.universe.ids)
                if type(item) is Clock:
                    if item.event_at >= current.clock.event_at and (item.session != current.clock.session or not item.is_open):
                        return False
                elif (item.instrument in status_times and item.event_at >= status_times[item.instrument]
                      and (item.halted or not item.tradable)):
                    return False
        return True
    except (TypeError, ValueError, OverflowError):
        return False

"""Adapt one registered, invented market slot to Scanner. Never read outcomes."""
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Callable

from backend.engines.research import archive_eligibility as archive
from backend.engines.scanner import watchlist as scanner

VERSION = 'synthetic-market-v1'
_BAR = timedelta(minutes=5)
_SEAL = timedelta(seconds=5)


@dataclass(frozen=True, slots=True)
class Window:
    """One instrument's sealed archive input, with its original event clocks."""
    manifest: archive.Manifest
    calendar: scanner.Calendar
    universe: scanner.Universe
    clock: scanner.Clock
    records: tuple[scanner.Metadata | scanner.Status | scanner.Quote | scanner.Bar, ...]


@dataclass(frozen=True, slots=True)
class Replay:
    run: str
    registrations: tuple[archive.Registration, ...]
    evaluated_at: datetime
    inputs: tuple[Window, ...]
    watchlist: scanner.Snapshot | scanner.Wait
    issues: tuple[str, ...]
    producer: str = 'Research'
    mode: str = 'synthetic'
    version: str = VERSION


def _utc(value):
    return type(value) is datetime and value.tzinfo is UTC and not value.fold


def _schedule(registrations, run, cutoff, decision_at, previous):
    # P05 includes its decision instant. P02 excludes the seal itself.
    if (type(run) is not str or not run.strip() or not _utc(cutoff) or not _utc(decision_at)
            or not _SEAL <= decision_at - cutoff < timedelta(seconds=7)):
        raise ValueError('Invalid slot control')
    last = cutoff + _SEAL - timedelta(microseconds=1)
    cases = tuple(registrations)
    if len(cases) != 3:
        raise ValueError('Register three instruments per slot')
    for case in cases:
        if (type(case) is not archive.Registration or type(case.identity) is not archive.Identity
                or case.identity.kind != 'market' or type(case.identity.instrument) is not str
                or case.identity.session != cutoff.date().isoformat()
                or type(case.inputs) is not tuple or len(case.inputs) != 2
                or not _utc(case.decision) or case.decision != last or case.inputs[1] != last):
            raise ValueError('Expected a registered market window through the last pre-seal instant')
    cases = tuple(sorted(cases, key=lambda c: c.identity.instrument))
    identities = tuple(c.identity for c in cases)
    if (len({i.instrument for i in identities}) != 3
            or any(replace(i, instrument=identities[0].instrument) != identities[0] for i in identities)
            or any(c.inputs != cases[0].inputs for c in cases)):
        raise ValueError('Inconsistent market series')
    if previous is not None and (
            type(previous) is not Replay or previous.version != VERSION
            or previous.producer != 'Research' or previous.mode != 'synthetic' or previous.run != run
            or tuple(c.identity for c in previous.registrations) != identities):
        raise ValueError('Incompatible previous replay')
    return cases


def _covered(event, span):
    if (not _utc(event.event_at) or not _utc(event.received_at) or not _utc(event.usable_at)
            or not span[0] <= event.event_at <= event.received_at <= event.usable_at <= span[1]):
        return False
    return type(event) is not scanner.Bar or event.event_at - span[0] >= _BAR


def _bound(window, selected, cutoff):
    if (type(window) is not Window or type(window.manifest) is not archive.Manifest
            or window.manifest != selected or type(window.manifest.revision) is not int
            or type(window.calendar) is not scanner.Calendar or type(window.clock) is not scanner.Clock
            or type(window.universe) is not scanner.Universe or type(window.records) is not tuple
            or any(type(item.verified) is not bool for item in
                   (window.calendar, window.universe, window.clock))
            or type(window.clock.is_open) is not bool):
        return False
    if not all(_covered(item, selected.span)
               for item in (window.calendar, window.universe, window.clock)):
        return False
    for item in window.records:
        if (type(item) not in (scanner.Metadata, scanner.Status, scanner.Quote, scanner.Bar)
                or item.instrument != selected.identity.instrument or not _covered(item, selected.span)):
            return False
        if type(item) is scanner.Bar and (item.event_at > cutoff or (cutoff - item.event_at) % _BAR):
            return False
    return True


def replay_slot(*, run: str, book: str, policy: scanner.Policy, cutoff: datetime,
                decision_at: datetime, evaluated_at: datetime, registrations, manifests,
                read: Callable[[archive.Manifest], Window | None], previous: Replay | None) -> Replay:
    """Screen the whole market inventory before loading any fixture payload.

    The reader returns the requested input or None for a gap. Pass the last
    result even after a wait. The caller retains the source records for replay.
    """
    cases = _schedule(registrations, run, cutoff, decision_at, previous)
    first = cases[0].identity
    if (type(policy) is not scanner.Policy or (policy.feed, policy.venue) != (first.feed, first.venue)
            or not _utc(evaluated_at)):
        raise ValueError('Incompatible market controls')
    if previous is not None:
        prior = previous.watchlist.slot
        if prior is None or (prior.book, prior.policy) != (book, policy):
            raise ValueError('Incompatible book or policy')
    decisions = archive.preflight(cases, manifests, kind='market', cutoff=evaluated_at)
    if any(type(d) is not archive.Decision or d.version != 'archive-preflight-v1'
           or d.cutoff != evaluated_at for d in decisions.values()):
        raise ValueError('Incompatible archive preflight')
    issues = {reason for decision in decisions.values() for reason in decision.reasons}
    if not issues and any(c.outcome[0] < decision_at for c in cases):
        issues.add('outcome_before_decision')

    # An excluded or missing input must also supersede an overlapping list.
    # No fabricated calendar or partial universe can fill that slot.
    def finish(reason, windows=()):
        observations = ()
        calendar = None
        if windows:
            calendar = windows[0].calendar
            observations = (windows[0].universe, windows[0].clock,
                            *(item for window in windows for item in window.records))
        result = scanner.scan(expected_ids=tuple(c.identity.instrument for c in cases),
                              observations=observations, calendar=calendar, policy=policy, book=book,
                              previous=previous.watchlist if previous else None, cutoff=cutoff,
                              decision_at=decision_at)
        if type(result) is scanner.Wait:
            return Replay(run, cases, evaluated_at, (), result, reason or (result.reason,))
        return Replay(run, cases, evaluated_at, windows, result, ())

    if issues:
        return finish(tuple(sorted(issues)))
    selected = tuple(m for c in cases for m in decisions[c.case_id].selected if m.part == 'inputs')
    if len(selected) != len(cases):
        raise ValueError('Expected selected input manifests')
    windows = []
    for manifest in selected:
        window = read(manifest)
        if window is None:
            return finish(('missing_window',))
        if not _bound(window, manifest, cutoff):
            return finish(('unbound_window',))
        if windows and (window.calendar, window.universe, window.clock) != (
                windows[0].calendar, windows[0].universe, windows[0].clock):
            return finish(('conflicting_controls',))
        windows.append(window)
    return finish((), tuple(windows))

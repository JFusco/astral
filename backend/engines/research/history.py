"""Reconstruct the frozen market-only pilot. Never open an external archive."""
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal

from backend.engines.accounting.trades import Scope
from backend.engines.execution import baseline
from backend.engines.research import archive_eligibility as archive, history_fixture as fixture, pilot
from backend.engines.research.market_inputs import replay_slot
from backend.engines.scanner import watchlist as scan
from backend.engines.strategy.market import Market


@dataclass(frozen=True, slots=True)
class Coverage:
    issues: tuple[str, ...]
    corrections: tuple[str, ...]
    selected: tuple[archive.Manifest, ...]


@dataclass(frozen=True, slots=True)
class Day:
    slot: pilot.Slot
    coverage: Coverage
    events: tuple[str, ...]
    ranking: tuple[str, ...]
    result: baseline.Attempt
    watchlist: str = ''


@dataclass(frozen=True, slots=True)
class Study:
    fingerprint: str
    days: tuple[Day, ...]
    mode: str = 'synthetic'
    version: str = pilot.RUN


def _screen(cases, records, kind):
    # Complete registration and permissions check before the first payload.
    rows = tuple(records)
    decisions = archive.preflight(cases, rows, kind=kind, cutoff=pilot.EVALUATION)
    bad_inventory = any(d.registration is None for d in decisions.values())
    inventory = defaultdict(list)
    for row in rows:
        if (type(row.available) is datetime and row.available.tzinfo is UTC
                and row.available <= pilot.EVALUATION):
            inventory[row.case_id].append(row)
    result = {}
    for case in cases:
        key = case.case_id
        reasons = set(decisions[key].reasons)
        if bad_inventory:
            reasons.add('unregistered_inventory')
        if kind == 'news':
            for row in inventory[key]:
                if (type(row.published) is not datetime or row.published.tzinfo is not UTC
                        or not case.inputs[1] <= row.published <= row.available):
                    reasons.add('invalid_media_clock')
        # A valid retrospective license cannot make a correction available earlier.
        cutoff = case.outcome[1] if kind == 'market' else case.decision
        selected = ()
        if not reasons:
            frozen = archive.preflight((case,), inventory[key], kind=kind, cutoff=cutoff)[key]
            reasons.update(frozen.reasons)
            selected = frozen.selected
        changes = {f'{key}.{r.part}.{r.revision}' for r in inventory[key]
                   if type(r.revision) is int and r.revision > 1 and type(r.part) is str
                   and r.identity == case.identity}
        result[key] = Coverage(tuple(f'{key} {r}' for r in sorted(reasons)),
                               tuple(sorted(changes)), selected)
    return result, inventory


def _combine(cases, verdicts):
    items = [verdicts[c.case_id] for c in cases]
    return Coverage(tuple(s for item in items for s in item.issues),
                    tuple(s for item in items for s in item.corrections),
                    tuple(m for item in items for m in item.selected))


def audit_media(records) -> dict[date, Coverage]:
    """Context metadata only. P05 never grants training rights or reads articles."""
    pilot.verify()
    slots = pilot.schedule()
    cases = tuple(s.media for s in slots)
    try:
        verdicts, _ = _screen(cases, records, 'news')
    except (ValueError, TypeError, AttributeError):
        return {s.day: Coverage(('invalid_media_inventory',), (), ()) for s in slots}
    return {s.day: verdicts[s.media.case_id] for s in slots}


def _reconstruct(slot, verdicts, inventory):
    coverage = _combine(slot.cases, verdicts)
    events = tuple(f'{symbol} delisted' for symbol, at in fixture.delistings(slot)
                   if at <= slot.market[0].decision)
    if events or any(verdicts[case.case_id].issues for case in slot.market):
        return Day(slot, coverage, events, (), baseline.Attempt('Gap', 'Incomplete market inventory'))

    # P10 rechecks the revision chain at the slot cutoff before reading payloads.
    manifests = (row for case in slot.market for row in inventory[case.case_id])
    replay = replay_slot(run=pilot.RUN, book='intraday', policy=pilot.POLICY, cutoff=slot.cutoff,
                         decision_at=slot.decision, evaluated_at=slot.decision,
                         registrations=slot.market, manifests=manifests,
                         read=lambda row: fixture.window(slot, row), previous=None)
    current = replay.watchlist
    if type(current) is scan.Wait:
        short = current.reason == 'no_normal_session' and slot.group == 'Calendar'
        state = 'Skipped' if short else 'Gap'
        reason = ', '.join(replay.issues)
        return Day(slot, coverage, events, (), baseline.Attempt(state, reason))

    events += tuple(f'{row.instrument} halted' for row in current.rows if row.status.halted)
    if not current.members:
        return Day(slot, coverage, events, (), baseline.Attempt('Skipped', 'No eligible instrument'),
                   current.version)
    # Only the top ranked name is evaluated. Never backfill after a wait or veto.
    symbol = current.members[0]
    window, = (w for w in replay.inputs if w.manifest.identity.instrument == symbol)
    identity = window.manifest.identity
    scope = Scope(pilot.RUN, identity.session, 'intraday', symbol, identity.venue, identity.source,
                  identity.feed, Decimal('0.001'), Decimal('0.01'))
    records = {r.source_id: r for r in window.records}
    bars = tuple(records[line.revisions[-1].source_id] for line in current.lineage
                 if line.instrument == symbol and line.close_at > current.clock.session.opens_at)
    quote = max((r for r in window.records if type(r) is scan.Quote), key=lambda r: r.event_at)
    market = Market(scope, slot.decision, current.clock, quote, bars, replay, ())

    def observe(at):
        stage = 'dispatch' if at == slot.decision + pilot.SECOND else 'match'
        key = f'{window.manifest.case_id}.{stage}'
        approval = verdicts[key]
        if approval.issues:
            return None
        outcome, = (row for row in approval.selected if row.part == 'outcome')
        return fixture.tick(slot, outcome, at)

    return Day(slot, coverage, events, current.members, baseline.attempt(market, observe),
               current.version)


def audit_market(records) -> Study:
    """Run only the built-in synthetic tape. Context is never an input."""
    fingerprint = pilot.verify()
    slots = pilot.schedule()
    verdicts, inventory = _screen(tuple(c for s in slots for c in s.cases), records, 'market')
    return Study(fingerprint, tuple(_reconstruct(s, verdicts, inventory) for s in slots))

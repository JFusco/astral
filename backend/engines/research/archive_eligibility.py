"""Preflight invented archive metadata only. No payload reader or access grant.

Run separately for market replay and news context. Registrations are the trusted
fixture schedule, never inferred from the inventory. All spans are inclusive UTC.
"""
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime

from backend.learning_engine import protected_windows, timestamp
from backend.learning_readiness import BASE, PINS, utc

Span = tuple[datetime, datetime]
RIGHTS = {'market': 'market-replay', 'news': 'news-context'}


@dataclass(frozen=True, slots=True)
class Identity:
    kind: str
    dataset: str
    source: str
    feed: str
    venue: str
    instrument: str
    session: str


@dataclass(frozen=True, slots=True)
class Registration:
    """One prespecified case. Inputs include every lookback. Only market has outcomes."""
    case_id: str
    identity: Identity
    inputs: Span
    decision: datetime
    outcome: Span | None


@dataclass(frozen=True, slots=True)
class Manifest:
    """Full coverage and use rights for one (case_id, part, revision).

    Each part starts with revision one and links to the preceding number.
    The permissions stated here become known with this revision.
    """
    case_id: str
    identity: Identity
    part: str  # inputs, or outcome for market only
    span: Span
    coverage: tuple[Span, ...]
    published: datetime
    available: datetime  # first usable time of this revision
    expires: datetime  # exclusive end of the permission to use this archive
    rights: str
    revision: int
    replaces: int | None
    schema: str = 'synthetic-archive-v1'


@dataclass(frozen=True, slots=True)
class Decision:
    registration: Registration | None
    cutoff: datetime
    selected: tuple[Manifest, ...]
    reasons: tuple[str, ...]
    version: str = 'archive-preflight-v1'


def _windows():
    windows = protected_windows()
    pins = {key: pin for key, pin in PINS.items() if key != BASE}
    if len(windows) != 2 or {w['id']: w['manifest_sha256'] for w in windows} != pins:
        raise ValueError('Protected registrations changed')
    return tuple((timestamp(w['starts_at']), timestamp(w['ends_at'])) for w in windows)


def _protected(start, end, windows):
    return any(start <= hi and end >= lo for lo, hi in windows)


def _identifier(value):
    return type(value) is str and bool(value) and value == value.strip()


def _identity(value, kind):
    return (type(value) is Identity and all(_identifier(field) for field in (
        value.kind, value.dataset, value.source, value.feed, value.venue, value.instrument, value.session
    )) and value.kind == kind)


def _known(value):
    try:
        utc(value)
        return True
    except ValueError:
        return False


def _span(value):
    return type(value) is tuple and len(value) == 2 and all(map(_known, value)) and value[0] <= value[1]


def _schedule(case, kind, cutoff, windows):
    if not _identity(case.identity, kind):
        return 'unsupported_identity'
    if not _span(case.inputs):
        return 'unknown_inputs'
    if not _known(case.decision) or not case.inputs[1] <= case.decision <= cutoff:
        return 'invalid_decision'
    end = case.decision
    if kind == 'market':
        if not _span(case.outcome) or not case.decision <= case.outcome[0] <= case.outcome[1] <= cutoff:
            return 'unknown_outcome'
        end = case.outcome[1]
        if end == case.decision:
            return 'unknown_outcome'
    elif case.outcome is not None:
        return 'unsupported_outcome'
    if _protected(case.inputs[0], end, windows):
        return 'protected_window'


def _coverage(row):
    """Exact continuous coverage. Adjacent pieces may share their boundary."""
    if type(row.coverage) is not tuple or not row.coverage or not all(map(_span, row.coverage)):
        return 'unknown_coverage'
    cursor = row.span[0]
    for start, end in sorted(row.coverage):
        if start < cursor or end > row.span[1]:
            return 'conflicting_coverage'
        if start > cursor:
            return 'coverage_gap'
        cursor = end
    if cursor != row.span[1]:
        return 'coverage_gap'


def _validate_revision(row):
    if type(row.revision) is not int or row.revision < 1:
        return 'invalid_revision'
    if row.replaces is not None and type(row.replaces) is not int:
        return 'invalid_revision'


def _validate(row, expected, windows):
    if not _span(row.span) or row.span != expected:
        return 'unregistered_span'
    if problem := _validate_revision(row):
        return problem
    if not _known(row.published) or not row.span[1] <= row.published <= row.available:
        return 'invalid_clock'
    if _protected(row.span[0], row.available, windows):
        return 'protected_window'
    return _coverage(row)


def _permission(row, kind, cutoff):
    if type(row.rights) is not str or row.rights != RIGHTS[kind]:
        return 'unsupported_rights'
    if not _known(row.expires):
        return 'unknown_expiry'
    if row.expires <= cutoff:
        return 'expired'


def _select(rows, case, span, cutoff, windows):
    revisions, reasons = {}, set()
    for row in rows:
        if type(row.schema) is not str or row.schema != 'synthetic-archive-v1':
            reasons.add('unsupported_schema')
            continue
        if not _identity(row.identity, case.identity.kind) or row.identity != case.identity:
            reasons.add('identity_mismatch')
            continue
        # Rights observations can only restrict use through evaluation. Later
        # content cannot replace decision inputs or reinstate stale rights.
        late = row.part == 'inputs' and row.available > case.decision
        problem = _validate_revision(row) if late else _validate(row, span, windows)
        reason = problem or _permission(row, case.identity.kind, cutoff)
        if reason:
            reasons.add(reason)
            continue
        kept = revisions.setdefault(row.revision, row)
        if row != kept:
            reasons.add('conflicting_revision')
    if reasons:
        return None, reasons
    previous = selected = None
    for number, row in enumerate(sorted(revisions.values(), key=lambda r: r.revision), 1):
        if row.revision != number or row.replaces != (previous.revision if previous else None):
            return None, {'broken_history'}
        if previous and row.available < previous.available:
            return None, {'reversed_history'}
        previous = row
        if row.part == 'inputs' and row.available > case.decision:
            continue
        if selected and row.published < selected.published:
            return None, {'reversed_history'}
        selected = row
    if selected is None:
        return None, {'missing_coverage'}
    return selected, set()


def preflight(registrations, manifests, *, kind: str, cutoff: datetime) -> dict[str, Decision]:
    """Screen one inventory by case. Inputs freeze at decision, outcomes at cutoff.

    The rights on every revision known by cutoff must still allow the use.
    A conflict or gap in the visible history excludes the entire case.
    A malformed schedule or unaddressable record invalidates this inventory.
    """
    if type(kind) is not str or kind not in RIGHTS:
        raise ValueError('Expected market or news inventory')
    utc(cutoff)
    windows = _windows()
    schedule, inventory = {}, defaultdict(list)
    for case in registrations:
        if type(case) is not Registration or not _identifier(case.case_id) or case.case_id in schedule:
            raise ValueError('Invalid or duplicate registration')
        schedule[case.case_id] = case
    for row in manifests:
        if type(row) is not Manifest:
            raise ValueError('Expected synthetic metadata')
        if _known(row.available) and row.available > cutoff:
            continue
        if not _identifier(row.case_id):
            raise ValueError('Unidentified manifest')
        inventory[row.case_id].append(row)

    result = {}
    for key in sorted(schedule.keys() | inventory.keys()):
        case = schedule.get(key)
        problem = _schedule(case, kind, cutoff, windows) if case else 'unregistered'
        if problem:
            result[key] = Decision(case, cutoff, (), (problem,))
            continue
        parts = {'inputs': case.inputs}
        if kind == 'market':
            parts['outcome'] = case.outcome
        visible = defaultdict(list)
        reasons, selected = set(), []
        for row in inventory[key]:
            if not _known(row.available):
                reasons.add('unknown_availability')
            elif type(row.part) is not str or row.part not in parts:
                reasons.add('unsupported_part')
            else:
                visible[row.part].append(row)
        for part, span in parts.items():
            chosen, blockers = _select(visible[part], case, span, cutoff, windows)
            reasons.update(f'{part}.{reason}' for reason in blockers)
            if chosen:
                selected.append(chosen)
        result[key] = Decision(case, cutoff, () if reasons else tuple(selected), tuple(sorted(reasons)))
    return result

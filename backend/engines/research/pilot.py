"""P15 synthetic coverage pilot. Registration never depends on inventory or outcomes."""
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta
from hashlib import sha256
from pathlib import Path
from zoneinfo import ZoneInfo

from backend.engines.research.archive_eligibility import Identity, Registration
from backend.engines.scanner.watchlist import Policy

RUN = 'synthetic-pilot-v1'
SYMBOLS = ('SPY', 'QQQ', 'IWM')
POLICY = Policy('XTST', 'invented')
EVALUATION = datetime(2026, 1, 1, tzinfo=UTC)
SECOND = timedelta(seconds=1)
BAR = timedelta(minutes=5)
NY = ZoneInfo('America/New_York')


@dataclass(frozen=True, slots=True)
class Slot:
    day: date
    group: str
    cutoff: datetime
    market: tuple[Registration, ...]
    media: Registration

    def handoff(self, stage):
        # A separate decision anchor and an inclusive, one-instant observation.
        at = self.decision + {'dispatch': 1, 'match': 2}[stage] * SECOND
        return tuple(replace(c, case_id=f'{c.case_id}.{stage}', decision=self.decision,
                             inputs=(self.decision, self.decision), outcome=(at, at))
                     for c in self.market)

    @property
    def cases(self):
        return self.market + self.handoff('dispatch') + self.handoff('match')

    @property
    def decision(self):
        return self.cutoff + 6 * SECOND


def _dates():
    # Calendar anchors only. A closed or missing date has no substitute.
    for group, first in [('Early', 2015), ('Late', 2021)]:
        for year in range(first, first + 5):
            for month in (2, 8):
                yield _weekday(year, month, 2, 2), group
    for year in range(2015, 2025):
        yield _weekday(year, 11, 3, 4) + timedelta(days=1), 'Calendar'
        yield _weekday(year + 1, 5, 2, 2), 'Ordinary'


def _weekday(year, month, weekday, occurrence):
    first = date(year, month, 1)
    return first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (occurrence - 1))


def opening(day):
    return datetime.combine(day, time(9, 30), NY).astimezone(UTC)


def _slot(day, group):
    cutoff = opening(day) + 36 * BAR
    seal = cutoff + 5 * SECOND - timedelta(microseconds=1)
    start = opening(day - timedelta(days=28))
    session = day.isoformat()

    def register(symbol, kind):
        source = 'fixture' if kind == 'market' else 'synthetic-media'
        identity = Identity(kind, RUN, source, POLICY.feed, POLICY.venue, symbol, session)
        outcome = (cutoff + 6 * SECOND, cutoff + 6 * SECOND) if kind == 'market' else None
        return Registration(f'{session}.{symbol}', identity, (start, seal), seal, outcome)

    return Slot(day, group, cutoff, tuple(register(s, 'market') for s in SYMBOLS),
                register('context', 'news'))


def schedule() -> tuple[Slot, ...]:
    return tuple(_slot(day, group) for day, group in sorted(_dates()))


# Pin the audited rule, data generator, evaluator and decision dependencies.
# A separate reviewed revision is needed to change the comparison baseline.
_SOURCES = (
    'requirements.txt', 'backend/learning_engine.py', 'backend/learning_readiness.py',
    'backend/engine.py', 'backend/risk.py', 'backend/timing.py', 'backend/inventory.py',
    'backend/config.py', 'backend/broker.py', 'backend/store.py',
    *(f'backend/engines/{module}.py' for module in (
        'research/pilot', 'research/history', 'research/history_fixture',
        'research/archive_eligibility', 'research/market_inputs', 'scanner/watchlist',
        'strategy/intraday', 'strategy/inventory', 'strategy/market',
        'risk/reservations', 'risk/shadow', 'execution/baseline', 'execution/checks',
        'execution/fills', 'execution/replay', 'accounting/expenses', 'accounting/marginal',
        'accounting/trades', 'accounting/statement', 'telemetry/usage',
    )),
)


def fingerprint() -> str:
    root = Path(__file__).resolve().parents[3]
    digest = sha256()
    for name in _SOURCES:
        digest.update(name.encode() + b'\0' + sha256((root / name).read_bytes()).digest())
    digest.update(repr(schedule()).encode())
    return digest.hexdigest()


def verify() -> str:
    observed = fingerprint()
    if observed != Path(__file__).with_suffix('.sha256').read_text().strip():
        raise ValueError('P15 baseline changed. Stop and review the study registration.')
    return observed

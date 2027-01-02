"""Closed registration for an invented evaluation. No outcome or provider inputs."""
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from hashlib import sha256
from pathlib import Path

from backend.engines.execution import baseline
from backend.engines.research import archive_eligibility as archive
from backend.engines.research import pilot

VERSION = 'synthetic-paired-v1'
ARMS = ('Cash', 'Frozen rule', 'Control A', 'Control B', 'Challenger')
DELAYS = (0, 2)
HURDLE = Decimal('0.01')
BILL_CENTS = 100
DAY = timedelta(days=1)
LOOKBACK = 28 * DAY
SPLITS = ('Development', 'Validation')


@dataclass(frozen=True)
class Session:
    split: str
    day: date
    decision: datetime
    cutoff: datetime

    @property
    def start(self):
        return pilot.opening(self.day - LOOKBACK)


@dataclass(frozen=True)
class Registration:
    sessions: tuple[Session, ...]
    baseline_hash: str
    digest: str
    cutoff: datetime = pilot.EVALUATION
    version: str = VERSION


def _sessions():
    # Four adjacent Tue/Wed pairs per split. All calendar facts are invented.
    for split, year in zip(SPLITS, (2019, 2024), strict=True):
        for week in range(4):
            for offset in (0, 1):
                day = date(year, 3, 5) + (7 * week + offset) * DAY
                decision = pilot.opening(day) + timedelta(hours=3, seconds=6)
                yield Session(split, day, decision, datetime.combine(day + DAY, time.min, UTC))


def _screen(sessions):
    cases = []
    previous = None
    for session in sessions:
        if previous and (session.decision <= previous.cutoff or (
                previous.split != session.split
                and session.start <= previous.cutoff + LOOKBACK + DAY)):
            raise ValueError('Overlapping sessions or inadequate embargo')
        previous = session
        for symbol in pilot.SYMBOLS:
            stamp = session.day.isoformat()
            identity = archive.Identity('market', VERSION, 'invented', pilot.POLICY.feed,
                                        pilot.POLICY.venue, symbol, stamp)
            inputs = session.start, session.decision - timedelta(seconds=1, microseconds=1)
            cases.append(archive.Registration(f'{stamp}.{symbol}', identity, inputs,
                                              session.decision, (session.decision, session.cutoff)))
    # Use P05 to check the pinned protected windows over the entire span.
    # No archive exists here. Only the two missing-coverage reasons are expected.
    checks = archive.preflight(cases, (), kind='market', cutoff=pilot.EVALUATION)
    missing = ('inputs.missing_coverage', 'outcome.missing_coverage')
    if len(checks) != len(cases) or any(item.reasons != missing for item in checks.values()):
        raise ValueError('Protected or invalid evaluation span')


def register() -> Registration:
    frozen = pilot.verify()
    sessions = tuple(_sessions())
    _screen(sessions)
    design = (VERSION, frozen, sessions, ARMS, DELAYS, HURDLE, BILL_CENTS, pilot.EVALUATION,
              baseline.CAPITAL, baseline.QUANTITY, baseline.FEE_BPS)
    digest = sha256(repr(design).encode())
    # Bind the invented dataset generator and scoring rules before generating outcomes.
    for name in ('study.py', 'examples.py', 'evaluation.py'):
        digest.update(sha256(Path(__file__).with_name(name).read_bytes()).digest())
    return Registration(sessions, frozen, digest.hexdigest())

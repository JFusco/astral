"""Synthetic decision and cost diagnostics. No ledger, broker, model or strategy calls."""
import argparse
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from decimal import Context, Decimal, ROUND_CEILING, localcontext
import hashlib
import json
from pathlib import Path
import re
import sys
from typing import Callable

from .learning_engine import digest

ROOT = Path(__file__).resolve().parents[1]
BASE = 'btc-daily-swing-v1'
PINS = {
    BASE: 'fbc02143eb5f1fbf631c127cf835e34b08a9c2ff1bf48315e8213d2a2ee0bd02',
    'btc-forward-holdout-v1': 'a4af1bade548e523b0fe3e30376a5775761431c1335dc08672f468716855d643',
    'btc-liquidity-depth-v1': 'd2032d2a385bdcdb64dea2a10948aa5ff0737dff0c6ee78412e585d401a6b6c5',
}
UTC = timezone.utc
START = datetime(2026, 11, 15, tzinfo=UTC)
CUTOFF = START + timedelta(days=30)
THRESHOLD = 20  # Synthetic full spread in basis points. No operational selection.
HOUR = timedelta(hours=1)


@dataclass(frozen=True)
class Screen:
    """An invented original screening packet. Retries cannot replace this record."""
    gates: str  # pass, veto or unknown for the remaining baseline gates
    calendar_known: datetime | None  # None unless coverage and event checks passed
    quote_at: datetime
    received: datetime
    bid: str
    ask: str
    venue: str = 'Alpaca US PAPER'
    resolution: str = 'unknown'  # baseline only, no profit or outcome value
    resolved_at: datetime | None = None


@dataclass(frozen=True)
class Observation:
    """Trusted fixture metadata. The inclusive span covers ALL underlying inputs."""
    packet: str
    epoch: datetime | None
    decision: datetime
    available: datetime
    span: tuple[datetime, datetime] | None
    load: Callable[[], Screen] | None = None
    kind: str = 'original'


@dataclass(frozen=True)
class Costs:
    """Disjoint, all-inclusive synthetic 30-day overhead amounts in USD."""
    common: str | None = None
    incremental: str | None = None


def utc(value):
    if type(value) is not datetime or value.tzinfo is not UTC:
        raise ValueError('UTC fixture timestamp required')
    return value


def amount(value):
    if type(value) is not str or not re.fullmatch(r'(0|[1-9][0-9]{0,11})(\.[0-9]{1,12})?', value):
        raise ValueError('Expected a nonnegative fixed-point amount')
    return Decimal(value)


def registration():
    """Check the frozen files before selecting a single decision."""
    drift, windows = [], []
    for key, pin in PINS.items():
        raw = (ROOT / 'experiments' / (key + '.json')).read_bytes()
        if hashlib.sha256(raw).hexdigest() != pin:
            raise ValueError('Registration bytes changed')
        doc = json.loads(raw)
        saved = doc.pop('manifest_sha256' if key == BASE else 'sha256')
        if digest(doc) != saved or doc['id'] != key:
            raise ValueError('Registration content changed')
        changed = [name for name, expected in doc['source_sha256'].items()
                   if hashlib.sha256((ROOT / name).read_bytes()).hexdigest() != expected]
        if key == BASE:
            if changed:
                raise ValueError('Frozen baseline source changed')
        else:
            if changed:
                drift.append(key)
            windows.append(tuple(utc(datetime.fromisoformat(doc[field])) for field in ('starts_at', 'ends_at')))
    contract = {
        'study': 'synthetic-btc-readiness-v1', 'venue': 'Alpaca US PAPER', 'symbol': 'BTC',
        'horizon': 'daily swing', 'baseline': BASE, 'entry_veto_above_bps': THRESHOLD,
        'start': START.isoformat(), 'cutoff': CUTOFF.isoformat(), 'registrations': dict(PINS),
        'unavailable_replays': drift, 'python': sys.version,
        'source': {name: hashlib.sha256((ROOT / 'backend' / name).read_bytes()).hexdigest()
                   for name in ('learning_engine.py', 'learning_readiness.py')},
        'evidence': 'synthetic only', 'decision_rules': 'frozen gates plus full-spread veto v1',
        'outcome': 'counts and zero-surplus expense thresholds only',
        'demo_history_limit': 'The invented spans omit daily-bar history, and an actual v1 packet in this period '
                              'would be excluded because its lookback of 51 to 90 completed daily bars overlaps '
                              'the reserved studies.',
    }
    return contract, windows


def serialized(row, screen):
    def encoded(value):
        return utc(value).isoformat()
    metadata = [row.packet, row.kind, row.epoch, row.decision, row.available, row.span]
    return digest(json.dumps([metadata, asdict(screen) if screen else None],
                             sort_keys=True, default=encoded, allow_nan=False))


def screen_decision(row, screen):
    """Return the frozen entry disposition and the additional veto separately."""
    if type(screen.gates) is not str or screen.gates not in ('pass', 'veto', 'unknown'):
        raise ValueError('Unknown baseline disposition')
    at = row.decision
    reasons = []
    if screen.gates == 'veto':
        reasons.append('baseline')
    if screen.calendar_known is None or not timedelta() <= at - utc(screen.calendar_known) <= 6 * HOUR:
        reasons.append('calendar')
    if screen.venue != 'Alpaca US PAPER' or not (
        utc(screen.quote_at) <= utc(screen.received) <= at
    ):
        return 'veto' if reasons else 'unknown', False, reasons + ['unusable_quote']
    try:
        bid, ask = amount(screen.bid), amount(screen.ask)
    except ValueError:
        return 'veto' if reasons else 'unknown', False, reasons + ['unusable_quote']
    if at - screen.quote_at > timedelta(seconds=15) or bid == 0 or ask < bid:
        return 'veto', False, reasons + ['baseline_quote']
    # Compare the full spread with the midpoint without rounding a ratio.
    numerator = 20000 * (ask - bid)
    if numerator > 35 * (ask + bid):
        reasons.append('baseline_spread')
    wide = numerator > THRESHOLD * (ask + bid)
    if reasons:
        return 'veto', False, reasons
    if screen.gates == 'unknown':
        return 'unknown', False, ['unverified_gates']
    return 'eligible', wide, []


def classify(row, screen, counts, reasons):
    times = (screen.calendar_known, screen.quote_at, screen.received, screen.resolved_at)
    if any(t is not None and not row.span[0] <= utc(t) <= row.span[1] for t in times):
        raise ValueError('Fixture violates declared provenance')
    state, changed, blockers = screen_decision(row, screen)
    reasons.update(blockers)
    counts[state] += 1
    if changed:
        counts['changed'] += 1
    if screen.resolution == 'unknown' and screen.resolved_at is None:
        if state == 'eligible':
            counts['unresolved'] += 1
        return
    if (state != 'eligible' or screen.resolution not in ('closed', 'nonfill')
            or screen.resolved_at is None or not row.decision < screen.resolved_at <= row.available):
        raise ValueError('Unsupported baseline resolution')
    counts[screen.resolution] += 1


def requirement(cost, n, complete):
    if not n or cost is None or not complete:
        return None
    return str((amount(cost) / n).quantize(Decimal('0.000001'), rounding=ROUND_CEILING))


def evaluate(rows, *, schedule, costs=Costs()):
    """Run a synthetic cohort only. No external input format or runtime adapter."""
    contract, windows = registration()
    if CUTOFF > datetime.now(UTC):
        raise ValueError('Future study cutoff')
    if type(costs) is not Costs:
        raise ValueError('Expected period costs')
    for cost in (costs.common, costs.incremental):
        if cost is not None:
            amount(cost)
    if schedule is not None:
        if (type(schedule) is not tuple or len(set(schedule)) != len(schedule)
                or not all(START <= utc(t) < CUTOFF for t in schedule)):
            raise ValueError('Invalid or duplicate scheduled epoch')
    epochs = set(schedule or ())
    contract.update(schedule=None if schedule is None else [t.isoformat() for t in sorted(epochs)],
                    costs_usd=asdict(costs))
    counts = Counter(dict.fromkeys(('observed', 'manual', 'late', 'occupied', 'empty', 'retry',
                                   'excluded', 'veto', 'unknown', 'eligible', 'changed', 'nonfill',
                                   'closed', 'unresolved', 'duplicates'), 0))
    reasons, fingerprints, originals, linked, retries = Counter(), [], {}, {}, []
    non_originals = set()
    future = 0
    with localcontext(Context(prec=60)):
        for row in rows:
            if type(row) is not Observation:
                raise ValueError('Expected synthetic metadata')
            if utc(row.available) > CUTOFF:
                future += 1
                continue
            if not START <= utc(row.decision) < CUTOFF or row.decision > row.available:
                raise ValueError('Invalid observation clock')
            if not isinstance(row.packet, str) or not row.packet:
                raise ValueError('Missing identity')
            if row.kind not in ('original', 'retry', 'manual', 'late', 'occupied', 'empty'):
                raise ValueError('Invalid cycle')
            epoch = utc(row.epoch) if row.epoch is not None else None
            if row.kind == 'manual':
                if epoch is not None:
                    raise ValueError('Manual cycle cannot cover an epoch')
            elif row.kind != 'retry' and (epoch is None or not START <= epoch <= row.decision
                    or (schedule is not None and epoch not in epochs)):
                raise ValueError('Unsupported schedule link')
            counts['observed'] += 1
            if row.span is None or not (utc(row.span[0]) <= row.decision <= utc(row.span[1]) <= row.available
                    and all(row.available < lo or row.span[0] > hi for lo, hi in windows)):
                counts['excluded'] += 1
                fingerprints.append(serialized(row, None))
                continue
            if row.kind not in ('manual', 'retry'):
                cycle = (row.kind, row.packet, row.decision)
                if linked.setdefault(epoch, cycle) != cycle:
                    raise ValueError('Conflicting scheduled cycle')
            if row.kind != 'original':
                fingerprints.append(serialized(row, None))
                attempt = (row.kind, row.packet, epoch, row.decision)
                if attempt in non_originals:
                    counts['duplicates'] += 1
                    continue
                non_originals.add(attempt)
                counts[row.kind] += 1
                if row.kind == 'retry':
                    retries.append(row)
                continue
            screen = row.load() if row.load is not None else None
            if type(screen) is not Screen:
                raise ValueError('Expected original screening evidence')
            key = serialized(row, screen)
            fingerprints.append(key)
            if row.packet in originals:
                if originals[row.packet] != (key, row.decision):
                    raise ValueError('Conflicting original packet')
                counts['duplicates'] += 1
                continue
            originals[row.packet] = key, row.decision
            classify(row, screen, counts, reasons)
        for retry in retries:
            cycle = linked.get(retry.epoch)
            if cycle is None or cycle[:2] != ('original', retry.packet) or retry.decision < cycle[2]:
                counts['unlinked_retries'] += 1
        missing = len(epochs - linked.keys()) if schedule is not None else None
        covered = missing == 0 and not any(counts[k] for k in ('excluded', 'unknown', 'unlinked_retries', 'late'))
        gaps = []
        if schedule is None:
            gaps.append('schedule unknown')
        elif missing:
            gaps.append('scheduled cycles missing')
        for key in ('excluded', 'unknown', 'unlinked_retries', 'late', 'unresolved'):
            if counts[key]:
                gaps.append(key)
        if not counts['closed']:
            gaps.append('no supported baseline round trips')
        if not counts['changed']:
            gaps.append('no changed decisions')
        if costs.common is None:
            gaps.append('baseline cost unknown')
        if costs.incremental is None:
            gaps.append('incremental cost unknown')
        absolute = requirement(costs.common, counts['closed'], covered and not counts['unresolved'])
        incremental = requirement(costs.incremental, counts['changed'], covered and not counts['unresolved'])
        # First-order equal-notional illustration. Never add these costs to net outcomes.
        friction = Decimal('25') * (2 * 25 + 10) / 10000
        report = {
            'contract': contract, 'selected_sha256': digest([contract, sorted(fingerprints)]),
            'scheduled': len(epochs) if schedule is not None else None, 'missing': missing,
            'counts': dict(counts, distinct_packets=len(originals), kept=counts['eligible'] - counts['changed']),
            'reasons': dict(reasons), 'coverage_supported': covered,
            'required_usd_per_closed_baseline_trip': absolute,
            'required_extra_usd_per_change': incremental,
            'illustrative_friction_usd': str(friction),
            'illustrative_one_percent_remainder_usd': str(Decimal('0.25') - friction),
            'decision': 'incomplete' if not covered else 'no contrast' if not counts['changed']
                        else 'costs or outcomes missing' if None in (absolute, incremental) else 'illustration only',
            'gaps': gaps, 'net_profit_usd': None, 'promotion': False,
        }
    return {'report': report, 'report_sha256': digest(report), 'future_records': future}


def demo():
    """Invented schedule and pre-adjudicated gates. No recorded market outcomes."""
    first, second, third = schedule = tuple(START + i * HOUR for i in range(1, 4))
    retry_at = third + timedelta(minutes=1)

    def example(packet, at, ask, calendar=True):
        end = at + HOUR
        decision = Screen('pass', at if calendar else None, at, at, '99.90', ask,
                          resolution='closed' if calendar else 'unknown', resolved_at=end if calendar else None)
        return Observation(packet, at, at, end, (at, end), lambda: decision)

    return evaluate([example('missing-calendar', first, '100.09', False),
                     example('tie', second, '100.10'), example('wide', third, '100.11'),
                     Observation('wide', third, retry_at, retry_at, (third, retry_at), kind='retry')],
                    schedule=schedule, costs=Costs('1.00', '0.10'))


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('--demo', action='store_true', required=True, help='Run only the built-in synthetic case')
    parser.parse_args()
    print(json.dumps(demo(), indent=2, sort_keys=True))


if __name__ == '__main__':
    main()

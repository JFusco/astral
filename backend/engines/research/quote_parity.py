"""Independent market projection for a supplied paper read. No provider access."""
from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from decimal import Decimal
import re
from zoneinfo import ZoneInfo

SYMBOLS = ('SPY', 'QQQ', 'IWM')
SECOND = 1_000_000_000
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_NY = ZoneInfo('America/New_York')
_STAMP = re.compile(
    r'(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d{1,9}))?(Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)',
    re.ASCII,
)


def instant(value: str) -> int:
    """Compare the stated instants without float rounding or microsecond truncation."""
    match = _STAMP.fullmatch(value)
    if not match or match[3] == '-00:00':
        raise ValueError('Unknown clock')
    seconds = datetime.fromisoformat(match[1] + match[3]).astimezone(UTC) - _EPOCH
    return (seconds.days * 86400 + seconds.seconds) * SECOND + int((match[2] or '').ljust(9, '0'))


def _day(at):
    return datetime.fromtimestamp(at // SECOND, _NY).date()


@dataclass(frozen=True, slots=True)
class Calendar:
    """Independently supplied NY dates. Today's close may explicitly be 'closed'."""
    day: date
    close: str
    following: date
    following_close: str


def _session(day, close):
    if type(day) is not date or day.weekday() >= 5 or close not in ('13:00', '16:00'):
        raise ValueError('Unsupported regular session')
    return tuple(instant(datetime.combine(day, time.fromisoformat(t), _NY).isoformat())
                 for t in ('09:30', close))


def check_clock(clock: dict, calendar: Calendar, received: int, cutoff: int) -> str:
    """Check both clock transitions and refuse a read that crosses a session boundary."""
    at = instant(clock['timestamp'])
    if not cutoff - 30 * SECOND <= at <= received <= cutoff:
        return 'clock.age'
    if (type(calendar) is not Calendar or type(calendar.day) is not date
            or type(calendar.following) is not date or calendar.following <= calendar.day
            or _day(at) != calendar.day or _day(cutoff) != calendar.day):
        return 'clock.calendar'
    next_open, next_close = _session(calendar.following, calendar.following_close)
    opened = False
    if calendar.close != 'closed':
        start, end = _session(calendar.day, calendar.close)
        if at < start <= cutoff or at < end <= cutoff:
            return 'clock.transition'
        opened = start <= at < end
        if at < start:
            next_open = start
        if at < end:
            next_close = end
    if (clock['is_open'] is not opened or instant(clock['next_open']) != next_open
            or instant(clock['next_close']) != next_close):
        return 'clock.calendar'
    return ''


@dataclass(frozen=True, slots=True)
class QuoteCheck:
    symbol: str
    age_ns: int | None
    issues: tuple[str, ...]
    version: str = 'quote-parity-v1'


def _number(value):
    if type(value) not in (int, Decimal) or value <= 0 or value > 10**15:
        raise ValueError('Unsupported market number')
    return Decimal(value)


def _reported(value):
    if type(value) is not str or not re.fullmatch(r'[0-9]{1,16}(?:\.[0-9]{1,18})?', value):
        raise ValueError('Invalid projection')
    return Decimal(value)


def _quote(symbol, raw, projected, feed, received, server, cutoff):
    at = instant(raw['t'])
    age = cutoff - at
    issues = []
    if not at <= received <= instant(projected['received_at']) <= server <= cutoff or age > 15 * SECOND:
        issues.append('age')
    if instant(projected['at']) != at:
        issues.append('timestamp')
    if projected['source'] != 'alpaca-' + feed:
        issues.append('feed')
    if _number(raw['bp']) > _number(raw['ap']):
        issues.append('crossed')
    for key, field in (('bp', 'bid'), ('ap', 'ask'), ('bs', 'bid_size'), ('as', 'ask_size')):
        expected = _number(raw[key])
        if key in ('bs', 'as') and expected != int(expected):
            issues.append(field + '_fractional')
        if _reported(projected[field]) != expected:
            issues.append(field)

    # Alpaca's CTA/UTP display change is effective Nov 3, 2025. It does not
    # resolve IEX, older observations or a reader that never attests units.
    if feed != 'sip' or _day(at) < date(2025, 11, 3) or projected.get('size_unit') != 'shares':
        issues.append('depth_unverified')
    return QuoteCheck(symbol, age, tuple(issues))


def check_quotes(raw, projected, *, feed, received, server, cutoff) -> tuple[QuoteCheck, ...]:
    checks = []
    for symbol in SYMBOLS:
        try:
            checks.append(_quote(symbol, raw['quotes'][symbol], projected[symbol],
                                 feed, received, server, cutoff))
        except (KeyError, TypeError, ValueError, ArithmeticError, OSError):
            checks.append(QuoteCheck(symbol, None, ('unverifiable',)))
    return tuple(checks)

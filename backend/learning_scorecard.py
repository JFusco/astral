"""Retrospective BTC price indexes only. No policy, execution or account interface."""
import csv
from datetime import date, timedelta
from decimal import Context, Decimal, localcontext
import hashlib
import io
import json
import re

_PRICE_HASH = '5b3789c9ed540a465b663899e77226012b0663d7fd15e30a3af7bcd1c73372fa'
_FORECAST_HASH = '5cbba498b39aeeda8d74a7c1a38da5cf19086687fc2750eb723b4a6cc3cef406'
_PRICE_FIELDS = ['asset', 'time', 'PriceUSD']
_FORECAST_FIELDS = ['date', 'up', 'historical_frequency', 'fair_coin', 'crypto', 'combined', 'repeat']
_DAY = timedelta(days=1)
_START = date(2021, 1, 1)
_END = date(2025, 12, 31)
_ARMS = ('cash', 'btc', 'repeat', 'crypto', 'combined')


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _fields(blob, header):
    rows = csv.reader(io.StringIO(blob.decode('ascii'), newline=''), strict=True)
    if next(rows, None) != header:
        raise ValueError('Unexpected header')
    for fields in rows:
        if len(fields) != len(header):
            raise ValueError('Unexpected field count')
        yield fields


def _number(text):
    if not re.fullmatch(r'(?:0|[1-9][0-9]{0,13})(?:\.[0-9]{1,24})?', text):
        raise ValueError('Expected a nonnegative finite decimal')
    return Decimal(text)


def _date(text, previous):
    day = date.fromisoformat(text)
    if (day.isoformat() != text or not date(2015, 11, 1) <= day <= _END
            or (previous is not None and day != previous + _DAY)):
        raise ValueError('Expected consecutive UTC dates in the historical window')
    return day


def _aligned(prices, forecasts):
    levels = {}
    last = None
    for asset, stamp, value in _fields(prices, _PRICE_FIELDS):
        if asset != 'btc' or stamp[10:] != 'T00:00:00.000000000Z':
            raise ValueError('Expected daily BTC observations')
        last = _date(stamp[:10], last)
        levels[last] = _number(value)
        if levels[last] <= 0:
            raise ValueError('Nonpositive BTC observation')

    days, signals = [], []
    for stamp, label, historical, coin, crypto, combined, repeat in _fields(forecasts, _FORECAST_FIELDS):
        day = _date(stamp, days[-1] if days else None)
        if day not in levels or day - 3 * _DAY not in levels:
            raise ValueError('Missing price or warmup')
        predicted = [_number(v) for v in (historical, coin, crypto, combined)]
        if max(predicted) > 1:
            raise ValueError('Invalid probability')
        trend = levels[day - 2 * _DAY] > levels[day - 3 * _DAY]
        if repeat != str(int(trend)) or label != str(int(levels[day] > levels[day - _DAY])):
            raise ValueError('Misaligned direction label or lagged signal')
        # Labels are cross-checks only. The earlier study counted a model
        # probability of exactly 0.5 as up.
        signals.append((False, True, trend, predicted[2] >= Decimal('0.5'), predicted[3] >= Decimal('0.5')))
        days.append(day)
    if len(days) < 2 or days[-1] != last:
        raise ValueError('Need aligned forecasts including a leading signal day')
    return days, signals, levels


def _show(value):
    return format(value, '.10f')


def _path(days, levels, exposure, bps):
    index = peak = year_open = Decimal(100)
    drawdown = Decimal(0)
    annual, daily = {}, []
    retained = 1 - Decimal(bps) / 10000
    prior, switches = False, 0
    for day, held in zip(days, exposure, strict=True):
        if held != prior:
            index *= retained
            switches += 1
        if held:
            index *= levels[day] / levels[day - _DAY]
        if day == days[-1] and held:
            index *= retained
            switches += 1
        peak = max(peak, index)
        drawdown = min(drawdown, index / peak - 1)
        daily.append(_show(index))
        if day == days[-1] or (day.month, day.day) == (12, 31):
            annual[str(day.year)] = _show((index / year_open - 1) * 100)
            year_open = index
        prior = held
    return {
        'daily_index': daily,
        'exposure': ''.join('1' if on else '0' for on in exposure),
        'exposed_days': sum(exposure),
        'switches': switches,
        'terminal_index': daily[-1],
        'calendar_return_pct': annual,
        'drawdown_pct': _show(drawdown * 100),
        'geometric_30_day_pct': _show(((index / 100) ** (Decimal(30) / len(days)) - 1) * 100),
    }


def _scenario(days, signals, levels, delay, bps):
    paths = {}
    for i, arm in enumerate(_ARMS):
        held = [signals[t - delay][i] for t in range(1, len(days))]
        paths[arm] = _path(days[1:], levels, held, bps)
    for path in paths.values():
        path['terminal_gap_points'] = {
            other: _show(Decimal(path['terminal_index']) - Decimal(paths[other]['terminal_index']))
            for other in ('cash', 'btc', 'repeat')
        }
    return {'delay_days': delay, 'cost_per_switch_bps': bps, 'paths': paths}


def _compare(prices, forecasts, *, archive):
    if any(type(item) is not bytes or len(item) > 1024 * 1024 for item in (prices, forecasts)):
        raise ValueError('Expected two bounded CSV byte strings')
    pins = (_sha(prices), _sha(forecasts))
    if archive and pins != (_PRICE_HASH, _FORECAST_HASH):
        raise ValueError('Archive fingerprint mismatch')
    with localcontext(Context(prec=50)):
        days, signals, levels = _aligned(prices, forecasts)
        if archive and (days[0] != _START or days[-1] != _END):
            raise ValueError('Incomplete archive')
        report = {
            'study': 'btc-direction-pressure-v1',
            'evidence': 'previously inspected price history' if archive else 'synthetic fixture',
            'limits': 'Development only. Assumed costs. Publication timing unverified. No executable returns.',
            'input_sha256': {'prices': pins[0], 'forecasts': pins[1]},
            'dates': [day.isoformat() for day in days[1:]],
            'initial_index': 100,
            'scenarios': [_scenario(days, signals, levels, delay, bps)
                          for delay in (0, 1) for bps in (0, 30, 50)],
        }
    encoded = json.dumps(report, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
    return {'report': report, 'report_sha256': _sha(encoded)}


def compare_archive(prices: bytes, forecasts: bytes):
    """Accept only the two original files from the fixed December 2026 study."""
    return _compare(prices, forecasts, archive=True)


def compare_fixture(prices: bytes, forecasts: bytes):
    """Exercise the same calculation with invented CSVs. Never certifies archive output."""
    return _compare(prices, forecasts, archive=False)

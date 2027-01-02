"""Compare a single supplied paper read. Never fetch, persist or grant authority."""
from dataclasses import dataclass
from decimal import Decimal
from hashlib import sha256
import json
import re

from backend.engines.research.quote_parity import (
    SECOND, Calendar, QuoteCheck, check_clock, check_quotes, instant,
)

_PAPER = 'https://paper-api.alpaca.markets/v2/'
_STOCKS = 'https://data.alpaca.markets/v2/stocks/quotes/latest'
_INVALID = (TypeError, KeyError, ValueError, ArithmeticError, OSError, RecursionError)


@dataclass(frozen=True, slots=True, repr=False)
class Read:
    """One successful request paired with its response bytes and actual receipt."""
    capture: str
    method: str
    url: str
    status: int
    received_at: str
    body: bytes


@dataclass(frozen=True, slots=True, repr=False)
class Projection:
    """Caller records ordered body digests alongside the existing reader's output."""
    capture: str
    digests: tuple[str, ...]
    snapshot: dict
    quotes: dict
    controls: dict


@dataclass(frozen=True, slots=True)
class Comparison:
    issues: tuple[str, ...]
    quotes: tuple[QuoteCheck, ...] = ()
    snapshot_span_ns: int | None = None
    version: str = 'paper-read-parity-v1'
    provenance: str = 'caller-supplied'
    authority: str = 'none'

    @property
    def agrees(self):
        return not self.issues and bool(self.quotes) and not any(q.issues for q in self.quotes)


def _object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError('Duplicate field')
    return obj


def _reject(_):
    raise ValueError('Non-finite number')


def _decode(reads, reader, feed):
    if (type(reader) is not Projection or type(reader.capture) is not str
            or not reader.capture.strip() or type(feed) is not str or feed not in ('sip', 'iex')
            or type(reads) is not tuple or len(reads) != 4):
        raise ValueError('Missing scope')
    routes = (_PAPER+'account', _PAPER+'positions', _PAPER+'clock',
              _STOCKS+'?symbols=SPY%2CQQQ%2CGLD%2CTLT%2CIWM&feed='+feed)
    bodies, times, digests = [], [], []
    for row, url in zip(reads, routes, strict=True):
        if (type(row) is not Read or row.capture != reader.capture or row.method != 'GET'
                or row.url != url or type(row.status) is not int or row.status != 200
                or type(row.body) is not bytes):
            raise ValueError('Different read')
        bodies.append(json.loads(row.body.decode('utf-8'), parse_float=Decimal,
                                 parse_constant=_reject, object_pairs_hook=_object))
        times.append(instant(row.received_at))
        digests.append(sha256(row.body).hexdigest())
    if reader.digests != tuple(digests):
        raise ValueError('Different response')
    return bodies, times


def _amount(value):
    if type(value) is not str or not re.fullmatch(r'-?[0-9]{1,20}(?:\.[0-9]{1,18})?', value):
        raise ValueError('Unsupported amount')
    return Decimal(value)


def _account(row, binding):
    if (not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', binding) or row['id'] != binding
            or row['status'] != 'ACTIVE' or row['currency'] != 'USD'
            or any(row[key] is not False for key in (
                'account_blocked', 'trading_blocked', 'trade_suspended_by_user'))):
        raise ValueError('Account identity or restrictions')
    return tuple(_amount(row[key]) for key in ('cash', 'equity', 'buying_power'))


def _positions(rows):
    if type(rows) is not list:
        raise ValueError('Positions unavailable')
    result = {}
    for row in rows:
        symbol = row['symbol']
        if not re.fullmatch(r'[A-Z0-9][A-Z0-9./-]{0,31}', symbol) or symbol in result:
            raise ValueError('Ambiguous position')
        qty, market = _amount(row['qty']), _amount(row['market_value'])
        if (qty == 0 or row['side'] != ('long' if qty > 0 else 'short')
                or (market != 0 and (qty < 0) != (market < 0))):
            raise ValueError('Invalid position')
        result[symbol] = qty, market
    return result


def _controls(state):
    policy = state['risk_policy']
    return (state['mode'] == 'alpaca' and state['paper_only'] is True
            and state['configured'] is True and state['connected'] is True
            and state['orders_enabled'] is False and state['halted'] is False
            and policy['latched'] is None and policy['automatic_entries'] is False
            and policy['local_exit_monitor'] is False
            and policy['quote_max_age_seconds'] == 15 and policy['snapshot_max_age_seconds'] == 30)


def compare(reads: tuple[Read, ...], reader: Projection, *, account_id: str,
            feed: str, calendar: Calendar, cutoff: str) -> Comparison:
    """Same-capture consistency only. A comparison never establishes connected provenance."""
    try:
        (account, positions, clock, stocks), times = _decode(reads, reader, feed)
        now = instant(cutoff)
        snapshot, state = reader.snapshot, reader.controls
        at, server = instant(snapshot['at']), instant(state['server_time'])
        first, second, third, last = times
        issues = []
        if not now - 30 * SECOND <= first <= second <= third <= at <= last <= server <= now:
            issues.append('snapshot.age_or_order')
        if instant(state['as_of']) != at or not _controls(state):
            issues.append('controls.unsafe_or_unbound')
    except _INVALID:
        return Comparison(('capture.unverifiable',))

    for field, raw, project in (
        ('account', account, lambda row: _account(row, account_id)),
        ('positions', positions, _positions),
        ('clock', clock, lambda row: (instant(row['timestamp']), instant(row['next_open']),
                                      instant(row['next_close']), row['is_open'])),
    ):
        try:
            if project(raw) != project(snapshot[field]):
                issues.append(field + '.mismatch')
            if field == 'clock':
                if type(snapshot[field]['is_open']) is not bool:
                    raise ValueError('Unknown session')
                reason = check_clock(clock, calendar, third, now)
                if reason:
                    issues.append(reason)
        except _INVALID:
            issues.append(field + '.unverifiable')
    quotes = check_quotes(stocks, reader.quotes, feed=feed, received=last, server=server, cutoff=now)
    return Comparison(tuple(issues), quotes, at - first if at >= first else None)

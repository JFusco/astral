"""Current ETF observations for the invented replay. Never load an archive."""
from dataclasses import dataclass, replace
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal
from fractions import Fraction
from zoneinfo import ZoneInfo

from backend.engines.accounting.trades import Scope
from backend.engines.research import market_inputs
from backend.engines.scanner import watchlist as scanner

BAR = timedelta(minutes=5)
NY = ZoneInfo('America/New_York')


@dataclass(frozen=True, slots=True)
class Market:
    """The caller supplies the latest controls, resolved bars and complete invalidations.

    Keep the current session's bars separately from the list. A Research gap
    replaces the list but does not erase independent evidence for a held exit.
    """
    scope: Scope
    at: datetime
    clock: scanner.Clock
    quote: scanner.Quote
    bars: tuple[scanner.Bar, ...]
    current: market_inputs.Replay | None
    invalidations: tuple[scanner.Status | scanner.Clock | scanner.Calendar | scanner.Bar, ...] | None


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def utc(value):
    return type(value) is datetime and value.tzinfo is UTC and not value.fold


def exact(value, *, zero=False):
    return (type(value) is Decimal and value.is_finite() and -12 <= value.as_tuple().exponent <= 12
            and value.adjusted() <= 12 and (value >= 0 if zero else value > 0))


def validate_scope(scope, at):
    require(utc(at) and type(scope) is Scope and scope.mode == 'replay' and scope.currency == 'USD'
            and all(type(v) is str and v.strip() for v in (scope.run, scope.book, scope.symbol,
                                                         scope.source, scope.feed, scope.venue))
            and scope.session == at.astimezone(NY).date().isoformat()
            and exact(scope.quantity_step) and exact(scope.price_tick), 'Invalid replay scope')


def _observed(item, market):
    require(item.venue == market.scope.venue and item.verified is True
            and type(item.source_id) is str and item.source_id.strip()
            and all(utc(t) for t in (item.event_at, item.received_at, item.usable_at))
            and item.event_at <= item.received_at <= item.usable_at <= market.at,
            'Unverified or unavailable observation')


def _prices(item, market, names, *, allow_zero=()):
    _observed(item, market)
    scope = market.scope
    require((item.instrument, item.feed, item.adjustment, item.price_unit, item.size_unit)
            == (scope.symbol, scope.feed, 'raw', 'USD', 'shares'), 'Wrong instrument, feed or units')
    fields = [getattr(item, name) for name in names]
    require(all(type(v) in (str, int) for v in fields), 'Invalid price or size')
    values = tuple(map(Decimal, fields))
    require(all(exact(value, zero=name in allow_zero) for name, value in zip(names, values)),
            'Invalid price or size')
    return values


def executable(market, *, held):
    """Use the exchange event clock for age, and separately require usability."""
    clock, quote = market.clock, market.quote
    require(type(clock) is scanner.Clock and type(clock.session) is scanner.Session,
            'Missing session clock')
    _observed(clock, market)
    session = clock.session
    start, end = session.opens_at, session.closes_at
    require(utc(start) and utc(end) and type(session.early_close) is bool, 'Invalid session')
    opening, closing = start.astimezone(NY), end.astimezone(NY)
    require(opening.date() == closing.date() and opening.weekday() < 5
            and opening.time() == time(9, 30)
            and (closing.time() < time(16) if session.early_close else closing.time() == time(16))
            and clock.is_open is True and start <= clock.event_at <= market.at < end,
            'ETF session is closed or inconsistent')
    require(type(quote) is scanner.Quote, 'Missing executable quote')
    bid, ask, bids, asks = _prices(quote, market, ('bid', 'ask', 'bid_size', 'ask_size'),
                                  allow_zero=('ask_size',) if held else ())
    tick = market.scope.price_tick
    require(bid <= ask and (held or min(bids, asks) >= 1) and not bid % tick and not ask % tick
            and quote.event_at >= start and market.at - quote.event_at <= timedelta(seconds=15),
            'Invalid or stale executable quote')
    return bid, ask


def closed_bars(market):
    """Validate even for price_signal, which does not check provenance or age."""
    scope, bars = market.scope, market.bars
    require(type(bars) is tuple and 31 <= len(bars) <= 78, 'Incomplete intraday series')
    clean = []
    ids = set()
    close = market.clock.session.opens_at
    for bar in bars:
        close += BAR
        require(type(bar) is scanner.Bar and bar.event_at == close, 'Missing or misaligned bar')
        o, high, low, c, volume = _prices(bar, market, ('open', 'high', 'low', 'close', 'volume'))
        require(low <= min(o, c) <= max(o, c) <= high and bar.source_id not in ids,
                'Inconsistent intraday bar')
        ids.add(bar.source_id)
        clean.append(dict(symbol=scope.symbol, source=scope.source, feed=scope.feed, adjustment='raw',
                          at=(close - BAR).isoformat(), closed_at=close.isoformat(),
                          known_at=bar.usable_at.isoformat(), open=o, high=high, low=low,
                          close=c, volume=volume))
    require(market.at - close <= timedelta(minutes=10), 'Stale intraday series')
    return clean


def _matches(bar, revision, prices):
    return (bar.source_id == revision.source_id and bar.received_at == revision.received_at
            and bar.usable_at == revision.usable_at
            and tuple(Fraction(prices[k]) for k in ('open', 'high', 'low', 'close', 'volume'))
            == revision.values)


def _subsequent(market, current, window, sealed_windows):
    row, = (r for r in current.rows if r.instrument == market.scope.symbol)
    latest = current.decision_at - row.quote_age
    q = market.quote
    require(q.event_at >= latest and market.clock.event_at >= current.clock.event_at,
            'Superseded quote or clock')
    require(any(type(item) is scanner.Quote and item.event_at == latest for item in window.records),
            'Missing source quote')
    for sealed in sealed_windows:
        for item in (sealed.calendar, sealed.universe, sealed.clock, *sealed.records):
            same_time = sealed is window and type(item) is scanner.Quote and item.event_at == q.event_at
            if item.source_id == q.source_id or same_time:
                # Compare event fields independently of delivery clocks and decimal spelling.
                require(type(item) is scanner.Quote
                        and replace(item, source_id=q.source_id, received_at=q.received_at,
                                    usable_at=q.usable_at, bid=q.bid, ask=q.ask,
                                    bid_size=q.bid_size, ask_size=q.ask_size) == q
                        and all(Decimal(getattr(q, k)) == Decimal(getattr(item, k))
                                for k in ('bid', 'ask', 'bid_size', 'ask_size')),
                        'Contradictory quote')


def current_list(market, bars):
    """Bind the final revision of every signal bar to the current P10 result."""
    scope, replay = market.scope, market.current
    require(type(replay) is market_inputs.Replay and replay.producer == 'Research'
            and replay.version == market_inputs.VERSION and replay.mode == 'synthetic'
            and replay.run == scope.run and replay.issues == (), 'Missing current market replay')
    current = replay.watchlist
    require(type(current) is scanner.Snapshot and current.slot.book == scope.book
            and current.clock.session == market.clock.session
            and (current.slot.policy.feed, current.slot.policy.venue) == (scope.feed, scope.venue)
            and current.slot.cutoff == market.bars[-1].event_at, 'Wrong book, session or slot')
    case, = (c for c in replay.registrations if c.identity.instrument == scope.symbol)
    identity = case.identity
    window, = (w for w in replay.inputs if w.manifest.identity == identity)
    require((identity.kind, identity.source, identity.session, identity.feed, identity.venue)
            == ('market', scope.source, scope.session, scope.feed, scope.venue)
            and window.manifest.case_id == case.case_id and window.manifest.part == 'inputs'
            and window.manifest.span == case.inputs
            and case.decision == current.slot.cutoff + timedelta(seconds=5, microseconds=-1)
            and window.manifest.available <= case.decision and market.at < window.manifest.expires,
            'Mismatched archive input')
    require(type(market.invalidations) is tuple, 'Missing invalidation inventory')
    controls = []
    for item in market.invalidations:
        if type(item) is scanner.Bar:
            require(utc(item.usable_at) and item.usable_at > market.at, 'Bar update requires a new slot')
        else:
            controls.append(item)
    require(scanner.is_member(current, current.version, scope.symbol, market.at, tuple(controls)),
            'Not a current watchlist member')
    _subsequent(market, current, window, replay.inputs)
    lines = {line.close_at: line.revisions for line in current.lineage if line.instrument == scope.symbol}
    for bar, prices in zip(market.bars, bars, strict=True):
        chain = lines[bar.event_at]
        require(_matches(bar, chain[-1], prices)
                and bar.replaces == (chain[-2].source_id if len(chain) > 1 else None),
                'Bar differs from sealed history')
    return current

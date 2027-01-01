"""Fixed synthetic ETF observations. A revised calendar arrives at the last scan."""
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from backend.engines.accounting.trades import Scope
from backend.engines.research import archive_eligibility as archive
from backend.engines.research.market_inputs import Window, replay_slot
from backend.engines.scanner import watchlist as scan
from backend.engines.strategy.market import Market

SECOND = timedelta(seconds=1)
BAR = timedelta(minutes=5)
OPEN = datetime(2027, 2, 3, 14, 30, tzinfo=UTC)
FIRST = OPEN + 36 * BAR
CLOSE = OPEN + 42 * BAR
NOTICE = CLOSE - BAR
POLICY = scan.Policy('XTST', 'invented')
SCOPE = Scope('p14', OPEN.date().isoformat(), 'intraday', 'SPY', POLICY.venue, 'fixture',
              POLICY.feed, Decimal('0.001'), Decimal('0.01'))
SYMBOLS = ('SPY', 'QQQ', 'IWM')
# Six successive slots. Each tuple gives the completed high, low, close
# and the first bid observed one second later. No price is a market claim.
_SLOTS = (
    ('99.60', '98.30', '99.50', '99.50'),
    ('100.00', '98.70', '99.90', '99.99'),
    ('101.00', '99.70', '100.90', '104.50'),
    ('104.80', '100.80', '104.70', '104.70'),
    ('105.20', '103.90', '105.10', '105.10'),
    ('105.30', '97.90', '98.00', '98.00'),
)


def _event(key, at):
    return dict(source_id=f'{key}.{at:%Y%m%d%H%M%S}', venue=POLICY.venue, event_at=at,
                received_at=at, usable_at=at, verified=True)


def _instrument(key, symbol, at):
    return dict(**_event(f'{key}.{symbol}', at), instrument=symbol, feed=POLICY.feed,
                adjustment='raw', price_unit='USD', size_unit='shares')


def _quote(symbol, at, bid, depth='5'):
    return scan.Quote(**_instrument('quote', symbol, at), bid=bid,
                      ask=str(Decimal(bid) + Decimal('0.01')), bid_size=depth, ask_size='5')


def _bars(symbol, session, count):
    current = session.opens_at == OPEN
    prior = '99.00'
    for number in range(1, count + 1):
        at = session.opens_at + number * BAR
        high, low, last = '99.30', '98.00', '99.00'
        if current and symbol == SCOPE.symbol and number >= 36:
            high, low, last, _ = _SLOTS[number - 36]
        yield scan.Bar(**_instrument('bar', symbol, at), high=high, low=low, open=prior,
                       close=last, volume=(300, 200, 100)[SYMBOLS.index(symbol)] if current else 100)
        prior = last


def _calendar(cutoff):
    normal = scan.Session(OPEN, OPEN + 78 * BAR, False)
    openings = (OPEN - timedelta(days=days) for days in range(28, 0, -1))
    past = tuple(scan.Session(day, day + 78 * BAR, False) for day in openings if day.weekday() < 5)
    revised = cutoff >= NOTICE
    today = scan.Session(OPEN, CLOSE, True) if revised else normal
    return scan.Calendar(**_event('calendar', NOTICE if revised else OPEN - SECOND),
                         sessions=(*past, today))


def slots():
    """Admit each complete, as-known window. Retain independent exit inputs on a Scanner wait."""
    previous = None
    for index, (_, _, _, bid) in enumerate(_SLOTS):
        cutoff = FIRST + index * BAR
        calendar = _calendar(cutoff)
        session = calendar.sessions[-1]
        seen = cutoff + SECOND
        at = cutoff + 6 * SECOND
        clock = scan.Clock(**_event('clock', seen), session=session, is_open=True)
        universe = scan.Universe(**_event('universe', OPEN - SECOND), ids=SYMBOLS, feed=POLICY.feed)
        sealed = cutoff + 5 * SECOND - timedelta(microseconds=1)
        audit = cutoff + 5 * BAR
        cases, manifests = [], []
        for symbol in SYMBOLS:
            identity = archive.Identity('market', 'invented', SCOPE.source, SCOPE.feed,
                                        SCOPE.venue, symbol, SCOPE.session)
            case = archive.Registration(f'{symbol}.{index}', identity,
                                        (calendar.sessions[0].opens_at, sealed), sealed, (at, cutoff + BAR))
            cases.append(case)
            for part, span in [('inputs', case.inputs), ('outcome', case.outcome)]:
                manifests.append(archive.Manifest(case.case_id, identity, part, span, (span,),
                                                  span[1], span[1], audit + SECOND, 'market-replay', 1, None))

        def read(manifest):
            symbol = manifest.identity.instrument
            halted = symbol == SCOPE.symbol and index == 0
            records = (scan.Metadata(**_instrument('metadata', symbol, cutoff)),
                       scan.Status(**_instrument('status', symbol, seen), halted=halted, tradable=True),
                       _quote(symbol, seen, bid if symbol == SCOPE.symbol else '99.00'),
                       *(bar for day in calendar.sessions for bar in _bars(symbol, day, 36 + index)))
            return Window(manifest, calendar, universe, clock, records)

        previous = replay_slot(run=SCOPE.run, book=SCOPE.book, policy=POLICY, cutoff=cutoff,
                               decision_at=at, evaluated_at=audit, registrations=cases,
                               manifests=manifests, read=read, previous=previous)
        yield Market(SCOPE, at, clock, _quote(SCOPE.symbol, seen, bid),
                     tuple(_bars(SCOPE.symbol, session, 36 + index)), previous, ())


def observe(market, at, *, bid=None, depth='5'):
    """Fresh quotes only while open. The last quote ages through the close."""
    session = market.clock.session
    opened = at < session.closes_at
    clock = scan.Clock(**_event('clock', at), session=session, is_open=opened)
    quote = _quote(SCOPE.symbol, at, bid or market.quote.bid, depth) if opened else market.quote
    return replace(market, at=at, clock=clock, quote=quote)

"""Invented source for the P15 proof. Calendar anchors imply no historical facts."""
from dataclasses import replace
from datetime import timedelta

from backend.engines.execution.baseline import Tick
from backend.engines.research import archive_eligibility as archive, pilot
from backend.engines.research.market_inputs import Window
from backend.engines.scanner import watchlist as scan

# Scenarios exercise failure modes, never determine an audit verdict.
_SCENES = {
    'Early': ('quiet', 'gap', 'cross', 'correction', 'delisting',
              'halt', 'limit', 'missing depth', 'quiet', 'late quote'),
    'Ordinary': ('limit', 'quiet', 'halt', 'cross', 'missing depth',
                 'correction', 'withdrawn', 'quiet', 'delisting', 'late quote'),
    'Late': ('gap', 'cross', 'quiet', 'halt', 'limit',
             'missing depth', 'correction', 'cross', 'quiet', 'withdrawn'),
}


def scene(slot):
    if slot.group == 'Calendar':
        return 'short'
    cohort = [s for s in pilot.schedule() if s.group == slot.group]
    return _SCENES[slot.group][cohort.index(slot)]


def _metadata(case, part, span):
    return archive.Manifest(case.case_id, case.identity, part, span, (span,), span[1], span[1],
                            pilot.EVALUATION + pilot.SECOND, archive.RIGHTS[case.identity.kind],
                            1, None)


def delistings(slot):
    """Independent synthetic reference notice usable before the opening."""
    if scene(slot) == 'delisting':
        return (('SPY', pilot.opening(slot.day) - pilot.SECOND),)
    return ()


def market():
    """A delisted constituent has a dated notice and no subsequent tape."""
    for slot in pilot.schedule():
        example = scene(slot)
        for case in slot.cases:
            focus = case.identity.instrument == 'SPY'
            if focus and example == 'delisting':
                continue
            inputs = _metadata(case, 'inputs', case.inputs)
            if case in slot.market and focus and example == 'gap':
                inputs = replace(inputs, coverage=((case.inputs[0] + pilot.SECOND, case.decision),))
            yield inputs
            if case in slot.market and focus and example in ('correction', 'withdrawn'):
                later = slot.cutoff + pilot.BAR
                yield replace(inputs, published=later, available=later, revision=2, replaces=1,
                              rights='withdrawn' if example == 'withdrawn' else inputs.rights)
            yield _metadata(case, 'outcome', case.outcome)


def media():
    # No articles or training rights. Independent errors in the context inventory.
    for index, slot in enumerate(pilot.schedule()):
        if index % 4 == 0:
            continue
        first = _metadata(slot.media, 'inputs', slot.media.inputs)
        yield first
        if index % 4 >= 2:
            later = slot.cutoff + pilot.BAR
            yield replace(first, revision=2, replaces=1, published=later, available=later,
                          rights='withdrawn' if index % 4 == 3 else first.rights)


def _event(name, at):
    return dict(source_id=f'{name}.{at:%Y%m%d%H%M%S}', venue=pilot.POLICY.venue, verified=True,
                event_at=at, received_at=at, usable_at=at)


def _record(name, symbol, at):
    return dict(**_event(f'{name}.{symbol}', at), instrument=symbol, feed=pilot.POLICY.feed,
                adjustment='raw', price_unit='USD', size_unit='shares')


def _session(day, short=False):
    start = pilot.opening(day)
    return scan.Session(start, start + (42 if short else 78) * pilot.BAR, short)


def _quote(symbol, at, bid, ask):
    return scan.Quote(**_record('quote', symbol, at), bid=bid, ask=ask, bid_size='5', ask_size='5')


def _bars(session, symbol, volume, breakout):
    for number in range(1, 37):
        at = session.opens_at + number * pilot.BAR
        high, close = ('100.00', '99.90') if breakout and number == 36 else ('99.30', '99.00')
        yield scan.Bar(**_record('bar', symbol, at), open='99.00', high=high,
                       low='98.00', close=close, volume=volume)


def window(slot, manifest):
    """Generate only the selected input revision for this fixture."""
    symbol = manifest.identity.instrument
    example = scene(slot)
    if manifest.revision != 1 or (symbol == 'SPY' and example == 'delisting'):
        return None
    at = slot.cutoff + pilot.SECOND
    past = (slot.day - timedelta(days=n) for n in range(28, 0, -1))
    history = tuple(_session(day) for day in past if day.weekday() < 5)
    today = _session(slot.day, example == 'short')
    before = today.opens_at - pilot.SECOND
    calendar = scan.Calendar(**_event('calendar', before), sessions=(*history, today))
    universe = scan.Universe(**_event('universe', before), ids=pilot.SYMBOLS, feed=pilot.POLICY.feed)
    clock = scan.Clock(**_event('clock', at), session=today, is_open=True)
    # Change only market inputs to rotate first place. Scanner still owns the order.
    lead = pilot.SYMBOLS[(slot.day.year + slot.day.month) % len(pilot.SYMBOLS)]
    volume = 400 if symbol == lead else 100 * (1 + pilot.SYMBOLS.index(symbol))
    active = symbol == lead and example not in ('quiet', 'halt')
    quote = _quote(symbol, at, '99.99', '100.00') if active else _quote(symbol, at, '99.00', '99.01')
    status = scan.Status(**_record('status', symbol, at), halted=example == 'halt', tradable=True)
    records = (scan.Metadata(**_record('metadata', symbol, slot.cutoff)), status, quote,
               *(b for day in history for b in _bars(day, symbol, 100, False)),
               *_bars(today, symbol, volume, active))
    return Window(manifest, calendar, universe, clock, records)


def tick(slot, manifest, at):
    """A single contemporaneous read at each handoff. No search for favorable quotes."""
    if (manifest.revision != 1 or manifest.span != (at, at) or manifest.available > at
            or manifest.part != 'outcome'):
        return None
    example = scene(slot)
    later = at == slot.decision + 2 * pilot.SECOND
    bid, ask = ('99.98', '99.99') if later and example != 'limit' else ('99.99', '100.00')
    quote = _quote(manifest.identity.instrument, at, bid, ask)
    if later and example == 'missing depth':
        quote = replace(quote, size_unit='unknown')
    if later and example == 'late quote':
        quote = replace(quote, usable_at=at + pilot.SECOND)
    clock = scan.Clock(**_event('clock', at), session=_session(slot.day), is_open=True)
    return Tick(clock, quote, ())

"""Research-to-Scanner acceptance on an invented calendar and market archive."""
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from backend.engines.research import archive_eligibility as archive
from backend.engines.research.market_inputs import Window, replay_slot
from backend.engines.scanner import watchlist as scanner

T = datetime(2027, 2, 3, 17, 30, tzinfo=UTC)
S = timedelta(seconds=1)
STEP = timedelta(minutes=5)
OPEN = T - 36 * STEP
IDS = ('A', 'B', 'C')
POLICY = scanner.Policy('XTST', 'prices', 'overlap-v1')


def session(day, short=False):
    start = OPEN - timedelta(days=day)
    return scanner.Session(start, start + (42 if short else 78) * STEP, short)


HISTORY = tuple(session(n, n == 5) for n in range(29, 0, -1)
                if (OPEN - timedelta(days=n)).weekday() < 5)
TODAY = session(0)
START = HISTORY[0].opens_at


def event(key, at):
    return dict(source_id=key, venue=POLICY.venue, event_at=at, received_at=at,
                usable_at=at, verified=True)


def instrument(name, at, key):
    return dict(**event(f'{key}.{name}.{at:%Y%m%d%H%M}', at), instrument=name,
                feed=POLICY.feed, adjustment='raw', price_unit='USD', size_unit='shares')


def records(name, cutoff):
    yield scanner.Metadata(**instrument(name, cutoff, 'metadata'))
    yield scanner.Quote(**instrument(name, cutoff + S, 'quote'), bid=100, ask='100.02',
                        bid_size=8, ask_size=5)
    yield scanner.Status(**instrument(name, cutoff + S, 'status'), halted=False, tradable=True)
    for day in (*HISTORY, TODAY):
        if not day.early_close:
            for n in range(1, (cutoff - OPEN) // STEP + 1):
                at = day.opens_at + n * STEP
                volume = dict(A=300, B=200, C=100)[name] if day == TODAY else 100
                yield scanner.Bar(**instrument(name, at, 'bar'), open=100, close=101,
                                  low=99, high=102, volume=volume)


def payload(manifest):
    cutoff = manifest.span[1] - 5 * S + timedelta(microseconds=1)
    return Window(manifest,
                  scanner.Calendar(**event('calendar', OPEN - S), sessions=(*HISTORY, TODAY)),
                  scanner.Universe(**event('universe', OPEN - S), ids=IDS, feed=POLICY.feed),
                  scanner.Clock(**event('clock', cutoff + S), session=TODAY, is_open=True),
                  tuple(records(manifest.identity.instrument, cutoff)))


def slot(cutoff=T, previous=None):
    end = cutoff + 5 * S - timedelta(microseconds=1)
    evaluated = cutoff + 5 * STEP
    cases, manifests = [], []
    for name in IDS:
        identity = archive.Identity('market', 'invented', 'fixture', POLICY.feed, POLICY.venue,
                                    name, cutoff.date().isoformat())
        key = f'{name}.{cutoff:%H%M}'
        case = archive.Registration(key, identity, (START, end), end, (cutoff + 6 * S, cutoff + STEP))
        cases.append(case)
        for part, span in [('inputs', case.inputs), ('outcome', case.outcome)]:
            manifests.append(archive.Manifest(key, identity, part, span, (span,), span[1], span[1],
                                              evaluated + S, 'market-replay', 1, None))
    return dict(run='study', book='book', policy=POLICY, cutoff=cutoff, decision_at=cutoff + 6 * S,
                evaluated_at=evaluated, registrations=cases, manifests=manifests,
                previous=previous, read=payload)


def test_only_frozen_inputs_reach_scanner_with_original_units_clocks_and_ranking():
    args = slot()
    reads = []
    first = args['manifests'][0]
    selected = replace(first, revision=2, replaces=1)
    later = replace(first, revision=3, replaces=2, available=T + 5 * S)
    args['manifests'].extend([later, selected, first])

    def read(manifest):
        reads.append(manifest)
        data = payload(manifest)
        quote = replace(data.records[1], usable_at=first.available)
        return replace(data, records=(quote, *reversed(data.records[2:]), data.records[0]))

    result = replay_slot(**(args | dict(read=read, registrations=reversed(args['registrations']),
                                        manifests=reversed(args['manifests']))))
    assert reads == [selected, args['manifests'][2], args['manifests'][4]]
    assert not result.issues
    assert result.watchlist.members == ('A', 'B')
    assert result.watchlist.rows[0].median_volume == 3600
    quote = result.inputs[0].records[0]
    assert (quote.bid_size, quote.ask_size, quote.size_unit) == (8, 5, 'shares')
    data = [payload(m) for m in reads]
    facts = [data[0].universe, data[0].clock]
    for window in data:
        facts.extend(replace(x, usable_at=first.available) if type(x) is scanner.Quote else x
                     for x in window.records)
    direct = scanner.scan(book='book', policy=POLICY, cutoff=T, decision_at=T + 6 * S,
                          previous=None, expected_ids=IDS, calendar=data[0].calendar,
                          observations=tuple(facts))
    assert result.watchlist == direct


@pytest.mark.parametrize('fault,reason', [
    ('outcome', 'outcome.missing_coverage'), ('rights', 'inputs.unsupported_rights'),
    ('feed', 'inputs.identity_mismatch'), ('clock', 'outcome_before_decision'),
    ('unregistered', 'unregistered'),
])
def test_one_exclusion_stops_all_payload_reads_and_clears_the_slot(fault, reason):
    args = slot()
    inventory = args['manifests']
    row = inventory[-2]
    if fault == 'outcome':
        inventory.pop()
    elif fault == 'rights':
        inventory.append(replace(row, rights='news-context', revision=2, replaces=1, available=T + 5 * S))
    elif fault == 'feed':
        inventory[-2] = replace(row, identity=replace(row.identity, feed='another'))
    elif fault == 'clock':
        span = (T + 5 * S, T + STEP)
        args['registrations'][-1] = replace(args['registrations'][-1], outcome=span)
        inventory[-1] = replace(inventory[-1], span=span, coverage=(span,))
    else:
        inventory.append(replace(row, case_id='extra'))
    args['read'] = lambda _: pytest.fail('read before preflight passed')
    result = replay_slot(**args)
    assert reason in result.issues and result.inputs == ()
    assert isinstance(result.watchlist, scanner.Wait)
    assert replay_slot(**slot(T + STEP, result)).watchlist.members == ('A', 'B')


@pytest.mark.parametrize('fault,reason', [
    ('wrong-revision', 'unbound_window'), ('foreign', 'unbound_window'),
    ('calendar', 'conflicting_controls'), ('seal', 'unbound_window'),
    ('unknown-size', 'invalid_units'), ('missing-close', 'missing_bar'),
    ('forming', 'unbound_window'), ('early-close', 'no_normal_session'),
    ('lookback', 'unbound_window'),
])
def test_invalid_market_window_never_supplies_partial_picks(fault, reason):
    def read(manifest):
        data = payload(manifest)
        if fault == 'early-close':
            short = session(0, True)
            return replace(data, calendar=replace(data.calendar, sessions=(*HISTORY, short)),
                           clock=replace(data.clock, session=short))
        if manifest.identity.instrument != 'B':
            return data
        if fault == 'calendar':
            return replace(data, calendar=replace(data.calendar, sessions=(TODAY,)))
        if fault == 'wrong-revision':
            return replace(data, manifest=replace(manifest, revision=2))
        rows = list(data.records)
        if fault == 'foreign':
            rows[0] = replace(rows[0], instrument='A')
        elif fault == 'seal':
            rows[1] = replace(rows[1], usable_at=T + 5 * S)
        elif fault == 'unknown-size':
            rows[1] = replace(rows[1], size_unit='lots')
        elif fault == 'missing-close':
            rows.pop()
        elif fault == 'forming':
            rows[-1] = replace(rows[-1], **event('forming', T + S))
        elif fault == 'lookback':
            rows[3] = replace(rows[3], **event('earlier', START))
        return replace(data, records=tuple(rows))

    result = replay_slot(**(slot() | dict(read=read)))
    assert result.issues == (reason,) and not result.inputs
    assert isinstance(result.watchlist, scanner.Wait)


def test_gap_supersedes_overlapping_list_and_linked_bar_changes_next_ranking():
    first = replay_slot(**slot())
    next_args = slot(T + STEP, first)
    gap = replay_slot(**(next_args | dict(read=lambda m: None if m.identity.instrument == 'C' else payload(m))))
    assert gap.issues == ('missing_window',)
    at = next_args['decision_at']
    assert scanner.is_member(first.watchlist, first.watchlist.version, 'B', at)
    assert not scanner.is_member(gap.watchlist, first.watchlist.version, 'B', at)

    def corrected(manifest):
        data = payload(manifest)
        if manifest.identity.instrument != 'C':
            return data
        bar = next(x for x in data.records if type(x) is scanner.Bar and x.event_at == T)
        update = replace(bar, volume=15000, replaces=bar.source_id, source_id='correction',
                         received_at=T + STEP + S, usable_at=T + STEP + S)
        return replace(data, records=(update, *data.records, update))

    recovered = replay_slot(**(slot(T + 2 * STEP, gap) | dict(read=corrected)))
    assert first.watchlist.members == ('A', 'B')
    assert recovered.watchlist.members == ('C', 'A')
    assert recovered.watchlist.previous_version == gap.watchlist.version
    assert any(line.revisions[-1].source_id == 'correction' and len(line.revisions) == 2
               for line in recovered.watchlist.lineage)


def test_headlines_cannot_enter_a_market_window_or_select_the_universe():
    args = slot()
    case = args['registrations'][0]
    news = replace(case, identity=replace(case.identity, kind='news'), outcome=None)

    def with_article(manifest):
        data = payload(manifest)
        return replace(data, records=(*data.records, news))

    with pytest.raises(ValueError, match='registered market'):
        replay_slot(**(args | dict(registrations=[news, *args['registrations'][1:]],
                                  read=lambda _: pytest.fail('read a news payload'))))
    denied = replay_slot(**(args | dict(read=with_article)))
    assert denied.issues == ('unbound_window',) and isinstance(denied.watchlist, scanner.Wait)
    # The new context reuses the market case ID. Only market manifests may be requested.
    market = {m: payload(m) for m in args['manifests'] if m.part == 'inputs'}
    article = replace(args['manifests'][0], identity=news.identity, rights='news-context')
    expected = replay_slot(**args).watchlist
    for headline in ('A rises', 'C rises', None):
        separate = {**market, article: headline}
        assert replay_slot(**(args | dict(read=separate.get))).watchlist == expected


def test_changing_the_source_or_run_cannot_extend_the_previous_series():
    first = replay_slot(**slot())
    args = slot(T + STEP, first)
    args['read'] = lambda _: pytest.fail('read for a different series')
    for change in [dict(run='other'), dict(book='other'), dict(policy=scanner.Policy('XTST', 'prices')),
                   dict(registrations=[replace(c, identity=replace(c.identity, source='other'))
                                       for c in args['registrations']])]:
        with pytest.raises(ValueError, match='Incompatible'):
            replay_slot(**(args | change))

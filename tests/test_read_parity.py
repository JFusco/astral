"""Invented captures exercise reader agreement, uncertainty and denial of authority."""
import asyncio
from dataclasses import replace
from datetime import date
from hashlib import sha256
import json
from unittest.mock import Mock

import httpx
import pytest

from backend.broker import AlpacaPaper
from backend.config import Settings
from backend.engines.health.read_parity import Projection, Read, compare
from backend.engines.research.quote_parity import Calendar

DAY = '2026-11-27'
NOW = DAY+'T17:59:59Z'
EVENT = DAY+'T17:59:58.000000001Z'
CALENDAR = Calendar(date(2026, 11, 27), '13:00', date(2026, 11, 30), '16:00')
PAPER = 'https://paper-api.alpaca.markets/v2/'
DATA = 'https://data.alpaca.markets/'
URLS = (PAPER+'account', PAPER+'positions', PAPER+'clock',
        DATA+'v2/stocks/quotes/latest?symbols=SPY%2CQQQ%2CGLD%2CTLT%2CIWM&feed=sip')


def bodies():
    return [
        dict(id='private-account', status='ACTIVE', currency='USD', cash='1928.12',
             equity='2500', buying_power='1900', account_blocked=False,
             trading_blocked=False, trade_suspended_by_user=False),
        [dict(symbol='SPY', side='long', qty='1', market_value='401.88'),
         dict(symbol='IWM', side='long', qty='2', market_value='170')],
        dict(timestamp=DAY+'T12:59:58-05:00', is_open=True, next_open='2026-11-30T09:30:00-05:00',
             next_close=DAY+'T13:00:00-05:00'),
        dict(quotes={s:dict(bp=100+i, ap=100.01+i, bs=5, t=EVENT, **{'as':7})
                     for i,s in enumerate(('SPY','IWM','QQQ'))}),
    ]


def controls():
    return dict(mode='alpaca', paper_only=True, configured=True, connected=True,
                orders_enabled=False, halted=False, server_time=NOW, as_of=NOW,
                risk_policy=dict(latched=None, automatic_entries=False, automatic_stops=False,
                                 local_exit_monitor=False,
                                 quote_max_age_seconds=15, snapshot_max_age_seconds=30))


def project(snapshot, quotes, reads):
    return Projection('demo', tuple(sha256(r.body).hexdigest() for r in reads),
                      snapshot, quotes, controls())


def review(reads, reader, **options):
    args = dict(account_id='private-account', feed='sip', calendar=CALENDAR, cutoff=NOW)
    return compare(tuple(reads), reader, **{**args, **options})


def test_existing_reader_preserves_prices_and_account_but_cannot_confirm_depth(monkeypatch):
    # Observe the actual adapter at its HTTP boundary. No socket or operational ledger.
    monkeypatch.setattr('backend.broker.utcnow', lambda: NOW)
    paths = [*URLS, DATA+'v1beta3/crypto/us/latest/quotes?symbols=BTC%2FUSD%2CETH%2FUSD%2CSOL%2FUSD',
             DATA+'v1beta3/crypto/us/latest/orderbooks?symbols=BTC%2FUSD%2CETH%2FUSD%2CSOL%2FUSD']
    responses = [*bodies(), {'quotes':{}}, {'orderbooks':{}}]
    reads = []

    def handle(request):
        assert request.method == 'GET' and str(request.url) == paths[len(reads)]
        response = httpx.Response(200, json=responses[len(reads)])
        reads.append(Read('demo', request.method, str(request.url), response.status_code,
                          NOW, response.content))
        return response

    async def run():
        broker = AlpacaPaper(Settings(api_key='fixture', secret_key='fixture', equity_feed='sip'),
                             Mock(spec=['put','event']), httpx.MockTransport(handle))
        try:
            return await broker.snapshot(), await broker.quotes()
        finally:
            await broker.close()

    snapshot, quotes = asyncio.run(run())
    assert len(reads) == len(paths)
    result = review(reads[:4], project(snapshot, quotes, reads[:4]))
    assert not result.agrees and not result.issues and result.authority == 'none'
    assert {q.symbol:q.issues for q in result.quotes} == {
        s:('depth_unverified',) for s in ('SPY','QQQ','IWM')}
    assert all(q.age_ns == 999_999_999 for q in result.quotes)


@pytest.fixture
def pair():
    account, positions, clock, stocks = bodies()
    reads = [Read('demo', 'GET', url, 200, NOW, json.dumps(row).encode())
             for url, row in zip(URLS, (account, positions, clock, stocks), strict=True)]
    snapshot = dict(account=account, positions=list(reversed(positions)), clock=clock, at=NOW)
    # Hypothetical verified shares exercise the success path separately from today's reader.
    quotes = {s:dict(bid=str(q['bp']), ask=str(q['ap']), bid_size='5', ask_size='7',
                     source='alpaca-sip', at=EVENT, received_at=NOW, size_unit='shares')
              for s,q in stocks['quotes'].items()}
    return reads, project(snapshot, quotes, reads)


def test_agreement_accepts_reordered_positions_but_never_confers_authority(pair):
    reads, reader = pair
    reads[0] = replace(reads[0], received_at=DAY+'T17:59:29Z')
    result = review(reads, reader)
    assert result.agrees and result.snapshot_span_ns == 30_000_000_000
    assert result.authority == 'none' and result.provenance == 'caller-supplied'
    assert 'private-account' not in repr(result) and '1928.12' not in repr(result)
    reads[0] = replace(reads[0], received_at=DAY+'T17:59:28.999999999Z')
    assert 'snapshot.age_or_order' in review(reads, reader).issues


@pytest.mark.parametrize('change', [
    dict(capture='other'), dict(method='POST'), dict(status=302), dict(status=200.0),
    dict(url='https://api.alpaca.markets/v2/account'), dict(body=b'{}'),
    dict(received_at=DAY+'T17:59:59'), dict(received_at=DAY+'T17:59:59.000000001Z'),
])
def test_rejects_unpaired_or_inconsistent_reads(pair, change):
    reads, reader = pair
    reads[0] = replace(reads[0], **change)
    assert not review(reads, reader).agrees


@pytest.mark.parametrize('field,value,issue', [
    ('id', 'someone-else', 'mismatch'),
    ('cash', '0', 'mismatch'),
    ('buying_power', '0', 'mismatch'),
    ('currency', 'EUR', 'mismatch'),
    ('status', 'INACTIVE', 'mismatch'),
    ('account_blocked', True, 'mismatch'),
    ('trading_blocked', True, 'mismatch'),
    ('trade_suspended_by_user', True, 'mismatch'),
    ('equity', 'NaN', 'unverifiable'),
    ('account_blocked', 0, 'unverifiable'),
    ('trade_suspended_by_user', None, 'unverifiable'),
    ('trading_blocked', ..., 'unverifiable'),
])
def test_account_drift_and_malformed_fields_stay_private(pair, field, value, issue):
    reads, reader = pair
    account = reader.snapshot['account']
    if value is ...:
        del account[field]
    else:
        account[field] = value
    result = review(reads, reader)
    assert result.issues == (f'account.{issue}',)
    assert not result.agrees and result.authority == 'none'
    assert all(private not in repr(result) for private in ('private-account', 'someone-else', '1928.12'))


@pytest.mark.parametrize('field,value,match_snapshot,issue', [
    ('trading_blocked', True, False, 'account.mismatch'),
    ('trading_blocked', True, True, 'account.restricted_or_unbound'),
    ('id', 'someone-else', True, 'account.restricted_or_unbound'),
])
def test_account_vetoes_are_distinct_from_reader_disagreement(
        pair, field, value, match_snapshot, issue):
    reads, reader = pair
    raw = json.loads(reads[0].body)
    raw[field] = value
    reads[0] = replace(reads[0], body=json.dumps(raw).encode())
    if match_snapshot:
        reader.snapshot['account'][field] = value
    result = review(reads, project(reader.snapshot, reader.quotes, reads))
    assert result.issues == (issue,)
    assert not result.agrees and result.authority == 'none'
    assert all(private not in repr(result) for private in ('private-account', 'someone-else', '1928.12'))


@pytest.mark.parametrize('field,value', [
    ('mode','simulator'), ('connected',False), ('configured',1), ('paper_only',0),
    ('halted',True), ('orders_enabled','false'), ('as_of',EVENT), ('server_time',EVENT),
    ('risk_policy.latched',{'reason':'stop'}), ('risk_policy.quote_max_age_seconds',60),
    ('risk_policy.automatic_stops', True), ('risk_policy.automatic_stops', 0),
    ('risk_policy.automatic_stops', ...),
])
def test_controls_cannot_silently_weaken_server_vetoes(pair, field, value):
    reads, reader = pair
    key, _, subkey = field.partition('.')
    target = reader.controls[key] if subkey else reader.controls
    field = subkey or key
    if value is ...:
        del target[field]
    else:
        target[field] = value
    result = review(reads, reader)
    assert not result.agrees and result.authority == 'none'


def test_missing_controls_empty_positions_and_duplicates_are_distinct(pair):
    reads, reader = pair
    positions = reader.snapshot['positions']
    positions.append(positions[0])
    assert 'positions.unverifiable' in review(reads, reader).issues
    positions.clear()
    assert 'positions.mismatch' in review(reads, reader).issues
    reads[1] = replace(reads[1], body=b'[]')
    reader = project(reader.snapshot, reader.quotes, reads)
    assert review(reads, reader).agrees
    del reader.controls['halted']
    assert not review(reads, reader).agrees


@pytest.mark.parametrize('field,value,issue', [
    ('bid','99','bid'), ('ask','101','ask'), ('bid_size','500','bid_size'),
    ('ask_size','0','ask_size'), ('source','alpaca-iex','feed'),
    ('at',DAY+'T17:59:58Z','timestamp'), ('size_unit','lots','depth_unverified'),
    ('received_at',EVENT,'age'), ('received_at',NOW[:-1],'unverifiable'),
])
def test_one_wrong_quote_blocks_agreement_and_identifies_symbol(pair, field, value, issue):
    reads, reader = pair
    reader.quotes['QQQ'][field] = value
    result = review(reads, reader)
    assert not result.agrees
    assert [(q.symbol,q.issues) for q in result.quotes if q.issues] == [('QQQ',(issue,))]


@pytest.mark.parametrize('malformed_receipt', [False, True], ids=['missing-size', 'multiple-gaps'])
def test_quote_mismatch_and_age_survive_unavailable_fields(pair, malformed_receipt):
    reads, reader = pair
    quote = reader.quotes['QQQ']
    quote['bid'] = '99'
    del quote['ask_size']
    if malformed_receipt:
        quote['received_at'] = NOW[:-1]
    result = review(reads, reader)
    assert not result.agrees and result.authority == 'none'
    assert {q.symbol: (q.age_ns, q.issues) for q in result.quotes} == {
        'SPY': (999_999_999, ()),
        'QQQ': (999_999_999, ('bid', 'unverifiable')),
        'IWM': (999_999_999, ()),
    }


@pytest.mark.parametrize('stamp,valid', [
    ('17:59:44Z',True), ('17:59:43.999999999Z',False), ('17:59:59.000000001Z',False),
    ('17:59:44.1234567891Z',False), ('17:59:44+00:70',False),
])
def test_projection_time_cannot_hide_stale_future_or_malformed_events(pair, stamp, valid):
    reads, reader = pair
    raw = json.loads(reads[3].body)
    raw['quotes']['SPY']['t'] = reader.quotes['SPY']['at'] = DAY+'T'+stamp
    reads[3] = replace(reads[3], body=json.dumps(raw).encode())
    assert review(reads, project(reader.snapshot, reader.quotes, reads)).agrees is valid


def test_early_close_requires_matching_transitions_and_a_fresh_clock(pair):
    reads, reader = pair
    assert 'clock.calendar' in review(reads, reader, calendar=replace(CALENDAR,close='16:00')).issues
    assert 'clock.transition' in review(reads, reader, cutoff=DAY+'T18:00:00Z').issues
    reader.snapshot['clock']['is_open'] = 1
    assert not review(reads, reader).agrees


@pytest.mark.parametrize('before,boundary,after,opened,next_close', [
    ('14:29:59', '14:30:00', '14:30:01', True, DAY+'T18:00:00Z'),
    ('17:59:59', '18:00:00', '18:00:01', False, '2026-11-30T21:00:00Z'),
], ids=['opening', 'early-close'])
def test_capture_spanning_a_session_transition_must_be_refreshed(
        pair, before, boundary, after, opened, next_close):
    reads, reader = pair
    first, transition, cutoff = (f'{DAY}T{stamp}Z' for stamp in (before, boundary, after))
    reads[:3] = [replace(read, received_at=transition) for read in reads[:3]]
    clock = dict(timestamp=transition, is_open=opened, next_open='2026-11-30T14:30:00Z',
                 next_close=next_close)
    reads[2] = replace(reads[2], body=json.dumps(clock).encode())
    stocks = json.loads(reads[3].body)
    for symbol, quote in reader.quotes.items():
        stocks['quotes'][symbol]['t'] = quote['at'] = quote['received_at'] = cutoff
    reads[3] = replace(reads[3], received_at=cutoff, body=json.dumps(stocks).encode())
    reader = project({**reader.snapshot, 'clock': clock, 'at': cutoff}, reader.quotes, reads)
    reader.controls.update(server_time=cutoff, as_of=cutoff)

    result = review(reads, reader, cutoff=cutoff)
    assert result.agrees and result.authority == 'none'
    reads[0] = replace(reads[0], received_at=first)
    result = review(reads, reader, cutoff=cutoff)
    assert result.issues == ('clock.transition',)
    assert not result.agrees and result.authority == 'none'


@pytest.mark.parametrize('field,value', [('qty', '1'), ('side', 'short')])
def test_independent_binding_missing_symbol_and_changed_position_block_agreement(pair, field, value):
    reads, reader = pair
    assert review(reads, reader, account_id='other').issues == ('account.restricted_or_unbound',)
    assert not review(reads, reader, feed='iex').agrees
    reader.snapshot['positions'][0][field] = value
    del reader.quotes['IWM']
    result = review(reads, reader)
    assert result.issues == ('positions.mismatch',)
    assert not result.agrees and result.authority == 'none'
    assert 'private-account' not in repr(result) and '1928.12' not in repr(result)
    assert [(q.symbol, q.age_ns, q.issues) for q in result.quotes if q.issues] == [
        ('IWM', None, ('unverifiable',))]


def test_matching_positions_with_inconsistent_side_cannot_agree(pair):
    reads, reader = pair
    positions = reader.snapshot['positions']
    positions[0]['side'] = 'short'
    reads[1] = replace(reads[1], body=json.dumps(positions).encode())
    result = review(reads, project(reader.snapshot, reader.quotes, reads))
    assert result.issues == ('positions.inconsistent',)
    assert not result.agrees and result.authority == 'none'
    assert 'private-account' not in repr(result) and '1928.12' not in repr(result)


def test_untrusted_json_with_duplicate_account_fields_remains_ambiguous(pair):
    reads, reader = pair
    reads[0] = replace(reads[0], body=b'{"trading_blocked":true,'+reads[0].body[1:])
    reader = project(reader.snapshot, reader.quotes, reads)
    assert not review(reads, reader).agrees


def test_matching_iex_reader_cannot_apply_consolidated_size_convention(pair):
    reads, reader = pair
    reads[3] = replace(reads[3], url=URLS[3].replace('feed=sip', 'feed=iex'))
    for quote in reader.quotes.values():
        quote['source'] = 'alpaca-iex'
    result = review(reads, reader, feed='iex')
    assert not result.agrees and all(q.issues == ('depth_unverified',) for q in result.quotes)


@pytest.mark.parametrize('calendar,stamp,opened,next_open,next_close', [
    (Calendar(date(2026, 11, 26), 'closed', date(2026, 11, 27), '13:00'),
     '2026-11-26T17:00:00Z', False, '2026-11-27T14:30:00Z', '2026-11-27T18:00:00Z'),
    (Calendar(date(2026, 3, 6), '16:00', date(2026, 3, 9), '16:00'),
     '2026-03-06T20:59:59Z', True, '2026-03-09T13:30:00Z', '2026-03-06T21:00:00Z'),
    (CALENDAR, DAY+'T14:29:59Z', False, DAY+'T14:30:00Z', DAY+'T18:00:00Z'),
    (CALENDAR, DAY+'T18:00:00Z', False, '2026-11-30T14:30:00Z', '2026-11-30T21:00:00Z'),
])
def test_session_boundaries_and_offset_changes(calendar, stamp, opened, next_open, next_close):
    from backend.engines.research.quote_parity import check_clock, instant
    clock = dict(timestamp=stamp, is_open=opened, next_open=next_open, next_close=next_close)
    at = instant(stamp)
    assert not check_clock(clock, calendar, at, at)
    assert check_clock({**clock, 'is_open':not opened}, calendar, at, at) == 'clock.calendar'

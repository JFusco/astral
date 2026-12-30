"""G3 producer through a synthetic supervisor pipe, generated ledger and HTTPX."""
import asyncio
import json
import os
import signal
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

import httpx
import pytest

from backend import activity_acquisition as acq
from backend import activity_qualification as q
from backend.config import Settings
from backend.activity_export import reconcile_handoff
from test_activity_export import image
from test_activity_qualification import Case, assert_receipt_matches, at, encode, synthetic, write

SINCE = '2025-12-31T23:59:59+00:00'
DUMMY = Settings(api_key='dummy-api-key', secret_key='dummy-only-secret')


def entry(path):
    raw = path.read_bytes()
    return {'path': str(path), 'sha256': q.sha(raw), 'bytes': len(raw)}


class Split(httpx.AsyncByteStream):
    def __init__(self, raw, fail=None):
        self.raw, self.fail, self.closed = raw, fail, False

    async def __aiter__(self):
        for i in range(0, len(self.raw), 7):
            yield self.raw[i:i + 7]
            if self.fail:
                raise self.fail

    async def aclose(self):
        self.closed = True


class Attempt:
    def __init__(self, root, source):
        self.root = root
        self.ledger, self.events, *_ = synthetic()
        self.snapshot = self.ledger['state']['account_snapshot']
        self.request, self.output = root/'in'/'request.json', root/'out'/'attempt'
        self.path = root/'snapshot'/'backup.sqlite'
        for p in (self.request, self.path, self.output):
            p.parent.mkdir(mode=0o700)
        write(self.path, image(root, self.ledger))
        account = self.ledger['account']
        typed = {k: {'columns': list(columns), 'rows': len(self.ledger['rows'].get(k, [])),
                     'sha256': q.sha(k.encode())} for k, columns in acq.RECOVERY_COLUMNS.items()}
        attempt = str(uuid4())
        self.recovery = {'original': typed, 'restored': json.loads(encode(typed)), 'attempt': attempt,
                         'source_sha256': q.digest(source), 'method_sha256': '5'*64,
                         'integrity_verified': True, 'typed_comparison_verified': True,
                         'schema': 'g3-v2-recovery-v1', 'account': account, 'ledger_id': self.ledger['ledger_id'],
                         'snapshot_sha256': entry(self.path)['sha256'], 'captured_at': at(20),
                         'restored_at': at(21), 'verifier': 'synthetic verifier', 'wal_included': True,
                         'restore_verified': True, 'raw_inventory_sha256': q.sha(b'recovery_basis'),
                         'row_order_sha256': q.digest({t: [r[fields[0]] for r in self.ledger['rows'][t]]
                                                      for t, fields in q.TABLES.items() if t != 'events'})}
        self.history = {'schema': 'g3-v2-history-v1', 'account': account, 'created_at': at(0),
                        'covered_since': SINCE, 'covered_until': at(16), 'verified_at': at(21),
                        'complete': True, 'zero_origin': True, 'endpoint_available': True, 'evidence_sha256': q.sha(b'history_basis'),
                        'snapshot_sha256': entry(self.path)['sha256'],
                        'movement_refs_sha256': q.digest(sorted(e['ref_id'] for e in self.events))}
        self.r = {'schema': 'g3-v2-acquisition-request', 'version': 1, 'attempt': attempt, 'credential_mechanism': 'Settings.from_env:process-only',
                  'account': account, 'ledger_id': self.ledger['ledger_id'], 'source': json.loads(encode(source)),
                  'environment': q.environment(), 'controls': dict.fromkeys(q.CONTROLS, False),
                  'since': SINCE, 'until': at(16), 'network': json.loads(encode(acq.NETWORK)),
                  'limits': dict(acq.LIMITS), 'start_window': {'not_before': at(22), 'before': at(29)},
                  'approval': {'operator': 'test', 'approved_at': at(22), 'accepted': True},
                  'supervision': {'qualified': True, 'parent_pid': os.getppid(), 'parent_identity_sha256': '6'*64,
                                  'parent_started_at': at(1), 'invocation_sha256': '3'*64,
                                  'method_sha256': q.sha(b'supervisor_basis'), 'stop_procedure': 'synthetic parent only'}}
        self.calls, self.loaded = [], []
        self.response = self.transport
        self.stream = None

    def args(self):
        args = ['--request-file', str(self.request), '--request-sha256', '',
                '--snapshot', str(self.path), '--output-dir', str(self.output)]
        self.r['invocation'] = {'executable': sys.executable, 'module': 'backend.activity_acquisition',
                                'arguments': args[:2] + args[4:]}
        inputs = self.r['inputs'] = {'snapshot': entry(self.path)}
        for role in ('recovery', 'history'):
            path = self.request.parent / (role + '.json')
            write(path, getattr(self, role))
            inputs[role] = entry(path)
        for role in ('recovery_basis', 'history_basis', 'supervisor_basis'):
            path = self.request.parent / role
            write(path, role.encode())
            inputs[role] = entry(path)
        write(self.request, self.r)
        args[3] = entry(self.request)['sha256']
        return args

    def events_body(self):
        # Never reproduce this stream from the decoded frames.
        def frame(event):
            body = json.dumps(event, ensure_ascii=False).encode().replace(b',', b',\r\ndata: ', 1)
            return b'data: ' + body + b'\r\n\r\n'
        return b'\xef\xbb\xbf: keep-alive\r\n\r\n' + b''.join(frame(e) for e in self.events)

    def transport(self, request):
        if request.url.path == '/v2/account':
            return httpx.Response(200, json=self.snapshot['account'])
        if request.url.path == '/v2/positions':
            return httpx.Response(200, json=self.snapshot['positions'])
        if request.url.path == '/v2beta1/events/activities':
            self.stream = self.stream or Split(self.events_body())
            return httpx.Response(200, headers={'content-type': 'text/event-stream', 'transfer-encoding': 'chunked'}, stream=self.stream)
        pytest.fail('unexpected request')

    def run(self, args=None, *, grant=None, closed=False, settings=DUMMY):
        args = self.args() if args is None else args
        def handler(request):
            self.calls.append((request.method, request.url))
            return self.response(request)
        def loader():
            self.loaded.append(True)
            return settings
        read, self.writer = os.pipe()
        try:
            os.write(self.writer, ((grant or q.digest(acq.launch_record(args[3], self.r['supervision'])))+'\n').encode())
            if closed:
                self.stop()
            return acq.run(args, grant_fd=read, settings_loader=loader, transport=httpx.MockTransport(handler))
        finally:
            os.close(read)
            if self.writer is not None:
                self.stop()

    def stop(self):
        os.close(self.writer)
        self.writer = None


@pytest.fixture(scope='module')
def source():
    return q.source_identity()


@pytest.fixture
def attempt(tmp_path, monkeypatch, source):
    monkeypatch.setattr(acq, 'process_pin', lambda pid: '6'*64)
    monkeypatch.setattr(acq, 'now', lambda: at(24))
    monkeypatch.setattr(q, 'source_identity', lambda: source)
    return Attempt(tmp_path.resolve(), source)


def test_full_bracket_preserves_original_stream_duplicates_and_input_bytes(attempt):
    a = attempt
    a.events[1]['comment'] = 'café'
    a.events.append(a.events[1])
    original = entry(a.path)
    result = a.run()
    assert result['status'] == 'CAPTURED' and result['g3_accepted'] is False, result
    assert entry(a.path) == original and a.stream.closed
    assert a.calls == [('GET', httpx.URL(q.PAPER_URL + path, params={'since': SINCE, 'until': at(16)}
                       if i == 2 else {})) for i, path in enumerate(
                       ['/v2/account', '/v2/positions', '/v2beta1/events/activities', '/v2/positions', '/v2/account'])]
    receipt = a.output/'receipt.json'
    assert result['receipt_sha256'] == entry(receipt)['sha256']
    assert result['request_sha256'] == entry(a.request)['sha256']
    for i, field in [(1, 'account'), (2, 'positions'), (4, 'positions'), (5, 'account')]:
        expected = json.dumps(a.snapshot[field], separators=(',', ':'), ensure_ascii=False).encode()
        assert (a.output/f'response-{i}.raw').read_bytes() == expected
    inventory = json.loads(receipt.read_bytes())
    assert set(inventory['outputs']) == {p.name for p in a.output.iterdir()} - {'receipt.json'}
    for name, meta in inventory['outputs'].items():
        path = a.output/name
        assert entry(path) == {'path': str(path), **meta}
        assert path.stat().st_mode & 0o077 == 0
        assert DUMMY.secret_key.encode() not in path.read_bytes()
    capture = json.loads((a.output/'activity-sse.json').read_bytes())
    assert (a.output/'response-3.raw').read_bytes() == a.events_body()
    assert capture['raw_sha256'] == q.sha(a.events_body()) and capture['raw_bytes'] == len(a.events_body())
    assert capture['events'] == a.events and (capture['delivered_count'], capture['distinct_count']) == (6, 5)


def test_actual_producer_documents_replay_with_separately_supplied_synthetic_expectations(attempt):
    a = attempt
    a.events.append(a.events[1])
    result = a.run()
    assert result['status'] == 'CAPTURED'
    root = a.root/'consumer'
    root.mkdir(mode=0o700)
    # Use the consumer suite's independent hand-calculated answers. Only rebind
    # its test inventory and capture ID. Never derive economics from the projector.
    case = Case(root)
    case.events.append(case.events[1])
    argv = case.prepare()
    def field(flag):
        return argv.index('--'+flag)+1
    request = Path(argv[field('request-file')])
    mapping = Path(argv[field('mapping-file')])
    expected = Path(argv[field('expectations-file')])
    control, evidence, answers = [json.loads(p.read_bytes()) for p in (request, mapping, expected)]
    entries = control['inputs']
    def bind(role, path):
        next(item for item in entries if item['role'] == role).update(entry(path))
    for role, arg, basename in [('ledger', 'ledger-capture', 'ledger-selected-readonly.json'),
                                ('capture', 'activity-capture', 'activity-sse.json'),
                                ('raw', 'raw-stream', 'response-3.raw')]:
        path = a.output/basename
        argv[field(arg)] = str(path)
        bind(role, path)
    for path in [*a.request.parent.iterdir(), *a.output.iterdir()]:
        if not any(i['path'] == str(path) for i in entries):
            entries.append({'role': 'support', **entry(path)})
    pins = {'request_pin': entry(a.request)['sha256'], 'receipt_pin': result['receipt_sha256']}
    completion = {k: result[k] for k in ('request_sha256', 'receipt_sha256', 'exit_code', 'status', 'cleanup')}
    completion.update(launch_sha256=q.digest(acq.launch_record(result['request_sha256'], a.r['supervision'])),
                      within_deadline=True, reaped=True, uninterrupted=True)
    pins['completion'] = completion
    inventory = (a.output/'receipt.json').read_bytes()
    with pytest.raises(q.QualificationError, match='supervisor_completion'):
        reconcile_handoff(a.output, a.request.read_bytes(), inventory, entries,
                          **{**pins, 'completion': {**completion, 'reaped': False}})
    with pytest.raises(q.QualificationError, match='handoff_inventory'):
        reconcile_handoff(a.output, a.request.read_bytes(), inventory,
                          [item for item in entries if item['role'] != 'raw'], **pins)
    reconcile_handoff(a.output, a.request.read_bytes(), inventory, entries, **pins)
    answers['inputs'] = [i for i in entries if i['role'] not in ('mapping', 'expectations')]
    answers['capture_id'] = a.r['attempt']
    answers['history']['since'] = SINCE
    evidence['source_files'] = {i['path']: i['sha256'] for i in answers['inputs']}
    write(mapping, evidence)
    bind('mapping', mapping)
    answers.update(mapping_sha256=entry(mapping)['sha256'], mapping_digest=q.digest(evidence))
    write(expected, answers)
    bind('expectations', expected)
    control["invocation"]["arguments"] = q.invocation_arguments(argv)
    write(request, control)
    argv[field('request-sha256')] = entry(request)['sha256']
    before = {p: entry(p) for p in a.output.iterdir()}
    outcome = q.run(argv, settings_loader=lambda: pytest.fail('offline replay requested credentials'))
    assert outcome['status'] == 'PASS', str(outcome)
    assert_receipt_matches(outcome)
    assert {p: entry(p) for p in a.output.iterdir()} == before
    # A substituted producer response cannot be replayed with the old approval.
    raw = a.output/'response-3.raw'
    raw.write_bytes(raw.read_bytes().replace(b'keep-alive', b'keep-Alive'))
    replaced = [{**i, **entry(raw)} if i['role'] == 'raw' else i for i in entries]
    with pytest.raises(q.QualificationError, match='handoff_inventory'):
        reconcile_handoff(a.output, a.request.read_bytes(), inventory, replaced, **pins)
    forged = json.loads(inventory)
    forged['outputs']['response-3.raw']['sha256'] = entry(raw)['sha256']
    with pytest.raises(q.QualificationError, match='handoff_pin'):
        reconcile_handoff(a.output, a.request.read_bytes(), encode(forged), replaced, **pins)
    later = root/'later'
    for flag, path in [('output-dir', later), ('database', later/'database.sqlite')]:
        argv[field(flag)] = str(path)
    control['destinations'] = {'output_dir': str(later), 'database': str(later/'database.sqlite')}
    control['invocation']['arguments'] = q.invocation_arguments(argv)
    write(request, control)
    argv[field('request-sha256')] = entry(request)['sha256']
    refused = q.run(argv, settings_loader=lambda: pytest.fail('tampered replay requested credentials'))
    assert refused['primary_failure']['reason'] == 'sealed_input_changed'


@pytest.mark.parametrize('change', [
    lambda a: a.r['supervision'].update(qualified=False),
    lambda a: a.r['supervision'].update(parent_pid=1),
    lambda a: a.r['approval'].update(accepted=1),
    lambda a: a.r['start_window'].update(before=at(24)),
    lambda a: a.r['controls'].update(enable_orders=0),
    lambda a: a.r['network'].update(host='https://api.alpaca.markets'),
    lambda a: a.r['network']['routes'].append('/v2/orders'),
    lambda a: a.r['source'].update(revision='0'*40),
    lambda a: a.r['environment'].update(python='unknown'),
    lambda a: a.r['limits'].update(whole_seconds=3721),
    lambda a: a.r['limits'].update(response_bytes=True),
    lambda a: a.r.update(since=at(1)),
    lambda a: a.history.update(zero_origin=False),
    lambda a: a.history.update(covered_until=at(14)),
    lambda a: a.recovery.update(restore_verified=False),
    lambda a: a.recovery.update(snapshot_sha256='9'*64),
    lambda a: a.path.with_name('backup.sqlite-wal').write_bytes(b'unsealed'),
    lambda a: a.output.mkdir(),
], ids=['unqualified', 'different-parent', 'truthy-approval', 'expired', 'numeric-control', 'wrong-host',
        'extra-route', 'code-drift', 'environment-drift', 'whole-limit', 'boolean-limit', 'late-since',
        'opening-balance', 'missing-history', 'unverified-recovery', 'snapshot-digest', 'wal', 'existing-output'])
def test_static_denial_precedes_settings_and_requests(attempt, change):
    change(attempt)
    result = attempt.run()
    assert result['status'] in ('FAIL', 'REJECTED', 'INCOMPLETE'), result
    assert not attempt.loaded and not attempt.calls
    assert not (attempt.output/'receipt.json').exists()


@pytest.mark.parametrize('fault', ['changed-digest', 'duplicate-argument', 'output-substitution', 'wrong-grant',
                                   'lost-parent', 'snapshot-drift', 'link', 'duplicate-field'])
def test_exact_approval_is_required_before_credentials(attempt, fault):
    a = attempt
    args = a.args()
    if fault == 'changed-digest':
        args[3] = '0'*64
    elif fault == 'duplicate-argument':
        args += args[-2:]
    elif fault == 'output-substitution':
        args[-1] += '-changed'
    elif fault == 'snapshot-drift':
        a.path.write_bytes(a.path.read_bytes()+b'changed')
    elif fault == 'link':
        (a.root/'alias').hardlink_to(a.path)
    elif fault == 'duplicate-field':
        write(a.request, b'{"version":1,' + a.request.read_bytes()[1:])
        args[3] = entry(a.request)['sha256']
    result = a.run(args, grant='a'*64 if fault == 'wrong-grant' else None, closed=fault == 'lost-parent')
    assert result['status'] != 'CAPTURED' and not a.loaded and not a.calls


def test_effective_order_switch_rejects_without_a_dispatch(attempt):
    result = attempt.run(settings=Settings(api_key='test', secret_key='secret', enable_orders=True))
    assert result['reason'] == 'effective_controls' and attempt.loaded and not attempt.calls


@pytest.mark.parametrize('ordinal,reply', [
    (1, httpx.Response(302, headers={'location': 'https://example.invalid/v2/account'})),
    (1, httpx.Response(429, headers={'retry-after': '1'})),
    (1, httpx.Response(200, json={'id': 'wrong'})),
    (2, httpx.Response(200, json=[{'symbol': 'BTC/USD', 'qty': '2'}])),
    (3, httpx.Response(200, content=b'data: {}\n\n')),
    (3, httpx.Response(200, headers={'content-type': 'text/event-stream', 'content-encoding': 'br'},
                       stream=Split(b'compressed'))),
    (3, httpx.Response(200, headers={'content-type': 'text/event-stream', 'transfer-encoding': 'chunked'}, stream=Split(b'data: {}\n'))),
    (3, httpx.Response(200, headers={'content-type': 'text/event-stream', 'transfer-encoding': 'chunked'}, stream=Split(b'data: {"k":0,"k":1}\n\n'))),
    (4, httpx.Response(200, json=[{'symbol': 'BTC/USD', 'qty': '1'}])),
    (5, httpx.Response(200, json={'id': 'wrong'})),
], ids=['redirect', 'cooldown', 'first-account', 'opening-holdings', 'media', 'encoding', 'truncated',
        'duplicate-field', 'closing-holdings', 'second-account'])
def test_invalid_response_ends_the_attempt_without_retry(attempt, ordinal, reply):
    a = attempt
    a.response = lambda req: reply if len(a.calls) == ordinal else a.transport(req)
    result = a.run()
    assert result['status'] != 'CAPTURED' and len(a.calls) == ordinal
    assert (a.output/'failure.json').exists() and not (a.output/'receipt.json').exists()


@pytest.mark.parametrize('change', [
    lambda events: events.pop(0),
    lambda events: events.pop(),
    lambda events: events[1].update(account_id='another'),
    lambda events: events[2].update(previous_id='revision'),
    lambda events: events[1].update(executed_at=at(16)),
    lambda events: events.append({**events[1], 'qty': '4'}),
    lambda events: events[1].update(qty='0.01'),
    lambda events: events[2].update(activity_type='UNKNOWN'),
], ids=['no-funding', 'missing-fee', 'wrong-owner', 'correction', 'after-cut', 'revised', 'underfill', 'unknown'])
def test_finite_sse_without_supported_history_cannot_be_accepted(attempt, change):
    change(attempt.events)
    result = attempt.run()
    assert result['status'] in ('INCOMPLETE', 'FAIL')
    assert (attempt.output/'response-3.raw').read_bytes() == attempt.events_body()
    assert not (attempt.output/'receipt.json').exists()


@pytest.mark.parametrize('budget', ['response_bytes', 'total_response_bytes'])
def test_partial_evidence_stops_at_the_approved_byte_limit(attempt, budget):
    attempt.r['limits'][budget] = 350
    result = attempt.run()
    assert result['reason'] == 'response_limit' and len(attempt.calls) == 3
    bodies = sorted(attempt.output.glob('response-*.raw'))
    sizes = [p.stat().st_size for p in bodies]
    assert (sizes[-1] if budget == 'response_bytes' else sum(sizes)) == 350
    expected = attempt.events_body()[:sizes[-1]]
    assert bodies[-1].read_bytes() == expected
    failure = json.loads((attempt.output/'failure.json').read_bytes())
    assert failure['outputs']['response-3.raw'] == {'bytes': len(expected), 'sha256': q.sha(expected)}


@pytest.mark.parametrize('fault', [asyncio.CancelledError, httpx.ReadTimeout, httpx.ReadError])
def test_interruption_preserves_the_prefix_and_requires_a_new_attempt(attempt, fault):
    a = attempt
    a.stream = Split(a.events_body(), fault(DUMMY.secret_key))
    args = a.args()
    result = a.run(args)
    assert result['status'] == 'INCOMPLETE' and len(a.calls) == 3 and a.stream.closed
    assert (a.output/'response-3.raw').read_bytes() == a.events_body()[:7]
    evidence = {p: p.read_bytes() for p in a.output.iterdir()}
    assert DUMMY.secret_key not in str(result) and all(DUMMY.secret_key.encode() not in b for b in evidence.values())
    assert a.run(args)['reason'] == 'output_exists' and len(a.calls) == 3
    assert all(p.read_bytes() == b for p, b in evidence.items())
    a.output = a.output.with_name('next')
    a.recovery['attempt'] = a.r['attempt'] = str(uuid4())
    a.stream = None
    assert a.run()['status'] == 'CAPTURED'


@pytest.mark.parametrize('fault', ['supervisor', 'source', 'snapshot', 'output', 'ledger', 'clock'])
def test_loss_of_custody_blocks_success(attempt, monkeypatch, fault):
    a = attempt
    def damage(request):
        if len(a.calls) == 1:
            if fault == 'supervisor':
                a.stop()
            elif fault == 'source':
                monkeypatch.setattr(q, 'source_identity', lambda: {})
            elif fault == 'snapshot':
                a.path.write_bytes(b'replaced')
            elif fault == 'output':
                a.output.rename(a.output.with_name('displaced'))
                a.output.mkdir(mode=0o700)
            elif fault == 'ledger':
                path = a.output/'ledger-selected-readonly.json'
                path.write_bytes(path.read_bytes())
            elif fault == 'clock':
                monkeypatch.setattr(acq, 'now', lambda: at(23))
        return a.transport(request)
    a.response = damage
    assert a.run()['status'] != 'CAPTURED'
    assert not (a.output/'receipt.json').exists()
    assert len(a.calls) == 1


def test_reflected_credentials_are_never_retained(attempt):
    a = attempt
    a.response = lambda req: httpx.Response(200, json={'body': DUMMY.secret_key})
    assert a.run()['reason'] == 'credential_echo'
    assert all(DUMMY.secret_key.encode() not in p.read_bytes() for p in a.output.iterdir())


def test_unapproved_cli_cannot_activate_or_echo_arbitrary_arguments():
    process = subprocess.run([sys.executable, '-m', 'backend.activity_acquisition', '--enable', DUMMY.secret_key],
                             stdin=subprocess.DEVNULL, capture_output=True, timeout=20, check=False)
    assert process.returncode == 2 and json.loads(process.stdout)['reason'] == 'arguments'
    assert DUMMY.secret_key.encode() not in process.stdout + process.stderr


@pytest.mark.parametrize('change,reason', [
    (lambda a: a.recovery.update(row_order_sha256='1'*64), 'unverified_row_order'),
    (lambda a: a.history.update(evidence_sha256='1'*64), 'basis_binding'),
    (lambda a: a.r['supervision'].update(parent_started_at=at(25)), 'supervisor_birth'),
    (lambda a: a.r.update(since=at(0)), 'unsupported_history'),
    (lambda a: a.r['limits'].update(snapshot_bytes=1), 'input_size'),
])
def test_insufficient_provenance_and_snapshot_budget_stop_before_settings(attempt, change, reason):
    change(attempt)
    assert attempt.run()['reason'] == reason
    assert not attempt.calls and not attempt.loaded


def test_matching_balances_and_normal_eof_cannot_hide_omitted_movements(attempt):
    refs = [e['ref_id'] for e in attempt.events] + ['extra-credit', 'extra-debit']
    attempt.history['movement_refs_sha256'] = q.digest(sorted(refs))
    assert attempt.run()['reason'] == 'movement_coverage'
    assert len(attempt.calls) == 3


@pytest.mark.parametrize('framing,reason', [
    ({}, 'missing_framing'),
    ({'content-length': '50000'}, 'content_length'),
    ({'content-length': '3', 'transfer-encoding': 'chunked'}, 'ambiguous_framing'),
    ({'transfer-encoding': 'gzip, chunked'}, 'ambiguous_framing'),
])
def test_parseable_stream_with_uncertain_http_completion_stays_incomplete(attempt, framing, reason):
    a = attempt
    def response(req):
        if len(a.calls) == 3:
            headers = {'content-type': 'text/event-stream', **framing}
            return httpx.Response(200, headers=headers, stream=Split(a.events_body()))
        return a.transport(req)
    a.response = response
    assert a.run()['reason'] == reason
    assert len(a.calls) == 3 and not (a.output/'activity-sse.json').exists()


def test_valid_sse_prefix_followed_by_incomplete_chunked_http_never_qualifies(attempt):
    class Broken(Split):
        async def __aiter__(self):
            yield self.raw
            raise httpx.RemoteProtocolError('missing terminating chunk')
    attempt.stream = Broken(attempt.events_body())
    assert attempt.run()['status'] == 'INCOMPLETE'
    assert len(attempt.calls) == 3 and attempt.stream.closed
    assert (attempt.output/'response-3.raw').read_bytes() == attempt.events_body()


@pytest.mark.parametrize('code', [200, 403])
def test_secret_echo_split_across_chunks_cannot_enter_a_package(attempt, code):
    a = attempt
    a.response = lambda req: httpx.Response(code, headers={'content-type': 'application/json',
        'transfer-encoding': 'chunked'}, stream=Split(encode({'echo': DUMMY.secret_key})))
    result = a.run()
    assert result['status'] == 'INCOMPLETE' and DUMMY.secret_key not in str(result)
    assert not (a.output/'receipt.json').exists()
    assert all(DUMMY.secret_key.encode() not in p.read_bytes() for p in a.output.iterdir())


def test_exhausted_aggregate_budget_prevents_even_the_next_dispatch(attempt):
    attempt.r['limits']['total_response_bytes'] = len(httpx.Response(200, json=attempt.snapshot['account']).content)
    assert attempt.run()['reason'] == 'response_limit' and len(attempt.calls) == 1


def test_storage_loss_after_dispatch_blocks_further_access(attempt, monkeypatch):
    save = acq.Journal.save
    def fail_body(self, name, raw):
        if name == 'response-2.raw':
            raise OSError(DUMMY.secret_key)
        return save(self, name, raw)
    monkeypatch.setattr(acq.Journal, 'save', fail_body)
    result = attempt.run()
    assert result['status'] == 'ERROR' and len(attempt.calls) == 2
    assert DUMMY.secret_key not in (attempt.output/'failure.json').read_text()


def test_deadline_preempts_further_dispatch_using_a_controlled_clock(attempt, monkeypatch):
    class Clock:
        value = 0
        def monotonic(self):
            return self.value
    clock = Clock()
    monkeypatch.setattr(acq, 'time', clock)
    def delayed(req):
        if len(attempt.calls) == 3:
            clock.value += 31
        return attempt.transport(req)
    attempt.response = delayed
    assert attempt.run()['reason'] == 'response_deadline' and len(attempt.calls) == 3


def test_killed_producer_cannot_issue_an_outcome_even_if_inventory_is_visible(tmp_path):
    # Kill only this disposable synthetic child after durable inventory publication.
    child = """
import os, signal, sys
from pathlib import Path
sys.path.insert(0, 'tests')
from test_activity_acquisition import Attempt, acq, at, q
a = Attempt(Path(sys.argv[1]).resolve(), q.source_identity())
acq.process_pin = lambda pid: '6'*64
acq.now = lambda: at(24)
publish = q.OutputDirectory.publish
def interrupted(*args):
    publish(*args)
    os.kill(os.getpid(), signal.SIGKILL)
q.OutputDirectory.publish = interrupted
print(a.run(), flush=True)
"""
    process = subprocess.run([sys.executable, '-c', child, str(tmp_path)], capture_output=True, timeout=60)
    assert process.returncode == -signal.SIGKILL and not process.stdout, process.stderr
    receipt = json.loads((tmp_path/'out'/'attempt'/'receipt.json').read_bytes())
    assert receipt['requires_supervisor_acceptance'] is True and 'status' not in receipt


@pytest.mark.parametrize('fault', ['inventory', 'failed-integrity', 'failed-typed', 'credential-source',
                                    'decoded', 'serialized', 'aggregate', 'parent-identity'])
def test_recovery_and_resource_prerequisites_deny_before_settings(attempt, fault):
    a = attempt
    if fault == 'inventory':
        a.recovery['restored']['fills']['rows'] += 1
    elif fault == 'failed-integrity':
        a.recovery['integrity_verified'] = False
    elif fault == 'failed-typed':
        a.recovery['typed_comparison_verified'] = False
    elif fault == 'credential-source':
        a.r['credential_mechanism'] = 'dotenv'
    elif fault == 'parent-identity':
        a.r['supervision']['parent_identity_sha256'] = '9'*64
    else:
        field = {'decoded': 'decoded_bytes', 'serialized': 'export_bytes', 'aggregate': 'input_bytes'}[fault]
        a.r['limits'][field] = 1
    assert a.run()['status'] != 'CAPTURED'
    assert not a.loaded and not a.calls


def test_process_only_settings_reject_file_configuration_and_never_probe_dotenv(monkeypatch):
    import dotenv.main
    env = {'ALPACA_PAPER_API_KEY': DUMMY.api_key, 'ALPACA_PAPER_SECRET_KEY': DUMMY.secret_key}
    monkeypatch.setattr(os, 'environ', env)
    def prohibited(*args, **kwargs):
        pytest.fail('dotenv file loading was attempted')
    monkeypatch.setattr(dotenv.main, 'DotEnv', prohibited)
    with pytest.raises(q.QualificationError, match='process_only_required'):
        acq.process_settings()
    env['PYTHON_DOTENV_DISABLED'] = '1'
    assert acq.process_settings() == DUMMY


@pytest.mark.parametrize('ending', ['broken-frame', 'cancel', 'close'])
def test_earlier_contradiction_survives_interrupted_stream(attempt, ending):
    a = attempt
    a.events.append({**a.events[1], 'qty': '4'})

    class Conflicted(Split):
        async def __aiter__(self):
            yield self.raw
            if ending == 'cancel':
                raise asyncio.CancelledError()
            yield b'data: {"bad"'

        async def aclose(self):
            if ending == 'close':
                raise OSError(DUMMY.secret_key)
    a.stream = Conflicted(a.events_body())
    result = a.run()
    assert result['status'] == 'FAIL' and result['reason'] == 'conflicting_history'
    assert result['secondary'] and DUMMY.secret_key not in str(result)
    assert not (a.output/'receipt.json').exists()


@pytest.mark.parametrize('when', ['during', 'after'])
def test_publication_refuses_identical_file_replacement(attempt, monkeypatch, when):
    publish = q.OutputDirectory.publish
    def replace(directory, *args):
        if when == 'after':
            publish(directory, *args)
        path = directory.path/'response-3.raw'
        other = directory.path/'swapped'
        write(other, path.read_bytes())
        other.replace(path)
        if when == 'during':
            publish(directory, *args)
    monkeypatch.setattr(q.OutputDirectory, 'publish', replace)
    assert attempt.run()['status'] == 'FAIL'
    assert not (attempt.output/'receipt.json').exists()


@pytest.mark.parametrize('same_chunk', [False, True])
@pytest.mark.parametrize('conflict', [False, True])
def test_invalid_utf8_preserves_only_demonstrated_contradictions(attempt, same_chunk, conflict):
    class Broken(Split):
        async def __aiter__(self):
            if same_chunk:
                yield self.raw + b'\xff'
            else:
                yield self.raw
                yield b'\xff'
    if conflict:
        attempt.events.append({**attempt.events[1], 'qty': '4'})
    attempt.stream = Broken(attempt.events_body())
    result = attempt.run()
    assert result['status'] == ('FAIL' if conflict else 'INCOMPLETE')
    assert 'invalid_evidence' in [result['reason'], *result['secondary']]
    assert (attempt.output/'response-3.raw').read_bytes() == attempt.events_body() + b'\xff'
    assert len(attempt.calls) == 3


@pytest.mark.parametrize('fault', ['selection', 'columns', 'count'])
def test_matching_but_incomplete_typed_inventories_block_credentials(attempt, fault):
    for key in ('original', 'restored'):
        manifest = attempt.recovery[key]
        if fault == 'selection':
            del manifest['research']
        elif fault == 'columns':
            manifest['state']['columns'].reverse()
        else:
            manifest['fills']['rows'] += 1
    assert attempt.run()['status'] == 'INCOMPLETE'
    assert not attempt.loaded and not attempt.calls

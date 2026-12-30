"""One supervised G3 evidence acquisition. No activation, evaluation or orders."""
import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timezone
import os
import re
import select
import stat
import subprocess
import sys
import time
from uuid import UUID

import httpx

from . import activity_qualification as q
from .activity_export import ACCOUNT, ACTIVITY, POSITIONS, ROUTES, complete, document, selected_ledger
from .activity_feed import ATTEMPT_SECONDS, IDLE_SECONDS, STREAM_SECONDS, SSEParser, parse_sse
from .activity_projection import canonical, digest, instant
from .config import PAPER_URL, Settings

NETWORK = {'method': 'GET', 'host': PAPER_URL, 'routes': ROUTES, 'max_gets': len(ROUTES)}
GRANT_SECONDS = 3
LIMITS = {'snapshot_bytes': 256 * 1024 * 1024, 'input_bytes': 384 * 1024 * 1024,
          'decoded_bytes': q.DATA_BYTES, 'export_bytes': q.DATA_BYTES, 'response_bytes': q.RAW_BYTES,
          'total_response_bytes': q.DATA_BYTES, 'whole_seconds': 3720}
FLAGS = ['--request-file', '--request-sha256', '--snapshot', '--output-dir']
EXITS = {'CAPTURED': 0, 'FAIL': 1, 'REJECTED': 2, 'INCOMPLETE': 3, 'ERROR': 4}


def now():
    return datetime.now(timezone.utc).isoformat()


def encoded(value):
    return canonical(value).encode('utf-8')


def match(value, expected, reason):
    q.require(encoded(value) == encoded(expected), reason)


def private_path(value, *, existing=True):
    path = q.clean_path(value, existing=existing)
    q.require(str(path) == value and not path.name.startswith('.env'), 'noncanonical_path')
    return path


def private_directory(fd, *, identity=None):
    info = os.fstat(fd)
    private = info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) == 0o700
    if identity is None:
        q.require(private, 'private_directory')
    else:
        q.require(private and q.inode(info) == identity, 'output_parent_changed', 'FAIL')
    return q.inode(info)


class Inputs:
    """Revalidate approved identities without reopening the database via SQLite."""
    def __init__(self):
        self.files = {}

    def read(self, entry, cap, *, snapshot=False):
        q.shape(entry, 'path sha256 bytes', 'input')
        path = private_path(entry['path'])
        q.require(path not in self.files, 'duplicate_input')
        q.hexsha(entry['sha256'])
        size = entry['bytes']
        complete(type(size) is int and 0 < size <= cap, 'input_size')
        with q.open_directory(path.parent) as parent:
            private_directory(parent)
            if snapshot:
                complete(os.listdir(parent) == [path.name], 'snapshot_not_isolated')
            q.require(stat.S_IMODE(os.stat(path.name, dir_fd=parent, follow_symlinks=False).st_mode)
                      == 0o600, 'private_input_mode')
            raw, identity = q.read_bytes(path.name, cap, expected_size=size, dir_fd=parent)
        q.require(q.sha(raw) == entry['sha256'], 'input_digest', 'FAIL')
        self.files[path] = (identity, snapshot)
        return raw

    def check(self):
        for path, (identity, snapshot) in self.files.items():
            with q.open_directory(path.parent) as parent:
                private_directory(parent)
                if snapshot:
                    complete(os.listdir(parent) == [path.name], 'snapshot_not_isolated')
                q.require(q.identity(path.name, dir_fd=parent) == identity, 'input_drift', 'FAIL')


def process_pin(pid):
    """Observe only the child or its direct launcher. No process arguments."""
    observation = subprocess.check_output(
        ['/bin/ps', '-ww', '-p', str(pid), '-o', 'lstart=', '-o', 'comm='],
        env={'LC_ALL': 'C', 'TZ': 'UTC'}, timeout=2, stderr=subprocess.DEVNULL)
    complete(bool(observation.strip()), 'process_identity')
    return q.sha(observation.strip())


def launch_record(pin, spec):
    return {'request_sha256': pin, 'supervision': spec, 'child_pid': os.getpid(),
            'child_identity_sha256': process_pin(os.getpid())}


class Supervision:
    """A qualified parent sends one digest over a pipe and keeps it open.

    The parent owns termination, one-shot approval custody and external attestation.
    The child cannot certify the supervisor or an operator's identity.
    """
    def __init__(self, fd):
        self.fd = fd
        self.parent = os.getppid()
        self.start = time.monotonic()
        self.started_at = self.last = now()

    def admit(self, request, pin):
        spec = q.shape(request['supervision'], 'qualified parent_pid parent_started_at parent_identity_sha256 invocation_sha256 method_sha256 stop_procedure', 'supervision')
        q.hexsha(spec['method_sha256'])
        q.hexsha(spec['invocation_sha256'])
        q.text(spec['stop_procedure'])
        q.require(instant(spec['parent_started_at']) <= instant(request['approval']['approved_at']),
                  'supervisor_birth')
        q.require(spec['qualified'] is True and type(spec['parent_pid']) is int
                  and spec['parent_pid'] == self.parent > 1, 'supervisor_binding')
        q.hexsha(spec['parent_identity_sha256'])
        self.deadline = self.start + request['limits']['whole_seconds']
        self.before = instant(request['start_window']['before'])
        self.launch = launch_record(pin, spec)
        wait = min(GRANT_SECONDS, self.deadline - time.monotonic())
        q.require(wait > 0 and stat.S_ISFIFO(os.fstat(self.fd).st_mode)
                  and select.select([self.fd], [], [], wait)[0]
                  and os.read(self.fd, 66) == (digest(self.launch) + '\n').encode('ascii'),
                  'launch_grant')
        self.check(starting=True)

    def check(self, *, starting=False, observe=False):
        if starting or observe:
            complete(process_pin(self.parent) == self.launch['supervision']['parent_identity_sha256']
                     and process_pin(os.getpid()) == self.launch['child_identity_sha256'], 'process_drift')
        utc = now()
        complete(os.getppid() == self.parent and not select.select([self.fd], [], [], 0)[0],
                 'supervision_lost')
        complete(time.monotonic() < self.deadline and instant(utc) >= instant(self.last), 'clock_or_deadline')
        if starting:
            q.require(instant(utc) < self.before, 'start_expired')
        self.last = utc
        return utc


def validate_request(r, argv, start):
    q.shape(r, 'schema version attempt account ledger_id invocation inputs source environment controls '
            'network limits start_window approval supervision since until credential_mechanism', 'request')
    q.require(r['schema'] == 'g3-v2-acquisition-request' and type(r['version']) is int
              and r['version'] == 1, 'request_version')
    for key in ('attempt', 'account'):
        q.require(str(UUID(r[key])) == r[key], 'uuid')
    q.text(r['ledger_id'])
    match(r['invocation'], {'executable': sys.executable, 'module': 'backend.activity_acquisition',
                            'arguments': argv[:2] + argv[4:]}, 'invocation_binding')
    q.require(r['credential_mechanism'] == 'Settings.from_env:process-only', 'credential_mechanism')
    match(r['network'], NETWORK, 'route_plan')
    match(r['controls'], dict.fromkeys(q.CONTROLS, False), 'request_controls')
    limits = q.shape(r['limits'], ' '.join(LIMITS), 'limits')
    for name, cap in LIMITS.items():
        q.require(type(limits[name]) is int and 0 < limits[name] <= cap, 'limits')
    window = q.shape(r['start_window'], 'not_before before', 'window')
    approval = q.shape(r['approval'], 'operator approved_at accepted', 'approval')
    q.text(approval['operator'])
    q.require(approval['accepted'] is True and instant(approval['approved_at']) <= instant(start)
              and instant(window['not_before']) <= instant(start) < instant(window['before'])
              and instant(window['before']) - instant(window['not_before']) <= 3720, 'approval_window')
    q.require(instant(r['since']) < instant(r['until']) <= instant(start), 'interval')
    q.shape(r['inputs'], 'snapshot recovery history recovery_basis history_basis supervisor_basis', 'inputs')
    q.require(r['inputs']['snapshot']['path'] == argv[5], 'snapshot_path')


def source_check(r):
    try:
        source = q.source_identity()
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        raise q.QualificationError('source_unavailable', 'INCOMPLETE') from exc
    complete(bool(source.get('revision')) and
             {'backend/activity_acquisition.py', 'backend/activity_export.py'} <= source.get('files', {}).keys(),
             'source_unavailable')
    q.require(encoded(r['source']) == encoded(source)
              and encoded(r['environment']) == encoded(q.environment()), 'source_environment_drift', 'FAIL')


# Named components of the independently verified raw comparison. This reader
# does not compute or reinterpret the raw hashes from decoded evidence.
RECOVERY_COLUMNS = {
    **q.TABLES, 'state': ('key', 'value'),
    'shadow': ('id', 'at', 'intent', 'result', 'context', 'input_hash'),
    'timing': ('id', 'at', 'symbol', 'strategy', 'result', 'context'),
    'research': ('id', 'at', 'packet', 'result', 'usage'),
    'news': ('id', 'revision', 'payload'),
}


def check_restore(recovery):
    baseline, restored = recovery['original'], recovery['restored']
    complete(type(baseline) is dict and baseline and type(restored) is dict, 'typed_inventory')
    complete(RECOVERY_COLUMNS.keys() <= baseline.keys(), 'typed_selection')
    for name, item in baseline.items():
        if name in RECOVERY_COLUMNS:
            complete(item['columns'] == list(RECOVERY_COLUMNS[name]), 'typed_selection')
        q.text(name)
        q.shape(item, 'columns rows sha256', 'typed_component')
        complete(type(item['columns']) is list and item['columns'] and all(q.text(c) for c in item['columns'])
                 and type(item['rows']) is int and item['rows'] >= 0, 'typed_component')
        q.hexsha(item['sha256'])
    q.require(encoded(baseline) == encoded(restored), 'typed_restore_mismatch', 'FAIL')
    complete(recovery['integrity_verified'] is True and recovery['typed_comparison_verified'] is True,
             'unverified_restore')


def process_settings():
    # The pinned loader returns before probing .env when this switch is set.
    complete(os.environ.get('PYTHON_DOTENV_DISABLED') == '1'
             and q.environment()['packages']['python-dotenv'] == '1.2.4', 'process_only_required')
    return Settings.from_env()


def prepare(argv, guard):
    q.require(argv[::2] == FLAGS and len(argv) == 8, 'arguments')
    path, pin = private_path(argv[1]), q.hexsha(argv[3])
    inputs = Inputs()
    raw = inputs.read({'path': argv[1], 'sha256': pin, 'bytes': q.identity(path)[2]}, q.CONTROL_BYTES)
    guard.request_pin = pin
    request = document(raw)
    validate_request(request, argv, guard.started_at)
    guard.admit(request, pin)
    source_check(request)
    output = private_path(argv[7], existing=False)
    q.require(not os.path.lexists(output), 'output_exists')
    with q.open_directory(output.parent) as parent:
        output_parent = private_directory(parent)
    entries = request['inputs']
    sizes = [e['bytes'] for e in entries.values()]
    complete(all(type(size) is int and size > 0 for size in sizes)
             and len(raw) + sum(sizes) <= request['limits']['input_bytes'], 'aggregate_input_budget')
    recovery = document(inputs.read(entries['recovery'], q.CONTROL_BYTES))
    history = document(inputs.read(entries['history'], q.CONTROL_BYTES))
    q.shape(recovery, 'schema account ledger_id snapshot_sha256 captured_at restored_at verifier '
            'wal_included restore_verified raw_inventory_sha256 row_order_sha256 '
            'attempt source_sha256 method_sha256 original restored integrity_verified typed_comparison_verified', 'recovery')
    history_fields = ('schema account created_at covered_since covered_until verified_at '
                      'snapshot_sha256 zero_origin complete evidence_sha256 movement_refs_sha256 endpoint_available')
    if 'inception_inclusive' in history:
        history_fields += ' inception_inclusive'
        q.require(type(history['inception_inclusive']) is bool, 'inception_inclusive')
    q.shape(history, history_fields, 'history')
    check_restore(recovery)
    q.hexsha(recovery['method_sha256'])
    account = request['account']
    q.require(recovery['schema'] == 'g3-v2-recovery-v1' and history['schema'] == 'g3-v2-history-v1'
              and recovery['account'] == history['account'] == account
              and recovery['ledger_id'] == request['ledger_id'] and recovery['attempt'] == request['attempt']
              and recovery['source_sha256'] == digest(request['source'])
              and recovery['snapshot_sha256'] == history['snapshot_sha256'] == entries['snapshot']['sha256'], 'support_binding')
    for role, expected in (('recovery_basis', recovery['raw_inventory_sha256']),
                           ('history_basis', history['evidence_sha256']),
                           ('supervisor_basis', request['supervision']['method_sha256'])):
        complete(entries[role]['sha256'] == q.hexsha(expected), 'basis_binding')
        inputs.read(entries[role], q.DATA_BYTES)
    q.hexsha(history['movement_refs_sha256'])
    q.hexsha(recovery['row_order_sha256'])
    q.text(recovery['verifier'])
    approved = instant(request['approval']['approved_at'])
    complete(recovery['wal_included'] is True and recovery['restore_verified'] is True
             and instant(recovery['captured_at']) <= instant(recovery['restored_at']) <= approved,
             'unverified_recovery')
    since, created = instant(request['since']), instant(history['created_at'])
    complete(history['endpoint_available'] is True and history['zero_origin'] is True and history['complete'] is True
             and instant(history['covered_since']) <= since
             and (since < created or (since == created and history.get('inception_inclusive') is True))
             and instant(request['until']) <= instant(history['covered_until'])
             <= instant(history['verified_at']) <= approved, 'unsupported_history')
    image = inputs.read(entries['snapshot'], request['limits']['snapshot_bytes'], snapshot=True)
    q.require(all(not output.is_relative_to(p.parent) for p in inputs.files), 'output_overlap')
    refs = [str(path)] + [entries[k]['path'] for k in sorted(entries) if k != 'snapshot']
    ledger = selected_ledger(image, account=account, ledger_id=request['ledger_id'],
                             capture_id=request['attempt'], captured_at=recovery['captured_at'],
                             producer_refs=refs, decoded_bytes=request['limits']['decoded_bytes'],
                             export_bytes=request['limits']['export_bytes'])
    order = {t: [row[fields[0]] for row in ledger['rows'][t]]
             for t, fields in q.TABLES.items() if t != 'events'}
    complete(all(recovery['original'][t]['rows'] == len(values) for t, values in order.items()),
             'typed_row_count')
    complete(digest(order) == recovery['row_order_sha256'], 'unverified_row_order')
    snapshot = ledger['state']['account_snapshot']
    complete(history['created_at'] == snapshot['account']['created_at']
             and instant(history['created_at']) <= instant(snapshot['at']) <= instant(request['until']),
             'uncovered_snapshot')
    return request, inputs, ledger, history, Destination(output, output_parent)


class Destination(q.OutputDirectory):
    receipt_id = None

    def __init__(self, path, parent_identity):
        super().__init__(path, None)
        self.parent_identity = parent_identity

    def check(self):
        try:
            with q.open_directory(self.path.parent) as parent:
                private_directory(parent, identity=self.parent_identity)
                current = os.stat(self.path.name, dir_fd=parent, follow_symlinks=False)
        except OSError as exc:
            raise q.QualificationError('output_replaced', 'FAIL') from exc
        self.check_binding(current)

    def check_retained_path(self, name, receipt_id, identities, names):
        self.check()
        super().check_retained_path(name, receipt_id, identities, names)
        self.check()
        self.receipt_id = receipt_id


class Journal:
    """All names are fixed here, never supplied by a provider."""
    def __init__(self, directory):
        self.directory = directory
        self.identities = {}
        self.records = []
        self.contradiction = None
        self.cleanup = []

    def save(self, name, raw):
        dst = self.directory
        dst.check()
        complete(len(raw) <= q.DATA_BYTES, 'artifact_limit')
        with os.fdopen(dst.new_file(name), 'wb') as stream:
            q.write_synced(stream, raw)
            identity = q.file_identity(os.fstat(stream.fileno()))
        retained, _ = q.read_bytes(name, len(raw), expected_size=len(raw), expected_identity=identity,
                                   changed_reason='artifact_changed', dir_fd=dst.fd)
        q.require(retained == raw, 'artifact_changed', 'FAIL')
        self.identities[name] = identity
        dst.transport_outputs[name] = {'sha256': q.sha(raw), 'bytes': len(raw)}
        return retained

    def check(self):
        dst = self.directory
        dst.check()
        q.require(set(os.listdir(dst.fd)) == set(self.identities), 'output_inventory', 'FAIL')
        for name, identity in self.identities.items():
            q.require(dst.entry_identity(name, 'artifact_changed') == identity, 'artifact_changed', 'FAIL')

    def seal(self, request, pin, launch):
        self.check()
        def fail(error):
            raise error
        outputs, identities, names = self.directory.inventory(fail)
        q.require(identities == self.identities, 'artifact_changed', 'FAIL')
        receipt = encoded({'schema': 'g3-v2-producer-inventory', 'version': 1,
                           'request_sha256': pin, 'attempt': request['attempt'], 'launch': launch,
                           'account': request['account'], 'inputs': request['inputs'],
                           'source_sha256': digest(request['source']), 'environment': request['environment'],
                           'responses': self.records, 'outputs': outputs,
                           'requires_supervisor_acceptance': True, 'g3_accepted': False})
        complete(len(receipt) <= q.CONTROL_BYTES, 'receipt_limit')
        self.directory.publish(receipt, identities, names)
        return q.sha(receipt)


def check_observation(route, body, snapshot):
    if route == ACCOUNT:
        expected = snapshot['account']
        q.require(body['id'] == expected['id'] and body['currency'] == 'USD'
                  and instant(body['created_at']) == instant(expected['created_at']),
                  'paper_identity', 'FAIL')
        complete(q.dec(body['cash']) == q.dec(expected['cash']), 'cash_changed')
    else:
        complete(type(body) is list, 'positions_shape')
        def quantities(snap):
            return {k: q.dec(v) for k, v in q.positions(snap).items() if q.dec(v)}
        complete(quantities({'positions': body}) == quantities(snapshot), 'positions_changed')


def check_history(events, ledger, orders, history):
    """Require reviewable examples and known order coverage. No fee assignment."""
    account = ledger['state']['account_snapshot']
    first, last = instant(account['account']['created_at']), instant(account['at'])
    seen, deliveries, traded = {}, {}, {}
    trade_orders, fees = {}, {}
    funding = False
    for event in events:
        ref, delivery = q.text(event['ref_id']), q.text(event['event_id'])
        fingerprint = digest(event)
        complete(deliveries.setdefault(delivery, fingerprint) == fingerprint
                 and seen.setdefault(ref, fingerprint) == fingerprint, 'conflicting_history')
        q.require(event['account_id'] == ledger['account'], 'event_account', 'FAIL')
        details = event['details']
        complete(type(details) is dict and event['status'] == 'executed' and not event.get('previous_id')
                 and not details.get('previous_id'), 'unsupported_revision')
        complete(first <= instant(event['at']) <= last and first <= instant(event['executed_at']) <= last,
                 'outside_balance_cut')
        qty, price, value = (q.dec(event[k]) for k in ('qty', 'price', 'net_amount'))
        kind, currency = event['activity_type'], event['currency']
        if kind == 'TRD':
            key = details['order_id']
            owner = orders.get(key)
            complete(owner and owner['client_id'] == details['client_order_id']
                     and owner['symbol'] == q.symbol(details['symbol']) and owner['side'] == details['side']
                     and currency == 'USD' and qty > 0 and price > 0, 'unsupported_trade')
            complete((owner['side'] == 'buy' and value <= 0) or
                     (owner['side'] == 'sell' and value >= 0), 'unsupported_trade')
            traded.setdefault(key, {})[ref] = qty
            trade_orders[ref] = key
        elif kind == 'JNLC':
            complete(qty == 0 and currency == 'USD', 'unsupported_journal')
            funding |= value > 0
        elif kind in ('CFEE', 'FEE'):
            if currency == 'USD':
                complete(qty == 0 and value < 0, 'unsupported_usd_fee')
            else:
                complete(currency in ('BTC', 'ETH', 'SOL') and qty < 0 and value == 0,
                         'unsupported_asset_fee')
            fees[ref] = (currency, details)
        else:
            complete(False, 'unsupported_movement')
    complete(digest(sorted(seen)) == history['movement_refs_sha256'], 'movement_coverage')
    eligible = {key: {'USD', order['symbol']} if order['side'] == 'buy' else {'USD'}
                for key, order in orders.items() if key in traded}
    all_currencies = set().union(*eligible.values())
    candidates = set()
    for currency, details in fees.values():
        parent, order_id = details.get('parent_id'), details.get('order_id')
        if parent is not None:
            key = trade_orders.get(parent)
            if key is None or order_id not in (None, key):
                continue
            order_id = key
        if currency in (all_currencies if order_id is None else eligible.get(order_id, ())):
            candidates.add(currency)
    complete(funding and 'USD' in candidates and bool(candidates - {'USD'}), 'missing_economic_examples')
    for key, order in orders.items():
        complete(sum(traded.get(key, {}).values()) == q.dec(order['filled_qty']), 'trade_coverage')
    return len(seen)


def authorized_orders(ledger):
    complete(not ledger['rows']['activities'] and not ledger['state'].get('fee_reconciliation_required'),
             'legacy_overlap')
    orders = {}
    for row in ledger['rows']['orders']:
        description = q.order_description(row)
        key = description['order_id']
        if key is not None:
            complete(q.text(key) and key not in orders, 'order_id')
            orders[key] = description
    complete(ledger['rows']['fills'] and any(q.dec(o['filled_qty']) > 0 for o in orders.values()),
             'missing_fills')
    by_client = {order['client_id']: order for order in orders.values()}
    filled = {}
    for row in ledger['rows']['fills']:
        item = document(row['payload'])
        client = row['client_id']
        order = by_client.get(client)
        complete(order and item['client_id'] == client and item['source'] == 'alpaca-cumulative-order-readback'
                 and q.symbol(item['symbol']) == order['symbol'] and item['side'] == order['side'], 'fill_identity')
        complete(instant(item['at']) <= instant(row['at']), 'fill_clock')
        qty, price, value = (q.dec(item[k]) for k in ('quantity', 'price', 'value'))
        complete(qty > 0 and price > 0 and value > 0 and qty * price == value, 'fill_economics')
        filled[client] = filled.get(client, 0) + qty
    for order in orders.values():
        complete(filled.pop(order['client_id'], 0) == q.dec(order['filled_qty']), 'fill_coverage')
    complete(not filled, 'unmatched_fill')
    return orders


def contradictions(raw, account):
    """Check complete deliveries even if a later frame or transport fails."""
    parser = SSEParser()
    try:
        # A later undecodable byte must not erase already complete deliveries.
        try:
            raw.decode('utf-8')
        except UnicodeDecodeError as exc:
            raw = raw[:exc.start]
        parser.feed(raw, final=True)
    except (ValueError, RecursionError):
        pass
    refs, deliveries = {}, {}
    for event, _ in parser.frames:
        if 'account_id' in event and event['account_id'] != account:
            return 'event_account'
        for field, seen in (('event_id', deliveries), ('ref_id', refs)):
            key = event.get(field)
            if isinstance(key, str) and seen.setdefault(key, digest(event)) != digest(event):
                return 'conflicting_history'
    return None


JSON_ESCAPES = re.compile(rb'\\(?:u00[a-fA-F0-9]{2}|["\\/bfnrt]|(?:u[a-fA-F0-9]{0,3})?\Z)')
SHORT_ESCAPES = dict(zip(b'"\\/bfnrt', b'"\\/\b\f\n\r\t'))


def screen(raw, settings, partial, *, json_response=False):
    # UTF-16/32 forms of ASCII JSON can conceal otherwise visible credentials.
    complete(b'\x00' not in raw, 'response_encoding')
    if json_response:
        try:
            raw.decode('utf-8')
        except UnicodeDecodeError as exc:
            # An interrupted UTF-8 character does not hide any ASCII header bytes.
            complete(partial and exc.reason == 'unexpected end of data', 'response_encoding')

    def unescape(match):
        escape = match[0]
        if len(escape) == 6:
            return bytes([int(escape[4:], 16)])
        if len(escape) == 2 and escape[1] in SHORT_ESCAPES:
            return bytes([SHORT_ESCAPES[escape[1]]])
        return b'' if partial else escape

    # Decode only the screening view. Keep the original bytes for retention.
    unescaped = JSON_ESCAPES.sub(unescape, raw)
    for token in (settings.api_key, settings.secret_key):
        secret = token.encode()
        if secret in raw or secret in unescaped or (partial and any(
                raw.endswith(secret[:n]) or unescaped.endswith(secret[:n])
                for n in range(1, min(len(secret), len(raw) + 1)))):
            complete(False, 'credential_echo')


def check_event_notices(raw):
    notices = {b'error', b'provider error', b'stream error', b'dropped', b'dropped message',
               b'dropped messages', b'message dropped', b'messages dropped'}
    for match in re.finditer(rb'(?:\A|[\r\n])event:([^\r\n]*)', raw.removeprefix(b'\xef\xbb\xbf')):
        name = b' '.join(re.findall(rb'[a-z0-9]+', match[1].lower()))
        complete(name not in notices, 'provider_notice')


class Acquisition:
    def __init__(self, request, inputs, guard, journal):
        self.request, self.inputs, self.guard, self.journal = request, inputs, guard, journal
        self.remaining = request['limits']['total_response_bytes']
        self.end = None

    def verify(self, *, starting=False):
        self.inputs.check()
        self.journal.check()
        utc = self.guard.check(starting=starting)
        if self.end is not None:
            complete(time.monotonic() < self.end, 'attempt_deadline')
        return utc

    @asynccontextmanager
    async def transport_scope(self, transport):
        async with asyncio.timeout(self.end - time.monotonic()):
            await transport.__aenter__()
        try:
            yield
        finally:
            try:
                async with asyncio.timeout(self.end - time.monotonic()):
                    await transport.__aexit__(*sys.exc_info())
            except BaseException:
                self.journal.cleanup.append('transport_close_failed')
                raise q.QualificationError('transport_close_failed', 'ERROR') from None

    async def fetch(self, transport, settings, route, deadline):
        complete(self.remaining > 0, 'response_limit')
        index = len(self.journal.records)
        q.require(index < len(ROUTES) and ROUTES[index] == route, 'route_order')
        params = {k: self.request[k] for k in ('since', 'until')} if route == ACTIVITY else {}
        request = httpx.Request('GET', PAPER_URL + route, params=params,
                                headers={'APCA-API-KEY-ID': settings.api_key,
                                         'APCA-API-SECRET-KEY': settings.secret_key,
                                         'Accept-Encoding': 'identity'})
        q.require(request.method == 'GET' and request.url.copy_with(query=None) == httpx.URL(PAPER_URL + route)
                  and request.headers['host'] == httpx.URL(PAPER_URL).host
                  and request.url.query == str(httpx.QueryParams(params)).encode()
                  and list(request.url.params.multi_items()) == list(params.items()), 'request_route')
        name = f'response-{index + 1}.raw'
        record = {'method': 'GET', 'host': PAPER_URL, 'path': route, 'params': params,
                  'body': name, 'status': None, 'complete': False, 'started_at': self.verify(starting=True)}
        self.journal.save(f'dispatch-{index + 1}.json', encoded(record))
        self.journal.records.append(record)
        raw = bytearray()
        source_check(self.request)
        record['sent_at'] = self.verify(starting=True)
        remaining = deadline - time.monotonic()
        complete(remaining > 0, 'response_deadline')
        request.extensions['timeout'] = httpx.Timeout(min(IDLE_SECONDS, remaining)).as_dict()
        response = await transport.handle_async_request(request)
        try:
            record['status'] = response.status_code
            complete(response.status_code == 200, 'http_status')
            complete(response.http_version == 'HTTP/1.1', 'http_version')
            media = 'text/event-stream' if route == ACTIVITY else 'application/json'
            complete(response.headers.get('content-type', '').split(';')[0].strip().lower() == media
                     and response.headers.get('content-encoding', 'identity').lower() == 'identity',
                     'unsupported_response')
            size = response.headers.get('content-length')
            transfer = response.headers.get('transfer-encoding', '').lower()
            if 'transfer-encoding' in response.headers:
                complete(transfer == 'chunked' and size is None, 'ambiguous_framing')
                record['framing'] = 'chunked'
            else:
                complete(size is not None and re.fullmatch('[0-9]{1,20}', size), 'missing_framing')
                record['framing'] = 'length'
                record['declared_bytes'] = int(size)
            limit = min(self.remaining, self.request['limits']['response_bytes'])
            async for chunk in response.stream:
                left = limit - len(raw)
                raw.extend(chunk[:left])
                self.guard.check()
                complete(time.monotonic() < deadline, 'response_deadline')
                complete(len(chunk) <= left, 'response_limit')
            complete(size is None or int(size) == len(raw),
                     'content_length')
            record['ended_at'] = self.guard.check()
        finally:
            try:
                async with asyncio.timeout(deadline - time.monotonic()):
                    await response.aclose()
            except BaseException:
                self.journal.cleanup.append('response_close_failed')
                raise q.QualificationError('response_close_failed', 'ERROR') from None
            else:
                record['closed_at'] = now()
            finally:
                body = bytes(raw)
                if route == ACTIVITY:
                    self.journal.contradiction = contradictions(body, self.request['account'])
                screen(body, settings, 'ended_at' not in record, json_response=route != ACTIVITY)
                retained = self.journal.save(name, body)
                record['retained_bytes'] = len(retained)
        complete(time.monotonic() < deadline, 'response_deadline')
        self.remaining -= len(raw)
        record.update(complete=True, received_at=self.verify())
        return body, retained

    async def collect(self, settings, transport, ledger, orders, history):
        snapshot = ledger['state']['account_snapshot']
        observations = []
        self.end = min(self.guard.deadline, time.monotonic() + ATTEMPT_SECONDS)
        async with self.transport_scope(transport):
            for route in ROUTES:
                deadline = self.end
                if route == ACTIVITY:
                    deadline = min(deadline, time.monotonic() + STREAM_SECONDS)
                async with asyncio.timeout(deadline - time.monotonic()):
                    body, original = await self.fetch(transport, settings, route, deadline)
                record = self.journal.records[-1]
                if route != ACTIVITY:
                    check_observation(route, document(body), snapshot)
                    observations.append(str(self.journal.directory.path / record['body']))
                    continue
                check_event_notices(body)
                parser = SSEParser()
                parser.feed(body, final=True)
                events = [event for event, _ in parser.frames]
                q.require(events == parse_sse(original), 'delivery_readback', 'FAIL')
                distinct = check_history(events, ledger, orders, history)
                capture = {
                    'schema': 'g3-v2-activity-capture', 'version': 1,
                    'account': ledger['account'], 'capture_id': ledger['capture_id'],
                    'request': {k: record[k] for k in ('method', 'host', 'path', 'status', 'params', 'received_at')},
                    'content_type': 'text/event-stream', 'stream_closed': True,
                    'parse_errors': [], 'limit_or_error': None, 'termination': 'normal-finite',
                    'raw_sha256': q.sha(body), 'raw_bytes': len(body), 'decoding_layer': 'HTTP identity entity',
                    'sent_at': record['sent_at'], 'ended_at': record['ended_at'],
                    'delivered_count': len(events), 'distinct_count': distinct,
                    'observation_refs': observations, 'producer_refs': ledger['producer_refs'], 'events': events}
        complete(len(self.journal.records) == len(ROUTES) and len(observations) == 4, 'incomplete_bracket')
        self.verify()
        envelope = encoded(capture)
        screen(envelope, settings, False)
        self.journal.save('activity-sse.json', envelope)


def failure(exc):
    if isinstance(exc, q.QualificationError):
        return exc.status, exc.reason
    if isinstance(exc, (asyncio.CancelledError, KeyboardInterrupt)):
        return 'INCOMPLETE', 'cancelled'
    if isinstance(exc, (TimeoutError, httpx.TimeoutException)):
        return 'INCOMPLETE', 'timeout'
    if isinstance(exc, httpx.HTTPError):
        return 'INCOMPLETE', 'transport'
    if isinstance(exc, FileNotFoundError):
        return 'INCOMPLETE', 'missing_input'
    if isinstance(exc, (ValueError, TypeError, KeyError, AttributeError, ArithmeticError, RecursionError)):
        return 'INCOMPLETE', 'invalid_evidence'
    return 'ERROR', 'acquisition_error'


def failure_details(exc, cleanup):
    pending, seen = [(exc, False)], {}
    while pending:
        error, causal = pending.pop()
        previous = seen.get(id(error))
        # Revisit a cause if another path reaches it as an independent failure.
        if previous is not None and (causal or not previous[1]):
            continue
        seen[id(error)] = (error, causal)
        group = isinstance(error, BaseExceptionGroup)
        cause, context = error.__cause__, error.__context__
        # Translation inside an exception handler often sets both links to the same error.
        if cause is not None and cause is not context:
            pending.append((cause, causal or not group))
        if context is not None:
            context_is_causal = (context is cause and not group) or isinstance(
                error, (asyncio.CancelledError, KeyboardInterrupt))
            pending.append((context, causal or context_is_causal))
        if group:
            pending.extend((member, causal) for member in reversed(error.exceptions))

    failures = []
    for error, causal in seen.values():
        if isinstance(error, BaseExceptionGroup):
            if isinstance(error, q.CleanupFailures):
                cleanup.append('descriptor_cleanup_unconfirmed')
            continue
        item = failure(error)
        if item[1] == 'receipt_cleanup_failed':
            cleanup.append('receipt_cleanup_unconfirmed')
        if causal and item == ('ERROR', 'acquisition_error') and not isinstance(error, q.QualificationError):
            continue
        failures.append(item)
    return failures


def run(argv, *, grant_fd=0, settings_loader=None, transport=None):
    guard = Supervision(grant_fd)
    output = journal = receipt = None
    status, reason, cleanup, secondary = 'REJECTED', 'arguments', [], []
    try:
        with q.arithmetic():
            request, inputs, ledger, history, output = prepare(argv, guard)
            output.create()
            journal = Journal(output)
            journal.save('ledger-selected-readonly.json', encoded(ledger))
            orders = authorized_orders(ledger)
            acquisition = Acquisition(request, inputs, guard, journal)
            source_check(request)
            acquisition.verify(starting=True)
            settings = (settings_loader or process_settings)()
            q.require(settings.mode == 'alpaca' and settings.configured
                      and all(getattr(settings, key) is False for key in q.CONTROLS), 'effective_controls')
            source_check(request)
            acquisition.verify(starting=True)
            inner = transport if transport is not None else httpx.AsyncHTTPTransport(
                verify=True, retries=0, trust_env=False, http1=True, http2=False)
            asyncio.run(acquisition.collect(settings, inner, ledger, orders, history))
            source_check(request)
            acquisition.verify()
            receipt = journal.seal(request, argv[3], guard.launch)
            inputs.check()
            source_check(request)
            guard.check(observe=True)
            output.check_retained_path('receipt.json', output.receipt_id, journal.identities, set(journal.identities))
            status, reason = 'CAPTURED', None
    except (Exception, asyncio.CancelledError, KeyboardInterrupt, BaseExceptionGroup) as exc:
        failures = failure_details(exc, cleanup)
        if journal is not None:
            cleanup.extend(journal.cleanup)
            if journal.contradiction:
                failures.insert(0, ('FAIL', journal.contradiction))
        status, reason = max(failures, key=lambda item: q.PRIORITY[item[0]])
        secondary = list(dict.fromkeys(label for _, label in failures if label != reason))[:8]
        if receipt is not None:
            try:
                output.revoke_after_close('receipt.json', output.receipt_id)
            except (Exception, BaseExceptionGroup) as revoke:
                cleanup.append('receipt_cleanup_unconfirmed')
                secondary = list(dict.fromkeys(secondary + [
                    label for _, label in failure_details(revoke, cleanup) if label != reason]))[:8]
        if journal is not None and output.fd is not None:
            try:
                journal.save('failure.json', encoded({'status': status, 'reason': reason,
                             'request_sha256': argv[3], 'responses': journal.records,
                             'outputs': output.transport_outputs, 'ended_at': now(), 'secondary': secondary,
                             'cleanup': list(dict.fromkeys(cleanup))}))
            except (Exception, q.CleanupFailures):
                cleanup.append('failure_record_unavailable')
    finally:
        if output is not None:
            try:
                output.close_directory()
            except (Exception, q.CleanupFailures):
                cleanup.append('directory_close_failed')
    if cleanup and status == 'CAPTURED':
        status, reason = 'ERROR', 'cleanup'
    return {'schema': 'g3-v2-acquisition-outcome', 'version': 1, 'status': status,
            'exit_code': EXITS[status], 'reason': reason, 'cleanup': list(dict.fromkeys(cleanup)), 'secondary': secondary,
            'request_sha256': getattr(guard, 'request_pin', None),
            'missing_evidence': [reason] if status == 'INCOMPLETE' else [],
            'receipt_sha256': receipt if status == 'CAPTURED' else None, 'g3_accepted': False}


def main():
    result = run(sys.argv[1:])
    print(canonical(result))
    return result['exit_code']


if __name__ == '__main__':
    sys.exit(main())

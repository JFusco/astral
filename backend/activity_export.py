"""Select G3 evidence from a sealed SQLite image. Never open a ledger path."""
from contextlib import closing
import math
import sqlite3
import struct

from . import activity_qualification as q
from .activity_projection import canonical, instant
from .evidence_codec import MAGIC, REFERENCE, unpack_text

REQUIRED_STATE = ('mode', 'account_binding', 'account_snapshot')
JSON_FIELDS = {'payload', 'context', 'request', 'raw'}


def complete(ok, reason):
    q.require(ok, reason, 'INCOMPLETE')


def document(raw):
    value = q.parse(raw)
    canonical(value)  # Reject non-finite values including JSON exponent overflow.
    return value


def check_snapshot(snapshot, account, captured_at):
    identity = snapshot['account']
    q.require(identity['id'] == account and identity['currency'] == 'USD', 'snapshot_identity', 'FAIL')
    complete(instant(snapshot['at']) <= instant(captured_at), 'future_snapshot')
    q.dec(identity['cash'])
    complete(type(snapshot['positions']) is list, 'snapshot_positions')
    q.positions(snapshot)


def declared_type(table, field):
    if table == 'evidence_blobs':
        return 'BLOB'
    if field in ('seq', 'external') or (table == 'observations' and field == 'id'):
        return 'INTEGER'
    return 'REAL' if field == 'deadline' else 'TEXT'


def check_schema(db):
    tables = {r[1]: r for r in db.execute('PRAGMA main.table_list')}
    expected = {'state': ('key', 'value'), **q.TABLES}
    if 'evidence_blobs' in tables:
        expected['evidence_blobs'] = ('sha256', 'payload')
    for name, columns in expected.items():
        table = tables.get(name)
        complete(table and table[2] == 'table' and not table[4], 'snapshot_table')
        info = list(db.execute(f'PRAGMA main.table_xinfo("{name}")'))
        complete(tuple(r[1] for r in info) == columns and not any(r[6] for r in info)
                 and all(r[2].upper() == declared_type(name, r[1]) for r in info)
                 and [r[1] for r in info if r[5]] == [columns[0]], 'snapshot_columns')


class DecodeBudget:
    """Charge every use of a shared blob before expanding it."""
    def __init__(self, limit):
        self.remaining = limit

    def text(self, db, value):
        if isinstance(value, str):
            size = len(value.encode())
        else:
            complete(isinstance(value, bytes), 'encoded_text')
            prefix, size = value, len(value)
            if value.startswith(REFERENCE):
                row = db.execute('SELECT substr(payload,1,?),length(payload) FROM evidence_blobs '
                                 'WHERE sha256=?', (len(MAGIC) + 4, value[len(REFERENCE):])).fetchone()
                complete(row is not None, 'missing_blob')
                prefix, size = row
            complete(isinstance(prefix, bytes), 'invalid_blob')
            if prefix.startswith(MAGIC):
                complete(len(prefix) >= len(MAGIC) + 4, 'truncated_blob')
                size = struct.unpack_from('>I', prefix, len(MAGIC))[0]
        complete(0 <= size <= self.remaining, 'decoded_limit')
        self.remaining -= size
        return unpack_text(value, db)


def selected_state(db, budget):
    keys = REQUIRED_STATE + q.OPTIONAL_STATE
    query = 'SELECT key,value FROM state WHERE key IN (' + ','.join('?' for _ in keys) + ')'
    state = {k: document(budget.text(db, v)) for k, v in db.execute(query, keys)}
    complete(set(REQUIRED_STATE) <= state.keys(), 'required_state')
    checkpoint = state.get('custody_checkpoint', {'seqs': []})
    seqs = checkpoint['seqs']
    complete(type(seqs) is list and all(type(n) is int and n > 0 for n in seqs)
             and len(seqs) == len(set(seqs)), 'checkpoint_sequences')
    return state, set(seqs)


def decoded_row(db, table, row, account, captured_at, budget):
    values = dict(row)
    parsed = {}
    for field, value in values.items():
        if field in JSON_FIELDS:
            text = values[field] = budget.text(db, value)
            parsed[field] = document(text)
            complete(type(parsed[field]) is dict, 'expected_json_object')
        elif field == 'external':
            complete(type(value) is int and value in (0, 1), 'external_flag')
        elif field == 'deadline':
            complete(type(value) in (int, float) and math.isfinite(value) and value >= 0, 'deadline')
        elif field == 'seq' or (field == 'id' and table == 'observations'):
            complete(type(value) is int, 'integer_key')
        else:
            complete(isinstance(value, str), 'text_field')
            if field in ('at', 'created_at', 'updated_at'):
                complete(instant(value) <= instant(captured_at), 'future_row')
    if table == 'events':
        point = parsed['payload']
        complete(values['type'] == 'custody_snapshot' and type(point['working_orders']) is list,
                 'checkpoint_payload')
        check_snapshot(point['snapshot'], account, captured_at)
    elif table == 'observations' and values['outcome'] == 'approved':
        check_snapshot(parsed['context']['snapshot'], account, captured_at)
    return values


def selected_rows(db, seqs, account, captured_at, budget, export_bytes):
    rows, remaining = {}, export_bytes
    for table, columns in q.TABLES.items():
        rows[table] = []
        seen = set()
        # The only selected events are the original checkpoint references.
        if table == 'events':
            stream = (db.execute('SELECT * FROM events WHERE seq=?', (seq,)).fetchone()
                      for seq in sorted(seqs))
        else:
            stream = db.execute(f'SELECT * FROM "{table}" ORDER BY rowid')
        for source in stream:
            complete(source is not None, 'checkpoint_reference_closure')
            row = decoded_row(db, table, source, account, captured_at, budget)
            key = row[columns[0]]
            complete(key not in seen, 'duplicate_key')
            seen.add(key)
            remaining -= len(canonical(row)) + bool(rows[table])  # ASCII JSON plus any comma
            complete(remaining >= 0, 'export_limit')
            rows[table].append(row)
    return rows


def selected_ledger(image, *, account, ledger_id, capture_id, captured_at, producer_refs,
                    decoded_bytes=None, export_bytes=None):
    """Decode only the already pinned bytes. No pathname reopen or Store setup."""
    decoded_bytes = q.DATA_BYTES if decoded_bytes is None else decoded_bytes
    export_bytes = q.DATA_BYTES if export_bytes is None else export_bytes
    complete(image.startswith(b'SQLite format 3\x00') and image[18:20] == b'\x01\x01',
             'sealed_snapshot_required')
    try:
        with closing(sqlite3.connect(':memory:')) as db:
            db.deserialize(image)
            db.row_factory = sqlite3.Row
            db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, q.DATA_BYTES)
            db.execute('PRAGMA trusted_schema=OFF')
            db.execute('PRAGMA temp_store=MEMORY')
            db.execute('PRAGMA query_only=ON')
            db.execute('BEGIN')
            check_schema(db)
            complete([r[0] for r in db.execute('PRAGMA integrity_check(1)')] == ['ok'],
                     'snapshot_integrity')
            budget = DecodeBudget(decoded_bytes)
            state, seqs = selected_state(db, budget)
            q.require(state['mode'] == 'alpaca' and state['account_binding'] == account,
                      'snapshot_binding', 'FAIL')
            check_snapshot(state['account_snapshot'], account, captured_at)
            ledger = {'schema': 'g3-v2-selected-ledger', 'version': 1, 'account': account,
                      'capture_id': capture_id, 'ledger_id': ledger_id, 'captured_at': captured_at,
                      'producer_refs': producer_refs, 'state': state, 'rows': {t: [] for t in q.TABLES},
                      'selection': {k: list(v) for k, v in q.TABLES.items()},
                      'optional_state': {k: k in state for k in q.OPTIONAL_STATE}}
            remaining = export_bytes - len(canonical(ledger))
            complete(remaining >= 0, 'export_limit')
            ledger['rows'] = selected_rows(db, seqs, account, captured_at, budget, remaining)
            return ledger
    except (ValueError, TypeError, AttributeError, KeyError, OverflowError, sqlite3.Error) as exc:
        raise q.QualificationError('snapshot_evidence', 'INCOMPLETE') from exc


def reconcile_handoff(directory, request_raw, receipt_raw, proposed_inputs, *,
                      request_pin, receipt_pin, completion):
    """Compare a proposed consumer inventory with *externally* retained pins.

    This pure check grants no authority. The supervised outcome and approval must
    be independently verified first. The consumer checks the actual files again.
    """
    q.require(q.sha(receipt_raw) == receipt_pin and q.sha(request_raw) == request_pin,
              'handoff_pin', 'FAIL')
    request, receipt = document(request_raw), document(receipt_raw)
    args = request['invocation']['arguments']
    q.require(receipt['request_sha256'] == request_pin and args[-1] == str(directory)
              and request['attempt'] == receipt['attempt'], 'handoff_attempt', 'FAIL')
    # Compare an externally verified supervision record. Never derive it from
    # a producer directory or infer success from the presence of a receipt.
    expected_completion = {'request_sha256': request_pin, 'receipt_sha256': receipt_pin,
                           'launch_sha256': q.digest(receipt['launch']), 'exit_code': 0,
                           'status': 'CAPTURED', 'within_deadline': True, 'reaped': True,
                           'uninterrupted': True, 'cleanup': []}
    complete(canonical(completion) == canonical(expected_completion), 'supervisor_completion')
    proposed = {i['path']: i for i in proposed_inputs}
    q.require(len(proposed) == len(proposed_inputs), 'duplicate_handoff_path')

    def check(path, meta, role='support'):
        expected = {'path': str(path), 'role': role, 'bytes': meta['bytes'], 'sha256': meta['sha256']}
        q.require(canonical(proposed.get(str(path))) == canonical(expected), 'handoff_inventory', 'FAIL')

    check(args[1], {'bytes': len(request_raw), 'sha256': request_pin})
    for role, entry in request['inputs'].items():
        if role != 'snapshot':
            check(entry['path'], entry)
    check(directory / 'receipt.json', {'bytes': len(receipt_raw), 'sha256': receipt_pin})
    roles = {'activity-sse.json': 'capture', 'ledger-selected-readonly.json': 'ledger', 'response-3.raw': 'raw'}
    q.require(roles.keys() <= receipt['outputs'].keys(), 'handoff_outputs', 'FAIL')
    for name, meta in receipt['outputs'].items():
        check(directory / name, meta, roles.get(name, 'support'))

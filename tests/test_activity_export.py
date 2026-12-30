"""Generated SQLite images only. The exporter never receives a path."""
from contextlib import closing
import json
import sqlite3
import struct
import zlib

import pytest

from backend import activity_qualification as q
from backend import activity_export as exporter
from backend.evidence_codec import MAGIC, REFERENCE, reference_text
from backend.store import Store, dumps
from test_activity_qualification import at, synthetic


def image(tmp_path, ledger, change=None):
    # Store only initializes the new fixture, just as the application does.
    source = tmp_path / 'generated.sqlite'
    assert not source.exists()
    with closing(Store(source, 'alpaca')) as store:
        for key, value in ledger['state'].items():
            store.put(key, value)
        store.put('research_review', {'unrelated': True})
        for table, names in q.TABLES.items():
            for entry in ledger['rows'][table]:
                row = dict(entry)
                for name in ('payload', 'request', 'raw', 'context'):
                    if name in row:
                        row[name] = reference_text(store.db, row[name])
                store.db.execute(f'INSERT INTO {table} VALUES ({",".join("?" for _ in names)})',
                                 [row[k] for k in names])
        store.event('unrelated', {'private': 'not part of selection'})
        if change:
            change(store.db)
        path = tmp_path / 'sealed.sqlite'
        with closing(sqlite3.connect(path)) as sealed:
            store.db.backup(sealed)
            assert sealed.execute('PRAGMA journal_mode=DELETE').fetchone() == ('delete',)
    return path.read_bytes()


def export(raw, ledger, **limits):
    return exporter.selected_ledger(raw, **limits, **{k: ledger[k] for k in
                                    ('account', 'capture_id', 'captured_at', 'ledger_id', 'producer_refs')})


def decoded_size(ledger):
    return (sum(len(key.encode()) + len(dumps(value).encode()) for key, value in ledger['state'].items())
            + sum(len(value.encode()) for rows in ledger['rows'].values() for row in rows
                  for value in row.values() if isinstance(value, str)))


def test_full_selection_decodes_exact_text_and_ignores_unreferenced_state_and_events(tmp_path):
    ledger = synthetic()[0]
    ledger['state']['assets'] = None
    ledger['optional_state']['assets'] = True
    ledger['rows']['fills'].reverse()
    ledger['rows']['fills'][0]['payload'] += ' \n '
    ledger['rows']['activities'].append({'id': 'legacy', 'type': 'CFEE', 'at': at(1), 'payload': '{}'})
    checkpoint = json.loads(ledger['rows']['events'][0]['payload'])
    checkpoint['working_orders'] = ['legacy-client']
    ledger['rows']['events'][0]['payload'] = json.dumps(checkpoint, indent=2)
    ledger['rows']['observations'].append({'id': 8, 'at': at(16), 'request': '{}', 'outcome': 'approved',
        'context': json.dumps({'snapshot': ledger['state']['account_snapshot'],
                               'working_orders': [{'client_id': 'working-café'}]}, ensure_ascii=False, indent=2)})
    raw = image(tmp_path, ledger)
    assert export(raw, ledger) == ledger


@pytest.mark.parametrize('damage', [
    'DELETE FROM evidence_blobs',
    "UPDATE evidence_blobs SET payload=x'7b7d'",
    'DELETE FROM events WHERE seq=1',
    "UPDATE events SET type='unrelated' WHERE seq=2",
    'ALTER TABLE orders ADD COLUMN unexpected TEXT',
    'DROP TABLE observations; CREATE TABLE observations(id TEXT PRIMARY KEY,at TEXT,request TEXT,outcome TEXT,context TEXT)',
    'ALTER TABLE observations RENAME TO orig; CREATE VIEW observations AS SELECT * FROM orig',
    "UPDATE fills SET at='2027-01-01T00:00:00Z'",
    "UPDATE orders SET external=3",
    "UPDATE fills SET payload='{\"a\":1,\"a\":2}'",
], ids=['missing-blob', 'changed-blob', 'dangling-checkpoint', 'wrong-event', 'column-drift', 'key-type',
        'view', 'future-fill', 'external-type', 'duplicate-json-key'])
def test_invalid_snapshot_never_produces_a_selection(tmp_path, damage):
    ledger = synthetic()[0]
    raw = image(tmp_path, ledger, lambda db: db.executescript(damage))
    with pytest.raises(q.QualificationError):
        export(raw, ledger)


def test_snapshot_cannot_be_rebound_to_another_account(tmp_path):
    ledger = synthetic()[0]
    raw = image(tmp_path, ledger)
    with pytest.raises(q.QualificationError, match='snapshot_binding'):
        export(raw, {**ledger, 'account': 'a-different-account'})


@pytest.mark.parametrize('table', ['events', 'observations'])
@pytest.mark.parametrize('damage', ['missing', 'wrong-list-type', 'empty-id', 'missing-object-id', 'future-snapshot'])
def test_custody_point_must_be_usable(tmp_path, table, damage):
    ledger = synthetic()[0]
    row = ledger['rows']['events'][0]
    point = json.loads(row['payload'])
    if damage == 'missing':
        del point['working_orders']
    elif damage == 'wrong-list-type':
        point['working_orders'] = {}
    elif damage == 'empty-id':
        point['working_orders'] = ['']
    elif damage == 'missing-object-id':
        point['working_orders'] = [{'id': 'order-id'}]
    else:
        point['snapshot']['at'] = at(1)
    if table == 'events':
        row['payload'] = json.dumps(point)
    else:
        ledger['rows']['observations'].append({'id': 1, 'at': at(0), 'request': '{}',
                                              'outcome': 'approved', 'context': json.dumps(point)})
    with pytest.raises(q.QualificationError, match='custody_point|custody_client_id|future_snapshot'):
        export(image(tmp_path, ledger), ledger)


def test_shared_compressed_blobs_consume_the_decode_budget_on_each_use(tmp_path):
    ledger = synthetic()[0]
    payload = json.dumps({'body': 'x' * 23000})
    ledger['rows']['observations'] = [
        {'id': k, 'at': at(3), 'request': '{}', 'outcome': 'blocked', 'context': payload}
        for k in (1, 2)]
    raw = image(tmp_path, ledger)
    exact = decoded_size(ledger)
    assert export(raw, ledger, decoded_bytes=exact, export_bytes=len(q.canonical(ledger))) == ledger
    with pytest.raises(q.QualificationError, match='decoded_limit'):
        export(raw, ledger, decoded_bytes=exact - 1)


def test_referenced_blob_stored_size_is_checked_before_full_read(tmp_path, monkeypatch):
    ledger = synthetic()[0]
    decoded = ledger['rows']['events'][-1]['payload'].encode()
    key = bytes.fromhex(q.sha(decoded))
    stored = MAGIC + struct.pack('>I', len(decoded)) + zlib.compress(decoded, level=0)
    raw = image(tmp_path, ledger, lambda db: db.execute(
        'UPDATE evidence_blobs SET payload=? WHERE sha256=?', (stored, key)))
    assert len(stored) > len(decoded)
    assert export(raw, ledger, decoded_bytes=decoded_size(ledger) + len(stored) - len(decoded)) == ledger

    unpack_text = exporter.unpack_text
    def check(db_value, db):
        assert db_value != REFERENCE + key, 'oversized referenced blob reached the codec'
        return unpack_text(db_value, db)
    monkeypatch.setattr(exporter, 'unpack_text', check)
    with pytest.raises(q.QualificationError, match='decoded_limit'):
        export(raw, ledger, decoded_bytes=decoded_size(ledger))

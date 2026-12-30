"""New consumer boundaries: synthetic evidence only, never an account fixture."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import subprocess
import sys

import httpx
import pytest

from backend import activity_qualification as q
from backend.config import Settings


def at(second):
    return f'2026-01-01T00:00:{second:02d}+00:00'


def encode(value):
    return json.dumps(value, separators=(',', ':')).encode()


def write(path, value):
    path.write_bytes(value if isinstance(value, bytes) else encode(value))
    path.chmod(0o600)
    return str(path)


def synthetic():
    account = {'id': '00000000-0000-4000-8000-000000000001', 'currency': 'USD', 'created_at': at(0), 'cash': '989'}
    def snapshot(t, qty, cash='989'):
        return {'at': at(t), 'account': {**account, 'cash': cash}, 'positions': [{'symbol': 'BTCUSD', 'qty': qty}], 'clock': {}}
    orders, fills = [], []
    for cid, side, qty, submitted, execution, known, value in [('buy', 'buy', '1', 1, 3, 4, '100'), ('sell', 'sell', '0.9', 10, 11, 12, '90')]:
        raw = {'id': 'o-'+cid, 'client_order_id': cid, 'symbol': 'BTC/USD', 'side': side,
               'status': 'filled', 'submitted_at': at(submitted), 'filled_at': at(execution),
               'filled_qty': qty, 'filled_avg_price': '100'}
        orders.append({'client_id': cid, 'request': json.dumps({'intent': {'strategy_id': 'manual'}}), 'raw': json.dumps(raw),
                       'status': 'filled', 'external': 0, 'deadline': 0.0, 'created_at': at(submitted), 'updated_at': at(known)})
        f = {'client_id': cid, 'source': 'alpaca-cumulative-order-readback', 'symbol': 'BTC/USD', 'side': side,
             'at': at(execution), 'quantity': qty, 'price': '100', 'value': value}
        fills.append({'id': 'fill-'+cid, 'client_id': cid, 'at': at(known), 'payload': json.dumps(f)})
    points = [{'seq': 1, 'at': at(0), 'type': 'custody_snapshot', 'payload': json.dumps({'snapshot': snapshot(0, '0', '0'), 'working_orders': []})},
              {'seq': 2, 'at': at(5), 'type': 'custody_snapshot', 'payload': json.dumps({'snapshot': snapshot(5, '0.9', '900'), 'working_orders': []})}]
    ledger = {'schema': 'g3-v2-selected-ledger', 'version': 1, 'capture_id': 'synthetic-case', 'account': account['id'],
              'ledger_id': 'synthetic-ledger', 'captured_at': at(20), 'selection': {k: list(v) for k, v in q.TABLES.items()}, 'producer_refs': [],
              'state': {'mode': 'alpaca', 'account_binding': account['id'], 'account_snapshot': snapshot(15, '0'),
                        'custody_checkpoint': {'seqs': [1, 2]}},
              'optional_state': {k: k == 'custody_checkpoint' for k in q.OPTIONAL_STATE},
              'rows': {'orders': orders, 'fills': fills, 'activities': [], 'observations': [], 'events': points}}
    def event(ref, kind, t, qty, net, currency='USD', details=None, price='0'):
        return {'ref_id': ref, 'event_id': 'event-'+ref, 'account_id': account['id'], 'activity_type': kind,
                'at': at(t), 'executed_at': at(t), 'status': 'executed', 'qty': qty, 'price': price,
                'net_amount': net, 'currency': currency, 'details': details or {}}
    events = [event('fund', 'JNLC', 0, '0', '1000'),
              event('buy', 'TRD', 3, '1', '-100', details={'order_id': 'o-buy', 'client_order_id': 'buy', 'symbol': 'BTC/USD', 'side': 'buy'}, price='100'),
              event('asset-fee', 'CFEE', 3, '-0.1', '0', 'BTC', {'order_id': 'o-buy', 'parent_id': 'buy'}),
              event('sell', 'TRD', 11, '0.9', '89', details={'order_id': 'o-sell', 'client_order_id': 'sell', 'symbol': 'BTC/USD', 'side': 'sell'}, price='100'),
              event('usd-fee', 'FEE', 11, '0', '-1', details={'order_id': 'o-sell', 'parent_id': 'sell'})]
    mapping = {'version': 1, 'kind': 'reviewed-provider', 'account_id': account['id'], 'known_at': at(25), 'source_files': {},
               'expected_events': {e['ref_id']: q.digest(e) for e in events},
               'trade_contracts': {e['ref_id']: {'sha256': q.digest(e), 'symbol': 'BTC', 'book': 'manual', 'currency': 'USD', 'cash_treatment': 'provider-net'} for e in events if e['activity_type'] == 'TRD'},
               'journal_contracts': {'fund': {'sha256': q.digest(events[0]), 'currency': 'USD'}}, 'fee_associations': []}
    for fee, trade, treatment in [(events[2], events[1], 'asset-debit'), (events[4], events[3], 'included-usd')]:
        mapping['fee_associations'].append({'id': 'association-'+fee['ref_id'], 'fee_ref_id': fee['ref_id'], 'fee_sha256': q.digest(fee),
                                          'trade_ref_id': trade['ref_id'], 'trade_sha256': q.digest(trade), 'order_id': trade['details']['order_id'],
                                          'client_id': trade['details']['client_order_id'], 'symbol': 'BTC', 'book': 'manual', 'treatment': treatment})
    economics = {}
    for e in events:
        ref = e['ref_id']; is_trade = e['activity_type'] == 'TRD'; journal = ref == 'fund'
        cid = None if journal else 'buy' if ref in ('buy', 'asset-fee') else 'sell'
        economics[ref] = {k: e[k] for k in ('qty', 'price', 'net_amount', 'currency')}
        economics[ref].update(symbol=None if journal else 'BTC', book=None if journal else 'manual',
                             client_id=cid, order_id=None if journal else 'o-'+cid,
                             treatment='journal' if journal else 'provider-net' if is_trade else 'asset-debit' if ref == 'asset-fee' else 'included-usd',
                             gross_value=('100' if ref == 'buy' else '90') if is_trade else None,
                             denomination='BTC' if ref == 'asset-fee' else 'USD', evidence_refs=[],
                             equation_evidence={k: {'exactness_evidenced': True, 'evidence_refs': []} for k in ('gross_from_qty_price', 'net_from_gross_and_included_fees')} if is_trade else None)
    custody = [{'client_id': 'buy', 'order_id': 'o-buy', 'symbol': 'BTC', 'book': 'manual', 'quantity': '0.1',
                'linked_confirmed_fee_quantity': '0.1', 'additional_debit_quantity': '0', 'classification': 'confirmed-fee',
                'checkpoints': [{'before': 'checkpoint:1', 'after': 'checkpoint:2', 'before_at': at(0), 'after_at': at(5),
                                 'before_quantity': '0', 'gross_buy_quantity': '1', 'after_quantity': '0.9', 'reduction_quantity': '0.1'}]}]
    return ledger, events, mapping, economics, custody


class Case:
    def __init__(self, root):
        self.root = root.resolve(); self.root.chmod(0o700)
        self.inputs = self.root/'inputs'; self.inputs.mkdir(mode=0o700)
        self.requests = self.root/'requests'; self.requests.mkdir(mode=0o700)
        self.ledger, self.events, self.mapping, self.economics, self.custody = synthetic()
        self.source = q.source_identity()
        self.serial = 0
        self.mutate_expected = lambda e: None

    def prepare(self, operation='replay', receipt=None, *, database_name='database.sqlite', copy_receipt=True):
        self.serial += 1
        support = write(self.inputs/'interpretation.json', {'synthetic': True, 'basis': 'Independent exact fixture equations; no operational claim.'})
        self.ledger['producer_refs'] = [support]
        raw = b''.join(b'data: '+encode(e)+b'\n\n' for e in self.events)
        cap = {'schema': 'g3-v2-activity-capture', 'version': 1, 'capture_id': 'synthetic-case', 'account': self.ledger['account'],
               'request': {'method': 'GET', 'host': q.PAPER_URL, 'path': q.ROUTES[5], 'status': 200,
                           'params': {'since': at(0), 'until': at(16)}, 'received_at': at(18)},
               'content_type': 'text/event-stream', 'stream_closed': True, 'parse_errors': [], 'limit_or_error': None,
               'termination': 'normal-finite', 'raw_sha256': q.sha(raw), 'raw_bytes': len(raw), 'decoding_layer': 'HTTP content-decoded body',
               'sent_at': at(16), 'ended_at': at(17), 'delivered_count': len(self.events), 'distinct_count': len({e['ref_id'] for e in self.events}),
               'observation_refs': [support], 'producer_refs': [support], 'events': self.events}
        paths = {'ledger': write(self.inputs/'ledger-selected-readonly.json', self.ledger), 'capture': write(self.inputs/'activity-sse.json', cap),
                 'raw': write(self.inputs/'activity-sse.raw', raw), 'support': support}
        def entry(role, path):
            b = Path(path).read_bytes()
            return {'role': role, 'path': path, 'sha256': q.sha(b), 'bytes': len(b)}
        self.mapping['source_files'] = {p: q.sha(Path(p).read_bytes()) for p in paths.values()}
        self.mapping['expected_events'] = {e['ref_id']: q.digest(e) for e in self.events}
        for e in self.events:
            if e['ref_id'] in self.mapping['trade_contracts']:
                self.mapping['trade_contracts'][e['ref_id']]['sha256'] = q.digest(e)
        for a in self.mapping['fee_associations']:
            a['fee_sha256'] = self.mapping['expected_events'][a['fee_ref_id']]
            a['trade_sha256'] = self.mapping['expected_events'][a['trade_ref_id']]
        paths['mapping'] = write(self.inputs/'mapping.json', self.mapping)
        economics = deepcopy(self.economics)
        for item in economics.values():
            item['evidence_refs'] = [support]
            for eq in (item['equation_evidence'] or {}).values():
                eq['evidence_refs'] = [support]
        exp = {'schema': 'g3-v2-reviewed-expectations', 'version': 1, 'account': self.ledger['account'], 'environment': 'paper',
               'amendment_sha256': 'a'*64, 'capture_id': 'synthetic-case', 'inputs': [entry(r, p) for r, p in paths.items() if r != 'mapping'],
               'mapping_sha256': q.sha(Path(paths['mapping']).read_bytes()), 'mapping_digest': q.digest(self.mapping), 'source': self.source,
               'evaluator': {'identity': 'Synthetic evaluator', 'method': 'Hand-calculated test schedule', 'sealed_at': at(28),
                             'derivation_refs': [support], 'limitations': ['Synthetic only'], 'independent': True},
               'history': {'since': at(0), 'until': at(16), 'balance_at': at(15), 'knowledge_cutoff': at(30),
                           'created_at': at(0), 'zero_origin': True, 'evidence_refs': [support]},
               'deliveries': [{'event_id': e['event_id'], 'ref_id': e['ref_id'], 'sha256': q.digest(e)} for e in self.events],
               'movements': {e['ref_id']: {'type': e['activity_type'], 'sha256': q.digest(e), 'at': e['at'], 'executed_at': e['executed_at']} for e in self.events},
               'orders': {r['client_id']: q.order_description(r) for r in self.ledger['rows']['orders']}, 'fills': {},
               'economics': economics, 'custody': self.custody,
               'coverage': {'included_usd': ['usd-fee'], 'asset_debit': ['asset-fee'], 'no_second_debit': [support]},
               'closing': {'cash': '989', 'included_fee_usd': '1', 'gross_books': {'BTC': {'manual': '0.1'}},
                           'net_books': {'BTC': {'manual': '0'}}, 'positions': {'BTC': '0'}}}
        for row in self.ledger['rows']['fills']:
            f = json.loads(row['payload'])
            exp['fills'][row['id']] = {k: f[k] for k in ('client_id', 'source', 'at', 'quantity', 'price', 'value')}
            exp['fills'][row['id']].update(row_sha256=q.digest(row), known_at=row['at'], trade_refs=[f['client_id']], evidence_refs=[support])
        self.mutate_expected(exp)
        paths['expectations'] = write(self.inputs/'expectations.json', exp)
        if receipt:
            paths['replay_receipt'] = (write(self.inputs/'accepted-replay.json', Path(receipt).read_bytes())
                                       if copy_receipt else str(receipt))
        output = self.root/f'output-{self.serial}'
        request_path = str(self.requests/f'request-{self.serial}.json')
        args = [operation, '--request-file', request_path, '--request-sha256', '0'*64,
                '--expectations-file', paths['expectations'], '--mapping-file', paths['mapping'], '--ledger-capture', paths['ledger'],
                '--activity-capture', paths['capture'], '--raw-stream', paths['raw'], '--database', str(output/database_name), '--output-dir', str(output)]
        receipt_binding = None
        if receipt:
            receipt_binding = {'path': paths['replay_receipt'], 'sha256': q.sha(Path(paths['replay_receipt']).read_bytes())}
            args += ['--replay-receipt', receipt_binding['path'], '--replay-receipt-sha256', receipt_binding['sha256']]
        now = datetime.now(timezone.utc)
        request = {'schema': 'g3-v2-operation-request', 'version': 1, 'operation': operation, 'attempt': f'synthetic-{self.serial}', 'account': self.ledger['account'],
                   'invocation': {'executable': sys.executable, 'module': 'backend.activity_qualification', 'arguments': q.invocation_arguments(args)},
                   'inputs': [entry(r, p) for r, p in paths.items()], 'source': self.source, 'environment': q.environment(),
                   'destinations': {'database': str(output/database_name), 'output_dir': str(output)}, 'controls': {k: False for k in q.CONTROLS},
                   'limits': {'input_bytes': 4*q.DATA_BYTES, 'response_bytes': q.RAW_BYTES, 'total_response_bytes': q.DATA_BYTES, 'whole_seconds': 60},
                   'start_window': {'not_before': (now-timedelta(minutes=1)).isoformat(), 'before': (now+timedelta(minutes=5)).isoformat()},
                   'supervision': {'request_sha256': 'b'*64, 'method_sha256': 'c'*64, 'stop_procedure': 'Owned synthetic test caller', 'qualified': True},
                   'attestation': {'operator': 'Synthetic operator', 'approved_at': now.isoformat(), 'accepted': True},
                   'replay_receipt': receipt_binding,
                   'compare': {'method': 'GET', 'host': q.PAPER_URL, 'routes': q.ROUTES, 'max_gets': 11, 'credential_mechanism': 'Settings.from_env'} if receipt else None}
        write(Path(request_path), request)
        args[args.index('--request-sha256')+1] = q.sha(Path(request_path).read_bytes())
        return args


@pytest.fixture
def case(tmp_path):
    return Case(tmp_path)


def assert_outcome(out, status, reason=None):
    assert out['status'] == status, out
    assert out['exit_code'] == q.EXIT[status]
    if reason:
        assert out['primary_failure']['reason'] == reason, out


def assert_receipt_matches(out):
    if out['receipt'] is None:
        assert out['receipt_sha256'] is None
        return
    raw = Path(out['receipt']).read_bytes()
    assert q.sha(raw) == out['receipt_sha256']
    body = json.loads(raw)
    for key in ('status', 'cleanup', 'primary_failure', 'secondary_failures', 'missing_evidence'):
        assert body[key] == out[key]


def assert_replay_denied(case, receipt, reason=None):
    calls, settings = [], []

    def settings_loader():
        settings.append('loaded')
        pytest.fail('Settings loaded for a failed replay receipt')

    args = case.prepare('compare', receipt, copy_receipt=False)
    out = q.run(args, settings_loader=settings_loader, transport=httpx.MockTransport(handler_for(case, calls)))
    assert_outcome(out, 'REJECTED', reason or ('invalid_document' if not receipt.stat().st_size else 'accepted_replay_not_pass'))
    assert calls == settings == []


def assert_inventory(out, expected_names):
    path = Path(out['receipt'])
    raw = path.read_bytes()
    assert q.sha(raw) == out['receipt_sha256']
    receipt = json.loads(raw)
    expected = {}
    for name in expected_names:
        data = (path.parent/name).read_bytes()
        expected[name] = {'bytes': len(data), 'sha256': q.sha(data)}
    assert receipt['outputs'] == expected
    return receipt


def before_inventory(monkeypatch, fault):
    original = q.clocks
    count = 0
    def clocks():
        nonlocal count
        count += 1
        if count == 2:
            fault()
        return original()
    monkeypatch.setattr(q, 'clocks', clocks)


def output_path(args):
    return Path(args[args.index('--output-dir')+1])


def add_second_asset_buy(case):
    # Two disjoint buy windows; the later sale closes both net lots.
    order = deepcopy(case.ledger['rows']['orders'][0])
    raw = json.loads(order['raw'])
    raw.update(id='o-buy-2', client_order_id='buy-2', submitted_at=at(6), filled_at=at(8))
    order.update(client_id='buy-2', raw=json.dumps(raw), created_at=at(6), updated_at=at(9))
    case.ledger['rows']['orders'].insert(1, order)
    fill = deepcopy(case.ledger['rows']['fills'][0])
    payload = json.loads(fill['payload']); payload.update(client_id='buy-2', at=at(8))
    fill.update(id='fill-buy-2', client_id='buy-2', at=at(9), payload=json.dumps(payload))
    case.ledger['rows']['fills'].insert(1, fill)
    buy, fee = deepcopy(case.events[1:3])
    buy.update(ref_id='buy-2', event_id='event-buy-2', at=at(8), executed_at=at(8))
    buy['details'].update(order_id='o-buy-2', client_order_id='buy-2')
    fee.update(ref_id='asset-fee-2', event_id='event-asset-fee-2', at=at(8), executed_at=at(8))
    fee['details'].update(order_id='o-buy-2', parent_id='buy-2')
    case.events[3:3] = [buy, fee]
    case.mapping['trade_contracts']['buy-2'] = deepcopy(case.mapping['trade_contracts']['buy'])
    association = deepcopy(case.mapping['fee_associations'][0])
    association.update(id='association-asset-fee-2', fee_ref_id='asset-fee-2', trade_ref_id='buy-2',
                       client_id='buy-2', order_id='o-buy-2')
    case.mapping['fee_associations'].append(association)
    for new, old in [('buy-2', 'buy'), ('asset-fee-2', 'asset-fee')]:
        case.economics[new] = deepcopy(case.economics[old])
        case.economics[new].update(client_id='buy-2', order_id='o-buy-2')
    sell = case.ledger['rows']['orders'][-1]
    raw = json.loads(sell['raw']); raw['filled_qty'] = '1.8'; sell['raw'] = json.dumps(raw)
    fill = case.ledger['rows']['fills'][-1]
    payload = json.loads(fill['payload']); payload.update(quantity='1.8', value='180')
    fill['payload'] = json.dumps(payload)
    case.events[-2].update(qty='1.8', net_amount='179')
    case.economics['sell'].update(qty='1.8', net_amount='179', gross_value='180')
    snapshot = case.ledger['state']['account_snapshot']
    snapshot['account']['cash'] = '979'
    point = deepcopy(snapshot); point.update(at=at(9), positions=[{'symbol': 'BTCUSD', 'qty': '1.8'}])
    point['account']['cash'] = '800'
    case.ledger['rows']['events'].append({'seq': 3, 'at': at(9), 'type': 'custody_snapshot',
                                         'payload': json.dumps({'snapshot': point, 'working_orders': []})})
    case.ledger['state']['custody_checkpoint']['seqs'].append(3)
    reduction = deepcopy(case.custody[0])
    reduction.update(client_id='buy-2', order_id='o-buy-2')
    reduction['checkpoints'][0].update(before='checkpoint:2', after='checkpoint:3', before_at=at(5),
                                       after_at=at(9), before_quantity='0.9', after_quantity='1.8')
    case.custody.append(reduction)
    def closing(exp):
        exp['closing'].update(cash='979', gross_books={'BTC': {'manual': '0.2'}})
    case.mutate_expected = closing


@pytest.mark.parametrize('changed_checkpoint,unexpected_output', [(False, False), (True, False), (False, True), (True, True)])
def test_two_buy_custody_windows_reconcile_each_checkpoint(case, monkeypatch, changed_checkpoint, unexpected_output):
    from backend import inventory
    add_second_asset_buy(case)
    original = inventory.attribute
    def attribute(*args, **kwargs):
        result = original(*args, **kwargs)
        if changed_checkpoint:
            result['custody_reconciliation']['reductions'][1]['checkpoints'][0]['after_quantity'] = '1.7'
        return result
    monkeypatch.setattr(inventory, 'attribute', attribute)
    args = case.prepare()
    if unexpected_output:
        # A dangling target ensures the unexpected entry cannot supply evidence.
        before_inventory(monkeypatch, lambda: (output_path(args)/'extra').symlink_to(case.root/'absent'))
    out = q.run(args)
    receipt = assert_inventory(out, {'database.sqlite'})
    reason = 'custody_checkpoint_quantity' if changed_checkpoint else 'unexpected_output' if unexpected_output else None
    assert_outcome(out, 'FAIL' if reason else 'PASS', reason)
    assert receipt['status'] == out['status']
    assert receipt['primary_failure'] == out['primary_failure']
    assert receipt['secondary_failures'] == out['secondary_failures']
    if changed_checkpoint and unexpected_output:
        assert [item['reason'] for item in receipt['secondary_failures']] == ['unexpected_output']
    if reason is None:
        assert {r['client_id'] for r in receipt['result']['custody']['reductions']} == {'buy', 'buy-2'}
        assert receipt['checks'] == dict.fromkeys(q.CHECKS, 'PASS')


def test_uncovered_asset_fee_cannot_pass_with_an_incomplete_reduction_set(case):
    add_second_asset_buy(case)
    case.ledger['rows']['events'].pop()
    case.ledger['state']['custody_checkpoint']['seqs'].pop()
    case.custody.pop()
    out = q.run(case.prepare())
    assert_outcome(out, 'INCOMPLETE', 'missing_required_custody')
    receipt = json.loads(Path(out['receipt']).read_bytes())
    assert receipt['status'] == 'INCOMPLETE'
    assert receipt['primary_failure']['detail'] == [['buy-2', 'o-buy-2', 'BTC', 'manual']]


def test_complete_evidence_replays_and_reopens_without_second_effect(case, monkeypatch):
    monkeypatch.setattr(Settings, 'from_env', lambda: pytest.fail('Offline must not load credentials'))
    args = case.prepare()
    before = {p: p.read_bytes() for p in case.inputs.iterdir()}
    out = q.run(args)
    assert_outcome(out, 'PASS')
    receipt = assert_inventory(out, {'database.sqlite'})
    assert receipt['outputs']['database.sqlite']['bytes'] > 0
    assert receipt['checks'] == dict.fromkeys(q.CHECKS, 'PASS')
    assert receipt['result']['independent']['cash'] == '989'
    assert receipt['result']['custody']['reductions'][0]['additional_debit_quantity'] == '0.0'
    assert all(p.read_bytes() == b for p, b in before.items())
    assert receipt['cutoff'] == at(30)


@pytest.mark.parametrize('replacement,equation_failure', [('absent', False), ('directory', False),
                                                          ('alias', False), ('directory', True)])
def test_finalization_rejects_displaced_output(case, monkeypatch, replacement, equation_failure):
    if equation_failure:
        case.economics['buy']['gross_value'] = '101'
    args = case.prepare()
    output, moved = output_path(args), case.root/'moved'
    def displace():
        output.rename(moved)
        if replacement == 'directory':
            output.mkdir(mode=0o700)
        elif replacement == 'alias':
            output.symlink_to(moved, target_is_directory=True)
    before_inventory(monkeypatch, displace)
    out = q.run(args)
    assert_outcome(out, 'FAIL', 'execution_equation_mismatch' if equation_failure else 'output_replaced')
    if equation_failure:
        assert [item['reason'] for item in out['secondary_failures']] == ['output_replaced']
    assert out['receipt'] is None and out['receipt_sha256'] is None
    assert not (output/'receipt.json').exists() and not (moved/'receipt.json').exists()
    assert (moved/'database.sqlite').exists() == (not equation_failure)
    if replacement == 'directory':
        assert list(output.iterdir()) == []
    elif replacement == 'absent':
        assert not output.exists()


@pytest.mark.parametrize('fault', ['deleted', 'copied', 'symbolic-link', 'hard-link', 'unexpected-file'])
def test_inventory_rejects_database_loss_aliases_and_extra_files(case, monkeypatch, fault):
    args = case.prepare()
    output = output_path(args)
    database, saved = output/'database.sqlite', case.root/'original.sqlite'
    def change():
        if fault == 'unexpected-file':
            write(output/'extra', b'unexpected')
        else:
            database.rename(saved)
            if fault == 'copied':
                write(database, saved.read_bytes())
            elif fault == 'symbolic-link':
                database.symlink_to(saved)
            elif fault == 'hard-link':
                os.link(saved, database)
    before_inventory(monkeypatch, change)
    out = q.run(args)
    reasons = {'deleted': 'missing_output', 'unexpected-file': 'unexpected_output'}
    assert_outcome(out, 'FAIL', reasons.get(fault, 'database_changed'))
    receipt = assert_inventory(out, {'database.sqlite'} if fault == 'unexpected-file' else set())
    assert receipt['status'] == 'FAIL'


@pytest.mark.parametrize('supported,residual,status', [(True, True, 'FAIL'), (False, True, 'INCOMPLETE'), (False, False, 'INCOMPLETE')])
def test_exactness_evidence_determines_equation_verdict(case, supported, residual, status):
    if residual:
        # Opposing differences leave closing cash unchanged.
        case.events[1]['net_amount'] = '-99'
        case.events[3]['net_amount'] = '88'
        case.economics['buy']['net_amount'] = '-99'
        case.economics['sell']['net_amount'] = '88'
    for item in case.economics.values():
        for eq in (item['equation_evidence'] or {}).values():
            eq['exactness_evidenced'] = supported
    assert_outcome(q.run(case.prepare()), status, 'execution_equation_mismatch' if supported else 'unsupported_rounding_semantics')


def test_supported_failure_survives_an_unsupported_relation(case):
    case.economics['buy']['gross_value'] = '101'
    case.economics['sell']['equation_evidence']['gross_from_qty_price']['exactness_evidenced'] = False
    assert_outcome(q.run(case.prepare()), 'FAIL', 'execution_equation_mismatch')


def test_equation_failure_retains_residuals_when_later_fee_denomination_is_unknown(case):
    case.economics['buy']['gross_value'] = '101'
    case.economics['asset-fee']['denomination'] = None
    out = q.run(case.prepare())
    assert_outcome(out, 'FAIL', 'execution_equation_mismatch')
    assert {(r['ref'], r['relation'], r['residual']) for r in out['primary_failure']['detail']} == {
        ('buy', 'gross_from_qty_price', '1'), ('buy', 'net_from_gross_and_included_fees', '1')}
    assert out['secondary_failures'] == [{'reason': 'fee_denomination_unknown', 'status': 'INCOMPLETE', 'detail': None}]
    receipt = assert_inventory(out, set())
    assert receipt['primary_failure'] == out['primary_failure']
    assert receipt['secondary_failures'] == out['secondary_failures']


@pytest.mark.parametrize('change,reason', [
    (lambda e: e['history'].update(zero_origin=False), 'unsupported_opening'),
    (lambda e: e['coverage'].update(included_usd=[]), 'missing_real_fee_coverage'),
    (lambda e: e['custody'].clear(), 'missing_expected_custody'),
    (lambda e: e['economics']['buy']['evidence_refs'].append('/unapproved/evidence'), 'unapproved_reference'),
])
def test_missing_or_unapproved_evidence_cannot_qualify(case, change, reason):
    case.mutate_expected = change
    out = q.run(case.prepare())
    assert out['status'] != 'PASS'
    assert out['primary_failure']['reason'] == reason


def test_checkpoint_reference_closure_and_column_order(case):
    for rows in case.ledger['rows'].values():
        for i, row in enumerate(rows):
            rows[i] = dict(reversed(list(row.items())))
    assert_outcome(q.run(case.prepare()), 'PASS')
    case.ledger['rows']['events'].pop()
    assert_outcome(q.run(case.prepare()), 'INCOMPLETE', 'checkpoint_reference_closure')


def test_duplicate_checkpoint_sequences_are_rejected(case):
    case.ledger['state']['custody_checkpoint']['seqs'] = [1, 1]
    assert_outcome(q.run(case.prepare()), 'REJECTED', 'checkpoint_sequences')


def test_timestamp_truncation_cannot_change_presubmission_decision(case):
    row = case.ledger['rows']['orders'][0]
    raw = json.loads(row['raw']); raw['submitted_at'] = '2026-01-01T00:00:00.000000001+00:00'
    row['raw'] = json.dumps(raw)
    assert_outcome(q.run(case.prepare()), 'INCOMPLETE', 'unsupported_timestamp_precision')


@pytest.mark.parametrize('value', ['NaN', True, 1, ' 1', '0.'+'1'*51, '1e101'])
def test_noncontract_decimal_never_qualifies(case, value):
    case.economics['buy']['gross_value'] = value
    assert q.run(case.prepare())['status'] != 'PASS'


def test_existing_output_and_tampered_input_denied(case, monkeypatch):
    args = case.prepare()
    Path(args[args.index('--output-dir')+1]).mkdir()
    assert_outcome(q.run(args), 'REJECTED', 'new_destination_required')
    args = case.prepare()
    monkeypatch.setattr('backend.store.Store', lambda *a, **kw: pytest.fail('Store before sealed-input verification'))
    with (case.inputs/'activity-sse.raw').open('ab') as f:
        f.write(b' ')
    assert_outcome(q.run(args), 'FAIL', 'sealed_input_changed')


def test_approved_oversized_input_remains_incomplete(case):
    args = case.prepare()
    path = Path(args[args.index('--request-file')+1])
    request = json.loads(path.read_bytes())
    next(e for e in request['inputs'] if e['role'] == 'raw')['bytes'] = q.RAW_BYTES + 1
    write(path, request)
    args[args.index('--request-sha256')+1] = q.sha(path.read_bytes())
    assert_outcome(q.run(args), 'INCOMPLETE', 'input_budget')


def test_input_growth_during_preservation_blocks_comparison_credentials(case, monkeypatch):
    from backend import activity_validation
    first = q.run(case.prepare()); assert_outcome(first, 'PASS')
    args = case.prepare('compare', first['receipt'])
    original = activity_validation.import_capture
    count = 0
    def import_capture(*a, **kw):
        nonlocal count
        result = original(*a, **kw)
        count += 1
        if count == 2:
            with (case.inputs/'activity-sse.raw').open('ab') as f:
                f.write(b' ')
        return result
    monkeypatch.setattr(activity_validation, 'import_capture', import_capture)
    calls = []
    out = q.run(args, settings_loader=lambda: pytest.fail('Credentials after input growth'),
                transport=httpx.MockTransport(handler_for(case, calls)))
    assert_outcome(out, 'FAIL', 'input_changed')
    assert calls == [] and count == 2


def handler_for(case, calls, change=None):
    def handler(request):
        calls.append((request.method, request.url.path))
        if change:
            override = change(request, len(calls))
            if override:
                return override
        if request.url.path == '/v2/account':
            return httpx.Response(200, json=case.ledger['state']['account_snapshot']['account'])
        if request.url.path == '/v2/positions':
            return httpx.Response(200, json=case.ledger['state']['account_snapshot']['positions'])
        if request.url.path == '/v2/clock':
            return httpx.Response(200, json={})
        if request.url.path == '/v2/orders':
            return httpx.Response(200, json=[json.loads(r['raw']) for r in case.ledger['rows']['orders']])
        return httpx.Response(200, headers={'content-type': 'text/event-stream'}, content=(case.inputs/'activity-sse.raw').read_bytes())
    return handler


def test_comparison_has_eleven_gets_after_full_offline_replay(case):
    first = q.run(case.prepare(database_name='prior.sqlite')); assert_outcome(first, 'PASS')
    assert_inventory(first, {'prior.sqlite'})
    (Path(first['receipt']).parent/'prior.sqlite').unlink()
    args = case.prepare('compare', first['receipt'])
    calls = []
    out = q.run(args, settings_loader=lambda: Settings(api_key='synthetic', secret_key='synthetic'),
                transport=httpx.MockTransport(handler_for(case, calls)))
    assert_outcome(out, 'PASS')
    assert calls == [('GET', route) for route in q.ROUTES]
    dispatch_names = [f'dispatch-{i:02d}.json' for i in range(1, 12)]
    response_names = [f'response-{i:02d}.raw' for i in range(1, 12)]
    receipt = assert_inventory(out, {'database.sqlite', *dispatch_names, *response_names})
    assert len(receipt['transport']) == 11
    for dispatch, response, record in zip(dispatch_names, response_names, receipt['transport']):
        data = json.loads((output_path(args)/dispatch).read_bytes())
        assert data == {**record, 'ended_at': None, 'status': None, 'content_type': None,
                        'content_encoding': None, 'bytes': 0, 'sha256': None, 'complete': False}
        assert record['complete'] and record['body'] == response
        assert receipt['outputs'][response] == {key: record[key] for key in ('bytes', 'sha256')}


@pytest.mark.parametrize('name,remove', [('response-01.raw', True), ('response-01.raw', False), ('dispatch-01.json', False)])
def test_comparison_rejects_missing_or_changed_transport_evidence(case, monkeypatch, name, remove):
    first = q.run(case.prepare()); assert_outcome(first, 'PASS')
    args = case.prepare('compare', first['receipt'])
    artifact = output_path(args)/name
    def change():
        artifact.unlink()
        if not remove:
            write(artifact, b'{}')
    before_inventory(monkeypatch, change)
    calls = []
    out = q.run(args, settings_loader=lambda: Settings(api_key='synthetic', secret_key='synthetic'),
                transport=httpx.MockTransport(handler_for(case, calls)))
    assert_outcome(out, 'FAIL', 'missing_output' if remove else 'output_changed')
    assert calls == [('GET', route) for route in q.ROUTES]
    receipt = json.loads(Path(out['receipt']).read_bytes())
    assert receipt['status'] == 'FAIL' and name not in receipt['outputs']
    assert 'database.sqlite' in receipt['outputs']


@pytest.mark.parametrize('fault', ['removed-directory', 'substituted-directory', 'copied-database'])
def test_output_change_after_replay_blocks_comparison_before_settings(case, monkeypatch, fault):
    first = q.run(case.prepare()); assert_outcome(first, 'PASS')
    args = case.prepare('compare', first['receipt'])
    output, moved = output_path(args), case.root/'moved'
    original = q.replay
    def replay(package, checks):
        result = original(package, checks)
        if fault == 'copied-database':
            package.database.rename(moved)
            write(package.database, moved.read_bytes())
        else:
            output.rename(moved)
            if fault == 'substituted-directory':
                output.mkdir(mode=0o700)
        return result
    monkeypatch.setattr(q, 'replay', replay)
    calls, settings = [], []
    def settings_loader():
        settings.append('loaded')
        pytest.fail('Credentials after output change')
    out = q.run(args, settings_loader=settings_loader, transport=httpx.MockTransport(handler_for(case, calls)))
    assert_outcome(out, 'FAIL', 'database_changed' if fault == 'copied-database' else 'output_replaced')
    assert calls == settings == []
    if fault == 'removed-directory':
        assert not output.exists()
    elif fault == 'substituted-directory':
        assert list(output.iterdir()) == []
    else:
        assert (output/'database.sqlite').read_bytes() == moved.read_bytes()


@pytest.mark.parametrize('get_number', [5, 7])
def test_acquisition_account_contradiction_fails_even_when_collection_is_incomplete(case, get_number):
    first = q.run(case.prepare()); assert_outcome(first, 'PASS')
    account = {**case.ledger['state']['account_snapshot']['account'], 'id': '00000000-0000-4000-8000-000000000002'}
    def change(request, count):
        if count == get_number:
            return httpx.Response(200, json=account)
    calls = []
    out = q.run(case.prepare('compare', first['receipt']),
                settings_loader=lambda: Settings(api_key='synthetic', secret_key='synthetic'),
                transport=httpx.MockTransport(handler_for(case, calls, change)))
    assert_outcome(out, 'FAIL', 'account_mismatch')
    receipt = json.loads(Path(out['receipt']).read_bytes())
    record = receipt['transport'][get_number-1]
    assert record['complete'] and record['status'] == 200
    assert json.loads((Path(out['receipt']).parent/record['body']).read_bytes()) == account


@pytest.mark.parametrize('conflict', ['none', 'revision', 'duplicate', 'account'])
def test_partial_stream_preserves_demonstrated_conflicts_without_inferring_disappearance(case, conflict):
    first = q.run(case.prepare()); assert_outcome(first, 'PASS')
    event = deepcopy(case.events[0])
    events = [event]
    if conflict == 'revision':
        event['net_amount'] = '1001'
    elif conflict == 'duplicate':
        other = deepcopy(event); other.update(event_id='other', net_amount='1001')
        events.append(other)
    elif conflict == 'account':
        event['account_id'] = '00000000-0000-4000-8000-000000000002'
    def change(request, count):
        if count == 6:
            body = b''.join(b'data: '+encode(e)+b'\n\n' for e in events)+b'data: {invalid}\n\n'
            return httpx.Response(200, headers={'content-type': 'text/event-stream'}, content=body)
    calls = []
    out = q.run(case.prepare('compare', first['receipt']),
                settings_loader=lambda: Settings(api_key='synthetic', secret_key='synthetic'),
                transport=httpx.MockTransport(handler_for(case, calls, change)))
    reasons = {'none': ('INCOMPLETE', 'current_acquisition_incomplete'),
               'revision': ('FAIL', 'current_disappearance_or_revision'),
               'duplicate': ('FAIL', 'current_conflict'), 'account': ('FAIL', 'account_mismatch')}
    assert_outcome(out, *reasons[conflict])
    assert len(calls) <= 8


def test_failed_offline_phase_never_loads_credentials_or_calls_transport(case):
    first = q.run(case.prepare()); assert_outcome(first, 'PASS')
    case.mutate_expected = lambda e: e['closing'].update(cash='988')
    calls = []
    out = q.run(case.prepare('compare', first['receipt']), settings_loader=lambda: pytest.fail('credentials before valid offline replay'),
                transport=httpx.MockTransport(handler_for(case, calls)))
    assert out['status'] != 'PASS' and calls == []


@pytest.mark.parametrize('attack', ['orders-cap', 'cash', 'new-history', 'redirect'])
def test_current_evidence_failures_stop_comparison(case, attack):
    first = q.run(case.prepare()); assert_outcome(first, 'PASS')
    def change(request, count):
        if attack == 'orders-cap' and count == 4:
            return httpx.Response(200, json=[{}]*500)
        if attack == 'cash' and count == 1:
            return httpx.Response(200, json={**case.ledger['state']['account_snapshot']['account'], 'cash': '988'})
        if attack == 'redirect' and count == 1:
            return httpx.Response(302, headers={'location': 'https://example.com/'})
        if attack == 'new-history' and count == 6:
            e = deepcopy(case.events[0]); e.update(ref_id='new', event_id='new')
            return httpx.Response(200, headers={'content-type': 'text/event-stream'}, content=(case.inputs/'activity-sse.raw').read_bytes()+b'data: '+encode(e)+b'\n\n')
    calls = []
    out = q.run(case.prepare('compare', first['receipt']), settings_loader=lambda: Settings(api_key='synthetic', secret_key='synthetic'),
                transport=httpx.MockTransport(handler_for(case, calls, change)))
    assert out['status'] != 'PASS'
    assert len(calls) <= 8 and all(m == 'GET' for m, _ in calls)


def test_cli_argument_failure_emits_one_machine_readable_outcome():
    proc = subprocess.run([sys.executable, '-m', 'backend.activity_qualification', 'replay'], capture_output=True, text=True)
    assert proc.returncode == 2
    assert json.loads(proc.stdout)['primary_failure']['reason'] == 'arguments'
    assert proc.stderr == ''


@pytest.mark.parametrize('status,reason', [('FAIL', 'execution_equation_mismatch'),
                                          ('INCOMPLETE', 'unsupported_rounding_semantics')])
def test_receipt_storage_failure_preserves_established_reason(case, monkeypatch, status, reason):
    if status == 'FAIL':
        case.economics['buy']['gross_value'] = '101'
    else:
        case.economics['buy']['equation_evidence']['gross_from_qty_price']['exactness_evidenced'] = False
    original = os.open
    def fail_receipt(path, flags, *args, **kwargs):
        if path == 'receipt.json' and flags & os.O_EXCL:
            raise OSError('synthetic write failure')
        return original(path, flags, *args, **kwargs)
    monkeypatch.setattr(os, 'open', fail_receipt)
    out = q.run(case.prepare())
    assert_outcome(out, status, reason)
    assert out['receipt'] is None and out['receipt_sha256'] is None
    assert out['secondary_failures'][0]['reason'] == 'unexpected_failure'
    assert out['missing_evidence'] == ([reason] if status == 'INCOMPLETE' else [])


@pytest.mark.parametrize('fault,reason', [
    ('sync', 'unexpected_failure'), ('sync-and-unlink', 'unexpected_failure'), ('sync-and-truncate', 'unexpected_failure'),
    ('directory', 'output_replaced'),
    ('database-removed', 'output_inventory_changed'), ('database-copied', 'output_changed'),
    ('extra-file', 'output_inventory_changed'), ('receipt-removed', 'receipt_changed'),
    ('receipt-replaced', 'receipt_changed'), ('receipt-edited', 'receipt_changed'),
    ('cleanup-race', 'unexpected_failure'), ('after-readback', 'receipt_changed'),
    ('writer-close', 'unexpected_failure'), ('descriptor-close', 'unexpected_failure'),
    ('receipt-replaced-and-writer-close', 'receipt_changed'),
])
def test_receipt_publication_failure_cleans_only_owned_receipt(case, monkeypatch, fault, reason):
    args = case.prepare()
    output, moved = output_path(args), case.root/'moved'
    receipt, database = output/'receipt.json', output/'database.sqlite'
    saved_receipt = (case.requests if fault == 'after-readback' else output)/'original-receipt'
    sync, unlink = os.fsync, os.unlink
    injected, writers, races, closed = [], [], [], []
    def fsync(fd):
        if not receipt.exists() or injected:
            return sync(fd)
        assert os.fstat(fd).st_ino == receipt.stat().st_ino
        assert json.loads(receipt.read_bytes())['status'] == 'PASS'
        injected.append(fault)
        writers.append(fd)
        if fault.startswith('sync') or fault == 'cleanup-race':
            raise OSError('synthetic receipt sync failure')
        sync(fd)
        if fault == 'directory':
            output.rename(moved)
            output.mkdir(mode=0o700)
        elif fault == 'database-removed':
            database.unlink()
        elif fault == 'database-copied':
            database.rename(moved)
            write(database, moved.read_bytes())
        elif fault == 'extra-file':
            write(output/'extra', b'extra')
        elif fault == 'receipt-removed':
            receipt.unlink()
        elif fault in ('receipt-replaced', 'receipt-replaced-and-writer-close'):
            receipt.unlink()
            write(receipt, b'foreign receipt')
        elif fault == 'receipt-edited':
            write(receipt, b'changed receipt')
    def fail_unlink(path, *args, **kwargs):
        if path == 'receipt.json' and fault == 'sync-and-unlink':
            raise PermissionError('synthetic receipt removal failure')
        return unlink(path, *args, **kwargs)

    rename = os.rename
    def cleanup_race(src, dst, **kwargs):
        if src == 'receipt.json':
            assert not receipt.read_bytes()
            assert os.path.samestat(os.fstat(writers[0]), receipt.stat())
            receipt.rename(saved_receipt)
            write(receipt, b'foreign receipt')
            races.append('removal')
        return rename(src, dst, **kwargs)

    read_bytes, truncate = q.read_bytes, os.ftruncate
    def replace_after_readback(path, *args, **kwargs):
        result = read_bytes(path, *args, **kwargs)
        if path == 'receipt.json':
            receipt.rename(saved_receipt)
            write(receipt, b'foreign receipt')
            races.append('readback')
        return result

    def truncate_original(fd, size):
        assert fd == writers[0] and os.path.samestat(os.fstat(fd), saved_receipt.stat())
        races.append('owned descriptor')
        return truncate(fd, size)

    def fail_truncate(fd, size):
        assert fd == writers[0]
        races.append('truncate failure')
        raise OSError('synthetic receipt truncation failure')

    real_close = os.close
    def fail_descriptor_close(fd):
        real_close(fd)
        if not closed and writers == [fd]:
            closed.append(fd)
            raise OSError('synthetic receipt descriptor close failure')

    monkeypatch.setattr(os, 'fsync', fsync)
    monkeypatch.setattr(os, 'unlink', fail_unlink)
    if fault == 'cleanup-race':
        monkeypatch.setattr(os, 'rename', cleanup_race)
    if fault == 'after-readback':
        monkeypatch.setattr(q, 'read_bytes', replace_after_readback)
        monkeypatch.setattr(os, 'ftruncate', truncate_original)
    if fault == 'sync-and-truncate':
        monkeypatch.setattr(os, 'ftruncate', fail_truncate)
    if fault == 'descriptor-close':
        monkeypatch.setattr(os, 'close', fail_descriptor_close)
    if fault.endswith('writer-close'):
        fail_file_close(monkeypatch, receipt, 'wb', closed)
    out = q.run(args)
    assert injected == [fault]
    assert_outcome(out, 'ERROR' if reason == 'unexpected_failure' else 'FAIL', reason)
    assert out['receipt'] is None and out['receipt_sha256'] is None
    if fault == 'sync-and-unlink':
        assert [item['reason'] for item in out['secondary_failures']] == ['receipt_cleanup_failed']
        assert out['cleanup'] == 'unknown'
        assert receipt.exists()
        assert receipt.read_bytes() == b''
        assert_replay_denied(case, receipt, 'private_regular_single_link_required')
        copy = output/'copied-invalid-receipt'
        write(copy, receipt.read_bytes())
        assert_replay_denied(case, copy, 'invalid_document')
    elif fault in ('receipt-replaced', 'receipt-replaced-and-writer-close', 'after-readback', 'cleanup-race'):
        assert receipt.read_bytes() == b'foreign receipt'
    else:
        assert not receipt.exists() and not (moved/'receipt.json').exists()
    if fault == 'directory':
        assert (moved/'database.sqlite').is_file() and list(output.iterdir()) == []
    if fault == 'cleanup-race':
        assert races == ['removal']
        assert saved_receipt.read_bytes() == b''
        assert_replay_denied(case, saved_receipt)
    if fault == 'after-readback':
        assert races == ['readback', 'owned descriptor']
        assert saved_receipt.read_bytes() == b''
    if fault == 'sync-and-truncate':
        assert races == ['truncate failure']
        assert [item['reason'] for item in out['secondary_failures']] == ['receipt_cleanup_failed']
        assert out['cleanup'] == 'unknown'
    if fault.endswith(('writer-close', 'descriptor-close')):
        assert len(closed) == 1 and out['cleanup'] == 'unknown'
        assert out['secondary_failures'] == ([CLOSE_ERROR] if fault.startswith('receipt-replaced') else [])


CLOSE_ERROR = {'reason': 'unexpected_failure', 'status': 'ERROR', 'detail': 'OSError'}


def fail_file_close(monkeypatch, path, mode, closed):
    fdopen = os.fdopen

    class FailClose:
        def __init__(self, file):
            self.file = file

        def __getattr__(self, attr):
            return getattr(self.file, attr)

        def close(self):
            fd = self.file.fileno()
            self.file.close()
            closed.append(fd)
            raise OSError('synthetic file close failure')

    def open_file(fd, file_mode, *args, **kwargs):
        file = fdopen(fd, file_mode, *args, **kwargs)
        if file_mode == mode and path.exists() and os.path.samestat(os.fstat(fd), path.stat()):
            return FailClose(file)
        return file

    monkeypatch.setattr(os, 'fdopen', open_file)


def test_inventory_reader_close_failure_is_retained_in_outcome_and_receipt(case, monkeypatch):
    args = case.prepare()
    closed = []
    fail_file_close(monkeypatch, output_path(args)/'database.sqlite', 'rb', closed)
    out = q.run(args)
    assert_outcome(out, 'ERROR', 'unexpected_failure')
    assert out['cleanup'] == 'unknown' and len(closed) == 1
    assert_inventory(out, set())
    assert_receipt_matches(out)


def observe_bound_closes(monkeypatch, output, after_close):
    real_open, real_close = os.open, os.close
    opened, active, closed = set(), {}, []

    def open_file(path, flags, *args, **kwargs):
        fd = real_open(path, flags, *args, **kwargs)
        if path == output.name and flags & os.O_DIRECTORY:
            label = 'directory'
        elif path == 'database.sqlite' and flags & os.O_EXCL:
            label = 'database'
        else:
            return fd
        if label not in opened:
            opened.add(label)
            active[fd] = label
        return fd

    def close(fd):
        label = active.pop(fd, None)
        real_close(fd)
        if label is not None:
            closed.append(label)
            after_close(label)

    monkeypatch.setattr(os, 'open', open_file)
    monkeypatch.setattr(os, 'close', close)
    return closed


@pytest.mark.parametrize('scenario,failed_closes', [
    ('replay', ('database',)), ('replay', ('directory',)), ('replay', ('database', 'directory')),
    ('compare', ('database',)), ('compare', ('directory',)),
    ('cash', ('database',)), ('cash', ('directory',)),
    ('inventory', ('database',)), ('inventory', ('directory',)),
    ('equation', ('directory',)),
])
def test_bound_close_faults_preserve_outcome_and_receipt(case, monkeypatch, scenario, failed_closes):
    calls, settings = [], []
    if scenario in ('compare', 'cash'):
        first = q.run(case.prepare())
        assert_outcome(first, 'PASS')
        args = case.prepare('compare', first['receipt'])
    else:
        if scenario == 'equation':
            case.economics['buy']['gross_value'] = '101'
        args = case.prepare()
    output = output_path(args)
    receipt = output/'receipt.json'
    if scenario == 'inventory':
        before_inventory(monkeypatch, lambda: write(output/'extra', b'unexpected'))

    def after_close(label):
        if label in failed_closes:
            raise OSError(f'synthetic {label} close failure')

    def settings_loader():
        settings.append('loaded')
        return Settings(api_key='synthetic', secret_key='synthetic')

    def change(request, count):
        if scenario == 'cash' and count == 1:
            account = case.ledger['state']['account_snapshot']['account']
            return httpx.Response(200, json={**account, 'cash': '988'})

    closed = observe_bound_closes(monkeypatch, output, after_close)
    out = q.run(args, settings_loader=settings_loader,
                transport=httpx.MockTransport(handler_for(case, calls, change)))
    assert closed == (['directory'] if scenario == 'equation' else ['database', 'directory'])
    assert (output/'database.sqlite').exists() == (scenario != 'equation')
    routes = {'compare': q.ROUTES, 'cash': q.ROUTES[:3]}
    assert calls == [('GET', route) for route in routes.get(scenario, [])]
    assert settings == (['loaded'] if scenario in routes else [])
    reasons = {'cash': 'cash_mismatch', 'inventory': 'unexpected_output', 'equation': 'execution_equation_mismatch'}
    assert_outcome(out, 'FAIL' if scenario in reasons else 'ERROR', reasons.get(scenario, 'unexpected_failure'))
    assert out['cleanup'] == 'unknown'
    assert out['secondary_failures'] == [CLOSE_ERROR] * (len(failed_closes) - (scenario not in reasons))
    assert (out['receipt'] is not None) == ('directory' not in failed_closes)
    assert_receipt_matches(out)
    if receipt.exists():
        assert out['receipt'] == str(receipt)
        if scenario not in routes:
            assert_replay_denied(case, receipt)


@pytest.mark.parametrize('target,replacement,close_fails,prior_failure', [
    ('database', 'directory', False, False),
    ('directory', 'directory', False, False),
    ('directory', 'database', False, False),
    ('directory', 'receipt', False, False),
    ('directory', 'receipt', True, False),
    ('directory', 'directory', True, False),
    ('directory', 'directory', False, True),
])
def test_bound_close_rejects_replaced_destination_or_evidence(case, monkeypatch, target, replacement,
                                                            close_fails, prior_failure):
    if prior_failure:
        case.economics['buy']['gross_value'] = '101'
    args = case.prepare()
    output = output_path(args)
    moved = case.root/'moved'
    moved.mkdir(mode=0o700)
    foreign = output/('foreign' if replacement == 'directory' else
                      'database.sqlite' if replacement == 'database' else 'receipt.json')
    changed = []

    def after_close(label):
        if label != target:
            return
        if replacement == 'directory':
            moved.rmdir()
            output.rename(moved)
            output.mkdir(mode=0o700)
        else:
            foreign.rename(moved/foreign.name)
        write(foreign, b'foreign bytes')
        changed.append(replacement)
        if close_fails:
            raise OSError('synthetic close failure after replacement')

    closed = observe_bound_closes(monkeypatch, output, after_close)
    out = q.run(args)
    assert changed == [replacement]
    assert closed == (['directory'] if prior_failure else ['database', 'directory'])
    reasons = {'directory': 'output_replaced', 'database': 'output_changed', 'receipt': 'receipt_changed'}
    reason = 'execution_equation_mismatch' if prior_failure else (
        'unexpected_failure' if close_fails else reasons[replacement])
    assert_outcome(out, 'ERROR' if close_fails else 'FAIL', reason)
    if prior_failure:
        assert out['secondary_failures'][0]['reason'] == 'output_replaced'
    if close_fails:
        assert out['cleanup'] == 'unknown'
    assert out['receipt'] is None and out['receipt_sha256'] is None
    assert foreign.read_bytes() == b'foreign bytes'
    if replacement == 'directory':
        assert list(output.iterdir()) == [foreign]
    else:
        assert (moved/foreign.name).is_file()
    owned_receipt = (output if replacement == 'database' else moved)/'receipt.json'
    if owned_receipt.exists():
        assert owned_receipt.read_bytes() == b''
        assert_replay_denied(case, owned_receipt)


@pytest.mark.parametrize('failure', ['intermediate', 'parent'])
def test_last_publication_walk_releases_each_descriptor_on_close_failure(case, monkeypatch, failure):
    args = case.prepare()
    output = output_path(args)
    target = (case.root.parent if failure == 'intermediate' else case.root).stat()
    closed = observe_bound_closes(monkeypatch, output, lambda label: None)
    real_open, real_close = os.open, os.close
    active, faulted, duplicates = set(), [], []
    walking = False

    def open_file(path, flags, *args, **kwargs):
        nonlocal walking
        fd = real_open(path, flags, *args, **kwargs)
        if closed and closed[-1] == 'directory' and path == '/' and not faulted:
            walking = True
        if walking:
            active.add(fd)
        return fd

    def close(fd):
        nonlocal walking
        selected = fd in active and os.path.samestat(os.fstat(fd), target)
        active.discard(fd)
        try:
            real_close(fd)
        except OSError:
            duplicates.append(fd)
            raise
        if selected:
            faulted.append(fd)
            walking = False
            raise OSError('synthetic directory walk close failure')

    monkeypatch.setattr(os, 'open', open_file)
    monkeypatch.setattr(os, 'close', close)
    out = q.run(args)
    assert len(faulted) == 1 and not active and not duplicates
    assert_outcome(out, 'ERROR', 'unexpected_failure')
    assert out['cleanup'] == 'unknown'
    assert out['receipt'] is None and out['receipt_sha256'] is None
    assert not (output/'receipt.json').exists()


def test_create_parent_close_failure_reports_started_cleanup(case, monkeypatch):
    args = case.prepare()
    output = output_path(args)
    closed = observe_bound_closes(monkeypatch, output, lambda label: None)
    parent = case.root.stat()
    real_close = os.close
    faulted = []

    def close(fd):
        selected = output.is_dir() and not faulted and os.path.samestat(os.fstat(fd), parent)
        real_close(fd)
        if selected:
            faulted.append(fd)
            raise OSError('synthetic creation parent close failure')

    monkeypatch.setattr(os, 'close', close)
    out = q.run(args)
    assert len(faulted) == 1 and closed == ['directory'] and output.is_dir()
    assert_outcome(out, 'ERROR', 'unexpected_failure')
    assert out['cleanup'] == 'unknown'
    assert_receipt_matches(out)


@pytest.mark.parametrize('prior_failure', [False, True])
def test_final_input_parent_close_releases_input_and_preserves_primary(case, monkeypatch, prior_failure):
    if prior_failure:
        case.economics['buy']['equation_evidence']['gross_from_qty_price']['exactness_evidenced'] = False
    args = case.prepare()
    request = Path(args[args.index('--request-file')+1])
    preserve, real_open, real_close = q.Package.preserve, os.open, os.close
    passes = 0
    opening_final_input = False
    parent_fd = input_fd = None
    closed = []

    def preserve_inputs(package):
        nonlocal passes, opening_final_input
        passes += 1
        opening_final_input = passes == (1 if prior_failure else 2)
        return preserve(package)

    def open_file(path, flags, *args, **kwargs):
        nonlocal parent_fd, input_fd
        fd = real_open(path, flags, *args, **kwargs)
        if opening_final_input and path == request.name:
            parent_fd, input_fd = kwargs['dir_fd'], fd
        return fd

    def close(fd):
        nonlocal opening_final_input
        if opening_final_input and fd == parent_fd:
            assert os.path.samestat(os.fstat(input_fd), request.stat())
            real_close(fd)
            closed.append('parent')
            raise OSError('synthetic input parent close failure')
        if opening_final_input and fd == input_fd:
            closed.append('input')
            opening_final_input = False
        real_close(fd)

    monkeypatch.setattr(q.Package, 'preserve', preserve_inputs)
    monkeypatch.setattr(os, 'open', open_file)
    monkeypatch.setattr(os, 'close', close)
    out = q.run(args)
    assert closed == ['parent', 'input']
    assert_outcome(out, 'INCOMPLETE' if prior_failure else 'ERROR',
                   'unsupported_rounding_semantics' if prior_failure else 'unexpected_failure')
    assert out['cleanup'] == 'unknown'
    assert out['secondary_failures'] == ([CLOSE_ERROR] if prior_failure else [])
    assert_receipt_matches(out)


def test_replay_mismatch_survives_store_close_failure(case, monkeypatch):
    from backend import inventory
    from backend.store import Store
    original_attribute, original_close = inventory.attribute, Store.close
    closed = []
    def attribute(*args, **kwargs):
        result = original_attribute(*args, **kwargs)
        result['custody_reconciliation']['reductions'][0]['checkpoints'][0]['after_quantity'] = '0.8'
        return result
    def close(store):
        closed.append(store.path if hasattr(store, 'path') else 'store')
        original_close(store)
        raise OSError('synthetic close failure')
    monkeypatch.setattr(inventory, 'attribute', attribute)
    monkeypatch.setattr(Store, 'close', close)
    out = q.run(case.prepare())
    assert_outcome(out, 'FAIL', 'custody_checkpoint_quantity')
    assert len(closed) == 1 and out['cleanup'] == 'unknown'
    assert out['secondary_failures'] == [{'reason': 'unexpected_failure', 'status': 'ERROR', 'detail': 'OSError'}]
    receipt = json.loads(Path(out['receipt']).read_bytes())
    assert receipt['cleanup'] == 'unknown' and receipt['secondary_failures'] == out['secondary_failures']


@pytest.mark.parametrize('store_close_fails', [False, True])
def test_comparison_mismatch_survives_transport_close_and_still_closes_store(case, monkeypatch, store_close_fails):
    from backend.store import Store
    first = q.run(case.prepare()); assert_outcome(first, 'PASS')
    closed, calls = [], []
    original_close = Store.close
    def close(store):
        closed.append('store')
        original_close(store)
        if store_close_fails and len(closed) == 4:
            raise OSError('synthetic store close failure')
    def change(request, count):
        if count == 1:
            return httpx.Response(200, json={**case.ledger['state']['account_snapshot']['account'], 'cash': '988'})
    class Transport(httpx.MockTransport):
        async def aclose(self):
            closed.append('transport')
            await super().aclose()
            raise OSError('synthetic transport close failure')
    monkeypatch.setattr(Store, 'close', close)
    out = q.run(case.prepare('compare', first['receipt']),
                settings_loader=lambda: Settings(api_key='synthetic', secret_key='synthetic'),
                transport=Transport(handler_for(case, calls, change)))
    assert_outcome(out, 'FAIL', 'cash_mismatch')
    assert closed == ['store', 'store', 'transport', 'store']
    assert out['cleanup'] == 'unknown'
    assert len(out['secondary_failures']) == 1 + store_close_fails
    assert all(e == {'reason': 'unexpected_failure', 'status': 'ERROR', 'detail': 'OSError'} for e in out['secondary_failures'])
    receipt = json.loads(Path(out['receipt']).read_bytes())
    assert receipt['cleanup'] == 'unknown' and receipt['primary_failure']['reason'] == 'cash_mismatch'


@pytest.mark.parametrize('close_fails', [False, True])
def test_recorder_setup_failure_still_closes_comparison_store(case, monkeypatch, close_fails):
    from backend.store import Store
    first = q.run(case.prepare()); assert_outcome(first, 'PASS')
    original = Store.close
    events, calls = [], []
    def setup(*args):
        events.append('recorder')
        raise RuntimeError('synthetic recorder setup failure')
    def close(store):
        original(store)
        events.append('closed')
        if close_fails and events == ['closed', 'closed', 'recorder', 'closed']:
            raise OSError('synthetic store close failure')
    monkeypatch.setattr(q, 'RecordingTransport', setup)
    monkeypatch.setattr(Store, 'close', close)
    out = q.run(case.prepare('compare', first['receipt']),
                settings_loader=lambda: Settings(api_key='synthetic', secret_key='synthetic'),
                transport=httpx.MockTransport(handler_for(case, calls)))
    assert_outcome(out, 'ERROR', 'unexpected_failure')
    assert out['primary_failure']['detail'] == 'RuntimeError'
    assert events == ['closed', 'closed', 'recorder', 'closed'] and calls == []
    failures = [{'reason': 'unexpected_failure', 'status': 'ERROR', 'detail': 'OSError'}] if close_fails else []
    assert out['secondary_failures'] == failures
    receipt = assert_inventory(out, {'database.sqlite'})
    assert receipt['cleanup'] == out['cleanup']
    if close_fails:
        assert out['cleanup'] == 'unknown'
    assert {file.name for file in Path(out['receipt']).parent.iterdir()} == {'database.sqlite', 'receipt.json'}


@pytest.mark.parametrize('link', ['symbolic', 'hard'])
def test_linked_inputs_are_denied_before_store_creation(case, link):
    args = case.prepare()
    path = case.inputs/'activity-sse.raw'
    saved = case.inputs/'unapproved.raw'
    path.rename(saved)
    if link == 'symbolic':
        path.symlink_to(saved)
    else:
        os.link(saved, path)
    out = q.run(args)
    assert out['status'] != 'PASS'
    assert not Path(args[args.index('--database')+1]).exists()


def test_ambiguous_custody_and_missing_window_do_not_pass(case):
    # A late checkpoint cannot cover the complete buy interval.
    point = json.loads(case.ledger['rows']['events'][0]['payload'])
    point['working_orders'] = ['buy']
    case.ledger['rows']['events'][0]['payload'] = json.dumps(point)
    assert_outcome(q.run(case.prepare()), 'FAIL', 'custody_membership')


def test_host_clock_cannot_change_historical_inventory(case, monkeypatch):
    monkeypatch.setattr('backend.inventory.utcnow', lambda: '2099-01-01T00:00:00+00:00')
    assert_outcome(q.run(case.prepare()), 'PASS')


def test_evidence_known_after_cutoff_is_incomplete(case):
    case.ledger['rows']['fills'][0]['at'] = at(31)
    assert_outcome(q.run(case.prepare()), 'INCOMPLETE', 'post_cutoff_evidence')


def test_inexact_multiplication_cannot_round_into_a_pass(case):
    for e in case.events:
        if e['ref_id'] == 'buy':
            e.update(qty='1.'+'1'*48, price='1.'+'1'*48)
    case.economics['buy'].update(qty='1.'+'1'*48, price='1.'+'1'*48)
    assert_outcome(q.run(case.prepare()), 'INCOMPLETE', 'unsupported_arithmetic')


@pytest.mark.parametrize('fault', ['omitted-check', 'empty-outputs', 'invalid-name', 'invalid-size', 'invalid-digest'])
def test_invalid_replay_receipt_blocks_all_credential_and_network_work(case, fault):
    first = q.run(case.prepare()); assert_outcome(first, 'PASS')
    prior = Path(first['receipt']); doc = json.loads(prior.read_bytes())
    entry = doc['outputs']['database.sqlite']
    if fault == 'omitted-check':
        del doc['checks']['custody']
    elif fault == 'empty-outputs':
        doc['outputs'] = {}
    elif fault == 'invalid-name':
        doc['outputs'] = {'../database.sqlite': entry}
    elif fault == 'invalid-size':
        entry['bytes'] = True
    elif fault == 'invalid-digest':
        entry['sha256'] = 'invalid'
    write(prior, doc)
    calls, settings = [], []
    def settings_loader():
        settings.append('loaded')
        pytest.fail('Credentials after invalid prior receipt')
    out = q.run(case.prepare('compare', str(prior)), settings_loader=settings_loader,
                transport=httpx.MockTransport(handler_for(case, calls)))
    reason = 'accepted_replay_not_pass' if fault == 'omitted-check' else 'accepted_replay_outputs'
    assert_outcome(out, 'REJECTED', reason)
    assert calls == settings == []


@pytest.mark.parametrize('fault', ['response-storage', 'directory-during-get'])
def test_response_retention_failure_prevents_another_dispatch(case, monkeypatch, fault):
    first = q.run(case.prepare()); assert_outcome(first, 'PASS')
    args = case.prepare('compare', first['receipt'])
    output, moved = output_path(args), case.root/'moved'
    original = q.os.open
    def storage_failure(path, flags, *args, **kwargs):
        if str(path).endswith('response-01.raw'):
            raise OSError('synthetic storage error')
        return original(path, flags, *args, **kwargs)
    if fault == 'response-storage':
        monkeypatch.setattr(q.os, 'open', storage_failure)
    def change(request, count):
        if fault == 'directory-during-get' and count == 1:
            output.rename(moved)
            output.mkdir(mode=0o700)
    calls = []
    out = q.run(args, settings_loader=lambda: Settings(api_key='synthetic', secret_key='synthetic'),
                transport=httpx.MockTransport(handler_for(case, calls, change)))
    assert out['status'] != 'PASS'
    assert calls == [('GET', '/v2/account')]
    if fault == 'directory-during-get':
        assert_outcome(out, 'FAIL', 'output_replaced')
        assert out['receipt'] is None and out['receipt_sha256'] is None
        assert list(output.iterdir()) == []
        assert (moved/'database.sqlite').is_file() and (moved/'dispatch-01.json').is_file()
        assert not list(moved.glob('response-*')) and not (moved/'receipt.json').exists()


def test_enabled_order_control_is_rejected_without_dispatch(case):
    first = q.run(case.prepare()); assert_outcome(first, 'PASS')
    calls = []
    out = q.run(case.prepare('compare', first['receipt']),
                settings_loader=lambda: Settings(api_key='synthetic', secret_key='synthetic', enable_orders=True),
                transport=httpx.MockTransport(handler_for(case, calls)))
    assert_outcome(out, 'REJECTED', 'effective_controls')
    assert calls == []


def test_final_clock_failure_does_not_replace_equation_failure(case, monkeypatch):
    case.economics['buy']['gross_value'] = '101'
    original = q.clocks
    count = 0
    def clock():
        nonlocal count
        count += 1
        if count == 2:
            raise OSError('synthetic clock failure')
        return original()
    monkeypatch.setattr(q, 'clocks', clock)
    out = q.run(case.prepare())
    assert_outcome(out, 'FAIL', 'execution_equation_mismatch')
    assert out['secondary_failures'][0]['reason'] == 'unexpected_failure'


def test_exact_checkpoint_values_allow_equivalent_serialization(case):
    checkpoint = case.custody[0]['checkpoints'][0]
    checkpoint['before_at'] = checkpoint['before_at'].replace('+00:00', 'Z')
    checkpoint['reduction_quantity'] = '0.10'
    assert_outcome(q.run(case.prepare()), 'PASS')


def test_reopen_failure_after_accepted_receipt_still_prevents_credentials(case, monkeypatch):
    from backend import activity_validation
    first = q.run(case.prepare()); assert_outcome(first, 'PASS')
    original = activity_validation.import_capture
    count = 0
    def fail_reopen(*args, **kwargs):
        nonlocal count
        count += 1
        if count == 2:
            raise OSError('synthetic reopen persistence failure')
        return original(*args, **kwargs)
    monkeypatch.setattr(activity_validation, 'import_capture', fail_reopen)
    settings, calls = [], []

    def settings_loader():
        settings.append('loaded')
        pytest.fail('Credentials after failed reopen')

    out = q.run(case.prepare('compare', first['receipt']), settings_loader=settings_loader,
                transport=httpx.MockTransport(handler_for(case, calls)))
    assert_outcome(out, 'ERROR', 'unexpected_failure')
    assert count == 2 and settings == calls == []


def test_numeric_json_checkpoint_quantity_is_rejected(case):
    row = case.ledger['rows']['events'][0]
    point = json.loads(row['payload'])
    point['snapshot']['positions'][0]['qty'] = 0
    row['payload'] = json.dumps(point)
    assert_outcome(q.run(case.prepare()), 'REJECTED', 'decimal_schema')

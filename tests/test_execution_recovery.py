"""Exercise the public drill across process loss, receipt gaps and cancel races."""
from dataclasses import asdict, replace
from decimal import Decimal as D
from hashlib import sha256
import json
import os
import subprocess
import sys

import pytest

from backend.engines.execution.recovery_drill import recover, rehearse


@pytest.fixture(scope='module')
def whole():
    return rehearse()


@pytest.fixture(scope='module')
def cancellation():
    return rehearse(through='exit_cancel')


def test_unknown_cancel_is_supervised_across_a_cold_process(cancellation, whole):
    # Only the serialized journal and separately retained checkpoint cross this boundary.
    code = """
from backend.engines.execution.recovery import Checkpoint
from backend.engines.execution.recovery_drill import recover
import json, sys
restored = recover(sys.stdin.buffer.read(), Checkpoint(**json.loads(sys.argv[1])),
                   through='entry_blocked')
sys.stdout.buffer.write(restored.journal)
"""
    result = subprocess.run(
        [sys.executable, '-B', '-c', code, json.dumps(asdict(cancellation.checkpoint))],
        input=cancellation.journal, stdout=subprocess.PIPE, check=True, timeout=60,
        env={**os.environ, 'PYTHONHASHSEED': '71'})
    assert result.stdout == whole.journal
    resumed = recover(cancellation.journal, cancellation.checkpoint, through='cancel_unknown')
    before = cancellation.current
    after = resumed.current
    assert before.phase == after.phase == 'cancel_pending'
    assert before.order_id == after.order_id and before.balance.working == D('0.04')
    assert after.balance.shares == after.balance.working == D('0.02')
    assert after.balance.reserved == D('0.06') and after.balance.supervised
    assert after.balance.accounted_shares == D('0.06')
    assert after.balance.pending_shares == D('-0.04')
    assert after.halted and resumed.authority == 'none'


@pytest.mark.parametrize('cut', [
    'entry_halt', 'fill_outstanding', 'conflicting_custody', 'exit_race',
    'exit_terminal', 'race_report', 'residual', 'exit_filled', 'flat',
])
def test_restart_stops_at_witness_then_continues_without_reissuing_orders(cut, whole):
    prior = rehearse(through=cut)
    assert recover(prior.journal, prior.checkpoint) == prior
    continued = recover(prior.journal, prior.checkpoint, through='entry_blocked')
    assert continued == whole
    assert all(row.halted for row in continued.observations[prior.checkpoint.count - 1:])
    assert continued.authority == 'none'


def test_unconfirmed_purchase_and_newer_conflict_keep_the_full_reservation(whole):
    rows = {r.step:r for r in whole.observations}
    for name in ('entry_unconfirmed', 'fill_outstanding'):
        pending = rows[name].balance
        assert pending.shares == pending.pending_shares == pending.reserved == D('0.06')
        assert pending.accounted_shares == 0 and pending.accounted_cash == D(10000)
    first, duplicate = rows['entry_report'], rows['duplicate_report']
    assert first.deliveries == duplicate.deliveries and len(first.deliveries) == 3
    assert first.fees == duplicate.fees == D('0.00119988')
    assert first.balance.accounted_cash == duplicate.balance.accounted_cash == D('9993.99940012')
    conflict, old, fresh = (rows[n] for n in ('conflicting_custody', 'stale_custody', 'entry_settled'))
    assert old.observed_at < conflict.observed_at < fresh.observed_at
    assert old.balance.at > conflict.balance.at and old.result == 'Settlement observation regressed'
    assert old.balance.reserved == conflict.balance.reserved == D('0.06')
    assert not old.confirmed and len(fresh.confirmed) == 1
    assert fresh.balance.reserved == 0 and fresh.balance.supervised


def test_late_fill_and_exit_receipts_do_not_release_or_sell_the_position_twice(whole):
    rows = {r.step:r for r in whole.observations}
    for name in ('exit_terminal', 'race_report', 'first_report'):
        row = rows[name]
        assert row.balance.reserved == D('0.06') and not row.balance.working
        assert row.balance.supervised and len(row.confirmed) == 1
    residual = rows['residual']
    new = rows['residual_reserved']
    assert residual.balance.supervised and residual.balance.reserved == 0
    assert residual.balance.shares == residual.balance.accounted_shares == D('0.02')
    assert new.order_id != residual.order_id and new.balance.reserved == D('0.02')
    assert new.side == 'sell' and new.halted
    sent = [r for r in whole.observations if r.phase == 'working' and r.step.endswith('_sent')]
    assert [r.side for r in sent] == ['buy', 'sell', 'sell']
    assert len({r.order_id for r in sent}) == 3
    assert all(r.balance.shares >= 0 for r in whole.observations)
    for name in ('exit_matched', 'exit_filled', 'exit_report'):
        assert rows[name].balance.supervised and rows[name].balance.shares == 0
    flat = rows['flat']
    assert not flat.balance.supervised and flat.balance.shares == flat.balance.accounted_shares == 0
    assert len(set(flat.confirmed)) == len(flat.confirmed) == 4
    assert len(set(flat.deliveries)) == len(flat.deliveries) == 9
    # One purchase at 99.99 and three sale deltas at 104.40. Both sides pay 2 bps.
    assert flat.fees == D('0.00245268')
    assert flat.balance.accounted_cash == flat.balance.cash == D('10000.26214732')
    assert whole.current.halted and whole.current.result == 'Entries halted or unknown'
    assert whole.current.balance.reserved == 0 and whole.current.order_id == new.order_id


@pytest.mark.parametrize('damage', ['lost', 'duplicate', 'reordered', 'changed', 'extra'])
def test_recovery_rejects_damage_even_if_an_inconsistent_witness_is_recalculated(cancellation, damage):
    lines = cancellation.journal.splitlines(keepends=True)
    if damage == 'lost':
        lines.pop(3)
    elif damage == 'duplicate':
        lines.insert(4, lines[3])
    elif damage == 'reordered':
        lines[3], lines[4] = lines[4], lines[3]
    elif damage == 'changed':
        lines[3] = lines[3].replace(b'entry_halt', b'entry_open')
    else:
        lines.append(b'{}\n')
    broken = b''.join(lines)
    changed = replace(cancellation.checkpoint, digest=sha256(broken).hexdigest(), count=len(lines))
    for expected in (cancellation.checkpoint, changed):
        with pytest.raises(ValueError):
            recover(broken, expected, through='entry_blocked')


def test_missing_halt_unrelated_checkpoint_and_rewind_do_not_enable_continuation(cancellation):
    early = rehearse(through='entry_sent')
    with pytest.raises(ValueError):
        recover(early.journal, early.checkpoint)
    for expected in (None, early.checkpoint, replace(cancellation.checkpoint, count=True),
                     replace(cancellation.checkpoint, step='residual')):
        with pytest.raises(ValueError):
            recover(cancellation.journal, expected)
    for end in ('entry_halt', 'unknown_step'):
        with pytest.raises(ValueError):
            recover(cancellation.journal, cancellation.checkpoint, through=end)

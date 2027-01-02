"""Operator decisions and stopping behavior for the orders-disabled rehearsal."""
from dataclasses import replace
from decimal import Decimal as D
from io import StringIO
import socket
import sqlite3

import pytest

from backend.broker import AlpacaPaper, Simulator
from backend.engines.execution import recovery_drill
from backend.engines.execution.recovery import record
from backend.engines.reporting.rehearsal import main

WORDS = ('start', 'exit', 'cancel', 'wait', 'reconcile', 'review', 'confirm', 'verify')
STEPS = ('entry_settled', 'exit_partial', 'exit_cancel', 'cancel_unknown',
         'residual', 'exit_filled', 'exit_report', 'entry_blocked')


def test_whole_rehearsal_finishes_only_after_fees_custody_and_veto(monkeypatch, capsys):
    def forbidden(*args, **kwargs):
        pytest.fail('Connected access or an order path was attempted')

    monkeypatch.setattr(socket.socket, 'connect', forbidden)
    monkeypatch.setattr(AlpacaPaper, '__init__', forbidden)
    monkeypatch.setattr(Simulator, 'submit', forbidden)
    monkeypatch.setattr(Simulator, 'cancel', forbidden)
    monkeypatch.setattr('sys.stdin', StringIO('\n'.join(WORDS) + '\n'))
    assert main([]) == 0
    output = capsys.readouterr().out
    assert 'P17 remains blocked' in output and 'Orders remain disabled' in output
    assert 'Pending -0.04 shares / 4.1751648 USD' in output
    assert 'Accounting 0 shares / 10000.26214732 USD' in output
    assert 'Posted trading fees 0.00245268 USD' in output
    assert 'Flat and reconciled. The next entry was blocked.' in output


@pytest.fixture(scope='module')
def history():
    return recovery_drill.rehearse().observations


@pytest.fixture
def pauses(history, monkeypatch):
    # Reuse the same immutable observations to test many operator choices cheaply.
    # Any advance, even without visible output, is observable at this boundary.
    seen = []

    def advance(*args, through):
        seen.append(through)
        return record(iter(history), through, journal=b'', expected=None)

    monkeypatch.setattr(recovery_drill, 'rehearse', advance)
    monkeypatch.setattr(recovery_drill, 'recover', advance)
    return seen


@pytest.mark.parametrize('position,response,expected', [
    (0, 'stop', 'Stopped before simulation'),
    (1, '', 'Buy reconciled'),
    (2, 'verify', 'Partial sale'),
    (3, 'cancel', 'Cancel pending'),  # Never accept the previous response twice.
    (4, EOFError(), 'Cancel unresolved'),
    (5, 'stop', 'Residual position'),
    (6, KeyboardInterrupt(), 'Venue shows zero'),
    (7, 'stop', 'Amounts agree'),
    pytest.param(1, UnicodeDecodeError('utf-8', b'\xff', 0, 1, 'invalid start byte'),
                 'Buy reconciled', id='undecodable-input-after-start'),
])
def test_refusal_keeps_the_last_exposure_without_advancing(position, response, expected,
                                                          pauses, monkeypatch, capsys):
    choices = iter((*WORDS[:position], response))

    def answer(prompt):
        value = next(choices)
        if isinstance(value, BaseException):
            raise value
        return value

    monkeypatch.setattr('builtins.input', answer)
    assert main([]) == 1
    assert pauses == list(STEPS[:position])
    output = capsys.readouterr().out
    assert expected in output and 'rehearsal complete' not in output
    if position:
        assert 'Supervision still required' in output
    if position in (6, 7):
        assert 'Reserved 0.02 shares' in output and 'Flat and reconciled' not in output


@pytest.mark.parametrize('stdin_state', ['detached', 'closed'])
def test_unavailable_stdin_stops_before_simulation(stdin_state, pauses, monkeypatch, capsys):
    stdin = None
    if stdin_state == 'closed':
        stdin = StringIO()
        stdin.close()
    monkeypatch.setattr('sys.stdin', stdin)

    assert main([]) == 1
    assert pauses == []
    output = capsys.readouterr().out
    assert 'Stopped before simulation.' in output
    assert 'rehearsal complete' not in output


def test_sqlite_replay_failure_retains_supervision(pauses, monkeypatch, capsys):
    advance = recovery_drill.recover

    def recover(*args, through):
        if through == 'exit_cancel':
            pauses.append(through)
            raise sqlite3.OperationalError('disk I/O error')
        return advance(*args, through=through)

    monkeypatch.setattr(recovery_drill, 'recover', recover)
    monkeypatch.setattr('sys.stdin', StringIO('\n'.join(WORDS) + '\n'))

    assert main([]) == 2
    assert pauses == list(STEPS[:3])
    output = capsys.readouterr().out
    assert 'State unknown. Stop and retain supervision.' in output
    assert 'Cancel pending.' not in output
    assert '[wait]' not in output
    assert 'rehearsal complete' not in output


@pytest.mark.parametrize('step,damage', [
    ('cancel_unknown', 'pending sign'),
    ('residual', 'duplicate receipt'),
    ('residual', 'missing fee'),
    ('exit_filled', 'lost reservation'),
    ('exit_report', 'halt lifted'),
    ('entry_blocked', 'matching but wrong cash'),
    ('entry_blocked', 'incorrect fee'),
    ('entry_blocked', 'missing veto'),
    ('entry_blocked', 'truncated journal'),
])
def test_contradictions_stop_at_the_affected_checkpoint(step, damage, pauses, monkeypatch, capsys):
    advance = recovery_drill.recover

    def corrupt(*args, through):
        report = advance(*args, through=through)
        if through != step:
            return report
        row = report.current
        b = row.balance
        if damage == 'truncated journal':
            return replace(report, journal=report.journal[:-1])
        changed = {
            'pending sign': dict(balance=replace(b, pending_shares=-b.pending_shares)),
            'duplicate receipt': dict(deliveries=row.deliveries[:-1] + (row.deliveries[0],)),
            'missing fee': dict(fees=None),
            'lost reservation': dict(balance=replace(b, reserved=D(0))),
            'halt lifted': dict(halted=False),
            'matching but wrong cash': dict(balance=replace(b, cash=D(10000), accounted_cash=D(10000))),
            'incorrect fee': dict(fees=row.fees + D('.00000001')),
            'missing veto': dict(result='Buy candidate'),
        }[damage]
        # A newly consistent journal cannot substitute for the independent ticket.
        rows = (*report.observations[:-1], replace(row, **changed))
        return record(iter(rows), step, journal=b'', expected=None)

    monkeypatch.setattr(recovery_drill, 'recover', corrupt)
    monkeypatch.setattr('sys.stdin', StringIO('\n'.join(WORDS) + '\n'))
    assert main([]) == 2
    assert pauses == list(STEPS[:STEPS.index(step)+1])
    output = capsys.readouterr().out
    assert 'State unknown' in output and 'rehearsal complete' not in output

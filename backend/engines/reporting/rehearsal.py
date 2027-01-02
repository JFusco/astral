"""P19. Walk an operator through the fixed SPY rehearsal with orders disabled."""
import argparse
from dataclasses import dataclass
from decimal import Context, Decimal as D, localcontext

from backend.engines.execution import recovery_drill
from backend.engines.execution.recovery import Report, record


# Independent check figures for the invented ticket, at successive fills.
# Start with $10,000. Buy .06 at 99.99, then sell three .02 lots at 104.40.
# Each side pays 2 bps. Compare posted fees only when a receipt arrives.
@dataclass(frozen=True)
class _Book:
    shares: D
    cash: D
    fees: D


_BUY = _Book(D('.06'), D('9993.99940012'), D('.00119988'))
_PARTIAL = _Book(D('.04'), D('9996.08698252'), D('.00161748'))
_RESIDUAL = _Book(D('.02'), D('9998.17456492'), D('.00203508'))
_FLAT = _Book(D('0'), D('10000.26214732'), D('.00245268'))


@dataclass(frozen=True)
class _Stage:
    word: str
    action: str
    step: str
    phase: str
    venue: _Book
    posted: _Book
    working: D
    reserved: D
    confirmed: int
    guidance: str


_STAGES = (
    _Stage('start', 'Simulate the buy and halt new entries', 'entry_settled', 'reconciled',
           _BUY, _BUY, D(0), D(0), 1, 'Buy reconciled. Review the held position for an exit.'),
    _Stage('exit', 'Simulate the first exit attempt', 'exit_partial', 'working',
           _PARTIAL, _BUY, D('.04'), D('.06'), 1, 'Partial sale. Keep the reservation.'),
    _Stage('cancel', 'Simulate a cancellation request', 'exit_cancel', 'cancel_pending',
           _PARTIAL, _BUY, D('.04'), D('.06'), 1, 'Cancel pending. Wait for terminal evidence.'),
    _Stage('wait', 'Observe the late fill and missing acknowledgment', 'cancel_unknown',
           'cancel_pending', _RESIDUAL, _BUY, D('.02'), D('.06'), 1,
           'Cancel unresolved. Do not retry. Await both reports and fresh custody.'),
    _Stage('reconcile', 'Check the cancellation and both sale receipts', 'residual',
           'reconciled', _RESIDUAL, _RESIDUAL, D(0), D(0), 3,
           'Residual position. Require a fresh Strategy and Risk review.'),
    _Stage('review', 'Recheck and simulate an exit for the residual only', 'exit_filled',
           'terminal', _FLAT, _RESIDUAL, D(0), D('.02'), 3,
           'Venue shows zero. Await the final fill and fee receipt.'),
    _Stage('confirm', 'Receive the final report', 'exit_report', 'terminal',
           _FLAT, _FLAT, D(0), D('.02'), 3,
           'Amounts agree. Keep the reservation until fresh custody reconciles.'),
    _Stage('verify', 'Check custody and the next entry veto', 'entry_blocked', 'reconciled',
           _FLAT, _FLAT, D(0), D(0), 4, 'Flat and reconciled. The next entry was blocked.'),
)


def _retained(ids, prior, count):
    return (type(ids) is tuple and len(ids) == count and ids[:len(prior)] == prior
            and all(type(value) is str and value.strip() for value in ids)
            and len(set(ids)) == count)


def _check(stage: _Stage, report: Report, previous: Report | None):
    """Compare the new pause with the ticket before displaying or advancing it."""
    if (type(report) is not Report or report.version != 'synthetic-recovery-v1'
            or report.authority != 'none' or report.checkpoint.step != stage.step
            or record(iter(report.observations), stage.step, journal=report.journal,
                      expected=report.checkpoint) != report):
        raise ValueError('Inconsistent rehearsal record')
    if previous and not report.journal.startswith(previous.journal):
        raise ValueError('History changed')

    rows = report.observations
    halt = next(i for i, r in enumerate(rows) if r.step == 'entry_halt')
    if not all(r.halted is True for r in rows[halt:]):
        raise ValueError('Entry halt lost')
    row = report.current
    balance = row.balance
    actual = (balance.shares, balance.cash, balance.accounted_shares, balance.accounted_cash,
              balance.pending_shares, balance.pending_cash, balance.working, balance.reserved,
              row.fees)
    venue, posted = stage.venue, stage.posted
    with localcontext(Context(prec=60)):
        expected = (venue.shares, venue.cash, posted.shares, posted.cash,
                    venue.shares - posted.shares, venue.cash - posted.cash,
                    stage.working, stage.reserved, posted.fees)
    if any(type(v) is not D or not v.is_finite() for v in actual) or actual != expected:
        raise ValueError('Unexpected cash, fees or exposure')

    # A posted fill and its fee precede release of the final reservation.
    posted_count = stage.confirmed + (1 if stage.step == 'exit_report' else 0)
    if (row.phase != stage.phase or balance.event != stage.step
            or not _retained(row.confirmed, previous.current.confirmed if previous else (),
                             stage.confirmed)
            or not _retained(row.deliveries, previous.current.deliveries if previous else ('opening',),
                             1 + 2 * posted_count)):
        raise ValueError('Unexplained execution or receipt')
    if stage.step == 'entry_blocked' and (balance.supervised or row.result != 'Entries halted or unknown'):
        raise ValueError('Unverified final stop')


def _display(report, stage):
    row = report.current
    b = row.balance
    heading = 'Supervision required' if b.supervised else 'Reconciled'
    print(f'\n{b.at:%H:%M:%S} UTC · {heading} · Entries halted')
    print(f'Venue {b.shares:f} shares / {b.cash:f} USD · '
          f'Accounting {b.accounted_shares:f} shares / {b.accounted_cash:f} USD')
    print(f'Pending {b.pending_shares:f} shares / {b.pending_cash:f} USD · '
          f'Working {b.working:f} · Reserved {b.reserved:f} shares')
    print(f'Posted trading fees {row.fees:f} USD · {stage.guidance}')


def main(argv=None):
    argparse.ArgumentParser(description=__doc__, allow_abbrev=False).parse_args(argv)
    print('Synthetic SPY rehearsal · Orders disabled · No trading authority')
    print('P17 remains blocked. Connected reads and share units are unverified.')
    print('Opening cash 10000 USD · No shares · Type only the requested word or stop.')
    report = None
    for stage in _STAGES:
        try:
            answer = input(f'{stage.action} [{stage.word}] or stop > ')
        except (EOFError, KeyboardInterrupt, OSError):
            answer = ''
        if answer != stage.word:
            print('\nStopped. Supervision still required.' if report else '\nStopped before simulation.')
            return 1
        try:
            if report is None:
                current = recovery_drill.rehearse(through=stage.step)
            else:
                current = recovery_drill.recover(report.journal, report.checkpoint, through=stage.step)
            _check(stage, current, report)
        except (KeyboardInterrupt, ValueError, TypeError, ArithmeticError, AttributeError,
                LookupError, StopIteration, OSError):
            print('\nState unknown. Stop and retain supervision. Do not retry an order.')
            return 2
        _display(current, stage)
        report = current
    print('Synthetic rehearsal complete. Orders remain disabled. Connected checks still required.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

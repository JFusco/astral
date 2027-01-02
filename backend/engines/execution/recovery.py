"""Bounded journal for the fixed P18 synthetic drill. No service persistence."""
from collections.abc import Iterator
from dataclasses import asdict, dataclass
from datetime import datetime
from decimal import Decimal
from hashlib import sha256
import json

from backend.engines.execution.venue import Balance

VERSION = 'synthetic-recovery-v1'


@dataclass(frozen=True, slots=True)
class Observation:
    """One named fixture input and its effect, including refusals and clock ticks."""
    step: str
    halted: bool
    phase: str
    order_id: str
    side: str
    limit: Decimal
    result: str
    balance: Balance
    confirmed: tuple[str, ...]
    deliveries: tuple[str, ...]
    fees: Decimal
    observed_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class Checkpoint:
    """Retain separately from the journal. Only the caller can establish freshness."""
    step: str
    count: int
    digest: str


@dataclass(frozen=True, slots=True)
class Report:
    observations: tuple[Observation, ...]
    journal: bytes
    checkpoint: Checkpoint
    version: str = VERSION
    authority: str = 'none'

    @property
    def current(self):
        return self.observations[-1]


def _record(index, row):
    data = (VERSION, index, asdict(row))
    return json.dumps(data, sort_keys=True, separators=(',', ':'), default=str).encode() + b'\n'


def _checkpoint(rows, journal):
    return Checkpoint(rows[-1].step, len(rows), sha256(journal).hexdigest())


def record(events: Iterator[Observation], through: str, *,
           journal: bytes, expected: Checkpoint | None) -> Report:
    """Verify a deterministic prefix before allowing any further simulated steps.

    The fixed fixture defines each input by name. Never interpret journal bytes as
    commands, deserialize objects or expose a partially reconstructed writer.
    """
    if type(through) is not str or type(journal) is not bytes:
        raise ValueError('Invalid drill input')
    if expected is None:
        if journal:
            raise ValueError('Missing independent checkpoint')
        count = 0
    else:
        if (type(expected) is not Checkpoint or type(expected.count) is not int
                or type(expected.step) is not str or type(expected.digest) is not str
                or not 0 < expected.count <= 64 or not 0 < len(journal) <= 256 * 1024
                or journal.count(b'\n') != expected.count
                or sha256(journal).hexdigest() != expected.digest):
            raise ValueError('Journal does not match checkpoint')
        count = expected.count

    rows, encoded = [], bytearray()
    for index, row in enumerate(events, 1):
        rows.append(row)
        encoded.extend(_record(index, row))
        if index <= count and not journal.startswith(encoded):
            raise ValueError('Recovery diverged from recorded history')
        if index == count and (encoded != journal or row.step != expected.step or not row.halted):
            raise ValueError('Expected a complete halted checkpoint')
        if row.step == through:
            if index < count:
                raise ValueError('Cannot rewind a checkpoint')
            return Report(tuple(rows), bytes(encoded), _checkpoint(rows, encoded))
    raise ValueError('Unknown or incomplete recovery step')

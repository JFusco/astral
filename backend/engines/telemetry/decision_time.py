"""Local replay timings. Never sent to Strategy, Risk or the business clock."""
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from time import perf_counter_ns


@dataclass(frozen=True, slots=True)
class Sample:
    stage: str
    cutoff: datetime
    elapsed_ns: int


@contextmanager
def measure(samples, stage, cutoff):
    if samples is None:
        yield
        return
    start = perf_counter_ns()
    yield
    samples.append(Sample(stage, cutoff, perf_counter_ns() - start))

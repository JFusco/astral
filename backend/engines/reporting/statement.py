"""Read one invented book at successive cutoffs. Accounting owns all amounts."""
from dataclasses import dataclass
from datetime import datetime, timedelta

from backend.engines.accounting import expenses, statement, trades
from backend.engines.health import observations as health

VERSION = 'synthetic-reporting-v1'


@dataclass(frozen=True, slots=True, kw_only=True)
class Evidence:
    scope: statement.StatementScope
    deliveries: tuple[trades.Delivery, ...]
    rows: tuple[dict, ...]
    plans: tuple[expenses.Plan, ...]
    coverage: tuple[expenses.Coverage, ...]
    monitors: tuple[health.Monitor, ...]
    heartbeats: tuple[health.Heartbeat, ...]
    postings: tuple[expenses.Posting, ...] = ()


@dataclass(frozen=True, slots=True)
class Revision:
    accounting: statement.CombinedStatement
    observations: tuple[health.Observation, ...]

    @property
    def mark_age(self) -> timedelta | None:
        mark = self.accounting.trading.mark_at
        return self.accounting.cutoff - mark if mark is not None else None


@dataclass(frozen=True, slots=True)
class History:
    revisions: tuple[Revision, ...]
    version: str = VERSION
    producer: str = 'Reporting'
    mode: str = 'synthetic'


def history(evidence: Evidence, *, cutoffs: tuple[datetime, ...]) -> History:
    """Read both producers at the same instants, never carry a total forward."""
    if (type(evidence) is not Evidence or type(evidence.scope) is not statement.StatementScope
            or type(cutoffs) is not tuple or not cutoffs
            or any(type(items) is not tuple for items in
                   (evidence.deliveries, evidence.rows, evidence.plans, evidence.coverage,
                    evidence.postings, evidence.monitors, evidence.heartbeats))):
        raise ValueError('Expected one repeatable replay and its cutoffs')

    # Public Health observations deliberately omit all source identifiers.
    # Bind the monitors before calling Health, while their scopes are available.
    if not evidence.monitors or any(type(m) is not health.Monitor or m.scope != evidence.scope.usage
                                    for m in evidence.monitors):
        raise ValueError('Expected monitors for this usage scope')
    labels = tuple(sorted(m.label for m in evidence.monitors))
    revisions = []
    for cutoff in cutoffs:
        account = statement.combined_statement(
            evidence.deliveries, evidence.rows, scope=evidence.scope, cutoff=cutoff,
            plans=evidence.plans, coverage=evidence.coverage, postings=evidence.postings)
        if (type(account) is not statement.CombinedStatement or account.producer != 'Accounting'
                or account.mode != 'synthetic' or account.version != 'synthetic-combined-v1'
                or account.cutoff != cutoff or account.scope != evidence.scope):
            raise ValueError('Incompatible Accounting statement')
        if revisions and cutoff <= revisions[-1].accounting.cutoff:
            raise ValueError('Use strictly increasing cutoffs')
        signals = health.assess(evidence.rows, monitors=evidence.monitors,
                                heartbeats=evidence.heartbeats, cutoff=cutoff)
        if (type(signals) is not tuple or any(
                type(s) is not health.Observation or s.version != 'synthetic-health-v1'
                or s.mode != 'synthetic' or s.cutoff != cutoff for s in signals)
                or tuple(s.label for s in signals) != labels):
            raise ValueError('Incompatible Health observations')
        revisions.append(Revision(account, signals))
    return History(tuple(revisions))

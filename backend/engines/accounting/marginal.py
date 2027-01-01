"""Decision-time ceiling for one invented, request-metered UTC trading day.

P08 closes days after the fact. Here the trusted study registration covers
one dedicated service and caps the entire lifecycle, including retries and
exits. Fixed subscription spend and fees already in the planner are separate.
"""
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from fractions import Fraction

from backend.engines.accounting import expenses, statement, trades
from backend.engines.telemetry.usage import Counter, OUTCOMES, Scope

VERSION = 'synthetic-marginal-v1'


@dataclass(frozen=True, slots=True)
class Ceiling:
    scope: statement.StatementScope
    counter: Counter
    max_requests: int
    known_at: datetime
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class Bound:
    ceiling: Ceiling
    plan: expenses.Plan
    cutoff: datetime
    upper_cents: int
    producer: str = 'Accounting'
    version: str = VERSION
    mode: str = 'synthetic'


def _utc(t):
    return type(t) is datetime and t.tzinfo is UTC and not t.fold


def _ids(*values):
    return all(type(i) is int and i > 0 for i in values)


def marginal_bound(ceiling: Ceiling, plans: tuple[expenses.Plan, ...], *, cutoff: datetime) -> Bound:
    """Reject unknown coverage. A dated explicit zero rate can prove a zero bound."""
    if (type(ceiling) is not Ceiling or not _utc(cutoff) or not _utc(ceiling.known_at)
            or not _utc(ceiling.expires_at) or not ceiling.known_at <= cutoff < ceiling.expires_at
            or not _ids(ceiling.max_requests) or type(plans) is not tuple):
        raise ValueError('Missing current request ceiling')
    scope, counter = ceiling.scope, ceiling.counter
    if (type(scope) is not statement.StatementScope or type(scope.book) is not trades.Scope
            or scope.book.mode != 'replay' or scope.book.currency != 'USD'
            or type(scope.day) is not date or scope.day != cutoff.date()
            or scope.book.session != scope.day.isoformat()
            or type(scope.plan_ids) is not frozenset or len(scope.plan_ids) != 1
            or type(scope.usage) is not Scope or type(counter) is not Counter
            or counter.unit != 'requests' or not _ids(*scope.plan_ids, counter.source_id,
                counter.provider_id, counter.service_id, counter.plan_version,
                scope.usage.run_id, scope.usage.book_id, scope.usage.session_id)):
        raise ValueError('Expected one dedicated replay service')
    until = datetime.combine(scope.day, time.min, UTC) + timedelta(days=1)
    if ceiling.expires_at < until:
        raise ValueError('Request ceiling does not cover the trading day')
    selected = None
    for plan in plans:
        if type(plan) is not expenses.Plan or not _utc(plan.known_at):
            raise ValueError('Missing plan provenance')
        if plan.known_at > cutoff:
            continue
        if (plan.version != expenses.VERSION or plan.currency != 'USD'
                or not _ids(plan.plan_id, plan.provider_id, plan.service_id, plan.plan_version)
                or plan.plan_id not in scope.plan_ids
                or (plan.provider_id, plan.service_id, plan.plan_version)
                != (counter.provider_id, counter.service_id, counter.plan_version)
                or not _utc(plan.expires_at) or plan.expires_at < until
                or type(plan.start) is not date or type(plan.end) is not date
                or not plan.start <= scope.day < plan.end
                or (plan.fixed_cents is not None
                    and (type(plan.fixed_cents) is not int or plan.fixed_cents < 0))
                or type(plan.rates) is not tuple or len(plan.rates) != 1):
            raise ValueError('Ambiguous, foreign or expired plan')
        rate, = plan.rates
        if (type(rate) is not expenses.Rate or rate.unit != counter.unit
                or type(rate.included) is not int or rate.included < 0
                or type(rate.per_unit) is not Decimal or not rate.per_unit.is_finite()
                or rate.per_unit < 0 or not -12 <= rate.per_unit.as_tuple().exponent <= 12
                or rate.per_unit.adjusted() > 12
                or type(rate.billable) is not frozenset or type(rate.free) is not frozenset
                or rate.billable & rate.free or rate.billable | rate.free != frozenset(OUTCOMES)):
            raise ValueError('Unbounded metered price')
        if selected is None:
            selected = plan
        elif plan != selected:
            raise ValueError('Ambiguous, foreign or expired plan')
    if selected is None:
        raise ValueError('No plan available')

    # No allowance assumed. With daily ties-to-even, adding exactly one cent
    # can move a prior half cent from zero to two cents. Bound both endpoints.
    delta = Fraction(selected.rates[0].per_unit) * ceiling.max_requests * 100
    whole, remainder = divmod(delta.numerator, delta.denominator)
    upper = whole + int(bool(remainder) or whole % 2 == 1)
    return Bound(ceiling, selected, cutoff, upper)

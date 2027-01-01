"""Offline operating costs for invented, cent-denominated plans. No FX or account adapters.

Service periods are half-open UTC dates. One service identifies one priced model.
A plan ID identifies one billing period across every declared scope and source.
"""
from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from fractions import Fraction
from operator import attrgetter

from backend.engines.telemetry.usage import OUTCOMES, UNITS, Delivery, Scope, summarize

VERSION = 'synthetic-expenses-v1'
USAGE_VERSION = 'synthetic-usage-v1'
DAY = timedelta(days=1)


@dataclass(frozen=True)
class Rate:
    """Decimal price in major currency units. Round once per day/unit to cents, ties to even."""
    unit: str
    included: int
    per_unit: Decimal | None
    billable: frozenset[str]
    free: frozenset[str]


@dataclass(frozen=True)
class Plan:
    plan_id: int
    provider_id: int
    service_id: int
    plan_version: int
    start: date
    end: date
    currency: str
    fixed_cents: int | None
    rates: tuple[Rate, ...]
    known_at: datetime
    expires_at: datetime | None = None
    version: str = VERSION

    @property
    def fixed_charge(self):
        return Charge(self.plan_id, self.start, self.end)


@dataclass(frozen=True)
class Coverage:
    """Independent inventory of attempts finished on this date. Empty means verified idle."""
    day: date
    expected: frozenset[tuple[Scope, int]]
    known_at: datetime
    expires_at: datetime | None = None
    version: str = VERSION


@dataclass(frozen=True)
class Charge:
    plan_id: int
    start: date
    end: date
    unit: str | None = None  # None for the full-period base, otherwise a daily unit charge.


@dataclass(frozen=True)
class Posting:
    """A bill or a credit against one charge. Empty included_credits means gross."""
    charge: Charge
    revision_id: int
    currency: str
    amount_cents: int
    included_credits: frozenset[int]
    known_at: datetime
    credit_id: int | None = None
    previous_revision_id: int | None = None
    expires_at: datetime | None = None
    version: str = VERSION


@dataclass(frozen=True)
class Budget:
    plan_id: int
    currency: str
    amount_cents: int
    known_at: datetime
    expires_at: datetime | None = None
    version: str = VERSION


@dataclass(frozen=True)
class Allocation:
    delivery: Delivery
    included: int | None
    overage: int | None


@dataclass(frozen=True)
class Line:
    charge: Charge
    day: date
    currency: str
    amount_cents: int | None  # Applied credits are negative.
    status: str
    posting: Posting | None
    allocations: tuple[Allocation, ...] = ()


@dataclass(frozen=True)
class Expenses:
    cutoff: datetime
    currency: str
    plans: tuple[Plan, ...]
    coverage: tuple[Coverage, ...]
    unmatched: tuple[Delivery, ...]
    postings: tuple[Posting, ...]
    budgets: tuple[Budget, ...]
    lines: tuple[Line, ...]
    issues: tuple[str, ...]
    total_cents: int | None
    actual_cents: int | None
    producer: str = 'Accounting'
    version: str = VERSION
    usage_version: str = USAGE_VERSION
    mode: str = 'synthetic'


def _ids(*values):
    if any(type(v) is not int or v <= 0 for v in values):
        raise ValueError('Expected positive fixture identities')


def _utc(value):
    if type(value) is not datetime or value.tzinfo is not timezone.utc:
        raise ValueError('Expected a UTC timestamp')


def _currency(value):
    if not (type(value) is str and len(value) == 3 and value.isascii()
            and value.isalpha() and value.isupper()):
        raise ValueError('Invalid currency')


def _count(value):
    if type(value) is not int or value < 0:
        raise ValueError('Expected a nonnegative integer amount')


def _period(item):
    _ids(item.plan_id)
    if type(item.start) is not date or type(item.end) is not date or item.end <= item.start:
        raise ValueError('Invalid service period')


def _validate(item):
    if type(item) is Coverage:
        if (type(item.day) is not date or item.day >= item.known_at.date()
                or type(item.expected) is not frozenset):
            raise ValueError('Expected coverage for a closed service date')
        for key in item.expected:
            if type(key) is not tuple or len(key) != 2 or type(key[0]) is not Scope:
                raise ValueError('Invalid attempt key')
            scope, attempt_id = key
            _ids(scope.run_id, scope.book_id, scope.session_id, attempt_id)
        return
    _currency(item.currency)
    if type(item) is Plan:
        _period(item)
        _ids(item.provider_id, item.service_id, item.plan_version)
        if item.fixed_cents is not None:
            _count(item.fixed_cents)
        if type(item.rates) is not tuple:
            raise ValueError('Expected a rate card')
        units = set()
        for rate in item.rates:
            if (type(rate) is not Rate or type(rate.unit) is not str
                    or rate.unit not in UNITS or rate.unit in units
                    or type(rate.billable) is not frozenset or type(rate.free) is not frozenset
                    or rate.billable & rate.free or (rate.billable | rate.free).difference(OUTCOMES)):
                raise ValueError('Invalid or ambiguous rate')
            units.add(rate.unit)
            _count(rate.included)
            price = rate.per_unit
            if price is not None and (type(price) is not Decimal or not price.is_finite() or price < 0):
                raise ValueError('Expected a nonnegative exact unit price')
        return
    _count(item.amount_cents)
    if type(item) is Budget:
        _ids(item.plan_id)
        return
    if type(item.charge) is not Charge or type(item.included_credits) is not frozenset:
        raise ValueError('Invalid posting')
    _period(item.charge)
    unit = item.charge.unit
    if unit is not None and (type(unit) is not str or unit not in UNITS
                             or item.charge.end > item.known_at.date()):
        raise ValueError('Expected a closed metered charge')
    _ids(item.revision_id, *item.included_credits)
    if item.credit_id is not None:
        _ids(item.credit_id)
        if item.included_credits:
            raise ValueError('A credit cannot include credits')
    if item.previous_revision_id is not None:
        _ids(item.previous_revision_id)


def _visible(items, kind, key, cutoff):
    records = {}
    for item in items:
        if type(item) is not kind:
            raise ValueError('Unexpected expense evidence')
        _utc(item.known_at)
        if item.known_at > cutoff:
            continue
        if type(item.version) is not str or item.version != VERSION:
            raise ValueError('Unsupported expense version')
        if item.expires_at is not None:
            _utc(item.expires_at)
            if item.expires_at <= item.known_at:
                raise ValueError('Invalid evidence lifetime')
        _validate(item)
        if records.setdefault(key(item), item) != item:
            raise ValueError('Conflicting expense evidence')
    return tuple(records[k] for k in sorted(records))


def _expired(item, cutoff):
    return item.expires_at is not None and item.expires_at <= cutoff


def _latest(postings):
    """One linear history per economic debit or credit. Never revive expired revisions."""
    latest, owners = defaultdict(dict), {}
    for row in sorted(postings, key=attrgetter('known_at')):
        if row.credit_id and owners.setdefault(row.credit_id, row.charge) != row.charge:
            raise ValueError('Credit moved to another charge')
        history = latest[row.charge]
        prior = history.get(row.credit_id)
        if (row.previous_revision_id != (prior.revision_id if prior else None)
                or prior and (row.known_at <= prior.known_at or row.currency != prior.currency)):
            raise ValueError('Broken posting revision chain')
        history[row.credit_id] = row
    for charge, history in latest.items():
        bill = history.get(None)
        if bill is not None:
            for credit_id in bill.included_credits:
                if owners.setdefault(credit_id, charge) != charge:
                    raise ValueError('Credit claimed by multiple charges')
    return latest


def _schedule(plans, through):
    schedule = {}
    ends = {}
    for plan in sorted(plans, key=attrgetter('start')):
        service = plan.provider_id, plan.service_id
        if plan.start < ends.get(service, plan.start):
            raise ValueError('Overlapping plans for one service')
        ends[service] = plan.end
        day = plan.start
        while day < min(plan.end, through):
            schedule[day, plan.provider_id, plan.service_id, plan.plan_version] = plan
            day += DAY
    return schedule


def _match(deliveries, coverage, schedule, cutoff, issues):
    manifests = {row.day: row for row in coverage}
    days = {key[0] for key in schedule}
    if not days or manifests.keys() - days:
        issues.add('missing_plan')
    declared = {}
    for row in coverage:
        for key in row.expected:
            if declared.setdefault(key, row.day) != row.day:
                raise ValueError('Attempt assigned to multiple service dates')
    unmatched = []
    groups, seen = defaultdict(lambda: defaultdict(list)), defaultdict(set)
    for delivery in deliveries:
        attempt = delivery.attempt
        day, counter = attempt.finished_at.date(), attempt.counter
        key = attempt.scope, attempt.attempt_id
        if (day in manifests or key in declared) and declared.get(key) != day:
            raise ValueError('Attempt outside declared coverage')
        if day >= cutoff.date():
            continue
        seen[day].add(key)
        plan = schedule.get((day, counter.provider_id, counter.service_id, counter.plan_version))
        if plan is None:
            unmatched.append(delivery)
            issues.add('missing_plan')
        else:
            groups[plan.plan_id, day][counter.unit].append(delivery)
    gaps = {day for day in days if day not in manifests or _expired(manifests[day], cutoff)
            or manifests[day].expected != seen[day]}
    if gaps:
        issues.add('incomplete_coverage')
    return groups, gaps, tuple(unmatched)


def _meter(deliveries, rate, remaining, issues):
    """Split attempts in service order, independent of arrival or iteration order."""
    allocations = []
    for delivery in sorted(deliveries, key=attrgetter(
            'attempt.finished_at', 'attempt.scope', 'attempt.attempt_id')):
        row = delivery.attempt
        included = overage = None
        if rate is None:
            issues.add('missing_rate')
        elif row.outcome in rate.free or (row.outcome in rate.billable and row.units == 0):
            included = overage = 0
        elif row.outcome not in rate.billable or row.units is None:
            issues.add('unknown_units' if row.outcome in rate.billable else 'unknown_billability')
            if remaining != 0:
                remaining = None
        elif remaining is not None:
            included = min(remaining, row.units)
            remaining -= included
            overage = row.units - included
        allocations.append(Allocation(delivery, included, overage))
    cents = None
    if rate is not None and all(a.overage is not None for a in allocations):
        units = sum(a.overage for a in allocations)
        if units and rate.per_unit is None:
            issues.add('missing_rate')
        else:
            cents = round(Fraction(rate.per_unit) * 100 * units) if units else 0
    return tuple(allocations), remaining, cents


def _allocate(cents, charge, day):
    """Use the whole period, even mid-cycle. Earliest dates receive the remainder cents."""
    base, remainder = divmod(cents, (charge.end - charge.start).days)
    return base + int((day - charge.start).days < remainder)


def _lines(charge, day, currency, estimate, evidence, cutoff, issues, allocations=()):
    bill = evidence.get(None)
    included = bill.included_credits if bill else frozenset()
    missing = included - evidence.keys()
    credits = [evidence[key] for key in included - missing]
    stale = any(credit.previous_revision_id is not None and credit.known_at > bill.known_at
                for credit in credits)
    uncertain_net = missing or stale or any(
        _expired(credit, cutoff) or credit.currency != bill.currency for credit in credits)
    if missing:
        issues.add('missing_credit')
    if stale:
        issues.add('stale_net_posting')
    if not bill:
        cents = None if estimate is None else _allocate(estimate, charge, day)
        yield Line(charge, day, currency, cents, 'unknown' if cents is None else 'estimated',
                   None, allocations)
    for key, row in sorted(evidence.items(), key=lambda pair: pair[0] or 0):
        if row.currency != currency:
            issues.add('currency_mismatch')
        expired = _expired(row, cutoff)
        if expired:
            issues.add('expired_posting')
        if key in included:
            continue
        cents = None
        if not expired and (key or not uncertain_net):
            cents = _allocate(row.amount_cents, charge, day) * (-1 if key else 1)
        yield Line(charge, day, row.currency, cents, 'unknown' if cents is None else 'confirmed',
                   row, () if key else allocations)


def _price(schedule, groups, gaps, evidence, cutoff, issues):
    remaining = {}
    for (day, *_), plan in sorted(schedule.items()):
        fixed = plan.fixed_charge
        stale = _expired(plan, cutoff)
        if stale:
            issues.add('expired_plan')
        elif plan.fixed_cents is None and None not in evidence.get(fixed, {}):
            issues.add('missing_fixed_cost')
        yield from _lines(fixed, day, plan.currency, None if stale else plan.fixed_cents,
                          evidence.get(fixed, {}), cutoff, issues)
        rates = {rate.unit: rate for rate in plan.rates}
        can_estimate = day not in gaps and not stale
        if not can_estimate:
            # Missing attempts may have consumed any remaining allowance.
            for unit, rate in rates.items():
                pool = plan.plan_id, unit
                if remaining.get(pool, rate.included) != 0:
                    remaining[pool] = None
        for unit, deliveries in sorted(groups[plan.plan_id, day].items()):
            charge = Charge(plan.plan_id, day, day + DAY, unit)
            pool = plan.plan_id, unit
            rate = rates.get(unit)
            balance = remaining.get(pool, rate.included if rate else None)
            charge_postings = evidence.get(charge, {})
            meter_issues = set()
            allocations, remaining[pool], cents = _meter(deliveries, rate, balance, meter_issues)
            if None not in charge_postings:
                if can_estimate and cents is None and not meter_issues:
                    meter_issues.add('unknown_allowance')
                issues.update(meter_issues)
            yield from _lines(charge, day, plan.currency, cents if can_estimate else None,
                              charge_postings, cutoff, issues, allocations)


def operating_expenses(rows, *, plans, coverage, cutoff, postings=(), budgets=(), currency='USD'):
    """Reconcile every closed UTC date in the supplied periods as known at cutoff.

    The total includes estimates. Actuals require confirmed coverage of every charge.
    No inventory is inferred from receipts, and budgets never enter either amount.
    """
    usage = summarize(rows, cutoff=cutoff)
    if usage.version != USAGE_VERSION or usage.mode != 'synthetic':
        raise ValueError('Unsupported telemetry contract')
    _currency(currency)
    plans = _visible(plans, Plan, attrgetter('plan_id'), cutoff)
    coverage = _visible(coverage, Coverage, attrgetter('day'), cutoff)
    postings = _visible(postings, Posting, attrgetter('revision_id'), cutoff)
    budgets = tuple(b for b in _visible(budgets, Budget, attrgetter('plan_id'), cutoff)
                    if not _expired(b, cutoff))
    schedule = _schedule(plans, cutoff.date())
    issues = set()
    groups, gaps, unmatched = _match(usage.first_deliveries, coverage, schedule, cutoff, issues)
    evidence = _latest(postings)
    lines = list(_price(schedule, groups, gaps, evidence, cutoff, issues))
    matched = {line.charge for line in lines}
    matched.update(plan.fixed_charge for plan in plans)  # Includes prepaid future periods.
    unmapped = evidence.keys() - matched
    if unmapped:
        issues.add('unmapped_charge')
        # An aggregate invoice cannot establish any of its component daily amounts.
        for index, line in enumerate(lines):
            if any(c.plan_id == line.charge.plan_id and c.unit == line.charge.unit
                   and c.start <= line.day < c.end for c in unmapped):
                lines[index] = replace(line, amount_cents=None, status='unknown')
    if any(line.currency != currency for line in lines):
        issues.add('unsupported_conversion')
    total = None if issues else sum(line.amount_cents for line in lines)
    actual = total if all(line.status == 'confirmed' for line in lines) else None
    return Expenses(cutoff, currency, plans, coverage, unmatched, postings, budgets,
                    tuple(lines), tuple(sorted(issues)), total, actual)

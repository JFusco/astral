"""Invented plan periods, P03 receipts and controlled UTC knowledge times."""
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, localcontext

import pytest

from backend.engines.accounting.expenses import (
    Budget, Charge, Coverage, Plan, Posting, Rate, operating_expenses,
)
from backend.engines.telemetry.usage import VERSION, Scope


def at(day, hour=0):
    return datetime(2024, 2, 28, hour, tzinfo=timezone.utc) + timedelta(days=day)


RATE = Rate('input_tokens', 10, Decimal('0.05'), frozenset({'completed', 'timeout'}),
            frozenset({'cached', 'skipped', 'failed'}))
PLAN = Plan(1, 7, 8, 9, at(0).date(), at(3).date(), 'USD', 300, (RATE,), at(-1))
BASE = Charge(1, PLAN.start, PLAN.end)
METER = Charge(1, at(1).date(), at(2).date(), RATE.unit)
A, B = Scope(1, 2, 3), Scope(1, 2, 4)


def receipt(day=1, *, scope=A, attempt=1, **changes):
    return dict({
        'version': VERSION, 'run_id': scope.run_id, 'book_id': scope.book_id,
        'session_id': scope.session_id, 'event_id': attempt, 'attempt_id': attempt,
        'delivery_id': attempt, 'provider_id': 7, 'service_id': 8, 'plan_version': 9,
        'source_id': 10, 'unit': 'input_tokens', 'units': 20, 'outcome': 'completed',
        'event_at': at(day), 'started_at': at(day, 1), 'finished_at': at(day, 2),
        'available_at': at(day, 2), 'received_at': at(day, 3),
    }, **changes)


def manifest(day, *keys):
    return Coverage(at(day).date(), frozenset(keys), at(day + 1))


IDLE = (manifest(0), manifest(1), manifest(2))
ACTIVE = (manifest(0), manifest(1, (A, 1)), manifest(2))
FIXED = Posting(BASE, 10, 'USD', 300, frozenset(), at(0))
OVERAGE = Posting(METER, 11, 'USD', 65, frozenset(), at(4))


def report(*rows, plans=(PLAN,), coverage=ACTIVE, cutoff=at(3), **options):
    return operating_expenses(rows, plans=plans, coverage=coverage, cutoff=cutoff, **options)


def daily(result, day):
    return [line for line in result.lines if line.day == at(day).date()]


def test_one_allowance_across_dates_sources_and_sessions_counts_retries_but_not_redelivery():
    first = receipt(0, units=7, outcome='timeout')
    retry = receipt(attempt=2, units=6, event_id=1, event_at=at(0))
    other = receipt(scope=B, source_id=17, units=7)
    coverage = (manifest(0, (A, 1)), manifest(1, (A, 2), (B, 1)), manifest(2))
    result = report(first, retry, other, coverage=coverage)
    copy = dict(first, delivery_id=5, received_at=at(2))
    assert report(other, copy, retry, first, retry, coverage=reversed(coverage),
                  plans=(PLAN, PLAN)) == result
    assert result.total_cents == 350
    assert daily(result, 0)[1].amount_cents == 0
    charge = daily(result, 1)[1]
    assert charge.amount_cents == 50
    assert [(a.delivery.attempt.scope, a.included, a.overage)
            for a in charge.allocations] == [(A, 3, 3), (B, 0, 7)]


def test_a_late_earlier_attempt_fills_a_gap_without_rewriting_a_prior_cutoff():
    coverage = (manifest(0, (A, 1)), manifest(1, (B, 1)), manifest(2))
    late, later = receipt(0, received_at=at(4), units=8), receipt(scope=B)
    early = report(later, coverage=coverage)
    assert early == report(late, later, coverage=coverage)
    assert 'incomplete_coverage' in early.issues and early.total_cents is None
    assert daily(early, 1)[1].amount_cents is None
    assert sum(line.amount_cents for line in early.lines if line.charge == BASE) == 300
    complete = report(later, late, coverage=coverage, cutoff=at(4))
    assert complete.total_cents == 390
    assert daily(complete, 1)[1].allocations[0].included == 2


def test_partial_period_uses_full_denominator_and_allocates_once_through_idle_leap_day():
    plan = replace(PLAN, fixed_cents=100)
    partial = report(plans=[plan], coverage=IDLE, cutoff=at(1, 23))
    assert partial.total_cents == 34 and partial.actual_cents is None
    assert report(plans=[plan], coverage=IDLE, cutoff=at(2)).total_cents == 67
    final = report(plans=[plan], coverage=IDLE)
    assert [(line.day, line.amount_cents) for line in final.lines] == [
        (date(2024, 2, 28), 34), (date(2024, 2, 29), 33), (date(2024, 3, 1), 33)]
    assert final.total_cents == 100
    posted = report(plans=[plan], coverage=IDLE, postings=[replace(FIXED, amount_cents=98)])
    assert [line.amount_cents for line in posted.lines] == [33, 33, 32]
    assert posted.actual_cents == posted.total_cents == 98


def test_next_period_resets_allowance_at_finish_midnight_and_open_dates_do_not_accrue():
    renewal = replace(PLAN, plan_id=2, start=PLAN.end, end=at(6).date())
    crossing = receipt(2, attempt=2, finished_at=at(3), available_at=at(3), received_at=at(3))
    claims = (*ACTIVE, manifest(3, (A, 2)))
    before = report(receipt(), crossing, plans=[renewal, PLAN], coverage=claims)
    assert before.total_cents == 350
    advance = replace(FIXED, charge=Charge(2, PLAN.end, renewal.end))
    prepaid = report(receipt(), crossing, plans=[PLAN, renewal], coverage=claims, postings=[advance])
    assert prepaid.lines == before.lines and prepaid.total_cents == 350
    next_day = report(crossing, receipt(), plans=[PLAN, renewal], coverage=claims, cutoff=at(4))
    assert next_day.total_cents == 500
    assert daily(next_day, 3)[1].allocations[0].included == 10


def test_a_visible_open_date_attempt_can_contradict_closed_coverage():
    open_attempt = receipt(day=3)
    before = report(open_attempt, cutoff=at(3, 2))
    assert 'incomplete_coverage' in before.issues and before.total_cents is None
    with pytest.raises(ValueError, match='Attempt outside declared coverage'):
        report(open_attempt, cutoff=at(3, 3))


def test_daily_roadmap_overage_is_replaced_and_only_fully_posted_spend_is_actual():
    early = report(receipt())
    assert early == report(receipt(), postings=[OVERAGE])
    assert [(line.amount_cents, line.status) for line in daily(early, 1)] == [
        (100, 'estimated'), (50, 'estimated')]
    assert sum(line.amount_cents for line in daily(early, 1)) == 150
    posted = report(receipt(), postings=[OVERAGE, OVERAGE], cutoff=at(4))
    assert [(line.amount_cents, line.status) for line in daily(posted, 1)] == [
        (100, 'estimated'), (65, 'confirmed')]
    assert sum(line.amount_cents for line in daily(posted, 1)) == 165
    assert posted.total_cents == 365 and posted.actual_cents is None
    assert report(receipt(), postings=[OVERAGE, FIXED], cutoff=at(4)).actual_cents == 365
    zero = replace(OVERAGE, previous_revision_id=11, revision_id=12,
                   known_at=at(5), amount_cents=0)
    revisions = [zero, FIXED, OVERAGE, zero]
    assert report(receipt(), postings=revisions, cutoff=at(4)).actual_cents == 365
    corrected = report(receipt(), postings=revisions, cutoff=at(5))
    assert corrected == report(receipt(), postings=reversed(revisions), cutoff=at(5))
    assert corrected.actual_cents == 300
    line = daily(corrected, 1)[1]
    assert line.charge == METER and line.posting == zero and line.amount_cents == 0


@pytest.mark.parametrize('row,rate,reason', [
    (receipt(), replace(RATE, per_unit=None), 'missing_rate'),
    (receipt(units=None), RATE, 'unknown_units'),
    (receipt(), replace(RATE, billable=frozenset({'timeout'})), 'unknown_billability'),
], ids=['missing-price', 'unmeasured', 'unclassified'])
def test_a_bill_settles_its_charge_when_metering_cannot_price_it(row, rate, reason):
    plan = replace(PLAN, rates=(rate,))
    unbilled = report(row, plans=[plan], postings=[FIXED], cutoff=at(4))
    assert unbilled.issues == (reason,) and unbilled.total_cents is None
    billed = report(row, plans=[plan], postings=[FIXED, OVERAGE], cutoff=at(4))
    assert billed.issues == () and billed.actual_cents == billed.total_cents == 365


@pytest.mark.parametrize('units,outcome,reason', [
    (20, 'timeout', 'unknown_allowance'),
    (None, 'timeout', 'unknown_units'),
    (0, 'cancelled', 'unknown_billability'),
], ids=['positive', 'unmeasured', 'unclassified-zero'])
def test_a_bill_for_unmeasured_usage_leaves_later_uncertain_cost_unknown(units, outcome, reason):
    coverage = (manifest(0, (A, 1)), manifest(1, (A, 2)), manifest(2))
    bill = replace(OVERAGE, charge=replace(METER, start=at(0).date(), end=at(1).date()))
    result = report(receipt(0, units=None), receipt(attempt=2, units=units, outcome=outcome),
                    coverage=coverage, postings=[FIXED, bill], cutoff=at(4))
    assert daily(result, 0)[1].amount_cents == 65
    assert daily(result, 1)[1].amount_cents is None
    assert result.issues == (reason,) and result.total_cents is None


def test_billable_zero_units_are_estimated_without_restoring_unknown_allowance():
    coverage = (manifest(0, (A, 1)), manifest(1, (A, 2)))
    bill = replace(OVERAGE, charge=replace(METER, start=at(0).date(), end=at(1).date()))
    rows = (receipt(0, units=None), receipt(attempt=2, units=0, outcome='timeout'))
    result = report(*rows, coverage=(*coverage, manifest(2)), postings=[FIXED, bill], cutoff=at(4))
    assert result.total_cents == 365 and result.actual_cents is None and result.issues == ()
    line = daily(result, 1)[1]
    assert line.amount_cents == 0 and line.status == 'estimated'
    allocation, = line.allocations
    assert allocation.included == allocation.overage == 0

    later = report(*rows, receipt(2, attempt=3), coverage=(*coverage, manifest(2, (A, 3))),
                   postings=[FIXED, bill], cutoff=at(4))
    assert daily(later, 2)[1].amount_cents is None
    assert later.issues == ('unknown_allowance',) and later.total_cents is None


def test_credit_is_deducted_once_from_a_gross_bill_and_retained_inside_a_net_bill():
    credit = replace(OVERAGE, revision_id=12, credit_id=37, amount_cents=15, known_at=at(5))
    corrected = replace(credit, revision_id=13, previous_revision_id=12, amount_cents=10,
                        known_at=at(6))
    net = replace(OVERAGE, revision_id=14, previous_revision_id=11, known_at=at(7),
                  amount_cents=55, included_credits=frozenset({37}))
    records = [net, OVERAGE, credit, FIXED, corrected, credit]
    assert report(receipt(), postings=records, cutoff=at(4)).actual_cents == 365
    gross = report(receipt(), postings=records, cutoff=at(5))
    assert gross.actual_cents == 350
    assert [line.amount_cents for line in daily(gross, 1)] == [100, 65, -15]
    assert report(receipt(), postings=records, cutoff=at(6)).actual_cents == 355
    final = report(receipt(), postings=records, cutoff=at(7))
    assert final.actual_cents == 355 and corrected in final.postings
    assert [line.amount_cents for line in daily(final, 1)] == [100, 55]
    missing = report(receipt(), postings=[FIXED, OVERAGE, net], cutoff=at(7))
    assert 'missing_credit' in missing.issues and missing.total_cents is None


@pytest.mark.parametrize('change,reason', [
    ({'expires_at': at(5)}, 'expired_posting'),
    ({'currency': 'EUR'}, 'currency_mismatch'),
])
def test_an_unusable_included_credit_cannot_confirm_the_net_charge(change, reason):
    credit = replace(OVERAGE, revision_id=12, credit_id=37, amount_cents=15, **change)
    net = replace(OVERAGE, amount_cents=50, included_credits=frozenset({37}))
    result = report(receipt(), postings=[FIXED, credit, net], cutoff=at(5))
    base, charge = daily(result, 1)
    assert base.amount_cents == 100 and base.status == 'confirmed'
    assert charge.amount_cents is None and charge.status == 'unknown'
    assert reason in result.issues and result.total_cents is result.actual_cents is None


@pytest.mark.parametrize('credit_day', [4, 5], ids=['same-day', 'late-original'])
def test_a_revised_credit_needs_a_refreshed_net_bill(credit_day):
    credit = replace(OVERAGE, revision_id=12, credit_id=37, amount_cents=15,
                     known_at=at(credit_day))
    net = replace(OVERAGE, amount_cents=50, included_credits=frozenset({37}))
    revised = replace(credit, revision_id=13, previous_revision_id=12, known_at=at(6),
                      amount_cents=10)
    refreshed = replace(net, revision_id=14, previous_revision_id=11, known_at=at(7),
                        amount_cents=55)
    rows = [FIXED, credit, net, revised, refreshed]
    if credit_day == 5:
        missing = report(receipt(), postings=rows, cutoff=at(4))
        assert missing.issues == ('missing_credit',) and missing.total_cents is None
    settled = report(receipt(), postings=rows, cutoff=at(credit_day))
    assert settled.issues == () and settled.actual_cents == 350
    stale = report(receipt(), postings=rows, cutoff=at(6))
    assert 'stale_net_posting' in stale.issues and stale.total_cents is stale.actual_cents is None
    assert daily(stale, 1)[1].amount_cents is None
    assert report(receipt(), postings=rows, cutoff=at(7)).actual_cents == 355


def test_unmapped_period_bills_cannot_replace_a_daily_estimate_or_support_a_total():
    aggregate = replace(OVERAGE, charge=replace(METER, start=PLAN.start))
    result = report(receipt(), postings=[aggregate], cutoff=at(4))
    assert 'unmapped_charge' in result.issues
    assert result.total_cents is result.actual_cents is None
    assert daily(result, 1)[1].amount_cents is None
    idle = report(coverage=IDLE, postings=[OVERAGE], cutoff=at(4))
    assert idle.total_cents is None and 'unmapped_charge' in idle.issues


def test_unsupported_conversion_preserves_native_amounts_and_keeps_budgets_separate():
    other = replace(PLAN, plan_id=2, service_id=12, currency='EUR', fixed_cents=120)
    mixed = report(receipt(), plans=[PLAN, other])
    assert mixed.total_cents is None and 'unsupported_conversion' in mixed.issues
    assert sum(line.amount_cents for line in mixed.lines if line.currency == 'EUR') == 120
    assert report(plans=[other], coverage=IDLE, currency='EUR').total_cents == 120
    mismatch = report(receipt(), postings=[replace(OVERAGE, currency='EUR')], cutoff=at(4))
    assert mismatch.total_cents is None and 'currency_mismatch' in mismatch.issues
    budget = Budget(1, 'EUR', 123456, at(0))
    cost = report(receipt(), budgets=[budget, budget])
    assert cost.budgets == (budget,) and replace(cost, budgets=()) == report(receipt())
    assert report(plans=[], coverage=[], budgets=[budget]).total_cents is None


@pytest.mark.parametrize('change', [
    {'plan_version': 2}, {'service_id': 2}, {'provider_id': 2}, {'unit': 'output_tokens'},
])
def test_a_different_counter_cannot_inherit_an_available_price(change):
    result = report(receipt(**change))
    assert result.total_cents is None
    assert 'missing_rate' in result.issues or 'missing_plan' in result.issues
    assert daily(result, 1)[0].amount_cents == 100


@pytest.mark.parametrize('outcome', ['failed', 'cached', 'skipped'])
def test_free_outcomes_need_an_explicit_rule_and_consume_no_allowance(outcome):
    free = receipt(outcome=outcome, units=None)
    assert report(free).total_cents == 300
    missing = replace(RATE, free=RATE.free - {outcome})
    result = report(free, plans=[replace(PLAN, rates=(missing,))])
    assert result.total_cents is None and 'unknown_billability' in result.issues
    billable = replace(missing, billable=missing.billable | {outcome})
    assert report(dict(free, units=20), plans=[replace(PLAN, rates=(billable,))]).total_cents == 350


def test_unmeasured_billable_units_withhold_that_allowance_but_keep_other_costs():
    second = replace(RATE, unit='requests', included=0)
    coverage = (manifest(0, (A, 1)), manifest(1, (A, 2), (B, 1)), manifest(2))
    result = report(receipt(0, units=None), receipt(attempt=2), receipt(scope=B, unit='requests'),
                    plans=[replace(PLAN, rates=(RATE, second))], coverage=coverage)
    assert result.total_cents is None and 'unknown_units' in result.issues
    assert [(line.charge.unit, line.amount_cents) for line in daily(result, 1)] == [
        (None, 100), ('input_tokens', None), ('requests', 100)]


@pytest.mark.parametrize('included, outcome, overage, cents', [
    (0, 'completed', 20, 100),
    (10, 'cached', 0, 0),
], ids=['zero-allowance', 'free-outcome'])
def test_unmeasured_usage_preserves_independent_costs_for_later_dates(included, outcome, overage, cents):
    plan = replace(PLAN, rates=(replace(RATE, included=included),))
    coverage = (manifest(0, (A, 1)), manifest(1, (A, 2)), manifest(2))
    result = report(receipt(0, units=None), receipt(attempt=2, outcome=outcome),
                    plans=[plan], coverage=coverage)
    assert 'unknown_units' in result.issues and result.total_cents is None
    assert daily(result, 0)[1].amount_cents is None
    line = daily(result, 1)[1]
    assert line.status == 'estimated' and line.amount_cents == cents
    allocation, = line.allocations
    assert (allocation.included, allocation.overage) == (0, overage)


def test_daily_unit_rounding_is_exact_even_at_low_decimal_precision():
    rate = replace(RATE, per_unit=Decimal('0.0025'), included=0)
    coverage = (manifest(0, (A, 1)), manifest(1, (B, 1), (A, 2), (A, 3)), manifest(2))
    with localcontext() as context:
        context.prec = 1
        result = report(receipt(0, units=2), receipt(scope=B, units=2),
                        receipt(attempt=2, units=2), receipt(attempt=3, units=2),
                        plans=[replace(PLAN, rates=(rate,))], coverage=coverage)
    assert [line.amount_cents for line in result.lines if line.charge.unit] == [0, 2]
    assert result.total_cents == 302


@pytest.mark.parametrize('options,reason', [
    ({'coverage': ACTIVE[1:]}, 'incomplete_coverage'),
    ({'coverage': (replace(ACTIVE[0], expires_at=at(3)), *ACTIVE[1:])}, 'incomplete_coverage'),
    ({'plans': [replace(PLAN, known_at=at(4))]}, 'missing_plan'),
    ({'plans': [replace(PLAN, expires_at=at(3))]}, 'expired_plan'),
    ({'plans': [replace(PLAN, fixed_cents=None)]}, 'missing_fixed_cost'),
    ({'plans': [replace(PLAN, rates=(replace(RATE, per_unit=None),))]}, 'missing_rate'),
    ({'postings': [replace(FIXED, expires_at=at(3))]}, 'expired_posting'),
], ids=['missing-idle-day', 'expired-inventory', 'future-plan', 'expired-plan',
        'unknown-base', 'unknown-price', 'expired-invoice'])
def test_incomplete_evidence_never_silently_becomes_zero(options, reason):
    result = report(receipt(), **options)
    assert reason in result.issues and result.total_cents is result.actual_cents is None


@pytest.mark.parametrize('included,cents,status,issues', [
    (0, 100, 'estimated', ('incomplete_coverage',)),
    (10, None, 'unknown', ('incomplete_coverage', 'unknown_allowance')),
], ids=['zero-allowance', 'positive-allowance'])
def test_missing_earlier_inventory_preserves_a_cost_with_zero_allowance(included, cents, status, issues):
    plan = replace(PLAN, rates=(replace(RATE, included=included),))
    result = report(receipt(), plans=[plan], coverage=ACTIVE[1:])
    line = daily(result, 1)[1]
    assert (line.amount_cents, line.status) == (cents, status)
    assert result.issues == issues and result.total_cents is result.actual_cents is None


@pytest.mark.parametrize('other', [
    replace(OVERAGE, amount_cents=0),
    replace(OVERAGE, revision_id=12),
    replace(OVERAGE, revision_id=12, previous_revision_id=11),
    replace(OVERAGE, revision_id=12, previous_revision_id=13, known_at=at(5)),
    replace(OVERAGE, revision_id=12, previous_revision_id=12, known_at=at(5)),
    replace(OVERAGE, revision_id=12, previous_revision_id=11, charge=BASE, known_at=at(5)),
], ids=['conflict', 'second-root', 'simultaneous', 'orphan', 'cycle', 'changed-charge'])
def test_contradictory_postings_cannot_invalidate_an_earlier_cutoff(other):
    assert report(receipt(), postings=[other, OVERAGE]) == report(receipt())
    with pytest.raises(ValueError):
        report(receipt(), postings=[other, OVERAGE], cutoff=at(5))


def test_a_credit_identity_cannot_be_reapplied_to_a_different_charge():
    credit = replace(FIXED, credit_id=3)
    with pytest.raises(ValueError, match='Credit'):
        report(receipt(), postings=[credit, replace(OVERAGE, credit_id=3)], cutoff=at(4))


def test_a_prepaid_net_bill_cannot_claim_another_charges_credit():
    renewal = replace(PLAN, plan_id=2, start=PLAN.end, end=at(6).date())
    credit = replace(FIXED, revision_id=12, credit_id=37, amount_cents=15, known_at=at(2))
    net = replace(FIXED, charge=renewal.fixed_charge, revision_id=13, amount_cents=285,
                  included_credits=frozenset({37}), known_at=at(3, 1))
    corrected = replace(net, revision_id=14, previous_revision_id=13, amount_cents=300,
                        included_credits=frozenset(), known_at=at(3, 2))
    postings = [FIXED, credit, net, corrected]
    options = dict(plans=[PLAN, renewal], coverage=IDLE)
    assert report(postings=postings, **options).actual_cents == 285
    for ordered in (postings, list(reversed(postings))):
        with pytest.raises(ValueError, match='Credit'):
            report(postings=ordered, cutoff=at(3, 1), **options)
    assert report(postings=postings, cutoff=at(3, 2), **options).actual_cents == 285


@pytest.mark.parametrize('row,options', [
    (receipt(run_id=99), {}),
    (receipt(day=0), {}),
    (receipt(), {'coverage': (*ACTIVE, manifest(1))}),
    (receipt(), {'plans': [PLAN, replace(PLAN, plan_id=2, plan_version=10)]}),
    (receipt(), {'plans': [replace(PLAN, rates=(RATE, RATE))]}),
    (receipt(), {'plans': [replace(PLAN, rates=(replace(RATE, per_unit=0.05),))]}),
    (receipt(), {'plans': [replace(PLAN, fixed_cents=True)]}),
    (receipt(), {'plans': [replace(PLAN, rates=(replace(RATE, unit=[]),))]}),
    (receipt(), {'postings': [replace(FIXED, charge=replace(BASE, unit=[]))]}),
    (receipt(), {'plans': [replace(PLAN, version='other')]}),
    (receipt(), {'postings': [replace(FIXED, known_at=datetime(2024, 2, 28))]}),
    (receipt(version='other'), {}),
], ids=['replayed-run', 'wrong-day', 'conflicting-coverage', 'overlap', 'ambiguous-rate',
        'float-price', 'boolean-cost', 'invalid-unit', 'invalid-bill-unit', 'unknown-plan-schema',
        'naive-bill', 'unknown-receipt-schema'])
def test_ambiguous_or_untrusted_evidence_is_rejected(row, options):
    with pytest.raises(ValueError):
        report(row, **options)

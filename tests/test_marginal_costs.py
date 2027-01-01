"""Prove a decision-time ceiling against the existing daily price calculation."""
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal as D

import pytest

from backend.engines.accounting.expenses import operating_expenses
from backend.engines.accounting.marginal import Ceiling, marginal_bound
from backend.engines.telemetry.usage import Counter, OUTCOMES
from test_combined_statement import BOOK, INVENTORY, PLAN, RATE, ROW, SCOPE, at

NOW = at(-60)
S = timedelta(seconds=1)
LIMIT = Ceiling(replace(SCOPE, book=replace(BOOK, session=NOW.date().isoformat())),
                Counter(8, 9, 1, 7, 'requests'), 2, NOW, at(0))
PRICE = replace(RATE, per_unit=D('0.005'), included=0, billable=frozenset(OUTCOMES))
CARD = replace(PLAN, rates=(PRICE,), expires_at=at(1))


def test_rounding_can_make_two_half_cent_requests_add_two_cents_to_a_day():
    def total(count):
        bill = operating_expenses([dict(ROW, units=count)], plans=(CARD,), coverage=(INVENTORY,),
                                  cutoff=at(0))
        assert not bill.issues
        return bill.total_cents

    bound = marginal_bound(LIMIT, (CARD,), cutoff=NOW)
    assert total(3) - total(1) == bound.upper_cents == 2
    assert total(1) == 100  # The fixed charge is already in the daily statement.


@pytest.mark.parametrize('price,requests,expected', [
    ('0', 9, 0), ('0.0001', 9, 1), ('0.01', 2, 2), ('0.05', 3, 16),
])
def test_assume_exhausted_allowance_and_price_all_attempts_with_no_fixed_charge(price, requests, expected):
    plan = replace(CARD, rates=(replace(PRICE, included=100, per_unit=D(price)),), fixed_cents=99000)
    ceiling = replace(LIMIT, max_requests=requests)
    assert marginal_bound(ceiling, (plan,), cutoff=NOW).upper_cents == expected


def test_late_conflict_never_changes_an_earlier_bound_or_falls_back_after_expiry():
    later = replace(CARD, known_at=NOW+S, rates=(replace(PRICE, per_unit=D(0)),))
    redelivery = replace(CARD, rates=(replace(
        PRICE, per_unit=D('0.0050'), billable=frozenset(reversed(OUTCOMES))),))
    result = marginal_bound(LIMIT, (CARD,), cutoff=NOW)
    assert marginal_bound(LIMIT, (later, CARD, redelivery), cutoff=NOW) == result
    with pytest.raises(ValueError):
        marginal_bound(LIMIT, (CARD, later), cutoff=NOW+S)


@pytest.mark.parametrize('invalid', [
    replace(CARD, rates=(replace(PRICE, included=False),)),
    replace(CARD, fixed_cents=D(CARD.fixed_cents)),
], ids=['boolean-allowance', 'decimal-fixed-cents'])
def test_equal_values_do_not_make_an_invalid_redelivery_usable(invalid):
    with pytest.raises(ValueError):
        marginal_bound(LIMIT, (CARD, invalid), cutoff=NOW)


@pytest.mark.parametrize('change', [
    dict(currency='EUR'), dict(end=NOW.date()), dict(start=at(0).date()),
    dict(known_at=NOW+S), dict(expires_at=None), dict(expires_at=NOW),
    dict(version='future'), dict(plan_id=99), dict(provider_id=99), dict(plan_version=99),
    dict(rates=()), dict(rates=(PRICE, PRICE)), dict(rates=(replace(PRICE, per_unit=None),)),
    dict(rates=(replace(PRICE, per_unit=D('NaN')),)), dict(rates=(RATE,)),
], ids=['currency', 'period-ended', 'not-started', 'not-known', 'no-expiry', 'expired',
        'schema', 'plan', 'provider', 'version', 'no-meter', 'extra-meter', 'unknown-price',
        'invalid-price', 'missing-outcomes'])
def test_no_bound_from_unusable_schedule(change):
    with pytest.raises(ValueError):
        marginal_bound(LIMIT, (replace(CARD, **change),), cutoff=NOW)


@pytest.mark.parametrize('change', [
    dict(known_at=NOW+S), dict(expires_at=NOW), dict(max_requests=None),
    dict(max_requests=False), dict(max_requests=0),
    dict(scope=replace(LIMIT.scope, plan_ids=frozenset({11, 12}))),
    dict(counter=replace(LIMIT.counter, unit='bytes')),
], ids=['not-known', 'expired', 'unknown', 'flag', 'zero', 'missing-plan', 'different-unit'])
def test_no_bound_without_current_complete_lifecycle_ceiling(change):
    with pytest.raises(ValueError):
        marginal_bound(replace(LIMIT, **change), (CARD,), cutoff=NOW)


def test_current_price_and_ceiling_must_cover_the_remaining_utc_day():
    for ceiling, plan in [(replace(LIMIT, expires_at=NOW+S), CARD),
                          (LIMIT, replace(CARD, expires_at=NOW+S))]:
        with pytest.raises(ValueError):
            marginal_bound(ceiling, (plan,), cutoff=NOW)
    assert marginal_bound(LIMIT, (replace(CARD, expires_at=at(0)),), cutoff=NOW).upper_cents == 2

"""Hypothetical USD result for one closed UTC day of an invented replay.

The caller declares which trade book owns this usage and the complete set
of plan IDs for the date. The source systems have different identity spaces.
Only this fixture's dedicated subscriptions are supported.
"""
from dataclasses import dataclass
from datetime import date, datetime, time, timezone
from decimal import Context, Decimal, DecimalException, Inexact, localcontext

from backend.engines.accounting import expenses, trades
from backend.engines.telemetry.usage import Scope as UsageScope

VERSION = 'synthetic-combined-v1'


@dataclass(frozen=True)
class StatementScope:
    day: date
    book: trades.Scope
    usage: UsageScope
    plan_ids: frozenset[int]


@dataclass(frozen=True)
class CombinedStatement:
    scope: StatementScope
    cutoff: datetime
    trading: trades.Statement
    expenses: expenses.Expenses  # Full billing history, including earlier allowance use.
    daily_lines: tuple[expenses.Line, ...]
    operating_cost_usd: Decimal | None
    combined_usd: Decimal | None
    status: str  # unknown, estimated or costs-confirmed. Open gains remain hypothetical.
    issues: tuple[str, ...]
    producer: str = 'Accounting'
    mode: str = 'synthetic'
    version: str = VERSION


def _validate(scope, cutoff):
    if (type(scope) is not StatementScope or type(scope.day) is not date
            or type(cutoff) is not datetime or cutoff.tzinfo is not timezone.utc
            or cutoff.date() <= scope.day):
        raise ValueError('Expected a closed UTC service day and UTC cutoff')
    if (type(scope.book) is not trades.Scope or type(scope.usage) is not UsageScope
            or type(scope.plan_ids) is not frozenset or not scope.plan_ids
            or type(scope.book.price_tick) is not Decimal
            or type(scope.book.quantity_step) is not Decimal):
        raise ValueError('Expected a replay book, usage scope and plan inventory')
    usage = scope.usage
    ids = (usage.run_id, usage.book_id, usage.session_id, *scope.plan_ids)
    if any(type(value) is not int or value <= 0 for value in ids):
        raise ValueError('Invalid usage or plan identity')


def _trading_day(deliveries, scope, cutoff):
    statements = trades.trade_statements(deliveries, cutoff=cutoff)
    if len(statements) != 1 or statements[0].scope != scope.book:
        raise ValueError('Expected one statement for the declared book')
    statement, = statements
    if (statement.version != 'simulated-trades-v1' or statement.producer != 'Accounting'
            or statement.cutoff != cutoff or statement.scope.mode != 'replay'
            or statement.scope.currency != 'USD'):
        raise ValueError('Incompatible trading statement')

    # A cumulative gain from an earlier lot is not a daily gain. Require a
    # flat start, allow external USD flows, and never reprice incoming assets.
    start = datetime.combine(scope.day, time.min, timezone.utc)
    for event in statement.inputs:
        if event.at.date() != scope.day:
            raise ValueError('Trade evidence outside the service day')
        if isinstance(event.data, trades.Opening) and (event.at != start or event.data.quantity):
            raise ValueError('A daily replay must start flat at midnight UTC')
        if isinstance(event.data, trades.Transfer) and event.data.unit != 'USD':
            raise ValueError('Asset transfers require separate period valuation')
    return statement


def _daily_lines(report, scope, cutoff):
    if (report.version != 'synthetic-expenses-v1' or report.producer != 'Accounting'
            or report.usage_version != 'synthetic-usage-v1' or report.mode != 'synthetic'
            or report.cutoff != cutoff or report.currency != 'USD'):
        raise ValueError('Incompatible operating expenses')

    # A different scope can consume allowance before the selected date.
    # Check the whole reconciled history, including missing and unpriced attempts.
    owners = {owner for row in report.coverage for owner, _ in row.expected}
    owners.update(item.attempt.scope for item in report.unmatched)
    owners.update(item.delivery.attempt.scope for line in report.lines for item in line.allocations)
    if owners - {scope.usage}:
        raise ValueError('Shared usage cannot be attributed to this book')

    lines = tuple(line for line in report.lines if line.day == scope.day)
    active = {line.charge.plan_id for line in lines if line.charge.unit is None}
    if active - scope.plan_ids:
        raise ValueError('Unexpected plan for this date')
    issues = set(report.issues)
    if scope.plan_ids - active:
        issues.add('missing_plan')
    if not any(row.day == scope.day for row in report.coverage):
        issues.add('incomplete_coverage')
    return lines, issues


def combined_statement(deliveries, rows, *, scope, cutoff, plans, coverage, postings=(), budgets=()):
    """Replay both sources at one cutoff. A later call never mutates an earlier result."""
    _validate(scope, cutoff)
    trading = _trading_day(deliveries, scope, cutoff)
    report = expenses.operating_expenses(rows, plans=plans, coverage=coverage, cutoff=cutoff,
                                         postings=postings, budgets=budgets)
    lines, issues = _daily_lines(report, scope, cutoff)
    spend = combined = None
    status = 'unknown'
    with localcontext(Context(prec=50)) as context:
        context.traps[Inexact] = True
        try:
            if not issues:
                spend = Decimal(sum(line.amount_cents for line in lines)).scaleb(-2)
            issues.update(trading.issues)
            if not issues and trading.trading_net_usd is not None:
                # Trading net already accounts for all incremental execution costs.
                combined = trading.trading_net_usd - spend
                estimated = (trading.fees.status == 'estimated'
                             or any(line.status == 'estimated' for line in lines))
                status = 'estimated' if estimated else 'costs-confirmed'
        except DecimalException as error:
            raise ValueError('Amounts exceed exact arithmetic bounds') from error
    return CombinedStatement(scope, cutoff, trading, report, lines, spend, combined,
                             status, tuple(sorted(issues)))

"""One fixed market day through real offline decisions, execution, and reporting."""
from dataclasses import replace
from decimal import Decimal as D
from itertools import count

import pytest

from backend.engines.accounting import trades
from backend.engines.execution.session import replay
from backend.engines.reporting.session import statement, summary
from backend.engines.research.session import BAR, CLOSE, FIRST, NOTICE, SECOND
from backend.engines.strategy.intraday import decide
from backend.engines.telemetry import decision_time


@pytest.fixture(scope='module')
def late():
    return replay()


@pytest.fixture(scope='module')
def timely():
    return replay(late=False)


def test_halted_leader_skips_the_slot_without_trading_a_replacement(late):
    halt, entry = late.reviews[:2]
    listing = halt.frame.request.market.current.watchlist
    row, = [row for row in listing.rows if row.instrument == 'SPY']
    assert row.status.halted and row.reasons == ('halted',)
    assert listing.members == ('QQQ', 'IWM')
    assert halt.decision.action == 'wait' and halt.risk is None
    assert all(u.at >= entry.decision.at for u in late.updates)
    assert entry.decision.at == FIRST + BAR + 6 * SECOND
    assert entry.risk.reservation.proposal.scope.symbol == 'SPY'


def test_held_target_has_priority_over_a_fresh_breakout_even_without_the_entry_halt(late):
    entry, exit_review, skip, again = late.reviews[1:5]
    request = exit_review.frame.request
    assert request.entries_halted and exit_review.frame.account.halted
    assert exit_review.risk.reservation.side == 'sell'
    unrestricted = replace(request, entries_halted=False)
    assert decide(unrestricted).action == 'sell_candidate'
    assert decide(replace(unrestricted, fills=())).action == 'buy_candidate'
    assert skip.risk is None and skip.decision.reason == 'Five-minute re-entry cooldown'
    sold, = [u for u in late.updates if u.phase == 'reconciled' and u.at < skip.decision.at
             and u.reservation.side == 'sell']
    assert skip.decision.inventory.flat_at == sold.at > sold.confirmed[0].at
    assert skip.decision.at < sold.at + BAR <= again.decision.at
    assert again.risk.reservation.side == 'buy'
    assert again.decision.plan.watchlist != entry.decision.plan.watchlist
    assert again.decision.plan.quote.event_at > again.frame.request.market.bars[-1].event_at


def test_calendar_correction_stops_scanning_but_preserves_stop_and_trend_exits(late):
    before, revised = late.reviews[4:6]
    earlier = before.frame.request.market
    assert earlier.at < NOTICE < revised.decision.at
    assert earlier.clock.session.closes_at > CLOSE and not earlier.clock.session.early_close
    request = revised.frame.request
    market = request.market
    assert market.clock.session.early_close and market.clock.session.closes_at == CLOSE
    assert market.current.issues == ('no_normal_session',)
    assert revised.decision.reason == 'Current bid crossed the stop reference'
    assert revised.risk.reservation.side == 'sell'
    assert decide(replace(request, market=replace(market, bars=()))).action == 'sell_candidate'
    neutral = replace(market.quote, bid='105.00', ask='105.01')
    trend = decide(replace(request, market=replace(market, quote=neutral)))
    assert trend.reason == 'Closed-bar trend invalidation'


def test_overdue_receipt_stays_supervised_without_new_execution_through_close(late):
    close = late.at_close
    assert close.shares == D('0.04') and close.accounted_shares == D('0.08')
    assert close.pending_shares == D('-0.04') and close.pending_cash == D('3.91561672')
    assert close.working == 0 and close.reserved == D('0.08')
    ticks = [r for r in late.reviews if NOTICE + 15 * SECOND < r.decision.at < CLOSE + 10 * SECOND]
    assert {r.decision.at for r in ticks} >= {CLOSE - SECOND * 10, CLOSE, CLOSE + 5 * SECOND}
    assert all(r.frame.request.pending_order and r.decision.action == 'wait'
               and r.decision.inventory is None and r.risk is None for r in ticks)
    assert all(b.supervised and b.reserved == close.reserved for b in late.balances
               if NOTICE + 15 * SECOND < b.at <= CLOSE + 10 * SECOND)
    assert not any(u.match for u in late.updates if u.at >= CLOSE)
    final = late.balances[-1]
    assert final.supervised and final.shares == final.accounted_shares == D('0.04')
    assert final.reserved == final.pending_cash == final.working == 0
    assert final.cash == final.accounted_cash == close.cash
    assert late.reviews[-1].decision.inventory.quantity == final.shares
    assert 'closed' in late.reviews[-1].decision.reason


def test_before_close_confirmation_allows_only_a_new_sale_of_the_remaining_shares(late, timely):
    shared = tuple(u for u in late.updates if u.at < CLOSE - 120 * SECOND)
    assert shared == timely.updates[:len(shared)]
    partial, retry = [u for u in timely.updates if u.at > NOTICE and u.match]
    assert retry.reservation.identifier != partial.reservation.identifier
    assert retry.reservation.side == 'sell'
    assert retry.reservation.quantity == retry.match.quantity == D('0.04')
    settled, = [u for u in timely.updates if u.phase == 'reconciled'
                and u.reservation == partial.reservation]
    assert settled.at < retry.reservation.proposal.at < retry.match.quote.event_at < CLOSE
    assert not timely.at_close.supervised
    assert timely.at_close.shares == timely.at_close.accounted_shares == 0


@pytest.mark.parametrize('ending', ['late', 'timely'])
def test_cash_and_shares_track_every_fill_once_across_knowledge_cutoffs(ending, request):
    session = request.getfixturevalue(ending)
    for row in session.balances:
        signed = [(u.match.quantity if u.reservation.side == 'buy' else -u.match.quantity, u.match.price)
                  for u in session.updates if u.match and u.at <= row.at]
        assert row.shares == sum(q for q, _ in signed) == row.accounted_shares + row.pending_shares
        cash = D('10000') - sum(price * (q + abs(q) * D('0.0002')) for q, price in signed)
        assert row.cash == cash == row.accounted_cash + row.pending_cash
    for balance in (session.at_close, session.balances[-1]):
        account, = trades.trade_statements(session.deliveries, cutoff=balance.at)
        assert account.open_quantity == balance.accounted_shares
        assert D('10000') + account.cash_change_usd == balance.accounted_cash


def test_stale_mark_withholds_unfinished_day_total_and_flat_control_pays_every_cost(late, timely):
    unfinished = statement(late).revisions[-1].accounting
    assert unfinished.trading.open_quantity == D('0.04')
    assert unfinished.status == 'unknown' and unfinished.combined_usd is None
    assert unfinished.issues == ('expired_mark',)
    assert unfinished.trading.fees.additional_cost_usd == D('0.00573512')
    complete = statement(timely).revisions[-1].accounting
    assert complete.status == 'costs-confirmed' and complete.trading.open_quantity == 0
    assert complete.trading.fees.additional_cost_usd == D('0.00651840')
    assert complete.operating_cost_usd == unfinished.operating_cost_usd == D('1.00')
    assert complete.combined_usd == timely.at_close.cash - 10000 - complete.operating_cost_usd

    for session, daily, expected in ((late, unfinished, 5), (timely, complete, 6)):
        metered = sum(len(line.allocations) for line in daily.daily_lines)
        buy_ceilings = [
            review.risk.reservation.bound.ceiling.max_requests
            for review in session.reviews if review.decision.action == 'buy_candidate'
        ]
        assert metered == expected <= min(buy_ceilings)


def test_measuring_real_stages_cannot_change_decisions_or_simulated_delays(monkeypatch, late):
    ticks = count(1_000, 37)
    monkeypatch.setattr(decision_time, 'perf_counter_ns', lambda: next(ticks))
    samples = []
    measured = replay(samples=samples)
    assert measured == late
    assert [s.cutoff for s in samples if s.stage == 'decision'] == [r.decision.at for r in late.reviews]
    assert {s.stage for s in samples} == {'decision', 'dispatch', 'match'}
    assert all(s.elapsed_ns == 37 for s in samples)
    report = statement(measured)
    assert report == statement(late)
    lines = tuple(summary(measured, report))
    assert any('receipt delay 302s' in line for line in lines)
    assert any('Early close' in line and 'supervision required' in line for line in lines)

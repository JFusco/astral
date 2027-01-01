"""Inputs and guards shared by simulated dispatch and each later match."""
from dataclasses import dataclass, replace
from datetime import timedelta

from backend.engines.accounting import expenses, marginal
from backend.engines.risk import reservations as risk, shadow
from backend.engines.strategy import intraday
from backend.engines.strategy.inventory import Confirmed
from backend.engines.strategy.market import exact, executable, require, utc, validate_scope


@dataclass(frozen=True, slots=True)
class Frame:
    """Current observations. Venue balances include every prior match.

    Strategy sees delivered confirmations only. Once dispatched, include this
    order in both the pending flag and the complete working order inventory.
    """
    request: intraday.Request
    account: risk.Account
    ceiling: marginal.Ceiling | None = None
    plans: tuple[expenses.Plan, ...] = ()


def history(fills, at):
    require(type(fills) is tuple, 'Missing confirmed history')
    by_id = {}
    for fill in fills:
        require(type(fill) is Confirmed and utc(fill.known_at) and fill.known_at <= at
                and by_id.setdefault(fill.fill_id, fill) == fill, 'Conflicting or future fill')
    return by_id


def _external(account, order, ask):
    """Remove only our exact acknowledged remainder from a full readback."""
    reserved = order.reserved
    own = tuple(w for w in account.working if w.identifier == reserved.identifier)
    if order.dispatched_at is None:
        require(not own, 'Order already visible before dispatch')
        return account
    require(len(own) == 1, 'Missing or ambiguous working order')
    row, = own
    statuses = ('pending_cancel',) if order.cancel_at else (
        ('partially_filled',) if order.matches else ('new',))
    require(row.symbol == account.scope.symbol and row.book == 'intraday'
            and row.side == reserved.side and row.limit == reserved.limit
            and row.quantity == order.remaining and row.status in statuses
            and (reserved.side == 'sell' or row.ask == ask), 'Working order changed')
    return replace(account, working=tuple(w for w in account.working if w is not row))


def _residual(account):
    return account.equity - account.cash - sum(h.market_value for h in account.holdings)


def _lots(account):
    return {h.symbol: (h.quantity, h.intraday, h.cost_basis) for h in account.holdings}


def _entry(order, frame, external, bid, book):
    reserved, original = order.reserved, order.initial
    plan = reserved.proposal.plan
    req = frame.request
    require(req.terms == plan.terms and bid > plan.stop and req.market.at < plan.expires_at,
            'Original entry terms, stop or expiry failed')
    # Isolate this order. Equity cannot silently stay unchanged through a
    # cash debit and a lower mark, or an unrelated holding disappearing.
    require(exact(external.cash, zero=True) and exact(external.equity)
            and _residual(external) == _residual(original.account), 'Inconsistent equity or cash')
    equity_adjustment = risk.ZERO
    if order.matches:
        # Isolate the proved purchase. Only planner reproduction uses the
        # equity adjustment. The server and exposure caps use current equity.
        ours = next(h for h in external.holdings if h.symbol == req.market.scope.symbol)
        debit = sum(m.quantity * m.price + m.fee for m in order.matches)
        require(ours.quantity == ours.intraday and ours.cost_basis == ours.quantity * reserved.limit
                and external.cash + debit == original.account.cash,
                'Unreconciled partial purchase')
        equity_adjustment = debit - ours.market_value
        external = replace(external, holdings=tuple(h for h in external.holdings if h is not ours),
                           cash=external.cash + debit)
    require(external.cash == original.account.cash and _lots(external) == _lots(original.account),
            'Funding or inventory changed during entry')
    external = replace(external, cash=book.spendable_cash(external.cash))
    clean = replace(req, fills=original.request.fills, pending_order=False)
    candidate = intraday.decide(clean)
    require(candidate.action == 'buy_candidate', candidate.reason)
    require(candidate.plan.watchlist == plan.watchlist, 'Watchlist version changed')
    result = shadow.recheck_entry(
        clean, candidate, account=external, quantity=reserved.quantity,
        ceiling=frame.ceiling, plans=frame.plans, equity_adjustment=equity_adjustment)
    require(result.reservation is not None, result.reason)
    bound = result.reservation.bound
    require(bound.ceiling == reserved.bound.ceiling and bound.plan == reserved.bound.plan
            and bound.upper_cents == reserved.bound.upper_cents, 'Changed cost registration')
    # A lower ask cannot shrink cash or exposure reserved for the resting limit.
    risk.entry_bound(original.request, reserved.proposal, external, reserved.quantity,
                     reserved.notional, reserved.bound, equity_adjustment=equity_adjustment)


def revalidate(order, frame, book):
    """Check current facts independently. Never replace the retained plan or limit."""
    reserved, original = order.reserved, order.initial
    proposal, req, account = reserved.proposal, frame.request, frame.account
    market = req.market
    scope, now = market.scope, market.at
    validate_scope(scope, now)
    buying = reserved.side == 'buy'
    require(type(req) is intraday.Request and type(account) is risk.Account
            and scope == proposal.scope == account.scope
            and intraday.decide(original.request) == proposal, 'Changed scope or proposal')
    require(req.pending_order is (order.dispatched_at is not None)
            and history(req.fills, now) == history(original.request.fills + order.confirmed, now),
            'Unreconciled order or fill history')
    bid, ask = executable(market, held=not buying)
    require(market.clock.session == original.request.market.clock.session
            and market.clock.event_at >= order.last_clock
            and market.quote.event_at >= order.last_quote, 'Session changed or observation regressed')
    held = risk.readback(account, now, order.remaining, ask, buying=buying)
    require(account.minimum == original.account.minimum
            and order.last_observed <= account.observed_at
            and now - account.observed_at <= timedelta(seconds=15)
            and (not order.dispatched_at or account.observed_at >= order.dispatched_at)
            and (not order.matches or account.observed_at >= order.matches[-1].at),
            'Stale or changed account evidence')
    expected = proposal.inventory.quantity + (order.matched if buying else -order.matched)
    require(held == expected, 'Venue inventory differs from matches')
    external = _external(account, order, ask)
    if buying:
        _entry(order, frame, external, bid, book)
    else:
        shadow.check_exit(reserved, external, market, order.remaining)

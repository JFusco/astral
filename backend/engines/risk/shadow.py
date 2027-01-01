"""Disposable simulator comparison for P12. No startup, broker or order writes.

The simulator sees an invented account snapshot, attributed holdings represented
by synthetic historical fills, and the supplied outstanding orders. Only
risk_payload is invoked. The temporary ledger never receives the candidate.
"""
from dataclasses import replace
from decimal import Context, Decimal, localcontext
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from backend.engines.risk import reservations as rules

_BAD = (ValueError, TypeError, AttributeError, ArithmeticError, KeyError, IndexError)


def _seed(store, account, decision):
    from backend.store import dumps

    stamp = account.observed_at.isoformat()
    scope, quote = account.scope, decision.quote
    balances = dict(cash=str(account.cash), equity=str(account.equity),
                    trading_blocked=account.trading_blocked, account_blocked=account.account_blocked,
                    trade_suspended_by_user=account.trade_suspended_by_user,
                    status='ACTIVE' if account.active else 'BLOCKED')
    positions = [dict(symbol=h.symbol, qty=str(h.quantity), market_value=str(h.market_value),
                      cost_basis=str(h.cost_basis)) for h in account.holdings]
    store.put('account_snapshot', dict(at=stamp, account=balances, positions=positions,
                                       clock=dict(is_open=account.session_open)))
    store.put('assets', {scope.symbol: dict(at=account.metadata_at.isoformat(), type='etf',
              broker_symbol=scope.symbol, tradable=account.tradable, minimum=str(account.minimum),
              increment=str(scope.quantity_step), price_increment=str(scope.price_tick))})
    quotes = {row.symbol: dict(ask=str(row.ask) if row.ask is not None else None, at=stamp)
              for row in (*account.holdings, *account.working)}
    quotes[scope.symbol] = dict(at=quote.event_at.isoformat(), bid=str(quote.bid), ask=str(quote.ask))
    store.put('quotes', quotes)
    store.put('risk_marks', dict(day_equity=str(account.day_equity), highwater=str(account.highwater)))
    store.put('halted', account.halted)
    store.put('risk_latch', account.latched)

    def seed_order(key, book, payload, status):
        request = dict(intent=dict(strategy_id=book), payload=payload)
        store.db.execute('INSERT INTO orders VALUES(?,?,?,?,0,0,?,?)',
                         (key, dumps(request), dumps(payload), status, stamp, stamp))

    for holding in account.holdings:
        for owner, qty in (('intraday', holding.intraday), ('manual', holding.quantity - holding.intraday)):
            if qty:
                key = f'holding-{holding.symbol}-{owner}'
                seed_order(key, owner, dict(symbol=holding.symbol, side='buy'), 'filled')
                fill = dict(client_id=key, symbol=holding.symbol, quantity=str(qty), side='buy', at=stamp)
                store.db.execute('INSERT INTO fills VALUES(?,?,?,?)', (key, key, stamp, dumps(fill)))
    for order in account.working:
        payload = dict(symbol=order.symbol, side=order.side, qty=str(order.quantity), filled_qty='0',
                       type='market' if order.limit is None else 'limit',
                       limit_price=str(order.limit) if order.limit is not None else None)
        seed_order('working-' + order.identifier, order.book, payload, order.status)


def _compare(account, decision, side, notional):
    # Lazy imports keep the pure checks independent of the service modules.
    from backend.config import Settings
    from backend.engine import Engine, RuleViolation
    from backend.store import Store

    with TemporaryDirectory(prefix='astral-shadow-') as directory:
        config = Settings(mode='simulator', db_path=Path(directory) / 'study.sqlite')
        store = Store(config.db_path, config.mode)
        try:
            _seed(store, account, decision)
            engine = Engine(config, store, broker=object())
            engine.connected = account.connected
            intent = dict(client_order_id='synthetic-comparison', symbol=account.scope.symbol,
                          side=side, execution='patient' if side == 'buy' else 'bounded',
                          notional=str(notional), strategy_id='intraday')
            store.db.execute('PRAGMA query_only=ON')
            try:
                with localcontext(Context(prec=28)):
                    result = engine.risk_payload(intent, shadow=True, as_of=decision.at.isoformat())
            except RuleViolation as veto:
                return rules.Shadow(False, str(veto))
            if (result['type'] != 'limit' or result['symbol'] != account.scope.symbol
                    or result['side'] != side):
                return rules.Shadow(False, 'Incompatible simulator response')
            return rules.Shadow(True, 'Simulator accepted', Decimal(result['qty']),
                                Decimal(result['limit_price']))
        finally:
            store.close()


def working_on(account, symbol):
    """Resolve pending-order aliases exactly as the simulator does."""
    from backend.engine import symbol_for

    return any(symbol_for(order.symbol) == symbol for order in account.working)


def check_exit(reserved, account, market, remaining):
    """Recheck the existing sell intent without asking for a second signal."""
    proposal = reserved.proposal
    rules.require(reserved.side == 'sell' and market.scope == account.scope == proposal.scope
                  and rules.exact(remaining) and remaining <= reserved.quantity,
                  'Wrong pending exit')
    decision = replace(proposal, quote=market.quote, at=market.at)
    shadow = _compare(account, decision, 'sell', remaining * Decimal(market.quote.ask))
    rules.require(shadow.allowed, shadow.reason)
    rules.require(shadow.quantity == remaining and remaining >= account.minimum
                  and 0 < shadow.limit <= Decimal(market.quote.bid)
                  and not shadow.limit % account.scope.price_tick
                  and not working_on(account, account.scope.symbol), 'Incompatible exit readback')


def recheck_entry(request, proposal, *, account, quantity, ceiling, plans, equity_adjustment):
    """Replay a proved isolated purchase without changing the retained claims."""
    return ReservationBook()._assess(
        request, proposal, cutoff=proposal.at, account=account, quantity=quantity,
        ceiling=ceiling, plans=plans, equity_adjustment=equity_adjustment)


class ReservationBook:
    """Single replay writer. No release on time, restart or presumed execution.

    Retain the same instance for the series. A local reservation has no
    acknowledgement until Execution and Accounting reconcile the final total.
    No entry rule prevents a separately reconciled exit in another name.
    """

    def __init__(self):
        self._reservations = {}
        self._schedule = None
        self._series = None
        self._last = None
        self._settled_at = None
        self._cash_ceiling = None
        self._unknown_sale_gross = rules.ZERO

    @property
    def reservations(self):
        return tuple(self._reservations.values())

    def spendable_cash(self, cash):
        """Allow reported unknown-fee proceeds without adding them to buying power."""
        rules.require(rules.exact(cash, zero=True), 'Invalid risk inputs')
        if self._cash_ceiling is None:
            return max(rules.ZERO, cash - self._unknown_sale_gross)
        rules.require(cash <= self._cash_ceiling + self._unknown_sale_gross,
                      'Cash exceeds reconciled funds')
        return min(cash, self._cash_ceiling)

    def assess(self, request, proposal, *, cutoff, account, quantity, ceiling=None, plans=()):
        """Admit an exact number of shares or veto. Never submit or assume a fill."""
        return self._assess(request, proposal, cutoff=cutoff, account=account, quantity=quantity,
                            ceiling=ceiling, plans=plans)

    def _assess(self, request, proposal, *, cutoff, account, quantity, ceiling, plans,
                equity_adjustment=rules.ZERO):
        shadow = None
        with localcontext(Context(prec=80)):
            try:
                decision = rules.validate(request, proposal, account, cutoff, quantity)
                scope = decision.scope
                series = (scope.run, scope.book, scope.session, scope.venue, scope.source, scope.feed)
                if self._series not in (None, series) or self._last and cutoff < self._last:
                    raise ValueError('Different book or decreasing cutoff')
                if self._settled_at and (cutoff <= self._settled_at
                                         or account.observed_at < self._settled_at):
                    raise ValueError('Need fresh evidence after settlement')
                self._series, self._last = series, cutoff
                side = 'buy' if decision.action == 'buy_candidate' else 'sell'
                if scope.symbol in self._reservations:
                    raise ValueError('Duplicate or unreconciled reservation')
                notional = quantity * Decimal(decision.quote.ask)
                bound = cost_error = None
                if side == 'buy':
                    try:
                        bound = rules.current_cost(decision, ceiling, plans)
                        # Pin valid pricing for retries even if this size is vetoed.
                        schedule = (ceiling.scope.usage, ceiling.counter, ceiling.max_requests, bound.plan)
                        if self._schedule is not None and self._schedule != schedule:
                            raise ValueError('Changed cost registration')
                        self._schedule = schedule
                    except _BAD as error:
                        cost_error = error
                    account = replace(account, cash=self.spendable_cash(account.cash))
                shadow = _compare(account, decision, side, notional)
                if not shadow.allowed:
                    return rules.Result(cutoff, shadow.reason, shadow, None)
                if working_on(account, scope.symbol):
                    raise ValueError('Working order for this instrument')
                if (shadow.quantity != quantity or quantity < account.minimum
                        or shadow.limit <= 0 or shadow.limit % scope.price_tick):
                    raise ValueError('Simulator size or limit mismatch')
                if side == 'buy':
                    if self._reservations:
                        raise ValueError('An earlier reservation still needs reconciliation')
                    if shadow.limit != Decimal(decision.quote.bid):
                        raise ValueError('Unexpected entry limit')
                    if cost_error is not None:
                        raise cost_error
                    rules.entry_bound(request, decision, account, quantity, notional, bound,
                                      equity_adjustment=equity_adjustment)
                    origin = decision.plan.identity
                else:
                    if quantity > decision.inventory.quantity or shadow.limit > Decimal(decision.quote.bid):
                        raise ValueError('Insufficient inventory or invalid exit limit')
                    origin = decision.inventory.plan.identity
                key = (side, origin, cutoff.isoformat(), decision.quote.source_id, quantity.normalize())
                identifier = sha256(repr(key).encode()).hexdigest()
                reservation = rules.Reservation(identifier, decision, side, quantity,
                                                shadow.limit, notional, bound)
            except _BAD as error:
                reason = str(error) if type(error) is ValueError else 'Invalid risk inputs'
                return rules.Result(cutoff, reason, shadow, None)
            self._reservations[scope.symbol] = reservation
            if self._cash_ceiling is None and rules.exact(account.cash, zero=True):
                self._cash_ceiling = (account.cash if side == 'buy'
                                      else self.spendable_cash(account.cash))
            return rules.Result(cutoff, 'Reserved in replay', shadow, reservation)

    def reconcile(self, reserved, terminal, deliveries, *, account, cutoff):
        """Release only the exact retained reservation against a final venue report."""
        symbol = reserved.proposal.scope.symbol
        with localcontext(Context(prec=80)):
            rules.require(self._reservations.get(symbol) is reserved and rules.utc(cutoff)
                          and cutoff >= self._last, 'No matching active reservation')
            statement = rules.verify_settlement(reserved, terminal, deliveries, account, cutoff)
            rules.require(not working_on(account, symbol)
                          and all(o.identifier != reserved.identifier for o in account.working),
                          'Order still working')
            # A stale cash readback must never fund the next buy. Unknown
            # sale proceeds add no buying power and never prevent an exit.
            change = statement.cash_change_usd
            rules.require(reserved.side != 'buy' or change is not None, 'Unknown purchase cost')
            if change is None:
                self._unknown_sale_gross += terminal.quantity * reserved.limit
            elif self._cash_ceiling is not None:
                self._cash_ceiling += change
            self._last = self._settled_at = cutoff
            del self._reservations[symbol]
            return statement

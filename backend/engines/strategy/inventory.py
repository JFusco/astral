"""Replay confirmed execution deltas. No order state, persistence or sizing authority."""
from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal
from hashlib import sha256

from backend import risk
from backend.engines.accounting.trades import Scope
from backend.engines.scanner.watchlist import Quote
from backend.engines.strategy.market import exact, require, utc


@dataclass(frozen=True, slots=True)
class Terms:
    equity: Decimal
    cash_cap: Decimal
    notional_cap: Decimal
    minimum: Decimal
    fee_bps: Decimal


@dataclass(frozen=True, slots=True)
class Plan:
    scope: Scope
    terms: Terms
    as_of: datetime
    watchlist: str
    expires_at: datetime
    quote: Quote
    planner_version: str
    input_sha256: str
    entry: Decimal
    stop: Decimal
    target: Decimal
    quantity: Decimal
    reward: Decimal
    loss: Decimal
    identity: str = ''

    def identifier(self):
        """Local content identity, not proof of origin or a signature."""
        return sha256(repr(replace(self, identity='')).encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class Confirmed:
    """One confirmed delta. Each buy carries the original planning references."""
    scope: Scope
    fill_id: str
    at: datetime
    known_at: datetime
    side: str
    quantity: Decimal
    plan: Plan | None = None


@dataclass(frozen=True, slots=True)
class Position:
    quantity: Decimal
    opened_at: datetime | None
    plan: Plan | None
    flat_at: datetime | None
    last_quote_id: str | None


def position(scope, fills, at):
    """Caller supplies complete history from a flat opening, including partials.

    Confirmation time on the closing delta includes final reconciliation.
    Redeliveries are harmless. An uncertain order must also be flagged at handoff.
    """
    require(type(fills) is tuple, 'Expected explicit confirmed fill history')
    seen = {}
    for item in fills:
        require(type(item) is Confirmed and utc(item.known_at), 'Invalid confirmation')
        if item.known_at > at:
            continue
        require(item.scope == scope and type(item.fill_id) is str and item.fill_id.strip()
                and utc(item.at) and item.at <= item.known_at and item.at.date() == at.date()
                and exact(item.quantity) and not item.quantity % scope.quantity_step
                and item.side in ('buy', 'sell'), 'Invalid fill identity, time or units')
        require(seen.setdefault(item.fill_id, item) == item, 'Conflicting confirmation')

    quantity = Decimal(0)
    plan = opened = flat = last_time = last_side = known = last_quote = None
    for item in sorted(seen.values(), key=lambda f: f.at):
        require(item.at != last_time or item.side == last_side, 'Ambiguous execution order')
        last_time, last_side = item.at, item.side
        known = max(item.known_at, known or item.known_at)
        if item.side == 'buy':
            ref = item.plan
            require(type(ref) is Plan and ref.scope == scope and ref.planner_version == risk.VERSION
                    and ref.identity == ref.identifier() and utc(ref.as_of) and ref.as_of < item.at
                    and (plan is None or ref == plan), 'Missing or conflicting original references')
            if not quantity:
                require(flat is None or ref.as_of > flat, 'Old entry reused after flatness')
                opened, plan, last_quote = item.at, ref, ref.quote.source_id
            quantity += item.quantity
        else:
            require(item.plan is None and item.quantity <= quantity, 'Unreconciled sale')
            quantity -= item.quantity
            if not quantity:
                opened = plan = None
                flat = known
    return Position(quantity, opened, plan, flat, last_quote)

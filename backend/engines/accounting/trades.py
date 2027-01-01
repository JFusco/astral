"""Pure USD statements for invented replay records. No account or audit adapters.

A fill is a confirmed execution delta at its actual price, including any spread,
slippage or price-embedded costs. Amounts and prices are Decimal. A statement
covers one book and instrument from its opening through the knowledge cutoff.
Cash is a change over that interval, never an inferred account balance.
"""
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Context, Decimal, DecimalException, Inexact, localcontext
from typing import Iterable


VERSION = 'simulated-trades-v1'
ZERO = Decimal(0)


@dataclass(frozen=True)
class Scope:
    run: str
    session: str
    book: str
    symbol: str
    venue: str
    source: str
    feed: str
    quantity_step: Decimal
    price_tick: Decimal
    currency: str = 'USD'
    mode: str = 'replay'


@dataclass(frozen=True)
class Opening:
    quantity: Decimal  # Explicit zero establishes a flat opening.
    basis_per_unit_usd: Decimal | None


@dataclass(frozen=True)
class Transfer:
    amount: Decimal  # Signed. Asset withdrawals remove FIFO basis without a sale.
    unit: str
    basis_per_unit_usd: Decimal | None = None


@dataclass(frozen=True)
class Fill:
    order_id: str
    side: str
    quantity: Decimal
    price_usd: Decimal
    charge_ids: tuple[str, ...] | None  # () confirms zero, None lacks coverage.
    net_cash_usd: Decimal | None = None  # Signed, after included charges only.


@dataclass(frozen=True)
class Fee:
    charge_id: str
    treatment: str  # standalone-usd, included-usd, embedded-usd or asset-debit
    amount: Decimal | None  # Positive debit in USD or units of the acquired asset.
    unit: str
    status: str  # confirmed, estimated or unknown


@dataclass(frozen=True)
class Mark:
    price_usd: Decimal


@dataclass(frozen=True)
class Event:
    scope: Scope
    producer: str
    event_id: str
    attempt_id: str
    revision_id: str
    at: datetime
    known_at: datetime
    data: Opening | Transfer | Fill | Fee | Mark
    previous_revision_id: str | None = None
    expires_at: datetime | None = None
    version: str = VERSION


@dataclass(frozen=True)
class Delivery:
    delivery_id: str
    event: Event


@dataclass(frozen=True)
class Fees:
    status: str
    standalone_usd: Decimal | None
    included_usd: Decimal | None
    embedded_usd: Decimal | None
    asset_quantity: Decimal | None
    asset_cost_usd: Decimal | None
    additional_cost_usd: Decimal | None  # Excludes costs already in prices.


@dataclass(frozen=True)
class Statement:
    scope: Scope
    cutoff: datetime
    inputs: tuple[Event, ...]
    external_cash_flow_usd: Decimal
    cash_change_usd: Decimal | None
    fees: Fees
    realized_usd: Decimal | None
    open_quantity: Decimal | None
    open_basis_usd: Decimal | None
    mark_at: datetime | None
    marked_value_usd: Decimal | None
    unrealized_usd: Decimal | None
    trading_net_usd: Decimal | None
    issues: tuple[str, ...]
    producer: str = 'Accounting'
    version: str = VERSION


def _utc(value):
    if not isinstance(value, datetime) or value.utcoffset() != timedelta(0):
        raise ValueError('UTC timestamps required')


def _ids(*values):
    if any(type(v) is not str or not v or v.strip() != v for v in values):
        raise ValueError('Missing or invalid identity')


def _amount(value, *, step=None, signed=False):
    if type(value) is not Decimal or not value.is_finite() or (not signed and value < 0):
        raise ValueError('Expected an exact finite amount')
    if step is not None and value % step:
        raise ValueError('Amount violates quantity step or price tick')


def _validate(event):
    scope, data = event.scope, event.data
    _ids(scope.run, scope.session, scope.book, scope.symbol, scope.venue, scope.source,
         scope.feed, event.event_id, event.attempt_id, event.revision_id)
    if event.previous_revision_id is not None:
        _ids(event.previous_revision_id)
    if (event.version != VERSION or scope.mode != 'replay' or scope.currency != 'USD'
            or scope.symbol == 'USD'):
        raise ValueError('Unsupported replay scope or version')
    for increment in (scope.quantity_step, scope.price_tick):
        _amount(increment)
        if not increment:
            raise ValueError('Positive increments required')
    _utc(event.at)
    if event.at > event.known_at:
        raise ValueError('First usable time precedes occurrence')
    producers = {Mark: 'Research', Fill: 'Execution', Fee: 'Execution',
                 Opening: 'Accounting', Transfer: 'Accounting'}
    if type(data) not in producers or event.producer != producers[type(data)]:
        raise ValueError('Unknown event or producer')
    if event.expires_at is not None:
        _utc(event.expires_at)
        if not isinstance(data, (Mark, Fee)) or event.expires_at <= event.at:
            raise ValueError('Invalid expiry')
    if isinstance(data, (Fill, Mark)):
        _amount(data.price_usd, step=scope.price_tick)
        if not data.price_usd:
            raise ValueError('Positive price required')
    if isinstance(data, Mark) and event.expires_at is None:
        raise ValueError('A mark must expire')
    if isinstance(data, Fill):
        _ids(data.order_id)
        _amount(data.quantity, step=scope.quantity_step)
        if not data.quantity or data.side not in ('buy', 'sell'):
            raise ValueError('Expected a positive execution delta')
        if data.charge_ids is not None:
            if type(data.charge_ids) is not tuple:
                raise ValueError('Expected charge identities')
            _ids(*data.charge_ids)
            if len(set(data.charge_ids)) != len(data.charge_ids):
                raise ValueError('Duplicate charge association')
        if data.net_cash_usd is not None:
            _amount(data.net_cash_usd, signed=True)
    elif isinstance(data, Fee):
        _ids(data.charge_id)
        asset = data.treatment == 'asset-debit'
        if (data.treatment not in ('standalone-usd', 'included-usd', 'embedded-usd', 'asset-debit')
                or data.unit != (scope.symbol if asset else 'USD')):
            raise ValueError('Invalid fee treatment or unit')
        if (data.status not in ('confirmed', 'estimated', 'unknown')
                or (data.amount is None) != (data.status == 'unknown')
                or (data.status == 'estimated' and event.expires_at is None)):
            raise ValueError('Invalid fee evidence')
        if data.amount is not None:
            _amount(data.amount, step=scope.quantity_step if asset else None)
    elif isinstance(data, (Opening, Transfer)):
        if isinstance(data, Opening):
            _amount(data.quantity, step=scope.quantity_step)
            incoming = data.quantity > 0
        else:
            if data.unit not in ('USD', scope.symbol):
                raise ValueError('Unsupported transfer unit')
            _amount(data.amount, step=None if data.unit == 'USD' else scope.quantity_step, signed=True)
            incoming = data.unit == scope.symbol and data.amount > 0
        if data.basis_per_unit_usd is not None:
            _amount(data.basis_per_unit_usd)
            if not incoming:
                raise ValueError('Basis only belongs to incoming inventory')


def _identity(data):
    if isinstance(data, Fee):
        return Fee, data.charge_id, data.treatment, data.unit
    if isinstance(data, Fill):
        return Fill, data.order_id, data.side
    if isinstance(data, Transfer):
        return Transfer, data.unit
    return type(data)


def _visible(deliveries, cutoff):
    """Resolve only visible chains. A correction cannot move a tied fill in FIFO."""
    received, histories = {}, defaultdict(dict)
    for delivery in deliveries:
        if type(delivery) is not Delivery or type(delivery.event) is not Event:
            raise ValueError('Expected an event delivery')
        event = delivery.event
        _utc(event.known_at)
        if event.known_at > cutoff:
            continue
        _ids(delivery.delivery_id)
        if type(event.scope) is not Scope:
            raise ValueError('Missing replay scope')
        _validate(event)
        history = histories[event.event_id]
        if (received.setdefault(delivery.delivery_id, event) != event
                or history.setdefault(event.revision_id, event) != event):
            raise ValueError('Conflicting duplicate')
    ordered = []
    for history in histories.values():
        chain = sorted(history.values(), key=lambda row: row.known_at)
        first = chain[0]
        if first.previous_revision_id is not None:
            raise ValueError('Missing original revision')
        for prior, row in zip(chain, chain[1:]):
            if (row.previous_revision_id != prior.revision_id or row.known_at <= prior.known_at
                    or row.scope != first.scope or row.at != first.at
                    or _identity(row.data) != _identity(first.data)):
                raise ValueError('Broken revision chain or changed economic identity')
        ordered.append((first.at, first.known_at, first.event_id, chain[-1]))
    return [item[-1] for item in sorted(ordered)]


def _known_total(values):
    total = ZERO
    for value in values:
        if value is None:
            return None
        total += value
    return total


def _fees(rows, cutoff, issues):
    """Bind charges to execution deltas before creating any lots."""
    charges, totals, used = {}, defaultdict(list), set()
    estimated = False
    for row in rows:
        fee = row.data
        if not isinstance(fee, Fee) or fee.charge_id in charges:
            continue
        amount = fee.amount
        if row.expires_at is not None and row.expires_at <= cutoff:
            issues.add('expired_fee')
            amount = None
        elif amount is None:
            issues.add('unknown_fee')
        elif fee.status == 'estimated':
            estimated = True
        charges[fee.charge_id] = (fee.treatment, amount)
        totals[fee.treatment].append(amount)

    debits, gross_cash, asset_costs = {}, ZERO, []
    for row in rows:
        fill = row.data
        if not isinstance(fill, Fill):
            continue
        buying = fill.side == 'buy'
        gross = fill.quantity * fill.price_usd * (-1 if buying else 1)
        gross_cash += gross
        attached = defaultdict(list)
        if fill.charge_ids is None or any(key not in charges for key in fill.charge_ids):
            issues.add('missing_fee_coverage')
            attached['included-usd'].append(None)
            if buying:
                attached['asset-debit'].append(None)
        for key in fill.charge_ids or ():
            if key not in charges:
                continue
            treatment, amount = charges[key]
            if treatment != 'standalone-usd' and key in used:
                raise ValueError('Ambiguous fee association')
            if treatment == 'asset-debit' and not buying:
                raise ValueError('Asset debit requires an acquisition')
            attached[treatment].append(amount)
            used.add(key)
        debit = _known_total(attached['asset-debit'])
        if debit is not None and debit > fill.quantity:
            raise ValueError('Asset debit exceeds acquisition')
        debits[row.event_id] = debit
        asset_costs.append(None if debit is None else debit * fill.price_usd)
        if fill.net_cash_usd is not None:
            included = attached['included-usd']
            cash_limit = gross - sum((amount for amount in included if amount is not None), ZERO)
            if (fill.net_cash_usd > cash_limit
                    or (None not in included and fill.net_cash_usd != cash_limit)):
                issues.add('unreconciled_fill_cash')
    unassigned = {kind for key, (kind, _) in charges.items()
                  if kind != 'standalone-usd' and key not in used}
    if unassigned:
        issues.add('unassigned_charge')

    def dollars(treatment):
        return None if 'missing_fee_coverage' in issues else _known_total(totals[treatment])

    standalone, included = dollars('standalone-usd'), dollars('included-usd')
    if 'asset-debit' in unassigned:
        asset_quantity = asset_cost = None
        debits = None
    else:
        asset_quantity = _known_total(debits.values())
        asset_cost = _known_total(asset_costs)
    if unassigned or 'unreconciled_fill_cash' in issues:
        cash_fees = None
    else:
        cash_fees = _known_total((standalone, included))
    additional = _known_total((cash_fees, asset_cost))
    status = 'unknown' if issues else 'estimated' if estimated else 'confirmed'
    fees = Fees(status, standalone, included, dollars('embedded-usd'),
                asset_quantity, asset_cost, additional)
    return fees, debits, None if cash_fees is None else gross_cash - cash_fees


def _fifo(rows, debits, issues):
    """Match surviving units at gross unit cost. Transfers carry no proceeds."""
    openings = [row for row in rows if isinstance(row.data, Opening)]
    if not openings:
        issues.add('missing_opening')
        return None, None, None
    opening = openings[0]
    if len(openings) > 1 or any(r.at < opening.at and not isinstance(r.data, Mark) for r in rows):
        raise ValueError('Expected a single opening before all movements')
    if debits is None or 'unreconciled_fill_cash' in issues:
        return None, None, None
    lots, realized = deque(), ZERO
    if opening.data.quantity:
        lots.append((opening.data.quantity, opening.data.basis_per_unit_usd))
    for row in rows:
        data = row.data
        if isinstance(data, Transfer):
            if data.unit == 'USD':
                continue
            quantity, basis = data.amount, data.basis_per_unit_usd
        elif not isinstance(data, Fill):
            continue
        elif data.side == 'buy':
            debit = debits[row.event_id]
            if debit is None:
                issues.add('unknown_received_quantity')
                lots.append((None, data.price_usd))
                continue
            quantity, basis = data.quantity - debit, data.price_usd
        else:
            quantity, basis = -data.quantity, None
        if quantity > 0:
            lots.append((quantity, basis))
        while quantity < 0:
            if not lots:
                issues.add('insufficient_same_book_inventory')
                return None, None, None
            units, cost = lots.popleft()
            if units is None:
                return None, None, None
            take = min(-quantity, units)
            if isinstance(data, Fill):
                if cost is None:
                    issues.add('missing_sold_basis')
                    realized = None
                elif realized is not None:
                    realized += take * (data.price_usd - cost)
            if take < units:
                lots.appendleft((units - take, cost))
            quantity += take
    if any(qty is None for qty, _ in lots):
        return realized, None, None
    basis = _known_total(None if cost is None else qty * cost for qty, cost in lots)
    if basis is None:
        issues.add('missing_open_basis')
    return realized, sum((qty for qty, _ in lots), ZERO), basis


def _statement(scope, rows, cutoff):
    issues = set()
    fees, debits, cash = _fees(rows, cutoff, issues)
    flows = sum((r.data.amount for r in rows if isinstance(r.data, Transfer)
                 and r.data.unit == 'USD'), ZERO)
    realized, quantity, basis = _fifo(rows, debits, issues)
    marks = [row for row in rows if isinstance(row.data, Mark)]
    mark = marks[-1] if marks else None
    value = None
    if quantity == 0:
        value = ZERO
    elif quantity is not None:
        if mark is None:
            issues.add('missing_mark')
        elif any(row.at == mark.at and (row.data, row.expires_at) != (mark.data, mark.expires_at)
                 for row in marks):
            issues.add('conflicting_marks')
        elif mark.expires_at <= cutoff:
            issues.add('expired_mark')
        else:
            value = quantity * mark.data.price_usd
    unrealized = None if value is None or basis is None else value - basis
    additional = fees.additional_cost_usd
    net = None
    if realized is not None and unrealized is not None and additional is not None:
        net = realized + unrealized - additional
    return Statement(scope, cutoff, rows, flows, None if cash is None else cash + flows,
                     fees, realized, quantity, basis, mark.at if mark else None,
                     value, unrealized, net, tuple(sorted(issues)))


def _by_book(rows):
    groups, scopes, charges = defaultdict(list), {}, {}
    run = None
    for row in rows:
        scope = row.scope
        key = (scope.book, scope.symbol)
        run = run or (scope.run, scope.session)
        if run != (scope.run, scope.session) or scopes.setdefault(key, scope) != scope:
            raise ValueError('Inconsistent replay scope')
        if isinstance(row.data, Fee):
            # Two reports of the same charge must agree before we count it once.
            terms = (scope, row.at, row.data, row.expires_at)
            if charges.setdefault(row.data.charge_id, terms) != terms:
                raise ValueError('Conflicting reports of one economic charge')
        groups[key].append(row)
    for key in sorted(groups):
        yield scopes[key], tuple(groups[key])


def trade_statements(deliveries: Iterable[Delivery], *, cutoff: datetime) -> tuple[Statement, ...]:
    """Replay one run/session. Event, delivery and economic IDs are run-wide."""
    _utc(cutoff)
    with localcontext(Context(prec=50)) as context:
        context.traps[Inexact] = True
        try:
            books = _by_book(_visible(deliveries, cutoff))
            return tuple(_statement(scope, rows, cutoff) for scope, rows in books)
        except DecimalException as error:
            raise ValueError('Amounts exceed exact arithmetic bounds') from error

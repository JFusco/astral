"""One-use resting limit matches and their dated P04 and P11 records."""
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, ROUND_DOWN

from backend.engines.accounting import trades
from backend.engines.risk.reservations import Reservation
from backend.engines.scanner.watchlist import Quote
from backend.engines.strategy.inventory import Confirmed
from backend.engines.strategy.market import exact, require


@dataclass(frozen=True, slots=True)
class Match:
    identifier: str
    at: datetime
    quote: Quote
    quantity: Decimal
    price: Decimal
    fee: Decimal | None

    def deliveries(self, reserved: Reservation, known_at: datetime):
        """Record one fictional USD charge, keeping an unknown sell fee unknown."""
        key, charge = self.identifier, self.identifier + '-fee'

        def deliver(name, data):
            event = trades.Event(reserved.proposal.scope, 'Execution', name, reserved.identifier,
                                 name, self.at, known_at, data)
            return trades.Delivery('delivery-' + name, event)

        fill = trades.Fill(reserved.identifier, reserved.side, self.quantity, self.price, (charge,))
        fee = trades.Fee(charge, 'standalone-usd', self.fee, 'USD',
                         'unknown' if self.fee is None else 'confirmed')
        return deliver(key, fill), deliver(charge, fee)

    def confirmation(self, reserved: Reservation, known_at: datetime):
        return Confirmed(reserved.proposal.scope, self.identifier, self.at, known_at,
                         reserved.side, self.quantity, reserved.proposal.plan)


def cross(reserved, market, remaining, account, index):
    """Use the original resting price. No queue prediction or price improvement."""
    quote = market.quote
    buying = reserved.side == 'buy'
    price = reserved.limit
    if (Decimal(quote.ask) > price if buying else Decimal(quote.bid) < price):
        return None, 'Outside limit'
    step = market.scope.quantity_step
    # A later top-of-book sample does not establish replenishment. Only
    # displayed shares beyond the quantity already matched are available.
    used = reserved.quantity - remaining
    depth = max(Decimal(0), Decimal(quote.ask_size if buying else quote.bid_size) - used)
    quantity = min(remaining, (depth / step).to_integral_value(rounding=ROUND_DOWN) * step)
    if quantity < account.minimum:
        return None, 'Insufficient executable depth'
    # Do not strand a sub-minimum residual in the simulated order.
    if 0 < remaining - quantity < account.minimum:
        quantity = ((remaining - account.minimum) // step) * step
        if quantity < account.minimum:
            return None, 'Insufficient depth for a tradable remainder'
    rate = account.fee_bps
    fee = None
    if exact(rate, zero=True) and rate <= 200:
        fee = price * quantity * rate / 10000
    require(not buying or fee is not None, 'Missing entry fee')
    key = f'{reserved.identifier}-{index}'
    return Match(key, market.at, quote, quantity, price, fee), 'Matched at limit'

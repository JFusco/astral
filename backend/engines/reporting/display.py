"""Render the read-only Reporting history as a standalone, script-free page."""
from datetime import timedelta
from html import escape
from pathlib import Path

from backend.engines.reporting.statement import History, VERSION

_COSTS = {'costs-confirmed': 'Costs confirmed', 'estimated': 'Estimated', 'unknown': 'Incomplete'}
_HEALTH = {
    'ok': 'Receipt and heartbeat are current.',
    'heartbeat': 'No current heartbeat. The dated statement remains separate.',
    'invalid': 'Health evidence could not be verified.',
    'scheduled': 'No activity expected.',
    'stale': 'The last receipt is stale.',
    'failed': 'The latest attempt failed.',
    'missing': 'No completed receipt.',
}
_ISSUES = {
    'expired_mark': 'The price mark expired. A newer observation is needed.',
    'missing_mark': 'No price mark is available.',
    'conflicting_marks': 'The latest price marks disagree.',
    'unknown_fee': 'The trading fee is unknown.',
    'expired_fee': 'The trading fee evidence expired.',
    'missing_fee_coverage': 'Trading fee coverage is incomplete.',
    'missing_opening': 'The opening position is missing.',
    'missing_plan': 'A plan charge is missing.',
    'incomplete_coverage': 'Usage coverage is incomplete.',
    'unknown_units': 'The billable usage units are unknown.',
    'unsupported_conversion': 'Operating costs cannot be converted to USD with the available evidence.',
}


def _money(value):
    """Keep sub-cent precision from Accounting, including in a negative result."""
    if value is None:
        return 'Unknown'
    whole, _, fraction = format(value.copy_abs(), ',f').partition('.')
    sign = '−' if value < 0 else ''
    return f"{sign}${whole}.{fraction.rstrip('0').ljust(2, '0')}"


def _cents(value, currency):
    if value is None:
        return 'Unknown'
    whole, cents = divmod(abs(value), 100)
    sign = '−' if value < 0 else ''
    unit = '$' if currency == 'USD' else f'{escape(currency)} '
    return f'{sign}{unit}{whole:,}.{cents:02d}'


def _age(delta):
    if delta is None:
        return 'Unknown'
    seconds, fraction = divmod(delta // timedelta(microseconds=1), 1_000_000)
    number = f'{seconds}.{fraction:06d}'.rstrip('0').rstrip('.')
    return f'{number} s'


def _line(label, value, status=''):
    note = f'<small>{escape(status.capitalize())}</small>' if status else ''
    return f'<div><dt>{escape(label)}{note}</dt><dd>{value}</dd></div>'


def _health(signal):
    tone = 'healthy' if signal.status == 'healthy' else 'uncertain'
    return f"""<div class="health {tone}">
      <div><h3>{escape(signal.label.title())} health</h3>
        <strong>{escape(signal.status.capitalize())}</strong></div>
      <p>{_HEALTH[signal.reason]}</p>
      <small>Source age {_age(signal.cutoff - signal.event_at if signal.event_at else None)}
      · Heartbeat age {_age(signal.cutoff - signal.heartbeat_at if signal.heartbeat_at else None)}</small>
    </div>"""


def _detail(revision, index, latest):
    account = revision.accounting
    trade = account.trading
    fees = trade.fees
    if fees.embedded_usd == 0:
        fee_lines = _line('Fees', _money(fees.additional_cost_usd), fees.status)
    else:
        fee_lines = (
            _line('Additional fees', _money(fees.additional_cost_usd), f'All fees {fees.status}')
            + _line('Fees included in fill prices', _money(fees.embedded_usd))
        )
    lines = ''.join(_line('Plan allocation' if line.charge.unit is None else 'Usage',
                          _cents(line.amount_cents, line.currency), line.status) for line in account.daily_lines)
    signal = ''.join(_health(item) for item in revision.observations)
    issues = {_ISSUES.get(code, 'Some evidence is missing or inconsistent.') for code in account.issues}
    explanation = ' '.join(sorted(issues)) or 'Includes open gains and losses. This amount can change.'
    cutoff = account.cutoff.isoformat(sep=' ').removesuffix('+00:00')
    state = 'unknown' if account.combined_usd is None else 'loss' if account.combined_usd < 0 else 'known'
    return f"""<article id="view-{index}" aria-label="{'Latest' if latest else 'Earlier'} statement">
      <div class="hero">
        <div class="pair"><h2>After costs</h2><span class="badge">{_COSTS[account.status]}</span></div>
        <output class="amount {state}" aria-label="After costs">{_money(account.combined_usd)}</output>
        <p>{explanation}</p>
        <div class="facts">
          <div><small>{'Latest' if latest else 'Earlier'} cutoff</small>{cutoff} UTC</div>
          <div><small>Mark age at cutoff</small>{_age(revision.mark_age)}</div>
        </div>
      </div>
      <div class="columns">
        <div><h3>Trading</h3><dl>
          {_line('Realized', _money(trade.realized_usd))}
          {_line('Open', _money(trade.unrealized_usd))}
          {fee_lines}
          {_line('Trading net', _money(trade.trading_net_usd))}
        </dl></div>
        <div><h3>Operating costs</h3><dl>
          {lines}
          {_line('Total spend', _money(account.operating_cost_usd))}
        </dl></div>
      </div>
      <div class="pair flow">External cash flow · excluded <b>{_money(trade.external_cash_flow_usd)}</b></div>
      {signal}
    </article>"""


def _change(revision, prior):
    now = revision.accounting
    if now.issues:
        return 'Mark expired' if 'expired_mark' in now.issues else 'Incomplete evidence'
    if not prior:
        return 'First estimate' if now.status == 'estimated' else 'First statement'
    before = prior.accounting
    if now.trading.mark_at != before.trading.mark_at:
        return 'New mark'
    if now.trading.fees != before.trading.fees:
        return 'Fee posted' if now.trading.fees.status == 'confirmed' else 'Fee update'
    if now.daily_lines != before.daily_lines:
        return 'Costs confirmed' if now.status == 'costs-confirmed' else 'Cost update'
    if now.trading.inputs != before.trading.inputs:
        return 'Trade update'
    if before.issues:
        return 'Evidence recovered'
    if any(s.reason == 'heartbeat' for s in revision.observations):
        return 'Heartbeat gap'
    if any((s.status, s.reason) != (p.status, p.reason)
           for s, p in zip(revision.observations, prior.observations)):
        return 'Health update'
    return 'New cutoff'


def _choice(revision, prior, index, latest):
    account = revision.accounting
    name = _change(revision, prior)
    estimate = '<small>Estimated</small>' if account.status == 'estimated' else ''
    return f"""<label for="rev-{index}">
      <input type="radio" name="revision" id="rev-{index}" aria-controls="view-{index}"
        {'checked' if latest else ''}>
      <span><b>{name}</b><small>{account.cutoff.time().isoformat()} UTC</small></span>
      <strong>{_money(account.combined_usd)}{estimate}</strong>
      <span class="sr">{'Latest' if latest else 'Earlier'}</span>
    </label>
    {_detail(revision, index, latest)}"""


def render(report: History) -> str:
    """Render only the selected public fields. Keep event and account identifiers private."""
    if (type(report) is not History or report.version != VERSION or report.mode != 'synthetic'
            or report.producer != 'Reporting' or not report.revisions):
        raise ValueError('Expected an offline Reporting history')
    revisions = report.revisions
    day = revisions[0].accounting.scope.day
    choices = ''.join(_choice(item, revisions[i - 1] if i else None, i + 1, i + 1 == len(revisions))
                      for i, item in enumerate(revisions))
    css = Path(__file__).with_name('statement.css').read_text(encoding='utf-8')
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>Daily statement · ASTRAL replay</title><style>{css}</style></head>
<body><main>
  <header><div class="brand"><svg aria-hidden="true" width="27" height="27" viewBox="0 0 28 28">
    <path fill="currentColor" d="M14 0 17 11 28 14 17 17 14 28 11 17 0 14 11 11Z"/>
    <circle cx="22" cy="6" r="2" fill="currentColor"/></svg>ASTRAL</div>
    <span>Offline replay</span></header>
  <div class="heading"><h1>Daily statement</h1>
    <p>{day:%b %d, %Y} · USD · Simulated</p></div>
  <fieldset><legend class="sr">Statement revisions</legend>
    <div class="layout" style="--rows:{len(revisions) + 1}">
      <div class="rail"><h2>Revisions</h2><p>Select a cutoff to inspect the result.</p></div>
      {choices}
    </div>
  </fieldset>
  <footer>Invented trades and charges. Results are hypothetical. No real funds or orders.</footer>
</main></body></html>"""

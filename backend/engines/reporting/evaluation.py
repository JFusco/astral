"""Read-only, self-contained P16 comparison. Only renders the built-in experiment."""
from decimal import Context, localcontext
from html import escape
from pathlib import Path

from backend.engines.learning import evaluation, study


def _money(value, digits=2):
    if value is None:
        return 'Unknown'
    sign = '−' if value < 0 else ''
    return f'{sign}${abs(value):.{digits}f}'


def _card(label, value, digits=2):
    return f'<div><dt>{label}</dt><dd>{_money(value, digits)}</dd></div>'


def _path(book):
    if book.net is None:
        return ''
    totals = [0]
    for row in book.days:
        totals.append(totals[-1] + row.statement.combined_usd)
    span = max(totals) - min(totals) or 1
    points = ' '.join(f'{i * 45},{5 + 92 * (max(totals) - total) / span:.2f}'
                      for i, total in enumerate(totals))
    return f"""<figure><svg aria-hidden="true" viewBox="-3 0 366 104">
<path d="M0 5H360M0 51H360M0 97H360" stroke="var(--line)" fill="none"/>
<polyline points="{points}" stroke="currentColor" stroke-width="3" fill="none"/></svg>
<figcaption>Running net · $0 to {_money(book.net)}</figcaption></figure>"""


def _details(book):
    rows = []
    for row in book.days:
        bill = row.statement
        name = '' if row.arm == 'Cash' else escape(bill.scope.book.symbol) + ' · '
        rows.append(f"""<li><time>{row.session.day}</time>
<span>{name}{escape(row.state)}</span><strong>{_money(bill.combined_usd, 6)}</strong></li>""")
    return f"""<details class="days"><summary>{escape(book.arm)} · {book.closed} closed trades</summary>
<ul>{''.join(rows)}</ul></details>"""


def _book(book):
    amounts = ''.join(_card(label, value, 6) for label, value in (
        ('Gross', book.gross), ('Fees', book.fees), ('Platform', book.spend),
        ('Net', book.net), ('Drawdown', book.drawdown)))
    return f'<div class="book"><h3>{escape(book.arm)}</h3><dl>{amounts}</dl></div>'


def _trial(trial):
    name = 'Standard' if not trial.delay else f'+{trial.delay} seconds'
    rows = ''.join(_book(book) for book in trial.books)
    pairs = ''.join(f'<li><span>{escape(pair.comparator)}</span><span>{_money(pair.mean, 6)}</span>'
                    f'<span>{_money(pair.lower, 6)}</span></li>' for pair in trial.pairs)
    comparison = f"""<h3>Challenger advantage per day</h3>
<p>All eight dates count. The fifth percentile summarizes 256 ways to resample
four two-day blocks. Four blocks cannot establish a reliable edge.</p>
<ul><li><b>Against</b><b>Mean</b><b>5th percentile</b></li>{pairs}</ul>""" if pairs else (
        '<p>Comparison withheld. Check unresolved exits, costs and matched positions below.</p>')
    net = _money(trial.books[-1].net)
    return f"""<details class="trial{'' if trial.pairs else ' gap'}"><summary><span>{escape(trial.split)} · {name}</span>
<span>Challenger {net}</span><strong>{escape(trial.verdict)}</strong></summary>
<div class="inside">{rows}{comparison}<h3>Daily results after costs</h3>
{''.join(_details(book) for book in trial.books)}</div></details>"""


def render():
    result = evaluation.evaluate(study.register())
    first = result.trials[0]
    challenger = first.books[-1]
    missing = sum(row.state == 'Missed exit' for trial in result.trials
                  for book in trial.books for row in book.days)
    cards = (_card('Before costs', challenger.gross) + _card('Fill fees', challenger.fees, 4)
             + _card('Platform', challenger.spend) + _card('After costs', challenger.net))
    css = Path(__file__).with_suffix('.css').read_text()
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>After costs · ASTRAL</title><style>{css}</style></head>
<body><main>
<header><div><svg aria-hidden="true" width="27" height="27" viewBox="0 0 28 28">
<path fill="currentColor" d="M14 0 17 11 28 14 17 17 14 28 11 17 0 14 11 11Z"/>
<circle cx="22" cy="6" r="2" fill="currentColor"/></svg>ASTRAL</div>
<span>P16 · {result.evidence}</span></header>
<h1>Did trading cover the costs?</h1>
<p>Invented intraday outcomes · Five independent books · No account activity</p>
<section><div><h2>Challenger · Development</h2><p>Standard timing · Eight days</p>
<dl>{cards}</dl>
<p>The frozen rule finished at {_money(first.books[1].net)}. Staying in cash returned $0.
The $1 daily bill applies even when no order fills.</p></div>{_path(challenger)}</section>
<aside><strong>{result.verdict}</strong>
<p>Missing sale confirmations affect {missing} books. An open position has no final return.
Unseen confirmation has not run.</p></aside>
<h2>All four trials</h2>
<p>Open each trial to compare fees, drawdown and daily results in USD.</p>
{''.join(_trial(trial) for trial in result.trials)}
<details class="rules"><summary>Study rules and registration</summary>
<p>Each day starts flat with $10,000. The frozen rule picks by relative volume.
The challenger chooses the tighter spread. Two seeded controls draw from the same pair.
Each trading book uses 0.08 share and pays two basis points per fill.
The delayed trials move both fills two seconds later without changing picks.</p>
<p>Require complete matched days and at least four round trips per trading book.
Both the mean and the fifth percentile must beat cash and exceed each trading alternative
by more than $0.01 a day. Drawdown cannot exceed the frozen rule’s. Every trial must pass.</p>
<p>Cutoff {result.registration.cutoff:%Y-%m-%d %H:%M} UTC · Both protected windows excluded.</p>
<p>Study digest <code>{result.registration.digest}</code></p>
<p>P15 baseline <code>{result.registration.baseline_hash}</code></p></details>
<footer>Offline evaluation · No historical performance, training or trading approval.</footer>
</main></body></html>"""


if __name__ == '__main__':
    with localcontext(Context(prec=50)):
        print(render())

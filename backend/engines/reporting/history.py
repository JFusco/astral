"""Self-contained, read-only P15 report. No provider, dashboard or account reads."""
from collections import Counter
from html import escape
from pathlib import Path

from backend.engines.research import history, history_fixture as fixture

_STATES = {
    'Matched': 'match', 'Nonfill': 'limit', 'Unknown depth': 'depth',
    'Unverified': 'unknown', 'Idle': 'idle', 'Skipped': 'skip', 'Gap': 'gap',
}


def _media(coverage):
    if any('unsupported_rights' in text for text in coverage.issues):
        return 'Rights denied'
    if coverage.issues:
        return 'Missing' if all('missing_coverage' in text for text in coverage.issues) else 'Blocked'
    return 'Corrected' if coverage.corrections else 'Available'


def _reason(row):
    if row.events:
        return 'Simulated · ' + ' · '.join(row.events)
    if any(issue.endswith(' unregistered_inventory') for issue in row.coverage.issues):
        return 'Unregistered case blocked the market inventory'
    if row.result.reason == 'no_normal_session':
        return 'Simulated short session excluded'
    if row.result.reason == 'missing_window':
        return 'Missing market input window'
    if any(issue.endswith('.expired') for issue in row.coverage.issues):
        return 'Market permission expired'
    if any('unsupported_rights' in issue for issue in row.coverage.issues):
        return 'Market rights denied'
    if any('coverage_gap' in issue for issue in row.coverage.issues):
        return 'Market history gap'
    return row.result.reason


def _details(row, context):
    result = row.result
    yield f'Invented {row.slot.group.lower()} case. Decision cutoff {row.slot.decision:%H:%M:%S} UTC.'
    if row.ranking:
        yield f'Ranked {" then ".join(row.ranking)}. Only the first name was evaluated.'
    if result.reserved:
        stage = 'Dispatched' if result.dispatched else 'Reserved'
        yield f'{stage} {result.reserved} share at a limit of ${result.limit}.'
        if result.ask is not None:
            yield f'Observed ask ${result.ask}.'
            yield f'Matched {result.matched} share.' if result.matched else 'No shares matched.'
        if result.fee is not None:
            yield f'Simulated fee ${result.fee}.'
        yield 'Reservation unresolved at the last observation. No exit or return calculated.'
    if row.coverage.issues:
        names = sorted({issue.split()[0].split('.')[1] for issue in row.coverage.issues})
        yield f'Market evidence incomplete for {", ".join(names)}.'
    if row.coverage.corrections:
        yield 'Market revisions retained. Later content cannot change the decision.'
    yield f'Media context · {_media(context)}. Training rights excluded.'


def _row(row, context):
    result, slot = row.result, row.slot
    body = ' '.join(_details(row, context))
    pick = row.ranking[0] if row.ranking else '—'
    return f"""<details class="case">
<summary><time datetime="{slot.day}">{slot.day:%b %d, %Y}</time>
<span class="group">{slot.group}</span><span class="pick">{escape(pick)}</span>
<span class="badge {_STATES[result.state]}">{result.state}</span>
<span class="reason">{escape(_reason(row))}</span><span class="media">{_media(context)}</span>
</summary><p>{escape(body)}</p></details>"""


def _coverage(days, media):
    rows = []
    for year in sorted({day.slot.day.year for day in days}):
        group = [d for d in days if d.slot.day.year == year]
        gaps = sum(bool(d.coverage.issues) or d.result.reason == 'missing_window' for d in group)
        missing = sum(bool(media[d.slot.day].issues) for d in group)
        rows.append(f'<tr><th scope="row">{year}</th><td>{len(group)}</td>'
                    f'<td>{gaps}</td><td>{missing}</td></tr>')
    return f"""<details class="sources"><summary>Source coverage by year</summary>
<p>Counts include missing records and denied rights. Media metadata cannot change market results.</p>
<table><thead><tr><th>Year</th><th>Dates</th><th>Market gaps</th><th>Media gaps</th></tr></thead>
<tbody>{"".join(rows)}</tbody></table></details>"""


def render(study: history.Study, media: dict) -> str:
    days = study.days
    counts = Counter(day.result.state for day in days)
    bar = ''.join(f'<i class="{color}"></i>' * counts[label] for label, color in _STATES.items())
    totals = ''.join(f'<div><dt class="{color}">{state}</dt><dd>{counts[state]}</dd></div>'
                     for state, color in _STATES.items())
    rows = ''.join(_row(day, media[day.slot.day]) for day in days)
    css = Path(__file__).with_suffix('.css').read_text()
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>Replay coverage · ASTRAL</title><style>{css}</style></head>
<body><main>
<header><div><svg aria-hidden="true" width="27" height="27" viewBox="0 0 28 28">
<path fill="currentColor" d="M14 0 17 11 28 14 17 17 14 28 11 17 0 14 11 11Z"/>
<circle cx="22" cy="6" r="2" fill="currentColor"/></svg>ASTRAL</div>
<span>P15 · Synthetic replay</span></header>
<h1>Replay coverage</h1>
<p>2015–2025 · One scan per candidate date at 12:30 p.m. New York time</p>
<section><h2>{len(days)} candidate dates</h2>
<p>Prices and events are invented. Actual trading dates and archive coverage remain unverified.</p>
<div class="band" aria-hidden="true">{bar}</div><dl>{totals}</dl>
<p>Matches are provisional. A nonfill requires an observed ask above the buy limit.</p></section>
{_coverage(days, media)}
<h2>Decision log</h2>
<div class="labels" aria-hidden="true"><span>Date</span><span>Group</span><span>Pick</span>
<span>Outcome</span><span>Market evidence</span><span>Media</span></div>
{rows}
<footer>Offline study · No account activity, training or investment results.</footer>
</main></body></html>"""


def main():
    study = history.audit_market(fixture.market())
    context = history.audit_media(fixture.media())
    print(render(study, context))


if __name__ == '__main__':
    main()

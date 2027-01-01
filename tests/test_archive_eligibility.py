"""Only invented metadata. No archive, article, price or account evidence."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from backend.engines.research import archive_eligibility as a

AT = datetime(2025, 1, 3, 16, tzinfo=timezone.utc)
HOUR = timedelta(hours=1)
TICK = timedelta(microseconds=1)
CUTOFF = AT + 2 * HOUR
MARKET = a.Identity('market', 'fixture-bars', 'source-a', 'feed-a', 'venue-a', 'A', 'session-a')
NEWS = replace(MARKET, kind='news', dataset='fixture-news', source='source-b', feed='feed-b')
CASE = a.Registration('a', MARKET, (AT - HOUR, AT - TICK), AT, (AT, AT + HOUR))
CONTEXT = replace(CASE, identity=NEWS, outcome=None)


def manifest(case, part='inputs'):
    span = case.inputs if part == 'inputs' else case.outcome
    rights = 'news-context' if case.identity.kind == 'news' else 'market-replay'
    return a.Manifest(case.case_id, case.identity, part, span, (span,), span[1], span[1],
                      span[1] + 4 * HOUR, rights, 1, None)


INPUT = manifest(CASE)
OUTCOME = manifest(CASE, 'outcome')
ARTICLE = manifest(CONTEXT)


def screen(*rows, case=CASE, cutoff=CUTOFF, kind='market'):
    return a.preflight([case], rows, kind=kind, cutoff=cutoff)[case.case_id]


def test_inventory_preserves_gaps_and_does_not_infer_registration_from_manifests():
    missing = replace(CASE, case_id='b', identity=replace(MARKET, instrument='B'))
    partial = replace(CASE, case_id='c', identity=replace(MARKET, instrument='C'))
    unknown = replace(CASE, case_id='d', identity=replace(MARKET, instrument='D'))
    middle = AT - HOUR / 2
    split = replace(INPUT, coverage=((middle, AT - TICK), (AT - HOUR, middle)))
    rows = [manifest(unknown), split, manifest(partial), OUTCOME, manifest(unknown, 'outcome')]
    cases = [partial, CASE, missing]
    result = a.preflight(cases, rows, kind='market', cutoff=CUTOFF)
    assert result == a.preflight(cases[::-1], rows[::-1], kind='market', cutoff=CUTOFF)
    assert result['a'].selected == (split, OUTCOME) and not result['a'].reasons
    assert result['b'].reasons == ('inputs.missing_coverage', 'outcome.missing_coverage')
    assert result['c'].reasons == ('outcome.missing_coverage',)
    assert result['d'].reasons == ('unregistered',)
    assert not any(result[key].selected for key in 'bcd')


@pytest.mark.parametrize('coverage,reason', [
    pytest.param(None, 'unknown_coverage', id='unknown'),
    pytest.param(((None, AT),), 'unknown_coverage', id='uncertain-start'),
    pytest.param(((AT, AT - HOUR),), 'unknown_coverage', id='reversed'),
    pytest.param(((AT - HOUR + TICK, AT - TICK),), 'coverage_gap', id='lost-lookback'),
    pytest.param(((AT - HOUR, AT - 2 * TICK),), 'coverage_gap', id='missing-tail'),
    pytest.param(((AT - HOUR, AT - HOUR / 2), (AT - HOUR / 2 + TICK, AT - TICK)),
                 'coverage_gap', id='interior-gap'),
    pytest.param((CASE.inputs, CASE.inputs), 'conflicting_coverage', id='overlap'),
])
def test_coverage_must_account_for_the_entire_registered_span(coverage, reason):
    result = screen(replace(INPUT, coverage=coverage), OUTCOME)
    assert not result.selected and result.reasons == (f'inputs.{reason}',)


@pytest.mark.parametrize('changes,reason', [
    pytest.param({'schema': 'unknown-v2'}, 'unsupported_schema', id='unknown-schema'),
    pytest.param({'identity': replace(MARKET, feed='other')}, 'identity_mismatch', id='wrong-feed'),
    pytest.param({'identity': replace(MARKET, venue='')}, 'identity_mismatch', id='no-venue'),
    pytest.param({'span': None}, 'unregistered_span', id='unknown-lineage'),
    pytest.param({'span': (AT - 2 * HOUR, AT - TICK)}, 'unregistered_span', id='changed-lineage'),
    pytest.param({'rights': None}, 'unsupported_rights', id='unverified-rights'),
    pytest.param({'rights': 'news-context'}, 'unsupported_rights', id='unrelated-license'),
    pytest.param({'published': None}, 'invalid_clock', id='unknown-publication'),
    pytest.param({'published': AT - HOUR}, 'invalid_clock', id='published-before-completion'),
    pytest.param({'published': AT}, 'invalid_clock', id='available-before-publication'),
    pytest.param({'expires': None}, 'unknown_expiry', id='unknown-expiry'),
    pytest.param({'expires': AT}, 'expired', id='expired-at-decision'),
    pytest.param({'available': AT + TICK}, 'missing_coverage', id='input-after-decision'),
])
def test_incompatible_input_cannot_pass_with_complete_outcomes(changes, reason):
    result = screen(replace(INPUT, **changes), OUTCOME)
    assert not result.selected and result.reasons == (f'inputs.{reason}',)


def test_decision_and_evaluation_freeze_distinct_views_with_no_future_revision_leak():
    entry = replace(INPUT, revision=2, replaces=1, available=AT)
    later = replace(entry, revision=3, replaces=2, available=AT + TICK)
    correction = replace(OUTCOME, revision=2, replaces=1, published=CUTOFF, available=CUTOFF)
    revoked = replace(correction, revision=3, replaces=2, available=CUTOFF + TICK, rights='revoked')
    rows = [revoked, later, correction, correction, OUTCOME, entry, INPUT]
    before = screen(*rows, cutoff=CUTOFF - TICK)
    assert before == screen(INPUT, entry, OUTCOME, cutoff=CUTOFF - TICK)
    assert before.selected == (entry, OUTCOME)
    assert screen(*rows) == screen(*reversed(rows)) == screen(INPUT, entry, OUTCOME, correction)
    assert screen(*rows).selected == (entry, correction)
    after = screen(*rows, cutoff=CUTOFF + TICK)
    assert not after.selected and after.reasons == ('outcome.unsupported_rights',)


INPUT_INVENTORIES = [
    pytest.param('market', CASE, INPUT, (OUTCOME,), id='market'),
    pytest.param('news', CONTEXT, ARTICLE, (), id='news'),
]


@pytest.mark.parametrize('kind,case,inputs,others', INPUT_INVENTORIES)
def test_later_content_cannot_replace_inputs_or_reinstate_use_rights(kind, case, inputs, others):
    def evaluate(*rows, cutoff=CUTOFF):
        return screen(*rows, *others, case=case, kind=kind, cutoff=cutoff)

    newer = replace(inputs, revision=2, replaces=1, published=AT + HOUR, available=AT + HOUR + TICK)
    assert evaluate(inputs, newer) == evaluate(inputs)
    expired = replace(inputs, expires=CUTOFF)
    assert evaluate(expired, newer, cutoff=CUTOFF - TICK).selected == (expired, *others)
    at_expiry = evaluate(expired, newer)
    assert not at_expiry.selected and at_expiry.reasons == ('inputs.expired',)
    withdrawn = replace(newer, rights='revoked')
    granted_again = replace(newer, revision=3, replaces=2, available=CUTOFF)
    after = evaluate(granted_again, inputs, withdrawn)
    assert not after.selected and after.reasons == ('inputs.unsupported_rights',)
    assert evaluate(inputs, replace(withdrawn, available=CUTOFF + TICK)) == evaluate(inputs)

    gap = evaluate(granted_again, inputs)
    assert gap == evaluate(inputs, granted_again)
    assert not gap.selected and gap.reasons == ('inputs.broken_history',)
    before_grant = CUTOFF - TICK
    assert evaluate(granted_again, inputs, cutoff=before_grant) == evaluate(inputs, cutoff=before_grant)
    assert evaluate(granted_again, inputs, newer) == evaluate(inputs)

    unknown_schema = replace(newer, schema='unknown-v2')
    unsupported = evaluate(inputs, unknown_schema)
    assert not unsupported.selected and unsupported.reasons == ('inputs.unsupported_schema',)
    before_revision = newer.available - TICK
    assert evaluate(inputs, unknown_schema, cutoff=before_revision) == evaluate(inputs, cutoff=before_revision)

    foreign = replace(newer, identity=replace(inputs.identity, feed='other'))
    malformed = replace(newer, identity=replace(inputs.identity, venue=''))
    for invalid in (foreign, malformed):
        rows = (inputs, invalid, granted_again)
        result = evaluate(*rows)
        assert result == evaluate(*reversed(rows))
        assert not result.selected and result.reasons == ('inputs.identity_mismatch',)
        assert evaluate(*rows, cutoff=before_revision) == evaluate(inputs, cutoff=before_revision)

    result = evaluate(inputs, foreign, withdrawn)
    assert result == evaluate(withdrawn, foreign, inputs)
    assert not result.selected
    assert result.reasons == ('inputs.identity_mismatch', 'inputs.unsupported_rights')


@pytest.mark.parametrize('kind,case,inputs,others', INPUT_INVENTORIES)
@pytest.mark.parametrize('changes', [
    pytest.param({'expires': CUTOFF + 3 * HOUR}, id='expiry'),
    pytest.param({'published': AT + HOUR + TICK}, id='publication'),
    pytest.param({'coverage': ((AT - HOUR, AT - HOUR / 2), (AT - HOUR / 2, AT - TICK))},
                 id='coverage'),
])
def test_late_duplicate_revisions_must_agree_on_all_metadata(kind, case, inputs, others, changes):
    newer = replace(inputs, revision=2, replaces=1, published=AT + HOUR, available=AT + HOUR + TICK)
    conflict = replace(newer, **changes)
    rows = (inputs, newer, conflict, *others)
    options = dict(case=case, kind=kind)
    result = screen(*rows, **options)
    assert result == screen(*reversed(rows), **options)
    assert not result.selected and result.reasons == ('inputs.conflicting_revision',)

    baseline = screen(inputs, *others, **options)
    assert screen(inputs, newer, replace(newer), *others, **options) == baseline
    assert screen(inputs, conflict, *others, **options) == baseline
    earlier = dict(options, cutoff=newer.available - TICK)
    assert screen(*rows, **earlier) == screen(inputs, *others, **earlier)


def test_future_unregistered_inventory_cannot_change_a_historical_report():
    future = replace(INPUT, case_id='not-yet-known', available=CUTOFF + TICK)
    result = a.preflight([CASE], [INPUT, OUTCOME, future], kind='market', cutoff=CUTOFF)
    assert result == {'a': screen(INPUT, OUTCOME)}


@pytest.mark.parametrize('changes,reason', [
    pytest.param({'revision': 3, 'replaces': 2}, 'broken_history', id='missing-revision'),
    pytest.param({'replaces': None}, 'broken_history', id='unlinked'),
    pytest.param({'replaces': True}, 'invalid_revision', id='ambiguous-predecessor'),
    pytest.param({'published': AT + HOUR}, 'reversed_history', id='publication-reversed'),
    pytest.param({'available': CUTOFF - 2 * TICK}, 'reversed_history', id='availability-reversed'),
])
def test_history_cannot_be_repaired_by_reordering_the_rows(changes, reason):
    first = replace(OUTCOME, published=AT + HOUR + TICK, available=CUTOFF - TICK)
    next_row = replace(first, revision=2, replaces=1, available=CUTOFF)
    result = screen(replace(next_row, **changes), INPUT, first)
    assert not result.selected and result.reasons == (f'outcome.{reason}',)


@pytest.mark.parametrize('case,original,others,available', [
    pytest.param(CASE, OUTCOME, (INPUT,), CUTOFF, id='market-outcome'),
    pytest.param(CASE, INPUT, (OUTCOME,), AT + TICK, id='market-input'),
    pytest.param(CONTEXT, ARTICLE, (), AT + TICK, id='news-input'),
])
def test_conflicting_first_availability_cannot_be_resolved_by_order(case, original, others, available):
    conflict = replace(original, available=available)
    options = dict(case=case, kind=case.identity.kind)
    result = screen(original, conflict, *others, **options)
    assert result == screen(conflict, original, *others, **options)
    assert not result.selected and result.reasons == (f'{original.part}.conflicting_revision',)
    if case.identity.kind == 'news':
        assert screen(original, conflict, cutoff=AT, **options) == screen(original, cutoff=AT, **options)


@pytest.mark.parametrize('changes,reason', [
    pytest.param({'available': None}, 'unknown_availability', id='missing-availability'),
    pytest.param({'available': AT.replace(tzinfo=None)}, 'unknown_availability', id='naive-time'),
    pytest.param({'coverage': ((AT, AT + HOUR - TICK),)}, 'outcome.coverage_gap', id='short-outcome'),
])
def test_uncertain_correction_cannot_fall_back_to_an_earlier_outcome(changes, reason):
    correction = replace(OUTCOME, revision=2, replaces=1, **changes)
    result = screen(OUTCOME, INPUT, correction)
    assert not result.selected and result.reasons == (reason,)


def test_news_has_its_own_scope_and_no_outcome_role_even_under_identical_case_ids():
    market = screen(INPUT, OUTCOME)
    assert screen(ARTICLE, case=CONTEXT, kind='news').selected == (ARTICLE,)
    revoked = replace(ARTICLE, rights='market-replay')
    assert screen(revoked, case=CONTEXT, kind='news').reasons == ('inputs.unsupported_rights',)
    assert screen(ARTICLE, OUTCOME, case=CONTEXT, kind='news').reasons == ('unsupported_part',)
    assert screen(ARTICLE, OUTCOME).reasons == ('inputs.identity_mismatch',)
    assert screen(INPUT, OUTCOME, case=CASE, kind='news').reasons == ('unsupported_identity',)
    assert screen(INPUT, OUTCOME) == market and market.selected == (INPUT, OUTCOME)


FIRST = datetime.fromisoformat('2026-10-25T11:30:31.730361+00:00')
LAST = datetime.fromisoformat('2026-11-08T12:52:45.889976+00:00')


@pytest.mark.parametrize('start,at,end,blocked', [
    pytest.param(FIRST - 2 * HOUR, FIRST - HOUR, FIRST, True, id='first-window-outcome-edge'),
    pytest.param(LAST, LAST + HOUR, LAST + 2 * HOUR, True, id='second-window-lookback-edge'),
    pytest.param(FIRST - HOUR, LAST + HOUR, LAST + 2 * HOUR, True, id='lookback-straddles-both'),
    pytest.param(FIRST - 2 * HOUR, FIRST - HOUR, LAST + HOUR, True, id='outcome-straddles-both'),
    pytest.param(FIRST - 2 * HOUR, FIRST - HOUR, FIRST - TICK, False, id='immediately-before'),
    pytest.param(LAST + TICK, LAST + HOUR, LAST + 2 * HOUR, False, id='immediately-after'),
])
def test_whole_market_intervals_remain_reserved_after_the_windows_close(start, at, end, blocked):
    case = replace(CASE, inputs=(start, at), decision=at, outcome=(at, end))
    rows = manifest(case), manifest(case, 'outcome')
    result = screen(*rows, case=case, cutoff=end)
    if blocked:
        assert result.reasons == ('protected_window',) and not result.selected
    else:
        assert result.selected == rows


def test_protection_includes_delayed_outcomes_and_news_lookbacks():
    at = FIRST - 2 * HOUR
    case = replace(CASE, inputs=(at - HOUR, at), decision=at, outcome=(at, at + HOUR))
    delayed = replace(manifest(case, 'outcome'), available=LAST + TICK, expires=LAST + HOUR)
    original = replace(manifest(case), expires=LAST + HOUR)
    result = screen(original, delayed, case=case, cutoff=LAST + TICK)
    assert not result.selected and result.reasons == ('outcome.protected_window',)
    news = replace(CONTEXT, inputs=(FIRST - HOUR, LAST + HOUR), decision=LAST + HOUR)
    result = screen(manifest(news), case=news, kind='news', cutoff=LAST + HOUR)
    assert not result.selected and result.reasons == ('protected_window',)


@pytest.mark.parametrize('changes,reason', [
    pytest.param({'inputs': None}, 'unknown_inputs', id='absent-lookback'),
    pytest.param({'outcome': None}, 'unknown_outcome', id='absent-outcome'),
    pytest.param({'decision': AT.replace(tzinfo=None)}, 'invalid_decision', id='naive-decision'),
    pytest.param({'outcome': (AT, CUTOFF + TICK)}, 'unknown_outcome', id='unresolved-outcome'),
])
def test_inventory_cannot_fill_in_an_uncertain_registration(changes, reason):
    result = screen(INPUT, OUTCOME, case=replace(CASE, **changes))
    assert result.reasons == (reason,) and not result.selected


def test_duplicate_schedule_or_unsupported_inventory_cannot_silently_pass():
    with pytest.raises(ValueError, match='duplicate registration'):
        a.preflight([CASE, replace(CASE, outcome=None)], [INPUT, OUTCOME], kind='market', cutoff=CUTOFF)
    with pytest.raises(ValueError, match='inventory'):
        screen(INPUT, OUTCOME, kind='mixed')
    with pytest.raises(ValueError, match='UTC'):
        screen(INPUT, OUTCOME, cutoff=CUTOFF.replace(tzinfo=None))


def test_replaced_registration_cannot_shrink_the_protected_window(monkeypatch):
    windows = a.protected_windows()
    windows[0].update(starts_at=windows[0]['ends_at'], manifest_sha256='0' * 64)
    monkeypatch.setattr(a, 'protected_windows', lambda: windows)

    def inventory():
        pytest.fail('Inspected inventory before confirming both protected registrations')
        yield INPUT

    with pytest.raises(ValueError, match='Protected registrations'):
        a.preflight([CASE], inventory(), kind='market', cutoff=CUTOFF)

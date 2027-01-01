"""Public contracts on an invented New York calendar and controlled UTC clock."""
from dataclasses import FrozenInstanceError, replace
from datetime import UTC, datetime, timedelta
from fractions import Fraction
from random import Random

import pytest

from backend.engines.scanner.watchlist import (
    Bar, Calendar, Clock, Metadata, Policy, Quote, Retry, Session, Snapshot,
    Status, Universe, Wait, is_member, scan,
)


T = datetime(2027, 2, 3, 17, 30, tzinfo=UTC)
SECOND = timedelta(seconds=1)
STEP = timedelta(minutes=5)
OPEN = T - 36 * STEP
TODAY = Session(OPEN, OPEN + 78 * STEP, False)
IDS = ("A", "B", "C")
POLICY = Policy("XTST", "synthetic")
OVERLAP = replace(POLICY, version="overlap-v1")


def session(month, day, *, early=False):
    start = OPEN.replace(year=2026 if month == 12 else 2027, month=month, day=day)
    return Session(start, start + (42 if early else 78) * STEP, early)


# The supplied calendar designates Jan 15 a short session. Dec 31 is normal
# but outside the last 20 full sessions. Neither contributes to the median.
HISTORY = tuple(session(1, d) for d in (4, 5, 6, 7, 8, 11, 12, 13, 14, 19, 20, 21, 22, 25, 26, 27, 28, 29))
HISTORY += (session(2, 1), session(2, 2))
SESSIONS = (session(12, 31), *HISTORY, session(1, 15, early=True), TODAY)


def event(key, at):
    return dict(source_id=key, venue=POLICY.venue, event_at=at, received_at=at, usable_at=at, verified=True)


def asset(kind, name, at):
    return dict(**event(f"{kind}.{name}.{at:%Y%m%d%H%M%S}", at), instrument=name,
                feed=POLICY.feed, adjustment="raw", price_unit="USD", size_unit="shares")


def bar(name, day, number, volume):
    at = day.opens_at + number * STEP
    high, low, opening, close = 108, 96, 100, 102
    if day == TODAY:
        if number == 35:
            high, low, close = 130, 70, 98
        if number == 36:
            opening, close = 106, 103
    elif number > 36:
        high, low, close = 140, 60, 98
    elif day == HISTORY[2]:
        high = 118
    elif day == HISTORY[-2]:
        low = 81
    return Bar(**asset("bar", name, at), high=high, low=low, open=opening, close=close, volume=volume)


def readings(cutoff):
    at = cutoff + SECOND
    yield Clock(**event(f"clock.{cutoff:%H%M}", at), session=TODAY, is_open=True)
    for name in IDS:
        yield Status(**asset("status", name, at), halted=False, tradable=True)
        yield Quote(**asset("quote", name, at), bid="102.98", ask="103.02", bid_size=1, ask_size=1)


def historical_volume(i):
    # Place outliers in the two middle calendar positions. Only the sorted
    # middle pair (90 and 110 shares per interval) defines the denominator.
    return {9: 1, 10: 900}.get(i, 90 if i < 10 else 110)


def observations():
    yield Universe(**event("market", OPEN - SECOND), ids=IDS, feed=POLICY.feed)
    yield from readings(T)
    for name, volume in zip(IDS, (300, 200, 100)):
        yield Metadata(**asset("metadata", name, T - 30 * SECOND))
        for i, day in enumerate(HISTORY):
            for n in range(1, 38):
                yield bar(name, day, n, historical_volume(i))
        yield bar(name, HISTORY[-1], 78, 50000)
        for n in range(1, 37):
            yield bar(name, TODAY, n, volume)


DATA = tuple(observations())
CALENDAR = Calendar(**event("calendar", OPEN - 2 * SECOND), sessions=SESSIONS)
BASE = dict(expected_ids=IDS, observations=DATA, calendar=CALENDAR, policy=POLICY,
            book="study", previous=None, cutoff=T, decision_at=T + 6 * SECOND)


def run(**changes):
    return scan(**(BASE | changes))


def later(previous, *, data=DATA, policy=POLICY, step=1):
    cutoff = T + step * STEP
    extra = [*readings(cutoff)]
    for n in range(37, 37 + step):
        for name, volume in zip(IDS, (300, 200, 100)):
            extra.append(bar(name, TODAY, n, volume))
            if n > 37:
                for i, day in enumerate(HISTORY):
                    extra.append(bar(name, day, n, historical_volume(i)))
    return run(previous=previous, observations=(*data, *extra), cutoff=cutoff,
               decision_at=cutoff + 6 * SECOND, policy=policy)


def find(kind, name="A", at=None):
    return next(x for x in DATA if type(x) is kind and getattr(x, "instrument", name) == name
                and (at is None or x.event_at == at))


def change(item, **values):
    return tuple(replace(x, **values) if x is item else x for x in DATA)


def row(result, name):
    return next(r for r in result.rows if r.instrument == name)


def restamp(item, at):
    return replace(item, event_at=at, received_at=at, usable_at=at)


def test_only_the_prescribed_windows_contribute_to_features_and_age():
    result = run()
    assert isinstance(result, Snapshot)
    assert result.members == result.added == ("A", "B")
    assert not result.removed
    assert row(result, "C").reasons == ("below_cutoff",)
    a = row(result, "A")
    assert (a.volume, a.median_volume, a.relative_volume) == (10800, 3600, 3)
    assert (a.movement, a.historical_high, a.historical_low) == (3, 118, 81)
    assert a.spread_per_share == Fraction(4, 100)
    assert a.spread_bps == Fraction(4 * 100, 103)
    assert a.quote_age == 5 * SECOND and result.queue_delay == SECOND
    assert result.expires_at == T + 60 * SECOND
    assert len(result.lineage) == 3 * 21 * 36
    assert run(book="manual-replay").version != result.version
    assert run(decision_at=T + 5 * SECOND).version != result.version
    with pytest.raises(FrozenInstanceError):
        result.members = ("C",)


def test_reordering_redelivery_and_one_linked_retry_preserve_the_canonical_seal():
    original = run()
    quote = find(Quote)
    retry = replace(quote, ask="103.020", received_at=T + 3 * SECOND, usable_at=T + 4 * SECOND)
    data = [*change(find(Universe), ids=IDS[::-1]), retry]
    Random(42).shuffle(data)
    assert run(observations=tuple(data), expected_ids=IDS[::-1],
               calendar=replace(CALENDAR, sessions=SESSIONS[::-1])) == original
    assert run(read_id="first", retry=Retry("again", "first", T + 2 * SECOND, (retry,))) == original
    missing = tuple(x for x in DATA if x is not quote)
    recovered = run(observations=missing, retry=Retry("again", "initial", T + 2 * SECOND, (retry,)))
    assert recovered.members == original.members and recovered.version != original.version
    assert run(previous=original) == original
    assert isinstance(run(previous=original, observations=change(quote, ask="104")), Wait)


@pytest.mark.parametrize("retry", [
    Retry("second", "other", T, ()),
    Retry("initial", "initial", T, ()),
    Retry("second", "initial", T + 5 * SECOND, ()),
    (Retry("second", "initial", T, ()), Retry("third", "second", T, ())),
], ids=["unlinked", "reused-id", "at-seal", "two-retries"])
def test_retry_requires_one_distinct_attempt_linked_before_the_seal(retry):
    assert run(retry=retry).reason == "invalid_retry"


def test_exact_volume_precedes_spread_then_stable_id_even_beyond_decimal_context_precision():
    tied = tuple(replace(x, volume=100) if type(x) is Bar and x.event_at > OPEN else x for x in DATA)
    assert run(observations=tied[::-1]).members == ("A", "B")
    quote = find(Quote, "B")
    tighter = tuple(replace(x, bid=103, ask=103) if x is quote else x for x in tied)
    assert run(observations=tighter).members == ("B", "A")
    exact = tuple(replace(x, volume="100." + "0" * 26 + "36")
                  if type(x) is Bar and x.instrument == "C" and x.event_at == T else x for x in tighter)
    result = run(observations=exact)
    assert result.members == ("C", "B")
    assert row(result, "C").relative_volume == Fraction(10**30 + 1, 10**30)
    assert row(result, "B").relative_volume == 1


def test_latest_source_time_controls_the_spread_threshold_and_member_status():
    quote = find(Quote)
    at_limit = replace(quote, bid="99.95", ask="100.05")
    wider = replace(restamp(at_limit, T + 4 * SECOND), source_id="wide", ask="100.0500000000001")
    assert row(run(observations=change(quote, bid="99.95", ask="100.05")), "A").spread_bps == 10
    assert run(observations=change(quote, bid="99.95", ask="100.05")).members == ("A", "B")
    result = run(observations=(wider, *DATA))
    assert result.members == ("B", "C") and row(result, "A").reasons == ("wide_spread",)
    halt = replace(restamp(find(Status), T + 4 * SECOND), source_id="halt", halted=True)
    forward = run(observations=(*DATA, halt))
    assert run(observations=(halt, *DATA[::-1])) == forward
    assert forward.members == ("B", "C") and row(forward, "A").reasons == ("halted",)


def test_complete_but_excluded_rows_produce_a_valid_empty_snapshot():
    def exclude(x):
        if type(x) is Bar and x.instrument == "A":
            return replace(x, volume=0, low=0)
        if type(x) is Quote and x.instrument == "B":
            return replace(x, bid=104, ask=103, ask_size="0.99")
        if type(x) is Status and x.instrument == "C":
            return replace(x, tradable=False)
        return x

    result = run(observations=tuple(map(exclude, DATA)))
    assert isinstance(result, Snapshot) and result.members == ()
    assert row(result, "A").relative_volume is None
    assert set(row(result, "A").reasons) == {"nonpositive_price", "nonpositive_volume", "nonpositive_median"}
    assert set(row(result, "B").reasons) == {"crossed_quote", "insufficient_size"}
    assert row(result, "C").reasons == ("untradable",)
    assert not is_member(result, result.version, "A", result.decision_at)


@pytest.mark.parametrize("extra,reason", [
    (replace(find(Quote), source_id="two", ask=105), "conflicting_quote"),
    (replace(find(Status), source_id="two", halted=True), "conflicting_status"),
    (replace(find(Quote), ask=105), "conflicting_source"),
    (replace(restamp(find(Status), T + 4 * SECOND), source_id="two", verified=False), "unverified_status"),
    (replace(restamp(find(Quote), T + 4 * SECOND), source_id="two", verified=False), "unverified_quote"),
], ids=["quote-tie", "status-tie", "changed-payload", "unverified-status", "unverified-quote"])
def test_unresolved_winners_withhold_the_entire_batch(extra, reason):
    assert run(observations=(*DATA, extra)).reason == reason
    assert run(observations=(extra, *DATA[::-1])).reason == reason


def test_multiple_admission_failures_are_stable_across_permutations_and_recovery():
    data = (replace(find(Status), feed="OTHER"), replace(find(Quote), size_unit="lots"), *DATA)
    forward = run(observations=data)
    reverse = run(observations=data[::-1])
    assert isinstance(forward, Wait) and isinstance(reverse, Wait)
    assert forward == reverse
    recovered = later(forward)
    assert isinstance(recovered, Snapshot) and recovered.members == ("A", "B")
    assert later(reverse) == recovered


@pytest.mark.parametrize("item,changes,reason", [
    (find(Quote), dict(usable_at=T + 5 * SECOND), "missing_quote"),
    (find(Quote), dict(event_at=T), "no_subsequent_quote"),
    (find(Quote), dict(received_at=T), "invalid_event_time"),
    (find(Bar, at=T), dict(usable_at=T - SECOND), "invalid_event_time"),
    (find(Clock), dict(event_at=T.replace(tzinfo=None)), "invalid_event_time"),
    (find(Bar), dict(venue="OTHER"), "invalid_source"),
    (find(Status), dict(feed="OTHER"), "mixed_feed"),
    (find(Bar), dict(adjustment="adjusted"), "invalid_units"),
    (find(Quote), dict(size_unit="lots"), "invalid_units"),
    (find(Metadata), dict(price_unit="EUR"), "invalid_units"),
    (find(Bar), dict(high=99), "invalid_range"),
    (find(Bar), dict(high=99, low=0), "invalid_range"),
    (find(Bar), dict(low=101), "invalid_range"),
    (find(Quote), dict(bid=102.98), "invalid_number"),
    (find(Bar), dict(volume="NaN"), "invalid_number"),
    (find(Quote), dict(ask_size=True), "invalid_number"),
    (find(Status), dict(halted=0), "invalid_status"),
    (find(Metadata), dict(verified=False), "unverified_metadata"),
    (find(Universe), dict(usable_at=OPEN), "unfrozen_universe"),
    (find(Universe), dict(ids=("A", "B", "X")), "universe_mismatch"),
    (find(Clock), dict(is_open=False), "session_changed"),
], ids=["quote-at-seal", "quote-at-T", "before-source", "before-receipt", "naive-time", "venue", "feed",
        "adjustment", "lots", "currency", "high", "high-with-zero-low", "low", "float", "nonfinite",
        "bool-size", "integer-halt", "metadata", "universe-at-open", "wrong-id", "closed-clock"])
def test_malformed_or_unverifiable_inputs_cannot_create_a_partial_list(item, changes, reason):
    result = run(observations=change(item, **changes))
    assert isinstance(result, Wait) and result.reason == reason


@pytest.mark.parametrize("missing", [
    find(Bar, "C", T),
    find(Bar, "A", HISTORY[8].opens_at + 9 * STEP),
    find(Bar, "B", OPEN + STEP),
    find(Status, "C"),
], ids=["last-bar", "middle-comparison-bar", "opening-bar", "status"])
def test_a_gap_even_for_a_lower_ranked_name_withholds_all_members(missing):
    result = run(observations=tuple(x for x in DATA if x is not missing))
    assert isinstance(result, Wait)
    assert result.reason == ("missing_status" if type(missing) is Status else "missing_bar")


def test_retry_cannot_introduce_a_quote_received_before_the_request():
    quote = find(Quote)
    missing = tuple(x for x in DATA if x is not quote)
    retry = Retry("again", "initial", T + 2 * SECOND, (quote,))
    assert run(observations=missing, retry=retry).reason == "invalid_retry"


def test_strict_utc_deadline_and_calendar_boundaries():
    tick = timedelta(microseconds=1)
    assert run(decision_at=T + 5 * SECOND - tick).reason == "outside_deadline"
    assert isinstance(run(decision_at=T + 7 * SECOND - tick), Snapshot)
    assert run(decision_at=T + 7 * SECOND).reason == "outside_deadline"
    assert run(cutoff=T.replace(tzinfo=None)).reason == "invalid_clock"
    for cutoff in (T - STEP, T + SECOND, TODAY.closes_at):
        assert run(cutoff=cutoff, decision_at=cutoff + 5 * SECOND).reason == "invalid_slot"
    short = session(2, 3, early=True)
    assert run(calendar=replace(CALENDAR, sessions=(*HISTORY, short))).reason == "no_normal_session"
    assert run(calendar=replace(CALENDAR, sessions=(*HISTORY[1:], TODAY))).reason == "incomplete_calendar"
    shifted = replace(TODAY, opens_at=OPEN - STEP)
    assert run(calendar=replace(CALENDAR, sessions=(*HISTORY, shifted))).reason == "invalid_session"
    assert run(calendar=replace(CALENDAR, usable_at=OPEN)).reason == "late_calendar"
    assert run(calendar=replace(CALENDAR, sessions=(*SESSIONS, TODAY))).reason == "conflicting_sessions"


@pytest.mark.parametrize("missed_slots", [1, 2], ids=["one-deadline", "two-deadlines"])
def test_late_decision_cannot_backfill_missed_slots(missed_slots):
    result = run(decision_at=T + missed_slots * STEP + 7 * SECOND)
    assert isinstance(result, Wait) and result.reason == "outside_deadline"
    for step in range(1, missed_slots + 1):
        result = later(result, step=step)
        assert isinstance(result, Wait)
    assert later(result, step=missed_slots + 1).members == ("A", "B")


@pytest.mark.parametrize("item,age", [
    (find(Status, "C"), 90), (find(Clock), 90), (find(Metadata), 3600),
    (find(Universe), 86400), (CALENDAR, 86400),
], ids=["status", "clock", "metadata", "universe", "calendar"])
def test_source_age_ends_validity_at_equality_even_after_fresh_receipt(item, age):
    def with_age(expiry):
        source = expiry - age * SECOND
        if item is CALENDAR:
            return run(calendar=replace(CALENDAR, event_at=source))
        return run(observations=change(item, event_at=source))

    assert with_age(T + 6 * SECOND).reason == "expired_evidence"
    result = with_age(T + 12 * SECOND)
    assert result.expires_at == T + 12 * SECOND
    assert is_member(result, result.version, "A", result.expires_at - timedelta(microseconds=1))
    assert not is_member(result, result.version, "A", result.expires_at)


def test_an_older_window_over_45_days_old_cannot_be_refreshed_by_late_receipt():
    stale = session(12, 18)
    calendar = replace(CALENDAR, sessions=(stale, *HISTORY[1:], TODAY))
    shift = HISTORY[0].opens_at - stale.opens_at
    data = tuple(replace(x, event_at=x.event_at - shift)
                 if type(x) is Bar and x.event_at.date() == HISTORY[0].opens_at.date()
                 else x for x in DATA)
    assert run(calendar=calendar, observations=data).reason == "expired_evidence"


def correction():
    old = find(Bar, "C", T)
    return replace(old, source_id="correction", replaces=old.source_id, volume=5100,
                   received_at=T + 30 * SECOND, usable_at=T + 30 * SECOND)


def test_late_correction_only_changes_the_next_qualifying_slot_and_keeps_its_lineage():
    first = run()
    corrected = correction()
    changed = (corrected, *DATA)
    assert run(observations=changed) == run(previous=first, observations=changed) == first
    assert is_member(first, first.version, "B", corrected.usable_at)
    plain, new = later(first), later(first, data=changed)
    assert plain.members == ("A", "B") and new.members == ("A", "C")
    assert (new.added, new.removed, new.previous_version) == (("C",), ("B",), first.version)
    assert row(new, "B").reasons == ("below_cutoff",)
    assert row(new, "C").relative_volume == Fraction(8700, 3700)
    assert (row(new, "C").historical_high, row(new, "C").historical_low) == (140, 60)
    line = next(x for x in new.lineage if x.instrument == "C" and x.close_at == T)
    assert [(r.source_id, r.usable_at) for r in line.revisions] == [
        (corrected.replaces, T), ("correction", T + 30 * SECOND)]
    assert later(first, data=(*DATA[::-1], corrected)) == new
    assert later(new, step=2).reason == "changed_history"
    assert later(first, data=change(find(Bar, "C", T), volume=5100)).reason == "changed_history"
    assert later(first, data=change(find(Bar, "C", T), source_id="swapped")).reason == "changed_history"


def test_a_linked_chain_counts_only_its_tail_even_when_delivered_backwards():
    first = run()
    edit = correction()
    final = replace(edit, source_id="final", replaces=edit.source_id, volume=200,
                    usable_at=T + 31 * SECOND)
    changed = (final, *DATA, edit, edit)
    result = later(first, data=changed)
    assert row(result, "C").volume == 3800
    assert result.members == ("A", "B")
    assert later(first, data=(*DATA, edit, final)) == result
    early = replace(edit, received_at=T + SECOND, usable_at=T + SECOND)
    assert later(first, data=(*DATA, early)).reason == "backdated_revision"
    assert later(first, data=(*DATA, final)).reason == "unlinked_revision"
    assert later(first, data=(*DATA, replace(edit, replaces=None))).reason == "competing_revisions"
    assert later(first, data=(*DATA, edit, replace(final, replaces=edit.replaces))).reason == "competing_revisions"
    assert later(first, data=(*DATA, edit, replace(final, replaces=final.source_id))).reason == "unlinked_revision"


def test_wait_replaces_the_previous_list_and_allows_recovery_only_at_a_later_slot():
    first = run(policy=OVERLAP)
    gap = tuple(x for x in DATA if x is not find(Bar, "B", T))
    failed = later(first, data=gap, policy=OVERLAP)
    assert failed.reason == "missing_bar"
    at = T + STEP + 6 * SECOND
    assert is_member(first, first.version, "A", at)
    assert not is_member(failed, first.version, "A", at)
    assert later(failed, policy=OVERLAP).reason == "missed_slot"
    assert later(failed, step=2, policy=OVERLAP).members == ("A", "B")
    assert later(replace(failed, lineage=()), step=2, policy=OVERLAP).reason == "invalid_previous"
    assert later(first, step=2, policy=OVERLAP).reason == "missed_slot"
    assert later(None).reason == "missed_slot"
    malformed = run(observations=change(find(Quote), bid="unknown"))
    assert later(malformed).members == ("A", "B")


def test_an_invalid_cutoff_and_subsequent_wait_preserve_sealed_history():
    first = run()
    failed = run(previous=first, cutoff=(T + STEP).replace(tzinfo=None),
                 decision_at=T + STEP + 6 * SECOND)
    assert isinstance(failed, Wait) and failed.reason == "invalid_clock"
    skipped = later(failed, step=2)
    assert isinstance(skipped, Wait)
    changed = change(find(Bar, "C", T), volume=5100)
    result = later(skipped, step=3, data=changed)
    assert isinstance(result, Wait) and result.reason == "changed_history"
    assert later(skipped, step=3, data=(*DATA, correction())).members == ("A", "C")


def test_replacement_alone_invalidates_the_old_version_even_for_a_retained_member():
    first = run(policy=OVERLAP)
    new = later(first, policy=OVERLAP)
    at = new.decision_at
    assert at < first.expires_at == T + 360 * SECOND
    assert is_member(first, first.version, "A", at)
    assert not is_member(new, first.version, "A", at)
    assert is_member(new, new.version, "A", at)
    assert not is_member(new, new.version, "C", at)
    assert not is_member(new, new.version, "A", at - SECOND)
    assert run(previous=new, policy=OVERLAP).reason == "superseded"
    assert later(first, policy=POLICY).reason == "different_series"
    assert run(previous=first, policy=OVERLAP, book="replay").reason == "different_series"


def test_only_verified_member_or_exchange_changes_end_the_list_before_expiry():
    result = run()
    at = T + 20 * SECOND
    status = replace(restamp(find(Status, "B"), at), source_id="halt", halted=True)
    short = session(2, 3, early=True)
    clock = replace(restamp(find(Clock), at), session=short, source_id="clock-change")
    calendar = replace(restamp(CALENDAR, at), sessions=(*HISTORY, short), source_id="change")
    for event_at_handoff in (status, replace(status, halted=False, tradable=False), clock, calendar):
        assert is_member(result, result.version, "A", at - SECOND, (event_at_handoff,))
        assert not is_member(result, result.version, "A", at, (event_at_handoff,))
        assert is_member(result, result.version, "A", at, (replace(event_at_handoff, verified=False),))
    earlier = restamp(status, T)
    assert is_member(result, result.version, "A", at, (earlier, replace(status, instrument="C")))
    resumed = replace(restamp(status, at + SECOND), source_id="resumed", halted=False)
    assert not is_member(result, result.version, "A", at + SECOND, (resumed, status))
    expired = (result.expires_at, T + 90 * SECOND, T + STEP)
    assert not any(is_member(result, result.version, name, handoff)
                   for handoff in expired for name in IDS)


@pytest.mark.parametrize("field", ["news", "article", "model", "eligibility", "account", "holding", "order"])
def test_unexpected_inputs_never_enter_the_market_evidence_or_invalidation_channels(field):
    extra = {field: "C"}
    assert run(observations=(*DATA, extra)).reason == "unexpected_observation"
    with pytest.raises(TypeError):
        run(**extra)


def test_news_changes_cannot_reorder_market_results_or_validate_a_tampered_list():
    baseline = run()
    context = ({"news": "C", "time": T}, {"news": "A", "time": T})
    for news in (context, context[::-1], ({"news": "revision", "time": T},),
                 ({"news": "late", "time": T + STEP},)):
        assert run(observations=(*DATA, *news)).reason == "unexpected_observation"
        with pytest.raises(TypeError):
            is_member(baseline, baseline.version, "A", baseline.decision_at, news)
        # After each rejected delivery, the original market-only replay must
        # still match all rows, exclusions, validity, membership and digest.
        assert run() == baseline
    altered = replace(baseline, members=("C", "A"))
    assert not is_member(altered, baseline.version, "C", baseline.decision_at)
    assert later(altered).reason == "invalid_previous"


def test_a_newer_quote_first_usable_at_the_seal_cannot_displace_an_admitted_one():
    new = replace(restamp(find(Quote), T + 4 * SECOND), source_id="late", ask=105,
                  usable_at=T + 5 * SECOND)
    assert run(observations=(*DATA, new)) == run()
    just_before = replace(new, usable_at=new.usable_at - timedelta(microseconds=1))
    assert run(observations=(*DATA, just_before)).members == ("B", "C")

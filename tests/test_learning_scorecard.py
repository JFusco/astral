"""Behavioral checks for the price-only, paired cost comparison."""
from datetime import date, timedelta
from decimal import Decimal, localcontext

import pytest

from backend.learning_scorecard import compare_archive, compare_fixture


def invented(prices=(98, 99, 99, 100, 110, 99), probabilities=('0.2', '0.5', '0.1'),
             first=date(2020, 12, 27)):
    bars = ['asset,time,PriceUSD']
    signals = ['date,up,historical_frequency,fair_coin,crypto,combined,repeat']
    for i, price in enumerate(prices):
        day = first + timedelta(days=i)
        bars.append(f'btc,{day}T00:00:00.000000000Z,{price}')
        if i >= 3:
            direction = int(price > prices[i - 1])
            prior = int(prices[i - 2] > prices[i - 3])
            signals.append(f'{day},{direction},0.6,0.5,{probabilities[i - 3]},0.8,{prior}')
    return '\n'.join(bars).encode(), '\n'.join(signals).encode()


def paths(report, bps=50, delay=0):
    case, = [c for c in report['scenarios'] if (c['cost_per_switch_bps'], c['delay_days']) == (bps, delay)]
    return case['paths']


def test_switches_charge_once_and_exposure_carries_through_new_year():
    report = compare_fixture(*invented())['report']
    assert report['dates'] == ['2020-12-31', '2021-01-01']
    assert {(case['delay_days'], case['cost_per_switch_bps']) for case in report['scenarios']} == {
        (day, bps) for day in (0, 1) for bps in (0, 30, 50)}
    cash, btc, crypto = (paths(report)[key] for key in ('cash', 'btc', 'crypto'))
    assert list(map(Decimal, cash['daily_index'])) == [100, 100] and cash['switches'] == 0
    assert btc == paths(report)['combined']
    assert btc['switches'] == 2 and btc['exposed_days'] == 2
    assert list(map(Decimal, btc['daily_index'])) == [Decimal('109.45'), Decimal('98.012475')]
    assert Decimal(btc['calendar_return_pct']['2020']) == Decimal('9.45')
    assert Decimal(btc['calendar_return_pct']['2021']) == Decimal('-10.45')
    assert crypto['exposure'] == '10' and crypto['switches'] == 2
    assert Decimal(crypto['terminal_index']) == Decimal('108.90275')
    assert Decimal(crypto['drawdown_pct']) == Decimal('-0.5')
    assert Decimal(crypto['terminal_gap_points']['btc']) == Decimal('10.890275')
    assert Decimal(crypto['terminal_gap_points']['cash']) == Decimal('8.90275')


def test_delay_changes_signal_day_without_shifting_returns_or_reusing_labels():
    report = compare_fixture(*invented())['report']
    current, stale = paths(report, 0), paths(report, 0, 1)
    assert current['btc']['daily_index'] == stale['btc']['daily_index']
    assert current['crypto']['exposure'] == '10' and stale['crypto']['exposure'] == '01'
    assert Decimal(stale['crypto']['terminal_index']) == 90
    assert current['repeat']['exposure'] == '01' and stale['repeat']['exposure'] == '10'
    assert Decimal(current['repeat']['terminal_index']) == 90
    assert Decimal(stale['repeat']['terminal_index']) == 110
    # Only the prices with dates t-1 and later change for the first scored day.
    changed = compare_fixture(*invented(prices=(98, 99, 99, 96, 93, 95)))['report']
    assert paths(changed, 0)['repeat']['exposure'] == '00'
    assert paths(changed, 0)['crypto']['exposure'] == '10'


@pytest.mark.parametrize('bps', [0, 30, 50])
def test_combined_delay_changes_exposure_and_switch_costs(bps):
    bars, predictions = invented()
    predictions = predictions.replace(b',0.8,', b',0.2,', 1)
    report = compare_fixture(bars, predictions)['report']
    retained = 1 - Decimal(bps) / 10000
    for delay, exposure, daily in (
        (0, '11', [110 * retained, 99 * retained ** 2]),
        (1, '01', [100, 90 * retained ** 2]),
    ):
        combined = paths(report, bps=bps, delay=delay)['combined']
        assert combined['exposure'] == exposure
        assert list(map(Decimal, combined['daily_index'])) == daily
        assert Decimal(combined['terminal_index']) == daily[-1]


def test_first_loss_uses_initial_peak_and_last_day_entry_pays_both_sides():
    data = invented((101, 100, 99, 100, 90), ('0.8', '0.9'))
    report = compare_fixture(*data)['report']
    btc = paths(report, 30)['btc']
    assert btc['switches'] == 2 and btc['exposed_days'] == 1
    assert Decimal(btc['terminal_index']) == Decimal('89.46081')
    assert Decimal(btc['drawdown_pct']) == Decimal('-10.53919')
    assert Decimal(paths(report, 0)['btc']['geometric_30_day_pct']) == (
        (Decimal('0.9') ** 30 - 1) * 100).quantize(Decimal('0.0000000001'))


def test_archive_refuses_substitutions_and_fixture_report_binds_even_unchanged_decisions():
    bars, predictions = invented()
    with pytest.raises(ValueError, match='fingerprint'):
        compare_archive(bars, predictions)
    result = compare_fixture(bars, predictions)
    assert result['report']['evidence'] == 'synthetic fixture'
    with localcontext() as ctx:
        ctx.prec = 4
        assert compare_fixture(bars, predictions) == result
    changed = compare_fixture(bars, predictions.replace(b',0.8,', b',0.9,'))
    assert changed['report']['scenarios'] == result['report']['scenarios']
    assert changed['report_sha256'] != result['report_sha256']


@pytest.mark.parametrize('bad', [
    pytest.param(lambda b, f: (b.replace(b'btc,', b'eth,'), f), id='wrong-market'),
    pytest.param(lambda b, f: (b.replace(b',98', b',0'), f), id='zero-price'),
    pytest.param(lambda b, f: (b.replace(b'2020-12-31', b'2020-12-30'), f), id='duplicate-day'),
    pytest.param(lambda b, f: (b + b'\n' + b.rsplit(b'\n', 1)[-1], f), id='duplicate-final-price'),
    pytest.param(lambda b, f: (b, f.replace(b',0.8,', b',NaN,')), id='not-finite'),
    pytest.param(lambda b, f: (b, f.replace(b',0.8,', b',1.1,')), id='not-probability'),
    pytest.param(lambda b, f: (b, f.replace(b',1,0.6', b',0,0.6')), id='target-mismatch'),
    pytest.param(lambda b, f: (b, f.replace(b',0.8,1', b',0.8,0')), id='lookahead-in-cheap-rule'),
    pytest.param(lambda b, f: (b, f.rsplit(b'\n', 1)[0]), id='missing-last-signal'),
    pytest.param(lambda b, f: (b, b'\n'.join(f.splitlines()[:-2] + f.splitlines()[-1:])), id='gap'),
    pytest.param(lambda b, f: (b, f + b',other'), id='unknown-column'),
    pytest.param(lambda b, f: invented(first=date(2026, 10, 25)), id='reserved-study-date'),
])
def test_questionable_inputs_withhold_the_whole_comparison(bad):
    with pytest.raises(ValueError):
        compare_fixture(*bad(*invented()))

from copy import deepcopy
from decimal import Decimal as D
import json
from pathlib import Path

import pytest

from dobar_quant.data import synthetic_bars
from dobar_quant.strategies import analyze, classify_regime, ema, evaluate, indicators, true_ranges


@pytest.fixture
def golden():
    file = Path(__file__).parents[1] / 'acceptance' / 'fixtures' / 'strategy_bars.json'
    return {s['strategy_id']: s for s in json.loads(file.read_text())['scenarios']}


@pytest.mark.parametrize('strategy_id', ['trend_breakout_v1', 'filtered_mean_reversion_v1'])
def test_unchanged_golden_fixture_produces_real_exact_target(golden, strategy_id):
    fixture = golden[strategy_id]
    result = evaluate(strategy_id, fixture['bars'], target_weight=fixture['expected_target_weight'])
    assert result['target_weight'] == '0.04'
    assert result['strategy_id'] == strategy_id
    assert result['source_bar_id'] == fixture['bars'][-1]['bar_id']
    assert D(result['entry_atr']) > 0
    assert evaluate(strategy_id, fixture['bars'][:99]) is None


def test_ema_sma_seed_and_true_range_are_exact():
    values = list(map(D, range(1, 51)))
    assert ema(values, 20)[:19] == [None] * 19
    assert ema(values, 20)[19] == D('10.5')
    assert ema(values, 50)[49] == D('25.5')
    assert true_ranges([{'high': '102', 'low': '98', 'close': '100'},
                        {'high': '110', 'low': '108', 'close': '109'}]) == [D('4'), D('10')]


def test_regime_strict_and_inclusive_boundaries():
    assert classify_regime(D('101'), D('100'), D('99'), D('4')) == 'RANGE'
    assert classify_regime(D('101.0001'), D('100'), D('99'), D('4')) == 'UPTREND'
    assert classify_regime(D('98.9999'), D('100'), D('101'), D('4')) == 'DOWNTREND'
    assert classify_regime(D('102'), D('100'), D('100'), D('4')) == 'UNCLASSIFIED'
    assert classify_regime(D('101'), D('100'), D('99'), D('0')) == 'UNKNOWN'


def test_breakout_excludes_current_high_but_is_strict(golden):
    bars = deepcopy(golden['trend_breakout_v1']['bars'])
    assert evaluate('trend_breakout_v1', bars)
    # Raise a prior high to exactly the current close; entry must disappear.
    bars[-2]['high'] = bars[-1]['close']
    assert evaluate('trend_breakout_v1', bars) is None


def test_population_zscore_entry_includes_exact_minus_two():
    bars = synthetic_bars(count=100, pattern='flat')
    values = [D('100')] * 80 + [D('101')] * 9 + [D('99')] * 7 + [D('100')] * 3 + [D('98')]
    for bar, close in zip(bars, values):
        bar.update(open=str(close), close=str(close), high='104', low='96')
    assert indicators(bars).zscore20 == D('-2')
    assert evaluate('filtered_mean_reversion_v1', bars)
    bars[-1]['open'] = bars[-1]['close'] = '98.01'
    assert indicators(bars).zscore20 > D('-2')
    assert evaluate('filtered_mean_reversion_v1', bars) is None


def test_exit_uses_actual_average_and_atr_at_entry(golden):
    bars = golden['filtered_mean_reversion_v1']['bars']
    assert indicators(bars).atr14 == D('8')
    position = {'qty': 3, 'average_price': '100', 'entry_atr': '0.10', 'bars_held': 1}
    assert evaluate('filtered_mean_reversion_v1', bars, position=position)['reason'] == 'ENTRY_ATR_STOP'
    position['entry_atr'] = '8.00'
    assert evaluate('filtered_mean_reversion_v1', bars, position=position) is None


@pytest.mark.parametrize('strategy_id,holding', [('trend_breakout_v1', 24), ('filtered_mean_reversion_v1', 12)])
def test_holding_exit_survives_entry_cooldown_and_warmup(strategy_id, holding):
    bars = synthetic_bars(count=10, pattern='flat')
    position = {'qty': 2, 'average_price': '100', 'entry_atr': '1', 'bars_held': holding}
    assert evaluate(strategy_id, bars, position=position, cooldown_remaining=2)['target_weight'] == '0'


def test_zero_variance_zero_atr_and_invalid_data_never_become_entry():
    bars = synthetic_bars(count=120, pattern='flat')
    assert analyze(bars)['state'] == 'INELIGIBLE'
    assert set(analyze(bars)['reasons']) == {'ZERO_OR_UNKNOWN_ATR', 'ZERO_OR_UNKNOWN_VARIANCE'}
    assert evaluate('trend_breakout_v1', bars) is None
    bars[-1]['volume'] = 0
    assert analyze(bars)['state'] == 'INVALID'
    assert evaluate('filtered_mean_reversion_v1', bars) is None


def test_cooldown_has_no_hidden_mutation_and_future_data_cannot_rewrite_prefix(golden):
    bars = golden['trend_breakout_v1']['bars']
    original = deepcopy(bars)
    for cooldown in (2, 1):
        assert evaluate('trend_breakout_v1', bars, cooldown_remaining=cooldown) is None
    expected = evaluate('trend_breakout_v1', bars, cooldown_remaining=0)
    future = synthetic_bars(count=150)
    future[:len(bars)] = deepcopy(bars)
    future[-1]['close'] = '9999'
    assert evaluate('trend_breakout_v1', future[:len(bars)]) == expected
    assert bars == original


def test_demo_generators_exercise_both_actual_rules():
    for symbol, strategy in [('XONE', 'trend_breakout_v1'), ('XTWO', 'filtered_mean_reversion_v1')]:
        bars = synthetic_bars(symbol, 180)
        entries = [i for i in range(len(bars)) if evaluate(strategy, bars[:i + 1])]
        assert entries == [105, 142, 179]

"""calc_cn_vix 单元测试 — 方差互换法中国VIX计算

覆盖函数:
1. _calc_var_swap        — 核心方差互换公式
2. _calc_forward_price   — 远期价格计算
3. _prepare_otm_puts     — 虚值Put筛选
4. _filter_low_volume    — 低流动性过滤
5. _composite_vix        — 综合VIX加权合成
"""
import sys
import os
import math

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest
import pandas as pd


# ============================================================
# 函数1: _calc_var_swap — 核心方差互换公式
# ============================================================

def test_calc_var_swap_basic():
    """基础方差互换公式验证

    strikes=[2.9, 3.0, 3.1], q_values有合理正数输入,
    返回variance>0, vix_annualized在(0, 200)合理范围。
    """
    from src.volatility_radar.calc_cn_vix import _calc_var_swap
    strikes = [2.9, 3.0, 3.1]
    q_values = [0.05, 0.03, 0.05]
    delta_k = [0.1, 0.1, 0.1]
    T = 30 / 365.0
    F = 3.0
    result = _calc_var_swap(strikes, q_values, delta_k, T, F)
    assert 'variance' in result
    assert result['variance'] > 0
    assert result['vix_annualized'] > 0
    assert result['vix_annualized'] < 200


def test_calc_var_swap_empty_data():
    """空数据应返回零值"""
    from src.volatility_radar.calc_cn_vix import _calc_var_swap
    result = _calc_var_swap([], [], [], 0.1, 100.0)
    assert result['variance'] == 0.0
    assert result['vix_annualized'] == 0.0


# ============================================================
# 函数2: _calc_forward_price — 远期价格计算
# ============================================================

def test_calc_forward_price():
    """远期价计算

    F = S * exp((r-q)*T)
    """
    from src.volatility_radar.calc_cn_vix import _calc_forward_price
    S = 3.0
    r = 0.02
    q = 0.015
    T = 30 / 365.0
    F = _calc_forward_price(S, r, q, T)
    expected = S * math.exp((r - q) * T)
    assert abs(F - expected) < 1e-6


# ============================================================
# 函数3: _prepare_otm_puts — 虚值Put筛选
# ============================================================

def test_prepare_otm_puts():
    """虚值Put筛选：只保留K < F的Put"""
    from src.volatility_radar.calc_cn_vix import _prepare_otm_puts
    df = pd.DataFrame({
        'exercise_price': [2.8, 2.9, 3.0, 3.1, 3.2],
        'call_put': ['P', 'P', 'P', 'P', 'P'],
        'close': [0.15, 0.10, 0.05, 0.02, 0.01],
        'vol': [1000, 800, 600, 200, 50],
    })
    F = 3.0
    result = _prepare_otm_puts(df, F)
    assert len(result) == 2  # K=2.8 和 K=2.9
    assert all(result['exercise_price'] < F)


# ============================================================
# 函数4: _filter_low_volume — 低流动性过滤
# ============================================================

def test_filter_low_volume():
    """低流动性过滤"""
    from src.volatility_radar.calc_cn_vix import _filter_low_volume
    df = pd.DataFrame({
        'exercise_price': [2.8, 2.9, 3.0],
        'vol': [10, 1000, 500],
    })
    avg_vol = df['vol'].mean()
    result = _filter_low_volume(df, avg_vol, ratio=0.1)
    assert len(result) == 2
    assert 10 not in result['vol'].values


# ============================================================
# 函数5: _composite_vix — 综合VIX加权合成
# ============================================================

def test_compute_composite_vix_weights():
    """综合VIX加权合成

    加权VIX应在各ETF VIX的最小值和最大值之间。
    """
    from src.volatility_radar.calc_cn_vix import _composite_vix
    etf_vix = {'OP588000.SH': 25.0, 'OP510300.SH': 18.0, 'OP510050.SH': 20.0}
    weights = {'OP588000.SH': 0.4, 'OP510300.SH': 0.4, 'OP510050.SH': 0.2}
    result = _composite_vix(etf_vix, weights)
    assert min(etf_vix.values()) <= result <= max(etf_vix.values())


if __name__ == '__main__':
    pytest.main([__file__, '-v'])

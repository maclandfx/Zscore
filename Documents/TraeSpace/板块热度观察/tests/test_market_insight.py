"""
market_insight 模块单元测试
覆盖: grade_signal / detect_divergence / lag_correlation
"""
import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import numpy as np
import pandas as pd
import pytest

from src.volatility_radar.market_insight import (
    FIXED_THRESHOLDS,
    grade_signal,
    detect_divergence,
    lag_correlation,
)


# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------
class TestFixedThresholds:
    def test_thresholds_keys(self):
        for key in ('iv_ratio', 'vxn_vix', 'kechuang_vix', 'term_structure'):
            assert key in FIXED_THRESHOLDS

    def test_thresholds_structure(self):
        for key, val in FIXED_THRESHOLDS.items():
            assert 'elevated' in val
            assert 'extreme' in val
            assert val['elevated'] < val['extreme']


# ---------------------------------------------------------------------------
# grade_signal
# ---------------------------------------------------------------------------
class TestGradeSignal:
    """信号分级: normal / elevated / extreme"""

    def test_normal(self):
        assert grade_signal('iv_ratio', 1.15) == 'normal'

    def test_elevated(self):
        assert grade_signal('iv_ratio', 1.35) == 'elevated'

    def test_extreme(self):
        assert grade_signal('iv_ratio', 1.60) == 'extreme'

    def test_cold_start_uses_fixed(self):
        """冷启动期(history_days<20)用固定阈值"""
        assert grade_signal('iv_ratio', 1.4, history_days=10) == 'elevated'

    def test_cold_start_percentile_85_none(self):
        """percentile_85=None 视为冷启动"""
        assert grade_signal('iv_ratio', 1.4, history_days=30,
                            percentile_85=None) == 'elevated'

    def test_boundary_elevated(self):
        """恰好等于 elevated 阈值 -> elevated"""
        assert grade_signal('iv_ratio', 1.3) == 'elevated'

    def test_boundary_extreme(self):
        """恰好等于 extreme 阈值 -> extreme"""
        assert grade_signal('iv_ratio', 1.5) == 'extreme'

    def test_just_below_elevated(self):
        """略低于 elevated 阈值 -> normal"""
        assert grade_signal('iv_ratio', 1.29) == 'normal'

    # --- 其他信号类型固定阈值 ---
    def test_vxn_vix_normal(self):
        assert grade_signal('vxn_vix', 1.1) == 'normal'

    def test_vxn_vix_elevated(self):
        assert grade_signal('vxn_vix', 1.25) == 'elevated'

    def test_vxn_vix_extreme(self):
        assert grade_signal('vxn_vix', 1.4) == 'extreme'

    def test_kechuang_vix_elevated(self):
        assert grade_signal('kechuang_vix', 1.6) == 'elevated'

    def test_kechuang_vix_extreme(self):
        assert grade_signal('kechuang_vix', 2.1) == 'extreme'

    def test_term_structure_normal(self):
        assert grade_signal('term_structure', 0.95) == 'normal'

    def test_term_structure_elevated(self):
        assert grade_signal('term_structure', 1.05) == 'elevated'

    def test_term_structure_extreme(self):
        assert grade_signal('term_structure', 1.15) == 'extreme'

    # --- 正常期: 用分位数 ---
    def test_normal_period_uses_percentile(self):
        """正常期优先用分位数"""
        # percentile_70=1.2, percentile_95=1.6
        # value=1.25 > 1.2 -> elevated
        result = grade_signal('iv_ratio', 1.25, history_days=30,
                              percentile_70=1.2, percentile_85=1.4,
                              percentile_95=1.6)
        assert result == 'elevated'

    def test_normal_period_extreme_via_percentile(self):
        """正常期用分位数判 extreme"""
        result = grade_signal('iv_ratio', 1.7, history_days=30,
                              percentile_70=1.2, percentile_85=1.4,
                              percentile_95=1.6)
        assert result == 'extreme'

    def test_normal_period_normal_via_percentile(self):
        """正常期用分位数判 normal"""
        result = grade_signal('iv_ratio', 1.1, history_days=30,
                              percentile_70=1.2, percentile_85=1.4,
                              percentile_95=1.6)
        assert result == 'normal'

    def test_fallback_to_fixed_when_percentile_none(self):
        """正常期但 percentile_70=None 时 fallback 到固定阈值"""
        result = grade_signal('iv_ratio', 1.35, history_days=30,
                              percentile_70=None, percentile_85=1.4,
                              percentile_95=1.6)
        assert result == 'elevated'

    def test_unknown_signal_type(self):
        """未知信号类型 fallback 到 iv_ratio 阈值"""
        assert grade_signal('unknown_type', 1.15) == 'normal'


# ---------------------------------------------------------------------------
# detect_divergence
# ---------------------------------------------------------------------------
class TestDetectDivergence:
    """背离检测"""

    def test_style_switch_detected(self):
        """科创50IV升 + 沪深300IV降 持续5天 -> 检测到 style_switch"""
        history = pd.DataFrame({
            'trade_date': ['20260706', '20260707', '20260708',
                           '20260709', '20260710'],
            'iv_kechuang': [0.20, 0.22, 0.25, 0.28, 0.30],   # 持续上升
            'iv_hs300':    [0.16, 0.15, 0.14, 0.13, 0.12],   # 持续下降
        })
        signals = detect_divergence(history, lookback_days=5)
        assert any(s['type'] == 'style_switch' for s in signals)

    def test_no_divergence_same_direction(self):
        """同向变化 -> 无背离信号"""
        history = pd.DataFrame({
            'trade_date': ['20260706', '20260707', '20260708',
                           '20260709', '20260710'],
            'iv_kechuang': [0.20, 0.22, 0.25, 0.28, 0.30],   # 上升
            'iv_hs300':    [0.16, 0.18, 0.21, 0.24, 0.27],   # 也上升
        })
        signals = detect_divergence(history, lookback_days=5)
        assert len(signals) == 0

    def test_style_switch_min_days_not_met(self):
        """方向相反但持续天数不足 min_days_style -> 不报"""
        # 前2天方向相反, 后2天同向, max_consecutive=2 < min_days_style=3
        history = pd.DataFrame({
            'trade_date': ['20260706', '20260707', '20260708',
                           '20260709', '20260710'],
            'iv_kechuang': [0.20, 0.22, 0.24, 0.26, 0.28],   # 持续上升
            'iv_hs300':    [0.16, 0.14, 0.12, 0.14, 0.16],   # 先降后升
        })
        signals = detect_divergence(history, lookback_days=5, min_days_style=3)
        assert not any(s['type'] == 'style_switch' for s in signals)

    def test_cross_market_detected(self):
        """A股ΔIV 与 VIXΔIV 方向相反 >= min_days_cross -> cross_market"""
        history = pd.DataFrame({
            'trade_date': ['20260706', '20260707', '20260708',
                           '20260709', '20260710'],
            'iv_kechuang': [0.20, 0.22, 0.25, 0.28, 0.30],
            'iv_hs300':    [0.16, 0.15, 0.14, 0.13, 0.12],
            'iv_a_share':  [0.20, 0.22, 0.25, 0.28, 0.30],   # A股IV上升
            'vix':         [20.0, 18.0, 16.0, 14.0, 12.0],   # VIX下降
        })
        signals = detect_divergence(history, lookback_days=5)
        assert any(s['type'] == 'cross_market' for s in signals)

    def test_cross_market_not_triggered_same_direction(self):
        """A股IV与VIX同向 -> 无 cross_market"""
        history = pd.DataFrame({
            'trade_date': ['20260706', '20260707', '20260708',
                           '20260709', '20260710'],
            'iv_kechuang': [0.20, 0.22, 0.25, 0.28, 0.30],
            'iv_hs300':    [0.16, 0.18, 0.21, 0.24, 0.27],
            'iv_a_share':  [0.20, 0.22, 0.25, 0.28, 0.30],   # 上升
            'vix':         [15.0, 17.0, 19.0, 21.0, 23.0],   # 也上升
        })
        signals = detect_divergence(history, lookback_days=5)
        assert not any(s['type'] == 'cross_market' for s in signals)

    def test_lookback_days_limits_window(self):
        """lookback_days 限制回看窗口"""
        # 10天数据, 只有最后3天方向相反
        dates = [f'2026070{i}' for i in range(1, 10)]
        iv_kc = [0.20, 0.22, 0.24, 0.26, 0.28, 0.30, 0.32, 0.30, 0.34]
        iv_hs = [0.16, 0.18, 0.20, 0.22, 0.24, 0.26, 0.24, 0.22, 0.20]
        history = pd.DataFrame({
            'trade_date': dates,
            'iv_kechuang': iv_kc,
            'iv_hs300': iv_hs,
        })
        # lookback=3 只看最后3天
        signals = detect_divergence(history, lookback_days=3, min_days_style=2)
        # 最后3天: kc=[0.32,0.30,0.34], hs=[0.24,0.22,0.20]
        # diff_kc = [NaN, -0.02, +0.04]
        # diff_hs = [NaN, -0.02, -0.02]
        # day2: (-0.02)*(-0.02)=+0.0004 >0 同向
        # day3: (+0.04)*(-0.02)=-0.0008 <0 反向
        # 只有1天反向, 不足 min_days_style=2
        assert not any(s['type'] == 'style_switch' for s in signals)

    def test_signal_has_days_field(self):
        """背离信号包含 days 字段"""
        history = pd.DataFrame({
            'trade_date': ['20260706', '20260707', '20260708',
                           '20260709', '20260710'],
            'iv_kechuang': [0.20, 0.22, 0.25, 0.28, 0.30],
            'iv_hs300':    [0.16, 0.15, 0.14, 0.13, 0.12],
        })
        signals = detect_divergence(history, lookback_days=5)
        style_signals = [s for s in signals if s['type'] == 'style_switch']
        assert len(style_signals) == 1
        assert 'days' in style_signals[0]
        assert style_signals[0]['days'] >= 3

    def test_empty_history(self):
        """空 DataFrame -> 空列表"""
        history = pd.DataFrame(columns=['trade_date', 'iv_kechuang', 'iv_hs300'])
        signals = detect_divergence(history)
        assert signals == []


# ---------------------------------------------------------------------------
# lag_correlation
# ---------------------------------------------------------------------------
class TestLagCorrelation:
    """滞后相关分析"""

    def test_following(self):
        """VIX先涨1天, IV_Ratio后涨 -> peak_lag=1, direction='following'"""
        n = 25
        # VIX 在第12天跳升, IV_Ratio 在第13天跳升 (滞后1天)
        vix = pd.Series([15.0] * 12 + [25.0] * 13)
        iv_ratio = pd.Series([1.0] * 13 + [2.0] * 12)
        result = lag_correlation(iv_ratio, vix, max_lag=3)
        assert result['peak_lag'] == 1
        assert result['direction'] == 'following'

    def test_sync(self):
        """同步联动 -> peak_lag=0, direction='sync'"""
        n = 25
        base = [15.0, 20.0, 25.0, 20.0, 15.0] * 5
        vix = pd.Series(base)
        iv_ratio = pd.Series([v / 15.0 for v in base])
        result = lag_correlation(iv_ratio, vix, max_lag=3)
        assert result['peak_lag'] == 0
        assert result['direction'] == 'sync'

    def test_insufficient_data(self):
        """数据量 < min_data -> direction='insufficient_data'"""
        vix = pd.Series([15.0, 20.0, 25.0])
        iv_ratio = pd.Series([1.0, 1.5, 2.0])
        result = lag_correlation(iv_ratio, vix, max_lag=3, min_data=20)
        assert result['direction'] == 'insufficient_data'

    def test_insufficient_data_custom_min(self):
        """自定义 min_data"""
        vix = pd.Series([15.0, 20.0, 25.0, 20.0, 15.0])
        iv_ratio = pd.Series([1.0, 1.5, 2.0, 1.5, 1.0])
        result = lag_correlation(iv_ratio, vix, max_lag=3, min_data=10)
        assert result['direction'] == 'insufficient_data'

    def test_independent(self):
        """低相关 -> direction='independent'"""
        np.random.seed(123)
        n = 30
        # 两组完全独立的随机数据
        vix = pd.Series(np.random.uniform(10, 30, n))
        iv_ratio = pd.Series(np.random.uniform(0.8, 1.5, n))
        result = lag_correlation(iv_ratio, vix, max_lag=3)
        assert result['direction'] == 'independent'

    def test_result_has_fields(self):
        """正常结果包含 peak_lag, peak_corr, direction"""
        n = 25
        base = [15.0, 20.0, 25.0, 20.0, 15.0] * 5
        vix = pd.Series(base)
        iv_ratio = pd.Series([v / 15.0 for v in base])
        result = lag_correlation(iv_ratio, vix, max_lag=3)
        assert 'peak_lag' in result
        assert 'peak_corr' in result
        assert 'direction' in result

    def test_insufficient_data_only_direction(self):
        """数据不足时只返回 direction"""
        vix = pd.Series([15.0, 20.0])
        iv_ratio = pd.Series([1.0, 1.5])
        result = lag_correlation(iv_ratio, vix, min_data=20)
        assert result == {'direction': 'insufficient_data'}

    def test_following_lag2(self):
        """VIX领先2天 -> peak_lag=2"""
        n = 30
        # VIX 在第15天跳升, IV_Ratio 在第17天跳升 (滞后2天)
        vix = pd.Series([15.0] * 15 + [25.0] * 15)
        iv_ratio = pd.Series([1.0] * 17 + [2.0] * 13)
        result = lag_correlation(iv_ratio, vix, max_lag=3)
        assert result['peak_lag'] == 2
        assert result['direction'] == 'following'

    def test_different_length_series(self):
        """不同长度的序列也能处理"""
        n = 25
        vix = pd.Series([15.0] * 12 + [25.0] * 13)
        iv_ratio = pd.Series([1.0] * 13 + [2.0] * 12)
        # 前面补一些数据使长度不同
        vix_long = pd.concat([pd.Series([10.0, 12.0]), vix])
        result = lag_correlation(iv_ratio, vix_long, max_lag=3)
        assert result['direction'] in ('following', 'sync', 'independent')

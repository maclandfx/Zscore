# tests/test_integration.py
"""端到端集成测试 — 使用模拟数据验证完整流程"""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pandas as pd
import pytest
from src.volatility_radar.vola_engine import (
    bs_price, bs_vega, solve_iv, compute_iv_ratio, check_put_call_parity
)
from src.volatility_radar.data_fetcher import (
    filter_contracts, join_basic_daily, select_atm_option, get_risk_free_rate,
    TARGET_ETF
)
from src.volatility_radar.market_insight import (
    grade_signal, detect_divergence, lag_correlation
)
from src.volatility_radar.radar_report import generate_signal_lights, generate_report


class TestFullPipeline:
    """完整流程集成测试"""

    def test_full_pipeline_with_mock_data(self):
        """用模拟数据验证完整流程：filter → join → select_atm → solve_iv → iv_ratio → grade → report"""
        # --- 1. 模拟 opt_basic + opt_daily 数据 ---
        basic_df = pd.DataFrame({
            'ts_code': ['1001.SH', '1002.SH', '1003.SH', '1004.SH'],
            'opt_code': ['OP588000.SH', 'OP588000.SH', 'OP510300.SH', 'OP510300.SH'],
            'exercise_price': [1.40, 1.50, 4.50, 4.60],
            'call_put': ['P', 'P', 'P', 'P'],
            'opt_multiplier': [10000.0, 10000.0, 10000.0, 10000.0],
            'maturity_date': ['20260820', '20260820', '20260820', '20260820'],
        })

        # 用 BS 模型生成合理的期权价格
        r = 0.0143
        T = 41 / 365.0
        # 科创50: spot=1.42, K=1.40 → ATM put
        price_kc_140 = bs_price(1.42, 1.40, r, 0.015, T, 0.25, 'put')
        price_kc_150 = bs_price(1.42, 1.50, r, 0.015, T, 0.25, 'put')
        # 沪深300: spot=4.52, K=4.50 → ATM put
        price_hs_450 = bs_price(4.52, 4.50, r, 0.025, T, 0.18, 'put')
        price_hs_460 = bs_price(4.52, 4.60, r, 0.025, T, 0.18, 'put')

        daily_df = pd.DataFrame({
            'ts_code': ['1001.SH', '1002.SH', '1003.SH', '1004.SH'],
            'trade_date': ['20260710'] * 4,
            'close': [price_kc_140, price_kc_150, price_hs_450, price_hs_460],
            'vol': [100, 200, 150, 180],
            'oi': [500, 800, 600, 700],
        })

        # --- 2. filter_contracts ---
        filtered = filter_contracts(basic_df)
        assert len(filtered) == 4  # 全部是目标ETF

        # --- 3. join_basic_daily ---
        merged = join_basic_daily(filtered, daily_df)
        assert len(merged) == 4
        assert 'exercise_price' in merged.columns
        assert 'close' in merged.columns

        # --- 4. select_atm_option ---
        spot_kc = 1.42
        spot_hs = 4.52
        atm_kc = select_atm_option(
            merged[merged['opt_code'] == 'OP588000.SH'], spot_kc, '20260710'
        )
        atm_hs = select_atm_option(
            merged[merged['opt_code'] == 'OP510300.SH'], spot_hs, '20260710'
        )
        assert len(atm_kc) == 1
        assert len(atm_hs) == 1
        # 科创50: spot=1.42, 距1.40=0.02, 距1.50=0.08 → 选1.40
        assert atm_kc['exercise_price'].iloc[0] == 1.40
        # 沪深300: spot=4.52, 距4.50=0.02, 距4.60=0.08 → 选4.50
        assert atm_hs['exercise_price'].iloc[0] == 4.50

        # --- 5. solve_iv ---
        iv_kc, conv_kc = solve_iv(
            atm_kc['close'].iloc[0], spot_kc, atm_kc['exercise_price'].iloc[0],
            r, 0.015, T, 'put'
        )
        iv_hs, conv_hs = solve_iv(
            atm_hs['close'].iloc[0], spot_hs, atm_hs['exercise_price'].iloc[0],
            r, 0.025, T, 'put'
        )
        assert conv_kc == True
        assert conv_hs == True
        # IV roundtrip: 应该恢复原始sigma
        assert abs(iv_kc - 0.25) < 1e-3
        assert abs(iv_hs - 0.18) < 1e-3

        # --- 6. compute_iv_ratio ---
        ratio_result = compute_iv_ratio(
            {'588000': iv_kc, '510300': iv_hs}, '588000', '510300'
        )
        assert ratio_result['ratio'] is not None
        assert ratio_result['low_confidence'] == False
        expected_ratio = 0.25 / 0.18
        assert abs(ratio_result['ratio'] - expected_ratio) < 0.01

        # --- 7. grade_signal ---
        level = grade_signal('iv_ratio', ratio_result['ratio'])
        assert level in ('normal', 'elevated', 'extreme')
        # 0.25/0.18 ≈ 1.39 → elevated (>1.3)
        assert level == 'elevated'

        # --- 8. check_put_call_parity ---
        # 用ATM put价格和对应call价格验证
        call_kc = bs_price(1.42, 1.40, r, 0.015, T, 0.25, 'call')
        deviation = check_put_call_parity(
            call_kc, atm_kc['close'].iloc[0], 1.40, 1.42, r, 0.015, T
        )
        assert deviation < 0.01  # 理论价格parity应该接近0

        # --- 9. generate_signal_lights ---
        signal_data = {
            'iv_ratio': ratio_result['ratio'],
            'vxn_vix': 1.10,
            'term_structure': 0.95,
            'cross_market': 'sync',
        }
        lights = generate_signal_lights(signal_data)
        assert 'IV_Ratio' in lights
        assert '🟡' in lights  # 1.39 → yellow

        # --- 10. generate_report ---
        report_data = {
            'trade_date': '20260710',
            'signal_lights': lights,
            'iv_matrix': [
                {
                    'etf': '科创50',
                    'atm_put_iv': iv_kc,
                    'contract_month': '2608',
                    't_days': 41,
                    'spot': spot_kc,
                    'strike': 1.40,
                    'quality': '✓' if conv_kc else '⚠',
                },
                {
                    'etf': '沪深300',
                    'atm_put_iv': iv_hs,
                    'contract_month': '2608',
                    't_days': 41,
                    'spot': spot_hs,
                    'strike': 4.50,
                    'quality': '✓' if conv_hs else '⚠',
                },
            ],
            'iv_ratio': ratio_result['ratio'],
            'vix': 14.3,
            'vxn': 18.1,
            'assessment': '科创50IV/沪深300IV偏高，成长溢价扩大',
            'divergence_signals': [],
            'lag_analysis': {'direction': 'sync', 'peak_corr': 0.65},
            'freshness': [
                {'table': 'opt_daily', 'latest_date': '20260710', 'status': 'green'},
                {'table': 'shibor', 'latest_date': '20260710', 'status': 'green'},
            ],
        }
        report = generate_report(report_data)
        assert '# 全球波动率雷达日报' in report
        assert '信号灯' in report
        assert '总评与操作提示' in report
        assert '科创50' in report
        assert '沪深300' in report
        assert '1.39' in report or '1.38' in report  # IV_Ratio数值


class TestDivergenceIntegration:
    """背离检测集成测试"""

    def test_style_switch_detection(self):
        """风格切换：科创50IV升 + 沪深300IV降"""
        history = pd.DataFrame({
            'trade_date': ['20260706', '20260707', '20260708', '20260709', '20260710'],
            'iv_kechuang': [0.20, 0.22, 0.25, 0.28, 0.30],
            'iv_hs300': [0.16, 0.15, 0.14, 0.13, 0.12],
        })
        signals = detect_divergence(history, lookback_days=5)
        assert len(signals) > 0
        assert any(s['type'] == 'style_switch' for s in signals)

    def test_no_divergence_when_synced(self):
        """同向变化无背离"""
        history = pd.DataFrame({
            'trade_date': ['20260706', '20260707', '20260708'],
            'iv_kechuang': [0.20, 0.22, 0.25],
            'iv_hs300': [0.16, 0.18, 0.20],
        })
        signals = detect_divergence(history, lookback_days=3)
        assert len(signals) == 0


class TestLagCorrelationIntegration:
    """滞后相关集成测试"""

    def test_following_pattern(self):
        """VIX先涨1天，IV_Ratio后涨 → following"""
        vix = pd.Series([15, 20, 20, 20, 20])
        iv_ratio = pd.Series([1.0, 1.0, 1.5, 1.5, 1.5])
        result = lag_correlation(iv_ratio, vix, max_lag=3, min_data=3)
        assert result['peak_lag'] == 1
        assert result['direction'] == 'following'


class TestShiborIntegration:
    """Shibor利率集成测试"""

    def test_shibor_rate_lookup(self):
        """Shibor 3m 小写字段 + 非交易日回退"""
        df = pd.DataFrame({
            'date': ['20260708', '20260709', '20260710'],
            '3m': [1.431, 1.429, 1.4279],
        })
        # 精确匹配
        rate = get_risk_free_rate('20260710', shibor_df=df)
        assert abs(rate - 0.014279) < 1e-6
        # 周六回退
        rate_sat = get_risk_free_rate('20260711', shibor_df=df)
        assert abs(rate_sat - 0.014279) < 1e-6

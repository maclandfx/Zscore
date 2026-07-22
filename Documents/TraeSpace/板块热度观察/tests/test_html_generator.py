"""HTML生成器单元测试"""
import pytest
import pandas as pd
import math
from src.volatility_radar.html_generator import (
    normalize_signal, _signal_color,
    build_signal_lights, build_radar_values,
    build_iv_matrix, build_comparison,
    build_trend_history, build_insight
)


class TestNormalizeSignal:
    def test_normal_value(self):
        assert normalize_signal(1.0, 1.3, 1.5, 2.0) < 33

    def test_elevated_value(self):
        val = normalize_signal(1.4, 1.3, 1.5, 2.0)
        assert 33 <= val < 66

    def test_extreme_value(self):
        val = normalize_signal(1.8, 1.3, 1.5, 2.0)
        assert 66 <= val <= 100

    def test_cap_at_100(self):
        val = normalize_signal(3.0, 1.3, 1.5, 2.0)
        assert val == 100

    def test_none_returns_0(self):
        assert normalize_signal(None, 1.3, 1.5, 2.0) == 0

    def test_nan_returns_0(self):
        assert normalize_signal(float('nan'), 1.3, 1.5, 2.0) == 0


class TestBuildSignalLights:
    def test_normal_values(self):
        data = {'iv_ratio': 1.2, 'vix': 15.0, 'vxn': 18.0}
        lights = build_signal_lights(data)
        assert lights['iv_ratio']['color'] == 'green'
        assert lights['vxn_vix']['value'] == '1.20'

    def test_missing_values(self):
        data = {'iv_ratio': None, 'vix': None, 'vxn': None}
        lights = build_signal_lights(data)
        assert lights['iv_ratio']['value'] == 'N/A'
        assert lights['iv_ratio']['color'] == 'gray'

    def test_extreme_iv_ratio(self):
        data = {'iv_ratio': 2.38, 'vix': 15.03, 'vxn': 24.89}
        lights = build_signal_lights(data)
        assert lights['iv_ratio']['color'] == 'red'
        assert lights['iv_ratio']['value'] == '2.38'

    def test_yellow_vxn_vix(self):
        data = {'iv_ratio': 1.0, 'vix': 15.0, 'vxn': 19.0}
        lights = build_signal_lights(data)
        assert lights['vxn_vix']['color'] == 'yellow'
        assert lights['vxn_vix']['value'] == '1.27'


class TestBuildRadarValues:
    def test_extreme_case(self):
        data = {'iv_ratio': 2.38, 'vix': 15.03, 'vxn': 24.89,
                'iv_kechuang': 64.76, 'iv_hs300': 27.17, 'iv_50etf': 23.52}
        values, raw = build_radar_values(data)
        assert len(values) == 6
        assert len(raw) == 6
        assert values[0] == 100  # IV_Ratio extreme
        assert values[4] == 100  # 科创50/VIX extreme
        assert raw[0] == '2.38'

    def test_missing_data(self):
        data = {'iv_ratio': None, 'vix': None, 'vxn': None,
                'iv_kechuang': None, 'iv_hs300': None, 'iv_50etf': None}
        values, raw = build_radar_values(data)
        assert values[0] == 0
        assert raw[0] == 'N/A'

    def test_nan_iv_ratio(self):
        data = {'iv_ratio': float('nan'), 'vix': 15.0, 'vxn': 20.0,
                'iv_kechuang': 30.0, 'iv_hs300': 22.0, 'iv_50etf': 20.0}
        values, raw = build_radar_values(data)
        assert values[0] == 0
        assert raw[0] == 'N/A'


class TestBuildIVMatrix:
    def test_with_data(self):
        data = {'iv_kechuang': 64.76, 'iv_hs300': 23.1, 'iv_50etf': 20.2}
        matrix = build_iv_matrix(data)
        assert len(matrix) == 3
        assert matrix[0]['etf'] == '科创50ETF'
        assert matrix[0]['atm_put_iv'] == '64.76%'
        assert matrix[0]['quality_color'] == 'yellow'  # 无atm_details时为基础级别

    def test_missing_data(self):
        data = {'iv_kechuang': None, 'iv_hs300': None, 'iv_50etf': None}
        matrix = build_iv_matrix(data)
        assert matrix[0]['atm_put_iv'] == 'N/A'
        assert matrix[0]['quality_color'] == 'yellow'


class TestBuildComparison:
    def test_with_data(self):
        data = {'iv_ratio': 2.38, 'vix': 15.03, 'vxn': 24.89}
        comp = build_comparison(data)
        assert comp['iv_ratio_str'] == '2.38'
        assert comp['vxn_vix_str'] == '1.66'
        assert comp['ratio_str'] == '1.44'
        assert comp['ratio_color'] == 'red'

    def test_missing_data(self):
        data = {'iv_ratio': None, 'vix': None, 'vxn': None}
        comp = build_comparison(data)
        assert comp['iv_ratio_str'] == 'N/A'
        assert comp['ratio_color'] == 'green'

    def test_vix_zero(self):
        data = {'iv_ratio': 2.38, 'vix': 0, 'vxn': 24.89}
        comp = build_comparison(data)
        assert comp['vxn_vix_str'] == 'N/A'


class TestBuildTrendHistory:
    def test_empty_history(self):
        data = {'iv_history': pd.DataFrame(), 'vix_history': pd.DataFrame()}
        trend = build_trend_history(data)
        assert trend == []

    def test_merged_history(self):
        iv_df = pd.DataFrame([
            {'trade_date': '20260708', 'iv_kechuang': 0.50, 'iv_hs300': 0.26, 'iv_50etf': 0.22, 'iv_ratio': 1.92}
        ])
        vix_df = pd.DataFrame([
            {'trade_date': '20260708', 'symbol': 'VIX', 'value': 14.5},
            {'trade_date': '20260708', 'symbol': 'VXN', 'value': 21.0}
        ])
        data = {'iv_history': iv_df, 'vix_history': vix_df}
        trend = build_trend_history(data)
        assert len(trend) == 1
        assert trend[0]['kc'] == 50.0  # 0.50 * 100
        assert trend[0]['hs'] == 26.0   # 0.26 * 100
        assert trend[0]['etf'] == 22.0  # 0.22 * 100
        assert trend[0]['vix'] == 14.5
        assert trend[0]['vxn'] == 21.0
        assert trend[0]['d'] == '26-07'

    def test_vix_only(self):
        """只有VIX数据时，A股IV字段为None"""
        vix_df = pd.DataFrame([
            {'trade_date': '20260708', 'symbol': 'VIX', 'value': 14.5},
            {'trade_date': '20260709', 'symbol': 'VIX', 'value': 14.8}
        ])
        data = {'iv_history': pd.DataFrame(), 'vix_history': vix_df}
        trend = build_trend_history(data)
        assert len(trend) == 2
        assert trend[0]['vix'] == 14.5
        assert trend[0]['kc'] is None


class TestBuildInsight:
    def test_extreme_iv_ratio(self):
        data = {'iv_ratio': 2.38, 'vix': 15.03, 'vxn': 24.89, 'iv_kechuang': 64.76}
        insight = build_insight(data)
        assert len(insight['insight_items']) >= 2
        assert insight['insight_items'][0]['color'] == 'red'
        assert '2.38' in insight['insight_items'][0]['text']

    def test_normal_iv_ratio(self):
        data = {'iv_ratio': 1.1, 'vix': 15.0, 'vxn': 18.0, 'iv_kechuang': 30.0}
        insight = build_insight(data)
        assert insight['insight_items'][0]['color'] == 'green'

    def test_missing_data(self):
        data = {'iv_ratio': None, 'vix': None, 'vxn': None, 'iv_kechuang': None}
        insight = build_insight(data)
        assert insight['insight_items'][0]['color'] == 'gray'
        assert '数据不足' in insight['summary']
        # 综合评级应包含安全等级（无极端/警戒信号时）
        assert '🟢' in insight['summary']

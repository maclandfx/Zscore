"""
信号分析模块测试
"""
import pytest
from unittest.mock import patch, MagicMock
from morning_report.signal_analyzer import SignalAnalyzer
from rotation_modules.macro_regime import classify_macro_regime, REGIME_SECTOR_MAP


class TestSignalAnalyzer:

    def test_analyze_returns_dict(self):
        """analyze 返回 dict 且包含 has_data"""
        sa = SignalAnalyzer()
        result = sa.analyze()
        assert isinstance(result, dict)
        assert 'has_data' in result
        if result['has_data']:
            assert 'market_overview' in result
            assert 'zscore_ranking' in result
            assert 'etf_signals' in result


class TestMacroRegimeClassification:
    """宏观 Regime 分类测试（原 test_regime_classification 重写）"""

    def test_overheat_regime(self):
        """经济增长 + 利率上行 → 过热期"""
        result = classify_macro_regime(
            hs300_return_20d=0.05,       # 正收益 → growth=True
            cyb_to_sz50_ratio_change=0.02,
            bond_yield_change=0.01,       # 利率上行
        )
        assert result['regime'] == 'overheat'
        assert result['regime_cn'] == '过热期'
        assert result['growth_signal'] is True
        assert result['rates_rising'] is True

    def test_expansion_regime(self):
        """经济增长 + 利率下行 → 扩张期"""
        result = classify_macro_regime(
            hs300_return_20d=0.03,
            cyb_to_sz50_ratio_change=0.01,
            bond_yield_change=-0.02,
        )
        assert result['regime'] == 'expansion'
        assert result['regime_cn'] == '扩张期'

    def test_slowdown_regime(self):
        """经济下行 + 利率下行 → 放缓期"""
        result = classify_macro_regime(
            hs300_return_20d=-0.03,
            cyb_to_sz50_ratio_change=-0.01,
            bond_yield_change=-0.01,
        )
        assert result['regime'] == 'slowdown'
        assert result['regime_cn'] == '放缓期'

    def test_contraction_regime(self):
        """经济下行 + 利率上行 → 收缩期"""
        result = classify_macro_regime(
            hs300_return_20d=-0.05,
            cyb_to_sz50_ratio_change=-0.02,
            bond_yield_change=0.02,
        )
        assert result['regime'] == 'contraction'
        assert result['regime_cn'] == '收缩期'

    def test_regime_all_in_expected_set(self):
        """所有 regime 分类都在预期集合内"""
        # 原测试的核心意图：确保分类结果在4个有效值之一
        for growth in [True, False]:
            for rates_up in [True, False]:
                result = classify_macro_regime(
                    hs300_return_20d=0.01 if growth else -0.01,
                    cyb_to_sz50_ratio_change=0.01,
                    bond_yield_change=0.01 if rates_up else -0.01,
                )
                assert result['regime_cn'] in ['过热期', '扩张期', '放缓期', '收缩期']

    def test_regime_without_bond_yield(self):
        """无利率数据时使用风险偏好反推"""
        result = classify_macro_regime(
            hs300_return_20d=0.02,
            cyb_to_sz50_ratio_change=0.03,  # 风险偏好高 → 利率下行
            bond_yield_change=None,
        )
        # growth=True + rates_rising=False → expansion
        assert result['regime'] == 'expansion'
        assert result['rates_rising'] is False

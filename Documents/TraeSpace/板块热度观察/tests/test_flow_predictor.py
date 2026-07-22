"""
资金流轮动预测模块测试
"""
import pytest
import pandas as pd
import numpy as np
from unittest.mock import patch, MagicMock
from morning_report.flow_predictor import FlowPredictor


class TestFlowPredictor:

    def test_acceleration_calc(self):
        """_calc_acceleration: (最新值 - 前N日均值) / |前N日均值|"""
        fp = FlowPredictor()
        # 模拟5日数据：最近1日=120，前4日均值=100
        data = pd.Series([100, 100, 100, 100, 120])
        acc = fp._calc_acceleration(data)
        assert acc == (120 - 100) / 100

    def test_acceleration_short_series(self):
        """数据不足2条时返回0"""
        fp = FlowPredictor()
        acc = fp._calc_acceleration(pd.Series([50]))
        assert acc == 0.0

    def test_acceleration_zero_mean(self):
        """前N日均值为0时返回0（避免除零）"""
        fp = FlowPredictor()
        acc = fp._calc_acceleration(pd.Series([0, 0, 0, 0, 10]))
        assert acc == 0.0

    def test_predict_no_data_returns_has_data_false(self):
        """无数据时 predict 返回 {'has_data': False}"""
        fp = FlowPredictor()
        with patch.object(fp, 'cache') as mock_cache:
            mock_cache.read_data.return_value = pd.DataFrame()
            result = fp.predict(target_date='20240101')
        assert isinstance(result, dict)
        assert result['has_data'] is False

    def test_predict_with_data_returns_full_dict(self):
        """有数据时 predict 返回完整字段"""
        fp = FlowPredictor()
        # 构造15日 industry 类型资金流数据
        dates = pd.date_range('2024-01-01', periods=10, freq='B').strftime('%Y%m%d')
        mock_data = pd.DataFrame({
            'trade_date': list(dates) * 3,
            'sector_name': ['银行'] * 10 + ['电子'] * 10 + ['医药'] * 10,
            'sector_type': ['industry'] * 30,
            'main_net': [5, 6, 7, 8, 9, 10, 11, 12, 13, 14] +  # 银行流入加速
                        [-3, -2, -1, -4, -5, -3, -2, -1, -0.5, -0.3] +  # 医药流出收敛
                        [1, 2, 1, 2, 1, 2, 1, 2, 1, 2],  # 电子震荡
        })
        with patch.object(fp, 'cache') as mock_cache:
            mock_cache.read_data.return_value = mock_data
            result = fp.predict(target_date='20240110')

        assert isinstance(result, dict)
        assert result['has_data'] is True
        assert 'inflow_accel' in result
        assert 'outflow_converge' in result
        assert 'migration' in result
        assert 'cross_signals' in result

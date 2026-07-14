"""
SignalTracker 单元测试
"""

import sys
from pathlib import Path
import pandas as pd
import numpy as np

sys.path.insert(0, str(Path(__file__).parent.parent / 'src'))
sys.path.insert(0, str(Path(__file__).parent.parent / 'src' / 'portfolio'))

from signal_tracker import SignalTracker


class TestSignalTrackerCore:
    """测试 SignalTracker 核心静态方法"""

    def test_calculate_direction_up(self):
        assert SignalTracker._calculate_direction(100.0, 102.0) == '涨'

    def test_calculate_direction_down(self):
        assert SignalTracker._calculate_direction(100.0, 98.0) == '跌'

    def test_calculate_direction_flat(self):
        assert SignalTracker._calculate_direction(100.0, 100.3) == '平'
        assert SignalTracker._calculate_direction(100.0, 99.7) == '平'

    def test_is_correct_bull_up(self):
        assert SignalTracker._is_correct('看多', '涨') is True

    def test_is_correct_bull_flat(self):
        assert SignalTracker._is_correct('看多', '平') is True

    def test_is_correct_bull_down(self):
        assert SignalTracker._is_correct('看多', '跌') is False

    def test_is_correct_bear_down(self):
        assert SignalTracker._is_correct('看空', '跌') is True

    def test_is_correct_bear_flat(self):
        assert SignalTracker._is_correct('看空', '平') is True

    def test_is_correct_bear_up(self):
        assert SignalTracker._is_correct('看空', '涨') is False

    def test_signal_direction_map(self):
        assert SignalTracker.SIGNAL_DIRECTION_MAP['进场'] == '看多'
        assert SignalTracker.SIGNAL_DIRECTION_MAP['出场'] == '看空'
        assert SignalTracker.SIGNAL_DIRECTION_MAP['持有'] == '中性'


class TestSignalTrackerInstance:
    """测试 SignalTracker 实例方法（需要 mock 数据库）"""

    def test_empty_report(self):
        st = SignalTracker()
        report = st._empty_report()
        assert report['total_signals'] == 0
        assert report['accuracy_5d_pct'] == 0.0
        assert report['by_signal_type'] == []

    def test_record_signals_empty(self):
        st = SignalTracker()
        count = st.record_signals(pd.DataFrame(), '20240101')
        assert count == 0

    def test_record_signals_filters_neutral(self):
        st = SignalTracker()
        df = pd.DataFrame([
            {'sector_name': 'A', 'signal': '持有', 'z_composite': 1.5, 'etfs': ['510300.SH']},
            {'sector_name': 'B', 'signal': '观望', 'z_composite': -0.5, 'etfs': ['510500.SH']},
            {'sector_name': 'C', 'signal': '关注', 'z_composite': 0.8, 'etfs': ['512000.SH']},
        ])
        count = st.record_signals(df, '20240101')
        # 持有、观望、关注都被过滤，不记录
        assert count == 0

    def test_price_at_index(self):
        st = SignalTracker()
        df = pd.DataFrame({
            'trade_date': ['20240101', '20240102', '20240103'],
            'close': [100.0, 101.0, 99.0],
        })
        assert st._price_at_index(df, 0) == 100.0
        assert st._price_at_index(df, 2) == 99.0
        assert st._price_at_index(df, -1) is None
        assert st._price_at_index(df, 5) is None


if __name__ == '__main__':
    import pytest
    pytest.main([__file__, '-v'])

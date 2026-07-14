"""
ReportFormatter 单元测试
"""

import sys
from pathlib import Path
import pandas as pd

sys.path.insert(0, str(Path(__file__).parent.parent / 'src'))
sys.path.insert(0, str(Path(__file__).parent.parent / 'src' / 'portfolio'))

from report_formatter import ReportFormatter, _parse_date, _weekday_cn, _action_cn


class TestReportFormatterHelpers:
    """测试辅助函数"""

    def test_parse_date_valid(self):
        dt = _parse_date('20240115')
        assert dt.year == 2024
        assert dt.month == 1
        assert dt.day == 15

    def test_parse_date_invalid(self):
        assert _parse_date('') is None
        assert _parse_date('invalid') is None

    def test_weekday_cn(self):
        dt = _parse_date('20240115')  # Monday
        assert _weekday_cn(dt) == '一'

    def test_action_cn(self):
        assert _action_cn('buy') == '买入'
        assert _action_cn('sell') == '卖出'
        assert _action_cn('liquidate_step1') == '清仓(第一步)'
        assert _action_cn('unknown') == 'unknown'


class TestReportFormatterMorningDigest:
    """测试晨报格式化"""

    def test_morning_digest_empty(self):
        summary = {
            'total_asset': 500000, 'cash': 500000,
            'holdings': [], 'num_holdings': 0,
            'initial_capital': 500000, 'return_pct': 0.0,
        }
        text = ReportFormatter.format_morning_digest(
            summary, None, [], {}, '20240115'
        )
        assert '📊 智能晨报' in text
        assert '2024-01-15' in text
        assert '当前无持仓' in text
        assert '今日无操作' in text

    def test_morning_digest_with_holdings(self):
        summary = {
            'total_asset': 520000, 'cash': 300000,
            'holdings': [
                {'ts_code': '510300.SH', 'name': '沪深300ETF', 'quantity': 1000,
                 'entry_price': 3.5, 'entry_signal': '进场', 'current_signal': '持有'},
            ],
            'num_holdings': 1, 'initial_capital': 500000, 'return_pct': 4.0,
        }
        text = ReportFormatter.format_morning_digest(
            summary, None, [], {}, '20240115'
        )
        assert '沪深300ETF' in text
        assert '¥520,000' in text
        assert '收益: +4.00%' in text

    def test_morning_digest_with_actions(self):
        summary = {
            'total_asset': 500000, 'cash': 500000,
            'holdings': [], 'num_holdings': 0,
            'initial_capital': 500000, 'return_pct': 0.0,
        }
        actions = [
            {'action': 'buy', 'ts_code': '510300.SH', 'name': '沪深300ETF',
             'quantity': 1000, 'price': 3.5, 'reason': 'Z-Score触发'},
        ]
        text = ReportFormatter.format_morning_digest(
            summary, None, actions, {}, '20240115'
        )
        assert '买入 1000股' in text
        assert 'Z-Score触发' in text


class TestReportFormatterEventAlert:
    """测试事件快报格式化"""

    def test_event_alert_empty(self):
        text = ReportFormatter.format_event_alert(
            [], [], {}, '20240115'
        )
        assert text == ""

    def test_event_alert_with_events(self):
        summary = {
            'total_asset': 510000, 'cash': 400000,
            'holdings': [
                {'ts_code': '510300.SH', 'name': '沪深300ETF', 'quantity': 1000,
                 'entry_price': 3.5, 'entry_signal': '进场', 'current_signal': '减仓'},
            ],
            'num_holdings': 1, 'initial_capital': 500000, 'return_pct': 2.0,
        }
        text = ReportFormatter.format_event_alert(
            ['沪深300ETF 信号变化: 持有 → 减仓'],
            [{'action': 'sell', 'ts_code': '510300.SH', 'name': '沪深300ETF',
              'quantity': 500, 'price': 3.6, 'reason': '信号降级'}],
            summary, '20240115'
        )
        assert '⚡ 信号变化快报' in text
        assert '沪深300ETF 信号变化' in text
        assert '卖出 500股' in text
        assert '¥510,000' in text


class TestReportFormatterWeeklyReview:
    """测试周末复盘格式化"""

    def test_weekly_review_empty(self):
        summary = {
            'total_asset': 500000, 'cash': 500000,
            'holdings': [], 'num_holdings': 0,
            'initial_capital': 500000, 'return_pct': 0.0,
        }
        accuracy = {
            'total_signals': 0, 'evaluated_5d': 0, 'accuracy_5d_pct': 0,
            'avg_return_5d_pct': 0, 'evaluated_10d': 0, 'accuracy_10d_pct': 0,
            'avg_return_10d_pct': 0, 'by_signal_type': [],
            'period_start': '', 'period_end': '',
        }
        text = ReportFormatter.format_weekly_review(
            accuracy, summary, [], '20240115'
        )
        assert '📈 周末复盘' in text
        assert '暂无足够数据' in text
        assert '无操作' in text

    def test_weekly_review_with_data(self):
        summary = {
            'total_asset': 530000, 'cash': 200000,
            'holdings': [
                {'ts_code': '510300.SH', 'name': '沪深300ETF', 'quantity': 1000,
                 'entry_price': 3.5, 'entry_signal': '进场', 'current_signal': '持有'},
            ],
            'num_holdings': 1, 'initial_capital': 500000, 'return_pct': 6.0,
        }
        accuracy = {
            'total_signals': 10, 'evaluated_5d': 8, 'accuracy_5d_pct': 62.5,
            'avg_return_5d_pct': 1.5, 'evaluated_10d': 6, 'accuracy_10d_pct': 66.7,
            'avg_return_10d_pct': 2.3, 'by_signal_type': [
                {'signal_type': '进场', 'count': 5, 'accuracy_5d': 60.0, 'accuracy_10d': 75.0},
            ],
            'period_start': '20240101', 'period_end': '20240115',
        }
        weekly_actions = [
            {'trade_date': '20240108', 'ts_code': '510300.SH', 'name': '沪深300ETF', 'action': 'buy'},
        ]
        text = ReportFormatter.format_weekly_review(
            accuracy, summary, weekly_actions, '20240115'
        )
        assert '总资产: ¥530,000' in text
        assert '累计收益: +6.00%' in text
        assert '10日准确率: 66.7%' in text
        assert '进场: 共5条' in text
        assert '信号体系表现良好' in text


if __name__ == '__main__':
    import pytest
    pytest.main([__file__, '-v'])

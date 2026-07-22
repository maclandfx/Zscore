"""
radar_report 模块单元测试
覆盖: generate_signal_lights / generate_report
"""
import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest

from src.volatility_radar.radar_report import (
    generate_signal_lights,
    generate_report,
)


# ---------------------------------------------------------------------------
# 辅助: 构造测试数据
# ---------------------------------------------------------------------------
def _full_report_data(**overrides):
    """构造完整的报告测试数据"""
    data = {
        'trade_date': '2026-07-10',
        'signal_lights': '🟢 IV_Ratio: 1.12  |  🟡 VXN/VIX: 1.28  |  🟢 期限结构: 0.95  |  🟢 跨市场: sync',
        'iv_matrix': [
            {
                'etf': '科创50ETF',
                'atm_put_iv': 0.25,
                'contract_month': '2026-08',
                't_days': 30,
                'spot': 1.05,
                'strike': 1.05,
                'quality': '✓ 高质量',
            },
            {
                'etf': '沪深300ETF',
                'atm_put_iv': 0.16,
                'contract_month': '2026-08',
                't_days': 30,
                'spot': 4.20,
                'strike': 4.20,
                'quality': '✓ 高质量',
            },
            {
                'etf': '50ETF',
                'atm_put_iv': 0.14,
                'contract_month': '2026-08',
                't_days': 30,
                'spot': 2.65,
                'strike': 2.65,
                'quality': '✓ 高质量',
            },
        ],
        'iv_ratio': 1.56,
        'vix': 15.5,
        'vxn': 18.6,
        'assessment': 'IV_Ratio偏高，科创50波动率显著高于沪深300，关注科技板块短期风险。',
        'divergence_signals': [
            {'type': 'style_switch', 'desc': '科创50IV与沪深300IV方向相反', 'days': 3},
        ],
        'lag_analysis': {
            'peak_lag': 1,
            'peak_corr': 0.65,
            'direction': 'following',
        },
        'freshness': [
            {'table': 'opt_daily', 'latest_date': '20260710', 'status': 'green'},
            {'table': 'vix_daily', 'latest_date': '20260709', 'status': 'green'},
            {'table': 'shibor_cache', 'latest_date': '20260710', 'status': 'green'},
            {'table': 'etf_daily', 'latest_date': '20260710', 'status': 'green'},
        ],
    }
    data.update(overrides)
    return data


# ---------------------------------------------------------------------------
# generate_signal_lights
# ---------------------------------------------------------------------------
class TestGenerateSignalLights:
    """信号灯仪表盘"""

    def test_all_green(self):
        """全绿数据 -> 包含🟢, 不包含🔴"""
        data = {
            'iv_ratio': 1.1,
            'vxn_vix': 1.1,
            'term_structure': 0.9,
            'cross_market': 'sync',
        }
        result = generate_signal_lights(data)
        assert '🟢' in result
        assert '🔴' not in result

    def test_all_red(self):
        """全红数据 -> 包含🔴"""
        data = {
            'iv_ratio': 1.6,
            'vxn_vix': 1.4,
            'term_structure': 1.2,
            'cross_market': 'following',
        }
        result = generate_signal_lights(data)
        assert '🔴' in result

    def test_mixed_lights(self):
        """混合信号灯"""
        data = {
            'iv_ratio': 1.1,       # 🟢
            'vxn_vix': 1.25,       # 🟡
            'term_structure': 0.9,  # 🟢
            'cross_market': 'sync', # 🟢
        }
        result = generate_signal_lights(data)
        assert '🟢' in result
        assert '🟡' in result
        assert '🔴' not in result

    def test_iv_ratio_boundary(self):
        """IV_Ratio 边界值"""
        # 1.3 -> 🟡
        result = generate_signal_lights({
            'iv_ratio': 1.3, 'vxn_vix': 1.0,
            'term_structure': 0.9, 'cross_market': 'sync',
        })
        assert '🟡' in result
        # 1.5 -> 🟡
        result = generate_signal_lights({
            'iv_ratio': 1.5, 'vxn_vix': 1.0,
            'term_structure': 0.9, 'cross_market': 'sync',
        })
        assert '🟡' in result

    def test_vxn_vix_boundary(self):
        """VXN/VIX 边界值"""
        # 1.2 -> 🟡
        result = generate_signal_lights({
            'iv_ratio': 1.0, 'vxn_vix': 1.2,
            'term_structure': 0.9, 'cross_market': 'sync',
        })
        assert '🟡' in result
        # 1.3 -> 🟡
        result = generate_signal_lights({
            'iv_ratio': 1.0, 'vxn_vix': 1.3,
            'term_structure': 0.9, 'cross_market': 'sync',
        })
        assert '🟡' in result

    def test_term_structure_boundary(self):
        """期限结构边界值"""
        # 1.0 -> 🟡
        result = generate_signal_lights({
            'iv_ratio': 1.0, 'vxn_vix': 1.0,
            'term_structure': 1.0, 'cross_market': 'sync',
        })
        assert '🟡' in result
        # 1.1 -> 🟡
        result = generate_signal_lights({
            'iv_ratio': 1.0, 'vxn_vix': 1.0,
            'term_structure': 1.1, 'cross_market': 'sync',
        })
        assert '🟡' in result

    def test_cross_market_independent_green(self):
        """cross_market=independent -> 🟢"""
        result = generate_signal_lights({
            'iv_ratio': 1.0, 'vxn_vix': 1.0,
            'term_structure': 0.9, 'cross_market': 'independent',
        })
        assert '🟢' in result
        assert '🔴' not in result

    def test_cross_market_slight_divergence_yellow(self):
        """cross_market=slight_divergence -> 🟡"""
        result = generate_signal_lights({
            'iv_ratio': 1.0, 'vxn_vix': 1.0,
            'term_structure': 0.9, 'cross_market': 'slight_divergence',
        })
        assert '🟡' in result
        assert '🔴' not in result

    def test_separator(self):
        """用 '  |  ' 连接各部分"""
        result = generate_signal_lights({
            'iv_ratio': 1.0, 'vxn_vix': 1.0,
            'term_structure': 0.9, 'cross_market': 'sync',
        })
        assert '  |  ' in result

    def test_contains_iv_ratio_value(self):
        """包含 IV_Ratio 数值"""
        result = generate_signal_lights({
            'iv_ratio': 1.12, 'vxn_vix': 1.0,
            'term_structure': 0.9, 'cross_market': 'sync',
        })
        assert '1.12' in result


# ---------------------------------------------------------------------------
# generate_report
# ---------------------------------------------------------------------------
class TestGenerateReport:
    """完整 MD 报告生成"""

    def test_contains_title(self):
        """报告包含标题"""
        report = generate_report(_full_report_data())
        assert '# 全球波动率雷达日报' in report

    def test_contains_signal_lights_header(self):
        """报告包含信号灯章节"""
        report = generate_report(_full_report_data())
        assert '信号灯' in report

    def test_contains_assessment_header(self):
        """报告包含总评章节"""
        report = generate_report(_full_report_data())
        assert '总评与操作提示' in report

    def test_contains_kechuang(self):
        """报告包含科创50"""
        report = generate_report(_full_report_data())
        assert '科创50' in report

    def test_contains_iv_ratio_value(self):
        """报告包含 iv_ratio 数值"""
        report = generate_report(_full_report_data())
        assert '1.56' in report

    def test_contains_trade_date(self):
        """报告包含交易日"""
        report = generate_report(_full_report_data())
        assert '2026-07-10' in report

    def test_contains_iv_matrix_table(self):
        """报告包含 A股波动率矩阵表格"""
        report = generate_report(_full_report_data())
        assert 'A股波动率矩阵' in report
        assert '| ETF |' in report or '|ETF|' in report

    def test_contains_comparison_table(self):
        """报告包含 IV_Ratio 与美股对比"""
        report = generate_report(_full_report_data())
        assert 'IV_Ratio' in report
        assert '美股' in report

    def test_contains_freshness(self):
        """报告包含数据新鲜度"""
        report = generate_report(_full_report_data())
        assert '数据新鲜度' in report

    def test_contains_lag_analysis(self):
        """报告包含跨市场联动分析"""
        report = generate_report(_full_report_data())
        assert '跨市场联动' in report
        assert 'following' in report

    def test_contains_divergence_signals(self):
        """报告包含背离信号"""
        report = generate_report(_full_report_data())
        assert '背离' in report

    def test_divide_by_zero_protection(self):
        """vix=0 时不崩溃"""
        data = _full_report_data(vix=0)
        report = generate_report(data)
        assert '# 全球波动率雷达日报' in report

    def test_empty_iv_matrix(self):
        """iv_matrix 为空时不崩溃"""
        data = _full_report_data(iv_matrix=[])
        report = generate_report(data)
        assert '# 全球波动率雷达日报' in report

    def test_no_divergence_signals(self):
        """无背离信号时正常生成"""
        data = _full_report_data(divergence_signals=[])
        report = generate_report(data)
        assert '# 全球波动率雷达日报' in report

    def test_report_is_string(self):
        """报告返回字符串"""
        report = generate_report(_full_report_data())
        assert isinstance(report, str)
        assert len(report) > 100

    def test_contains_iv_matrix_columns(self):
        """矩阵表包含必要列"""
        report = generate_report(_full_report_data())
        assert 'ATM Put IV' in report or 'ATM' in report
        assert '数据质量' in report

    def test_minimal_data(self):
        """最小数据集也能生成报告"""
        data = {
            'trade_date': '2026-07-10',
            'signal_lights': '🟢 IV_Ratio: 1.12',
            'iv_matrix': [],
            'iv_ratio': 1.12,
            'vix': 15.0,
            'vxn': 18.0,
            'assessment': '正常',
            'divergence_signals': [],
            'lag_analysis': {'direction': 'insufficient_data'},
            'freshness': [],
        }
        report = generate_report(data)
        assert '# 全球波动率雷达日报' in report
        assert '信号灯' in report

    def test_nan_values_show_na(self):
        """NaN 输入时信号灯显示 N/A"""
        import math
        data = {
            'iv_ratio': float('nan'),
            'vxn_vix': float('nan'),
            'term_structure': 0.95,
            'cross_market': 'sync',
        }
        result = generate_signal_lights(data)
        assert '⚪ IV_Ratio: N/A' in result
        assert '⚪ VXN/VIX: N/A' in result
        assert '🟢' in result  # term_structure=0.95 -> green
        assert 'nan' not in result  # 不应出现裸的 nan 字样

    def test_nan_vix_vxn_in_comparison_table(self):
        """对比表中 VXN=NaN 时显示 N/A"""
        import math
        data = _full_report_data(vxn=float('nan'))
        report = generate_report(data)
        assert 'VXN=N/A' in report or 'N/A' in report
        assert 'nan' not in report.lower()  # 不应出现裸的 nan 字样


# ---------------------------------------------------------------------------
# 审计修复测试: step7 硬编码默认值 + 对比表保护
# ---------------------------------------------------------------------------

class TestRadarReportAuditFixes:
    """审计修复: cross_market sync 待验证 + vix=0 对比表"""

    def test_cross_market_sync_shows_pending(self):
        """当 cross_market='sync' 时在信号灯中标注(待验证)"""
        data = {
            'iv_ratio': 1.1,
            'vxn_vix': 1.1,
            'term_structure': 0.95,
            'cross_market': 'sync',
            '_cross_market_verified': False,
        }
        result = generate_signal_lights(data)
        assert '待验证' in result

    def test_cross_market_sync_verified_no_pending(self):
        """当 cross_market='sync' 且已验证时，不标注(待验证)"""
        data = {
            'iv_ratio': 1.1,
            'vxn_vix': 1.1,
            'term_structure': 0.95,
            'cross_market': 'sync',
            '_cross_market_verified': True,
        }
        result = generate_signal_lights(data)
        assert '待验证' not in result

    def test_empty_vix_show_na_in_comparison(self):
        """vix=0 时对比表正确显示 N/A 而非 0.00"""
        data = _full_report_data(vix=0, vxn=0)
        report = generate_report(data)
        # vix=0 时，VIX应显示为 N/A（因为 0 被视为无效值）
        assert 'VIX=N/A' in report

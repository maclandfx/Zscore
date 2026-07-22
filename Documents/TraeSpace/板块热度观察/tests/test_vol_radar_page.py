"""
波动率雷达仪表板页面模块 (vol_radar_page.py) 单元测试

TDD: 先写测试 -> 验证失败 -> 实现 -> 验证通过

覆盖函数:
1. load_vol_data            — 从 vol_cache 读取波动率数据
2. build_signal_lights_html — 生成信号灯仪表盘 HTML
3. build_iv_comparison_chart — 生成 IV 对比柱状图 ECharts HTML
4. build_iv_ratio_timeline  — 生成 IV_Ratio 30天时序图 ECharts HTML
5. render_volatility_radar — 主渲染函数，组合所有组件
"""

import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'dashboard'))

import pytest
import sqlite3
import pandas as pd
import tempfile
from unittest.mock import MagicMock, patch
from pathlib import Path

from src.volatility_radar.vol_cache import (
    init_vol_tables,
    write_iv_ratio_history,
    write_vix_daily,
    read_vol_table,
)


# ============================================================
# Harness: 测试夹具
# ============================================================

@pytest.fixture
def db_path():
    """创建临时SQLite数据库，测试结束后自动清理"""
    fd, path = tempfile.mkstemp(suffix='.db')
    yield path
    os.close(fd)
    os.unlink(path)


@pytest.fixture
def db_conn(db_path):
    """提供已启用WAL模式的数据库连接"""
    conn = sqlite3.connect(db_path, timeout=60.0)
    conn.execute('PRAGMA journal_mode=WAL')
    conn.execute('PRAGMA busy_timeout=60000')
    conn.commit()
    yield conn
    conn.close()


@pytest.fixture
def cache_manager_with_data(db_path, db_conn):
    """提供 mock cache_manager，内部持有 vol_cache db 连接"""

    # 初始化波动率缓存表
    init_vol_tables(db_conn)

    # 写入 iv_ratio_history 数据（35天，测试最近30天过滤）
    iv_rows = []
    for i in range(35):
        day = f'2026{i % 12 + 1:02d}{10 + i:02d}'
        # 跳过无效日期（月/日超过范围的）
        if i == 12:  # 2月42不存在，跳过
            continue
        iv_rows.append({
            'trade_date': day,
            'iv_kechuang': 0.20 + i * 0.002,
            'iv_hs300': 0.16 + i * 0.001,
            'iv_50etf': 0.15 + i * 0.001,
            'iv_ratio': 1.15 + i * 0.01,
        })
    write_iv_ratio_history(db_conn, pd.DataFrame(iv_rows[:30]))  # 写入30条

    # 写入 vix_daily_cache 数据（5天）
    vix_rows = []
    for i in range(5):
        day = f'202607{6 + i:02d}'
        vix_rows.append({'trade_date': day, 'symbol': 'VIX', 'value': 15.0 + i})
        vix_rows.append({'trade_date': day, 'symbol': 'VXN', 'value': 24.0 + i * 0.5})
    write_vix_daily(db_conn, pd.DataFrame(vix_rows))

    db_conn.close()

    # 创建 mock cache_manager，使用 get_vol_conn 返回数据库连接
    mock_cm = MagicMock()
    mock_cm.db_path = db_path

    def mock_get_vol_conn():
        c = sqlite3.connect(db_path, timeout=60.0)
        c.execute('PRAGMA busy_timeout=60000')
        return c

    mock_cm.get_vol_conn = mock_get_vol_conn
    return mock_cm


@pytest.fixture
def cache_manager_empty(db_path):
    """提供空数据的 mock cache_manager"""

    conn = sqlite3.connect(db_path, timeout=60.0)
    conn.execute('PRAGMA journal_mode=WAL')
    conn.commit()
    init_vol_tables(conn)
    conn.close()

    mock_cm = MagicMock()
    mock_cm.db_path = db_path

    def mock_get_vol_conn():
        c = sqlite3.connect(db_path, timeout=60.0)
        c.execute('PRAGMA busy_timeout=60000')
        return c

    mock_cm.get_vol_conn = mock_get_vol_conn
    return mock_cm


# ============================================================
# 函数1: load_vol_data — 读取波动率数据
# ============================================================

class TestLoadVolData:
    """load_vol_data 测试"""

    def test_returns_correct_structure_with_data(self, cache_manager_with_data):
        """有数据时返回正确结构: iv_history, vix_history, trade_date"""
        from dashboard.vol_radar_page import load_vol_data
        result = load_vol_data(cache_manager_with_data)
        assert isinstance(result, dict)
        assert 'iv_history' in result
        assert 'vix_history' in result
        assert 'trade_date' in result
        assert isinstance(result['iv_history'], pd.DataFrame)
        assert isinstance(result['vix_history'], pd.DataFrame)
        assert isinstance(result['trade_date'], str)
        assert len(result['iv_history']) > 0

    def test_returns_empty_dataframes_when_no_data(self, cache_manager_empty):
        """无数据时返回空 DataFrame，trade_date 为 None"""
        from dashboard.vol_radar_page import load_vol_data
        result = load_vol_data(cache_manager_empty)
        assert isinstance(result, dict)
        assert isinstance(result['iv_history'], pd.DataFrame)
        assert len(result['iv_history']) == 0
        assert result['trade_date'] is None

    def test_iv_history_limit_30_days(self, cache_manager_with_data):
        """iv_history 最多返回30天数据"""
        from dashboard.vol_radar_page import load_vol_data
        result = load_vol_data(cache_manager_with_data)
        assert len(result['iv_history']) <= 30

    def test_vix_history_limit_5_days(self, cache_manager_with_data):
        """vix_history 最多返回5天数据"""
        from dashboard.vol_radar_page import load_vol_data
        result = load_vol_data(cache_manager_with_data)
        assert len(result['vix_history']) <= 10  # 5天 * 2个symbol(VIX+VXN)

    def test_uses_latest_date_when_trade_date_none(self, cache_manager_with_data):
        """trade_date=None 时自动取最新日期"""
        from dashboard.vol_radar_page import load_vol_data
        result = load_vol_data(cache_manager_with_data, trade_date=None)
        assert result['trade_date'] is not None
        # trade_date 应该是 iv_ratio_history 中最新日期
        assert len(result['iv_history']) > 0


# ============================================================
# 函数2: build_signal_lights_html — 信号灯仪表盘 HTML
# ============================================================

class TestBuildSignalLightsHtml:
    """build_signal_lights_html 测试"""

    def _get_func(self):
        from dashboard.vol_radar_page import build_signal_lights_html
        return build_signal_lights_html

    def test_returns_html_string(self):
        """返回的是 HTML 字符串"""
        func = self._get_func()
        result = func({
            'iv_ratio': 1.15,
            'vxn_vix': 1.18,
            'term_structure': 0.95,
            'cross_market': 'sync'
        })
        assert isinstance(result, str)
        assert '<' in result  # 包含HTML标签

    def test_contains_color_codes(self):
        """HTML 包含信号灯颜色代码 (#16A34A, #D97706, #DC2626)"""
        func = self._get_func()
        result = func({
            'iv_ratio': 1.15,
            'vxn_vix': 1.25,
            'term_structure': 1.05,
            'cross_market': 'sync'
        })
        # 应包含至少一个颜色代码
        assert any(c in result for c in ['#16A34A', '#D97706', '#DC2626'])

    def test_normal_values_show_green(self):
        """正常值显示绿色 (#16A34A)"""
        func = self._get_func()
        result = func({
            'iv_ratio': 1.15,
            'vxn_vix': 1.10,
            'term_structure': 0.95,
            'cross_market': 'sync'
        })
        assert '#16A34A' in result

    def test_extreme_values_show_red(self):
        """极端值显示红色 (#DC2626)"""
        func = self._get_func()
        result = func({
            'iv_ratio': 2.0,
            'vxn_vix': 1.8,
            'term_structure': 1.5,
            'cross_market': 'severe_divergence'
        })
        assert '#DC2626' in result

    def test_intermediate_values_show_yellow(self):
        """中间值显示琥珀色 (#D97706)"""
        func = self._get_func()
        result = func({
            'iv_ratio': 1.35,
            'vxn_vix': 1.25,
            'term_structure': 1.05,
            'cross_market': 'slight_divergence'
        })
        assert '#D97706' in result

    def test_contains_value_text(self):
        """HTML 包含数值文本"""
        func = self._get_func()
        result = func({
            'iv_ratio': 1.35,
            'vxn_vix': 1.25,
            'term_structure': 1.05,
            'cross_market': 'sync'
        })
        assert '1.35' in result
        assert '1.25' in result

    def test_na_values_handled(self):
        """NA 值不导致异常"""
        func = self._get_func()
        result = func({
            'iv_ratio': None,
            'vxn_vix': float('nan'),
            'term_structure': 0.95,
            'cross_market': 'sync'
        })
        assert isinstance(result, str)
        assert len(result) > 0


# ============================================================
# 函数3: build_iv_comparison_chart — IV 对比柱状图
# ============================================================

class TestBuildIvComparisonChart:
    """build_iv_comparison_chart 测试"""

    def _get_func(self):
        from dashboard.vol_radar_page import build_iv_comparison_chart
        return build_iv_comparison_chart

    def test_returns_html_string(self):
        """返回的是 HTML 字符串"""
        func = self._get_func()
        iv_data = {
            'iv_matrix': [
                {'etf': '科创50', 'atm_put_iv': 0.25, 'spot': 1.42, 'strike': 1.40},
                {'etf': '沪深300', 'atm_put_iv': 0.18, 'spot': 4.52, 'strike': 4.50},
                {'etf': '50ETF', 'atm_put_iv': 0.16, 'spot': 2.85, 'strike': 2.85},
            ]
        }
        result = func(iv_data)
        assert isinstance(result, str)
        assert '<' in result

    def test_contains_etf_names(self):
        """HTML 包含 '科创50' 和 '沪深300' 文本"""
        func = self._get_func()
        iv_data = {
            'iv_matrix': [
                {'etf': '科创50', 'atm_put_iv': 0.25, 'spot': 1.42, 'strike': 1.40},
                {'etf': '沪深300', 'atm_put_iv': 0.18, 'spot': 4.52, 'strike': 4.50},
                {'etf': '50ETF', 'atm_put_iv': 0.16, 'spot': 2.85, 'strike': 2.85},
            ]
        }
        result = func(iv_data)
        assert '科创50' in result
        assert '沪深300' in result

    def test_contains_vix_text(self):
        """HTML 包含 'VIX' 文本"""
        func = self._get_func()
        iv_data = {
            'iv_matrix': [
                {'etf': '科创50', 'atm_put_iv': 0.25, 'spot': 1.42, 'strike': 1.40},
                {'etf': '沪深300', 'atm_put_iv': 0.18, 'spot': 4.52, 'strike': 4.50},
                {'etf': '50ETF', 'atm_put_iv': 0.16, 'spot': 2.85, 'strike': 2.85},
            ],
            'vix_history': pd.DataFrame([
                {'trade_date': '20260710', 'symbol': 'VIX', 'value': 15.0},
                {'trade_date': '20260710', 'symbol': 'VXN', 'value': 24.0},
            ])
        }
        result = func(iv_data)
        assert 'VIX' in result

    def test_contains_echarts_config(self):
        """HTML 包含 ECharts 配置标识"""
        func = self._get_func()
        iv_data = {
            'iv_matrix': [
                {'etf': '科创50', 'atm_put_iv': 0.25, 'spot': 1.42, 'strike': 1.40},
            ]
        }
        result = func(iv_data)
        assert 'echarts' in result.lower() or 'xAxis' in result

    def test_empty_iv_matrix_handled(self):
        """空的 iv_matrix 不导致异常"""
        func = self._get_func()
        result = func({'iv_matrix': []})
        assert isinstance(result, str)


# ============================================================
# 函数4: build_iv_ratio_timeline — IV_Ratio 时序图
# ============================================================

class TestBuildIvRatioTimeline:
    """build_iv_ratio_timeline 测试"""

    def _get_func(self):
        from dashboard.vol_radar_page import build_iv_ratio_timeline
        return build_iv_ratio_timeline

    def test_returns_html_string(self):
        """返回的是 HTML 字符串"""
        func = self._get_func()
        df = pd.DataFrame({
            'trade_date': ['20260701', '20260702', '20260703'],
            'iv_ratio': [1.15, 1.20, 1.18]
        })
        result = func(df)
        assert isinstance(result, str)
        assert '<' in result

    def test_contains_iv_ratio_text(self):
        """HTML 包含 'IV_Ratio' 文本"""
        func = self._get_func()
        df = pd.DataFrame({
            'trade_date': ['20260701', '20260702', '20260703'],
            'iv_ratio': [1.15, 1.20, 1.18]
        })
        result = func(df)
        assert 'IV_Ratio' in result

    def test_contains_echarts_config(self):
        """HTML 包含 ECharts 配置标识"""
        func = self._get_func()
        df = pd.DataFrame({
            'trade_date': ['20260701', '20260702', '20260703'],
            'iv_ratio': [1.15, 1.20, 1.18]
        })
        result = func(df)
        assert 'echarts' in result.lower() or 'xAxis' in result

    def test_empty_dataframe_handled(self):
        """空 DataFrame 不导致异常"""
        func = self._get_func()
        result = func(pd.DataFrame())
        assert isinstance(result, str)


# ============================================================
# 函数5: render_volatility_radar — 主渲染函数
# ============================================================

class TestRenderVolatilityRadar:
    """render_volatility_radar 测试"""

    def test_returns_dict(self, cache_manager_with_data):
        """返回 dict"""
        from dashboard.vol_radar_page import render_volatility_radar
        result = render_volatility_radar(cache_manager_with_data)
        assert isinstance(result, dict)

    def test_has_section_html_key(self, cache_manager_with_data):
        """返回字典有 section_html 键"""
        from dashboard.vol_radar_page import render_volatility_radar
        result = render_volatility_radar(cache_manager_with_data)
        assert 'section_html' in result

    def test_section_html_contains_title(self, cache_manager_with_data):
        """section_html 包含 '波动率雷达' 文本"""
        from dashboard.vol_radar_page import render_volatility_radar
        result = render_volatility_radar(cache_manager_with_data)
        assert '波动率雷达' in result['section_html']

    def test_has_data_key(self, cache_manager_with_data):
        """返回字典有 data 键"""
        from dashboard.vol_radar_page import render_volatility_radar
        result = render_volatility_radar(cache_manager_with_data)
        assert 'data' in result
        assert isinstance(result['data'], dict)

    def test_empty_data_handled(self, cache_manager_empty):
        """无数据时不崩溃"""
        from dashboard.vol_radar_page import render_volatility_radar
        result = render_volatility_radar(cache_manager_empty)
        assert isinstance(result, dict)
        assert 'section_html' in result
        assert '波动率雷达' in result['section_html']

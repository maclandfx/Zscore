# tests/test_cache_integration.py
"""缓存集成测试 — 验证 step7 数据正确写入 vol_cache，health_checker 正确读取

使用 harness（临时数据库），不依赖真实缓存。
"""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

import pytest
import sqlite3
import pandas as pd
import tempfile
import numpy as np


# ============================================================
# Harness: 测试夹具
# ============================================================
@pytest.fixture
def db_path():
    """创建临时SQLite数据库"""
    fd, path = tempfile.mkstemp(suffix='.db')
    yield path
    os.close(fd)
    os.unlink(path)


@pytest.fixture
def db_conn(db_path):
    """提供WAL模式数据库连接"""
    conn = sqlite3.connect(db_path, timeout=60.0)
    conn.execute('PRAGMA journal_mode=WAL')
    conn.execute('PRAGMA busy_timeout=60000')
    conn.commit()
    yield conn
    conn.close()


@pytest.fixture
def vol_tables(db_conn):
    """初始化波动率缓存表"""
    from volatility_radar.vol_cache import init_vol_tables
    init_vol_tables(db_conn)
    return db_conn


# ============================================================
# 测试：init_vol_tables 与 health_checker 联动
# ============================================================
class TestHealthCheckIntegration:
    """health_checker 应能从 vol_cache 表读取新鲜度"""

    def test_opt_daily_freshness_green(self, vol_tables):
        """opt_daily_cache 有今日数据 → green"""
        from volatility_radar.vol_cache import write_opt_daily
        df = pd.DataFrame({
            'ts_code': ['1001.SH'],
            'trade_date': ['20260710'],
            'close': [0.15],
            'vol': [100],
            'oi': [500],
            'amount': [15000],
        })
        write_opt_daily(vol_tables, df)

        from volatility_radar.health_checker import check_volatility_freshness

        # 构造 mock cache_manager
        class MockCache:
            class _Conn:
                def __enter__(self): return self
                def __exit__(self, *a): pass
                def cursor(self): return vol_tables.cursor()
            def _get_connection(self, readonly=False): return self._Conn()

        result = check_volatility_freshness(MockCache(), '20260710')
        opt_item = next((r for r in result if r['table'] == 'opt_daily_cache'), None)
        assert opt_item is not None
        assert opt_item['status'] == 'green'

    def test_shibor_freshness_yellow(self, vol_tables):
        """shibor_cache 数据差1天 → yellow"""
        from volatility_radar.vol_cache import write_shibor
        df = pd.DataFrame({
            'date': ['20260709'],
            'on': [1.5], '1w': [1.6], '2w': [1.7], '1m': [1.8],
            '3m': [1.9], '6m': [2.0], '9m': [2.1], '1y': [2.2],
        })
        write_shibor(vol_tables, df)

        from volatility_radar.health_checker import check_volatility_freshness

        class MockCache:
            class _Conn:
                def __enter__(self): return self
                def __exit__(self, *a): pass
                def cursor(self): return vol_tables.cursor()
            def _get_connection(self, readonly=False): return self._Conn()

        result = check_volatility_freshness(MockCache(), '20260710')
        shibor_item = next((r for r in result if r['table'] == 'shibor_cache'), None)
        assert shibor_item is not None
        assert shibor_item['status'] == 'yellow'  # 差1天，yellow_days=2内为yellow

    def test_empty_table_returns_red(self, vol_tables):
        """空表 → red"""
        from volatility_radar.health_checker import check_volatility_freshness

        class MockCache:
            class _Conn:
                def __enter__(self): return self
                def __exit__(self, *a): pass
                def cursor(self): return vol_tables.cursor()
            def _get_connection(self, readonly=False): return self._Conn()

        result = check_volatility_freshness(MockCache(), '20260710')
        # 所有表都是空的
        statuses = [r['status'] for r in result]
        assert all(s == 'red' for s in statuses)

    def test_overall_status(self, vol_tables):
        """get_overall_status 正确聚合"""
        from volatility_radar.health_checker import get_overall_status

        assert get_overall_status([]) == 'red'
        assert get_overall_status([
            {'table': 'a', 'status': 'green'},
            {'table': 'b', 'status': 'green'},
        ]) == 'green'
        assert get_overall_status([
            {'table': 'a', 'status': 'green'},
            {'table': 'b', 'status': 'yellow'},
        ]) == 'yellow'
        assert get_overall_status([
            {'table': 'a', 'status': 'green'},
            {'table': 'b', 'status': 'red'},
        ]) == 'red'


# ============================================================
# 测试：完整写入-读取 roundtrip
# ============================================================
class TestWriteReadRoundtrip:
    """验证 vol_cache 写入后可正确读取"""

    def test_iv_ratio_roundtrip(self, vol_tables):
        """IV比值写入后可读取"""
        from volatility_radar.vol_cache import write_iv_ratio_history, read_vol_table
        df = pd.DataFrame({
            'trade_date': ['20260710'],
            'iv_kechuang': [0.6476],
            'iv_hs300': [0.2717],
            'iv_50etf': [0.2352],
            'iv_ratio': [2.384],
        })
        n = write_iv_ratio_history(vol_tables, df)
        assert n == 1

        read_df = read_vol_table(vol_tables, 'iv_ratio_history')
        assert len(read_df) == 1
        assert abs(read_df['iv_ratio'].iloc[0] - 2.384) < 1e-4

    def test_signal_history_roundtrip(self, vol_tables):
        """信号历史写入后可读取"""
        from volatility_radar.vol_cache import write_signal_history, read_vol_table
        df = pd.DataFrame({
            'trade_date': ['20260710'],
            'signal_type': ['iv_ratio'],
            'signal_level': ['extreme'],
            'value': [2.384],
            'etf_code': ['588000.SH'],
        })
        write_signal_history(vol_tables, df)

        read_df = read_vol_table(vol_tables, 'signal_history')
        assert len(read_df) == 1
        assert read_df['signal_level'].iloc[0] == 'extreme'

    def test_vix_roundtrip(self, vol_tables):
        """VIX写入后可读取"""
        from volatility_radar.vol_cache import write_vix_daily, read_vol_table
        df = pd.DataFrame({
            'trade_date': ['20260710'],
            'symbol': ['VIX'],
            'value': [15.03],
        })
        write_vix_daily(vol_tables, df)

        read_df = read_vol_table(vol_tables, 'vix_daily_cache')
        assert len(read_df) == 1
        assert abs(read_df['value'].iloc[0] - 15.03) < 1e-4

    def test_read_vol_table_with_date_filter(self, vol_tables):
        """日期范围过滤"""
        from volatility_radar.vol_cache import write_opt_daily, read_vol_table
        df = pd.DataFrame({
            'ts_code': ['1001.SH', '1002.SH'],
            'trade_date': ['20260708', '20260710'],
            'close': [0.15, 0.16],
            'vol': [100, 200],
            'oi': [500, 600],
            'amount': [15000, 16000],
        })
        write_opt_daily(vol_tables, df)

        read_df = read_vol_table(vol_tables, 'opt_daily_cache', start_date='20260709')
        assert len(read_df) == 1
        assert read_df['trade_date'].iloc[0] == '20260710'

    def test_read_vol_table_limit(self, vol_tables):
        """读取限制1000行"""
        from volatility_radar.vol_cache import write_iv_ratio_history, read_vol_table
        rows = []
        for i in range(100):
            rows.append({
                'trade_date': f'202601{str(i%30+1).zfill(2)}',
                'iv_kechuang': 0.3,
                'iv_hs300': 0.2,
                'iv_50etf': 0.25,
                'iv_ratio': 1.5,
            })
        write_iv_ratio_history(vol_tables, pd.DataFrame(rows))

        read_df = read_vol_table(vol_tables, 'iv_ratio_history')
        assert len(read_df) <= 1000

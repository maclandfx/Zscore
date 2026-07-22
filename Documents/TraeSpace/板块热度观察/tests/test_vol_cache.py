"""
波动率雷达 SQLite 缓存模块 (vol_cache) 单元测试

TDD: 先写测试 -> 验证失败 -> 实现 -> 验证通过

覆盖函数:
1. init_vol_tables      — 创建6张波动率相关表+索引
2. write_opt_basic      — 写入期权合约基础数据 (UPSERT)
3. write_opt_daily      — 写入期权日线 (UPSERT)
4. write_shibor         — 写入Shibor (UPSERT)
5. write_vix_daily      — 写入VIX (UPSERT)
6. write_iv_ratio_history — 写入IV比值历史 (UPSERT)
7. write_signal_history — 写入信号历史 (UPSERT)
8. read_vol_table       — 通用读取函数
"""

import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest
import sqlite3
import pandas as pd
import tempfile
from pathlib import Path

from src.volatility_radar.vol_cache import (
    init_vol_tables,
    write_opt_basic,
    write_opt_daily,
    write_shibor,
    write_vix_daily,
    write_iv_ratio_history,
    write_signal_history,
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


# ============================================================
# 函数1: init_vol_tables — 创建表和索引
# ============================================================

class TestInitVolTables:
    """init_vol_tables 测试"""

    EXPECTED_TABLES = {
        'opt_basic_cache', 'opt_daily_cache', 'shibor_cache',
        'vix_daily_cache', 'iv_ratio_history', 'signal_history',
    }

    def test_creates_all_tables(self, db_conn):
        """调用后6张表全部存在"""
        init_vol_tables(db_conn)
        cursor = db_conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        tables = {row[0] for row in cursor.fetchall()}
        for t in self.EXPECTED_TABLES:
            assert t in tables, f"表 {t} 未创建"

    def test_creates_indexes(self, db_conn):
        """调用后索引存在"""
        init_vol_tables(db_conn)
        cursor = db_conn.execute("SELECT name FROM sqlite_master WHERE type='index' AND name NOT LIKE 'sqlite_%'")
        indexes = {row[0] for row in cursor.fetchall()}
        assert len(indexes) > 0, "未创建任何索引"
        # 检查一些关键索引
        assert 'idx_opt_basic_ts' in indexes or 'idx_opt_basic_code' in indexes, "opt_basic_cache 索引缺失"
        assert 'idx_opt_daily_date' in indexes or 'idx_opt_daily_ts' in indexes, "opt_daily_cache 索引缺失"

    def test_idempotent(self, db_conn):
        """重复调用不报错（幂等性）"""
        init_vol_tables(db_conn)
        init_vol_tables(db_conn)  # 第二次不应报错
        cursor = db_conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        tables = {row[0] for row in cursor.fetchall()}
        for t in self.EXPECTED_TABLES:
            assert t in tables, f"幂等调用后表 {t} 丢失"


# ============================================================
# 函数2: write_opt_basic — 写入期权合约基础数据
# ============================================================

class TestWriteOptBasic:
    """write_opt_basic 测试"""

    def test_write_3_rows(self, db_conn):
        """写入3行后 count=3"""
        init_vol_tables(db_conn)
        df = pd.DataFrame([
            {'ts_code': '10002567.SZ', 'opt_code': '10002567', 'exercise_price': 3.5,
             'call_put': 'C', 'maturity_date': '20260826', 'opt_multiplier': 10000},
            {'ts_code': '10002568.SZ', 'opt_code': '10002568', 'exercise_price': 3.6,
             'call_put': 'P', 'maturity_date': '20260924', 'opt_multiplier': 10000},
            {'ts_code': '10002569.SZ', 'opt_code': '10002569', 'exercise_price': 3.7,
             'call_put': 'C', 'maturity_date': '20261022', 'opt_multiplier': 10000},
        ])
        count = write_opt_basic(db_conn, df)
        assert count == 3
        row_count = db_conn.execute("SELECT COUNT(*) FROM opt_basic_cache").fetchone()[0]
        assert row_count == 3

    def test_upsert_same_ts_code(self, db_conn):
        """重复写入相同 ts_code 后仍是3行（UPSERT）"""
        init_vol_tables(db_conn)
        df1 = pd.DataFrame([
            {'ts_code': '10002567.SZ', 'opt_code': '10002567', 'exercise_price': 3.5,
             'call_put': 'C', 'maturity_date': '20260826', 'opt_multiplier': 10000},
            {'ts_code': '10002568.SZ', 'opt_code': '10002568', 'exercise_price': 3.6,
             'call_put': 'P', 'maturity_date': '20260924', 'opt_multiplier': 10000},
            {'ts_code': '10002569.SZ', 'opt_code': '10002569', 'exercise_price': 3.7,
             'call_put': 'C', 'maturity_date': '20261022', 'opt_multiplier': 10000},
        ])
        write_opt_basic(db_conn, df1)

        # 重复写入，其中两条 ts_code 相同，一条新增
        df2 = pd.DataFrame([
            {'ts_code': '10002567.SZ', 'opt_code': '10002567-NEW', 'exercise_price': 4.0,
             'call_put': 'C', 'maturity_date': '20260826', 'opt_multiplier': 10000},
            {'ts_code': '10002568.SZ', 'opt_code': '10002568', 'exercise_price': 3.6,
             'call_put': 'P', 'maturity_date': '20260924', 'opt_multiplier': 10000},
        ])
        count = write_opt_basic(db_conn, df2)
        assert count == 2
        row_count = db_conn.execute("SELECT COUNT(*) FROM opt_basic_cache").fetchone()[0]
        assert row_count == 3  # UPSERT，总行数不变

    def test_empty_dataframe(self, db_conn):
        """空DataFrame返回0"""
        init_vol_tables(db_conn)
        df = pd.DataFrame(columns=['ts_code', 'opt_code', 'exercise_price',
                                   'call_put', 'maturity_date', 'opt_multiplier'])
        count = write_opt_basic(db_conn, df)
        assert count == 0


# ============================================================
# 函数3: write_opt_daily — 写入期权日线
# ============================================================

class TestWriteOptDaily:
    """write_opt_daily 测试"""

    def test_write_and_read_close(self, db_conn):
        """写入后可读取 close=预期值"""
        init_vol_tables(db_conn)
        df = pd.DataFrame([
            {'ts_code': '10002567.SZ', 'trade_date': '20260710', 'close': 0.1523,
             'vol': 50000, 'oi': 30000, 'amount': 7600.5},
            {'ts_code': '10002567.SZ', 'trade_date': '20260711', 'close': 0.1687,
             'vol': 62000, 'oi': 31000, 'amount': 10500.0},
        ])
        count = write_opt_daily(db_conn, df)
        assert count == 2
        row = db_conn.execute(
            "SELECT close FROM opt_daily_cache WHERE ts_code='10002567.SZ' AND trade_date='20260711'"
        ).fetchone()
        assert row is not None
        assert abs(row[0] - 0.1687) < 1e-6

    def test_upsert(self, db_conn):
        """UPSERT更新已有数据"""
        init_vol_tables(db_conn)
        df1 = pd.DataFrame([
            {'ts_code': '10002567.SZ', 'trade_date': '20260710', 'close': 0.1523,
             'vol': 50000, 'oi': 30000, 'amount': 7600.5},
        ])
        write_opt_daily(db_conn, df1)

        df2 = pd.DataFrame([
            {'ts_code': '10002567.SZ', 'trade_date': '20260710', 'close': 0.2000,
             'vol': 70000, 'oi': 40000, 'amount': 14000.0},
        ])
        write_opt_daily(db_conn, df2)

        row_count = db_conn.execute("SELECT COUNT(*) FROM opt_daily_cache").fetchone()[0]
        assert row_count == 1
        row = db_conn.execute(
            "SELECT close FROM opt_daily_cache WHERE ts_code='10002567.SZ' AND trade_date='20260710'"
        ).fetchone()
        assert abs(row[0] - 0.2000) < 1e-6


# ============================================================
# 函数4: write_shibor — 写入Shibor
# ============================================================

class TestWriteShibor:
    """write_shibor 测试"""

    def test_write_and_read_3m(self, db_conn):
        """写入后可读取 3m=预期值"""
        init_vol_tables(db_conn)
        df = pd.DataFrame([
            {'date': '20260710', 'on': 1.65, '1w': 1.78, '2w': 1.85,
             '1m': 1.90, '3m': 1.95, '6m': 2.02, '9m': 2.08, '1y': 2.15},
            {'date': '20260711', 'on': 1.63, '1w': 1.76, '2w': 1.83,
             '1m': 1.88, '3m': 1.93, '6m': 2.00, '9m': 2.06, '1y': 2.13},
        ])
        count = write_shibor(db_conn, df)
        assert count == 2
        row = db_conn.execute(
            "SELECT \"3m\" FROM shibor_cache WHERE date='20260711'"
        ).fetchone()
        assert row is not None
        assert abs(row[0] - 1.93) < 1e-6


# ============================================================
# 函数5: write_vix_daily — 写入VIX
# ============================================================

class TestWriteVixDaily:
    """write_vix_daily 测试"""

    def test_write_vix_vxn(self, db_conn):
        """写入 VIX=15.03, VXN=24.89 后可读取"""
        init_vol_tables(db_conn)
        df = pd.DataFrame([
            {'trade_date': '20260710', 'symbol': 'VIX', 'value': 15.03},
            {'trade_date': '20260710', 'symbol': 'VXN', 'value': 24.89},
        ])
        count = write_vix_daily(db_conn, df)
        assert count == 2

        row_vix = db_conn.execute(
            "SELECT value FROM vix_daily_cache WHERE trade_date='20260710' AND symbol='VIX'"
        ).fetchone()
        assert row_vix is not None
        assert abs(row_vix[0] - 15.03) < 1e-6

        row_vxn = db_conn.execute(
            "SELECT value FROM vix_daily_cache WHERE trade_date='20260710' AND symbol='VXN'"
        ).fetchone()
        assert row_vxn is not None
        assert abs(row_vxn[0] - 24.89) < 1e-6

    def test_upsert_vix(self, db_conn):
        """UPSERT更新已有VIX数据"""
        init_vol_tables(db_conn)
        df1 = pd.DataFrame([
            {'trade_date': '20260710', 'symbol': 'VIX', 'value': 15.03},
        ])
        write_vix_daily(db_conn, df1)

        df2 = pd.DataFrame([
            {'trade_date': '20260710', 'symbol': 'VIX', 'value': 16.50},
        ])
        write_vix_daily(db_conn, df2)

        row_count = db_conn.execute("SELECT COUNT(*) FROM vix_daily_cache").fetchone()[0]
        assert row_count == 1
        row = db_conn.execute(
            "SELECT value FROM vix_daily_cache WHERE trade_date='20260710' AND symbol='VIX'"
        ).fetchone()
        assert abs(row[0] - 16.50) < 1e-6


# ============================================================
# 函数6: write_iv_ratio_history — 写入IV比值历史
# ============================================================

class TestWriteIvRatioHistory:
    """write_iv_ratio_history 测试"""

    def test_write_and_read_iv_ratio(self, db_conn):
        """写入后可读取 iv_ratio=预期值"""
        init_vol_tables(db_conn)
        df = pd.DataFrame([
            {'trade_date': '20260710', 'iv_kechuang': 0.22, 'iv_hs300': 0.18,
             'iv_50etf': 0.16, 'iv_ratio': 1.22},
            {'trade_date': '20260711', 'iv_kechuang': 0.21, 'iv_hs300': 0.19,
             'iv_50etf': 0.17, 'iv_ratio': 1.11},
        ])
        count = write_iv_ratio_history(db_conn, df)
        assert count == 2

        row = db_conn.execute(
            "SELECT iv_ratio FROM iv_ratio_history WHERE trade_date='20260710'"
        ).fetchone()
        assert row is not None
        assert abs(row[0] - 1.22) < 1e-6


# ============================================================
# 函数7: write_signal_history — 写入信号历史
# ============================================================

class TestWriteSignalHistory:
    """write_signal_history 测试"""

    def test_write_and_read(self, db_conn):
        """写入后可读取"""
        init_vol_tables(db_conn)
        df = pd.DataFrame([
            {'trade_date': '20260710', 'signal_type': 'vol_spike',
             'signal_level': 'HIGH', 'value': 2.5, 'etf_code': '159915.SZ'},
            {'trade_date': '20260710', 'signal_type': 'iv_divergence',
             'signal_level': 'MEDIUM', 'value': 1.3, 'etf_code': '510300.SH'},
        ])
        count = write_signal_history(db_conn, df)
        assert count == 2

        row = db_conn.execute(
            "SELECT signal_level, value FROM signal_history "
            "WHERE trade_date='20260710' AND signal_type='vol_spike' AND etf_code='159915.SZ'"
        ).fetchone()
        assert row is not None
        assert row[0] == 'HIGH'
        assert abs(row[1] - 2.5) < 1e-6

    def test_upsert_signal(self, db_conn):
        """UPSERT更新已有信号"""
        init_vol_tables(db_conn)
        df1 = pd.DataFrame([
            {'trade_date': '20260710', 'signal_type': 'vol_spike',
             'signal_level': 'HIGH', 'value': 2.5, 'etf_code': '159915.SZ'},
        ])
        write_signal_history(db_conn, df1)

        df2 = pd.DataFrame([
            {'trade_date': '20260710', 'signal_type': 'vol_spike',
             'signal_level': 'LOW', 'value': 0.8, 'etf_code': '159915.SZ'},
        ])
        write_signal_history(db_conn, df2)

        row_count = db_conn.execute("SELECT COUNT(*) FROM signal_history").fetchone()[0]
        assert row_count == 1
        row = db_conn.execute(
            "SELECT signal_level FROM signal_history "
            "WHERE trade_date='20260710' AND signal_type='vol_spike' AND etf_code='159915.SZ'"
        ).fetchone()
        assert row[0] == 'LOW'


# ============================================================
# 函数8: read_vol_table — 通用读取函数
# ============================================================

class TestReadVolTable:
    """read_vol_table 测试"""

    def test_read_written_data(self, db_conn):
        """读取刚写入的数据"""
        init_vol_tables(db_conn)
        df = pd.DataFrame([
            {'trade_date': '20260710', 'iv_kechuang': 0.22, 'iv_hs300': 0.18,
             'iv_50etf': 0.16, 'iv_ratio': 1.22},
            {'trade_date': '20260711', 'iv_kechuang': 0.21, 'iv_hs300': 0.19,
             'iv_50etf': 0.17, 'iv_ratio': 1.11},
        ])
        write_iv_ratio_history(db_conn, df)

        result = read_vol_table(db_conn, 'iv_ratio_history')
        assert len(result) == 2
        assert 'iv_ratio' in result.columns
        assert abs(result[result['trade_date'] == '20260710']['iv_ratio'].values[0] - 1.22) < 1e-6

    def test_start_date_filter(self, db_conn):
        """start_date过滤有效"""
        init_vol_tables(db_conn)
        df = pd.DataFrame([
            {'trade_date': '20260709', 'iv_kechuang': 0.20, 'iv_hs300': 0.17,
             'iv_50etf': 0.15, 'iv_ratio': 1.18},
            {'trade_date': '20260710', 'iv_kechuang': 0.22, 'iv_hs300': 0.18,
             'iv_50etf': 0.16, 'iv_ratio': 1.22},
            {'trade_date': '20260711', 'iv_kechuang': 0.21, 'iv_hs300': 0.19,
             'iv_50etf': 0.17, 'iv_ratio': 1.11},
        ])
        write_iv_ratio_history(db_conn, df)

        result = read_vol_table(db_conn, 'iv_ratio_history', start_date='20260710')
        assert len(result) == 2
        dates = set(result['trade_date'].tolist())
        assert dates == {'20260710', '20260711'}

    def test_empty_table(self, db_conn):
        """空表返回空DataFrame"""
        init_vol_tables(db_conn)
        result = read_vol_table(db_conn, 'iv_ratio_history')
        assert isinstance(result, pd.DataFrame)
        assert len(result) == 0

    def test_ts_code_filter(self, db_conn):
        """ts_code 过滤有效"""
        init_vol_tables(db_conn)
        df = pd.DataFrame([
            {'ts_code': '10002567.SZ', 'trade_date': '20260710', 'close': 0.1523,
             'vol': 50000, 'oi': 30000, 'amount': 7600.5},
            {'ts_code': '10002568.SZ', 'trade_date': '20260710', 'close': 0.2100,
             'vol': 30000, 'oi': 20000, 'amount': 6300.0},
        ])
        write_opt_daily(db_conn, df)

        result = read_vol_table(db_conn, 'opt_daily_cache', ts_code='10002567.SZ')
        assert len(result) == 1
        assert result.iloc[0]['ts_code'] == '10002567.SZ'


# ============================================================
# 函数8补充: read_vol_table — 审计修复测试
# ============================================================

class TestReadVolTableFixes:
    """read_vol_table 审计修复: 表名白名单 + LIMIT截断日志 + 异常级别"""

    def test_unknown_table_warns(self, db_conn):
        """不在白名单中的表名返回空DataFrame"""
        init_vol_tables(db_conn)
        result = read_vol_table(db_conn, 'nonexistent_table')
        assert isinstance(result, pd.DataFrame)
        assert len(result) == 0

    def test_limit_truncation(self, db_conn):
        """写入超过5000行时读取不崩溃，start_date=None时结果被LIMIT截断"""
        init_vol_tables(db_conn)
        # 写入5100行到 iv_ratio_history
        rows = []
        for i in range(5100):
            rows.append({
                'trade_date': f'2026{i:04d}',
                'iv_kechuang': 0.20 + i * 0.001,
                'iv_hs300': 0.17 + i * 0.001,
                'iv_50etf': 0.15 + i * 0.001,
                'iv_ratio': 1.18 + i * 0.001,
            })
        df = pd.DataFrame(rows)
        write_iv_ratio_history(db_conn, df)

        # 不指定 start_date，应被 LIMIT 5000 截断
        result = read_vol_table(db_conn, 'iv_ratio_history')
        assert isinstance(result, pd.DataFrame)
        assert len(result) == 5000

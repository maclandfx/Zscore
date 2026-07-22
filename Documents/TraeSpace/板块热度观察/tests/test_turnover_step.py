"""测试 write_turnover 方法"""
import sys
from pathlib import Path

# 添加src到路径
project_root = Path(__file__).parent.parent.absolute()
src_path = project_root / 'src'
if str(src_path) not in sys.path:
    sys.path.insert(0, str(src_path))

import pandas as pd
from cache_manager import DataCacheManager


def test_write_turnover_inserts_and_updates():
    """测试 write_turnover 能正确插入和更新换手率"""
    cache = DataCacheManager()

    # 构造测试数据：ts_code + trade_date + turnover_rate
    df = pd.DataFrame({
        'ts_code': ['000001.SZ', '000002.SZ'],
        'trade_date': ['20260708', '20260708'],
        'turnover_rate': [1.23, 0.45]
    })

    n = cache.write_turnover(df)
    assert n == 2, f"期望写入2条，实际{n}条"

    # 验证数据已写入
    with cache._get_connection() as conn:
        row = conn.execute(
            "SELECT turnover FROM stock_daily WHERE ts_code='000001.SZ' AND trade_date='20260708'"
        ).fetchone()
        assert row is not None, "数据未写入"
        assert abs(row[0] - 1.23) < 0.01, f"turnover值不匹配: {row[0]}"


def test_write_turnover_empty_df():
    """测试空 DataFrame 不报错"""
    cache = DataCacheManager()
    n = cache.write_turnover(pd.DataFrame())
    assert n == 0


def test_write_turnover_upsert():
    """测试 UPSERT：同一条记录第二次写入应更新而非报错"""
    cache = DataCacheManager()

    df1 = pd.DataFrame({
        'ts_code': ['600000.SH'],
        'trade_date': ['20260708'],
        'turnover_rate': [0.5]
    })
    cache.write_turnover(df1)

    df2 = pd.DataFrame({
        'ts_code': ['600000.SH'],
        'trade_date': ['20260708'],
        'turnover_rate': [0.8]
    })
    cache.write_turnover(df2)

    with cache._get_connection() as conn:
        row = conn.execute(
            "SELECT turnover FROM stock_daily WHERE ts_code='600000.SH' AND trade_date='20260708'"
        ).fetchone()
        assert row is not None
        assert abs(row[0] - 0.8) < 0.01, f"UPSERT后值应为0.8，实际{row[0]}"

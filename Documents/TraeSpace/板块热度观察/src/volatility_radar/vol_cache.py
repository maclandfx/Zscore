"""
波动率雷达 SQLite 缓存模块

提供9张波动率相关表的创建、写入(UPSERT)和读取功能，
与现有 DataCacheManager 安全隔离，不修改 write_data() 分支逻辑。

表:
- opt_basic_cache:    期权合约基础数据
- opt_daily_cache:    期权日线行情
- shibor_cache:       Shibor利率
- vix_daily_cache:    VIX/VXN 波动率指数
- iv_ratio_history:   IV比值历史
- signal_history:     信号历史
- cn_vix_daily:       中国VIX日线（按ETF分列）
- cn_vix_composite:   中国VIX合成指数
- linkage_daily:      中美VIX联动数据
"""

import sqlite3
import pandas as pd
from loguru import logger


# ============================================================
# 表创建DDL
# ============================================================

_TABLE_DDL = {
    'opt_basic_cache': """
        CREATE TABLE IF NOT EXISTS opt_basic_cache (
            ts_code TEXT PRIMARY KEY,
            opt_code TEXT,
            exercise_price REAL,
            call_put TEXT,
            maturity_date TEXT,
            opt_multiplier REAL
        )
    """,
    'opt_daily_cache': """
        CREATE TABLE IF NOT EXISTS opt_daily_cache (
            ts_code TEXT,
            trade_date TEXT,
            close REAL,
            vol REAL,
            oi REAL,
            amount REAL,
            PRIMARY KEY (ts_code, trade_date)
        )
    """,
    'shibor_cache': """
        CREATE TABLE IF NOT EXISTS shibor_cache (
            date TEXT PRIMARY KEY,
            "on" REAL,
            "1w" REAL,
            "2w" REAL,
            "1m" REAL,
            "3m" REAL,
            "6m" REAL,
            "9m" REAL,
            "1y" REAL
        )
    """,
    'vix_daily_cache': """
        CREATE TABLE IF NOT EXISTS vix_daily_cache (
            trade_date TEXT,
            symbol TEXT,
            value REAL,
            PRIMARY KEY (trade_date, symbol)
        )
    """,
    'iv_ratio_history': """
        CREATE TABLE IF NOT EXISTS iv_ratio_history (
            trade_date TEXT PRIMARY KEY,
            iv_kechuang REAL,
            iv_hs300 REAL,
            iv_50etf REAL,
            iv_ratio REAL
        )
    """,
    'signal_history': """
        CREATE TABLE IF NOT EXISTS signal_history (
            trade_date TEXT,
            signal_type TEXT,
            signal_level TEXT,
            value REAL,
            etf_code TEXT,
            PRIMARY KEY (trade_date, signal_type, etf_code)
        )
    """,
    'cn_vix_daily': """
        CREATE TABLE IF NOT EXISTS cn_vix_daily (
            trade_date TEXT NOT NULL,
            etf_code TEXT NOT NULL,
            cn_vix REAL,
            vix_near REAL,
            vix_next REAL,
            forward_price REAL,
            risk_free_rate REAL,
            total_weighted_vega REAL,
            cn_skew REAL,
            n_contracts INTEGER,
            PRIMARY KEY (trade_date, etf_code)
        )
    """,
    'cn_vix_composite': """
        CREATE TABLE IF NOT EXISTS cn_vix_composite (
            trade_date TEXT PRIMARY KEY,
            cn_vix REAL NOT NULL,
            kechuang_vix REAL,
            hs300_vix REAL,
            etf50_vix REAL,
            weights TEXT DEFAULT '0.4,0.4,0.2'
        )
    """,
    'linkage_daily': """
        CREATE TABLE IF NOT EXISTS linkage_daily (
            trade_date TEXT PRIMARY KEY,
            cn_vix REAL,
            us_vix REAL,
            cn_vix_weekly_chg REAL,
            us_vix_weekly_chg REAL,
            corr_60d REAL,
            corr_120d REAL,
            regime TEXT DEFAULT 'moderate',
            divergence_type TEXT DEFAULT 'neutral'
        )
    """,
}

_INDEX_DDL = [
    "CREATE INDEX IF NOT EXISTS idx_opt_basic_ts ON opt_basic_cache(ts_code)",
    "CREATE INDEX IF NOT EXISTS idx_opt_daily_date ON opt_daily_cache(trade_date)",
    "CREATE INDEX IF NOT EXISTS idx_opt_daily_ts ON opt_daily_cache(ts_code)",
    "CREATE INDEX IF NOT EXISTS idx_shibor_date ON shibor_cache(date)",
    "CREATE INDEX IF NOT EXISTS idx_vix_daily_date ON vix_daily_cache(trade_date)",
    "CREATE INDEX IF NOT EXISTS idx_vix_daily_sym ON vix_daily_cache(symbol)",
    "CREATE INDEX IF NOT EXISTS idx_iv_ratio_date ON iv_ratio_history(trade_date)",
    "CREATE INDEX IF NOT EXISTS idx_signal_date ON signal_history(trade_date)",
    "CREATE INDEX IF NOT EXISTS idx_signal_type ON signal_history(signal_type)",
    "CREATE INDEX IF NOT EXISTS idx_signal_etf ON signal_history(etf_code)",
    "CREATE INDEX IF NOT EXISTS idx_cnvix_date ON cn_vix_daily(trade_date)",
    "CREATE INDEX IF NOT EXISTS idx_cnvix_etf ON cn_vix_daily(etf_code)",
    "CREATE INDEX IF NOT EXISTS idx_cnvix_comp_date ON cn_vix_composite(trade_date)",
    "CREATE INDEX IF NOT EXISTS idx_linkage_date ON linkage_daily(trade_date)",
]


# ============================================================
# 函数1: init_vol_tables
# ============================================================

def init_vol_tables(conn: sqlite3.Connection) -> None:
    """创建6张波动率相关表和索引（幂等，CREATE IF NOT EXISTS）

    Args:
        conn: sqlite3 数据库连接（需已启用 WAL 模式）
    """
    cursor = conn.cursor()
    for name, ddl in _TABLE_DDL.items():
        cursor.execute(ddl)
    for ddl in _INDEX_DDL:
        cursor.execute(ddl)
    conn.commit()
    logger.debug(f"波动率缓存表初始化完成 ({len(_TABLE_DDL)} 张表, {len(_INDEX_DDL)} 个索引)")


# ============================================================
# 内部UPSERT辅助
# ============================================================

def _upsert(conn: sqlite3.Connection, table: str, columns: list, df: pd.DataFrame) -> int:
    """通用UPSERT辅助：将DataFrame写入指定表

    Args:
        conn: 数据库连接
        table: 表名
        columns: 需要写入的列名列表
        df: 数据源DataFrame

    Returns:
        写入的行数
    """
    if df is None or df.empty:
        return 0

    df = df.copy()
    # 缺失列填充None
    for col in columns:
        if col not in df.columns:
            df[col] = None

    placeholders = ','.join(['?' for _ in columns])
    col_str = ','.join([f'"{c}"' for c in columns])  # 用双引号包裹，支持数字+字母列名

    rows = df[columns].to_records(index=False).tolist()

    cursor = conn.cursor()
    cursor.executemany(
        f'INSERT OR REPLACE INTO "{table}" ({col_str}) VALUES ({placeholders})',
        rows
    )
    conn.commit()
    return len(rows)


# ============================================================
# 函数2: write_opt_basic
# ============================================================

def write_opt_basic(conn: sqlite3.Connection, df: pd.DataFrame) -> int:
    """写入期权合约基础数据到 opt_basic_cache (UPSERT)

    Args:
        conn: 数据库连接
        df: 需包含 ts_code 列（主键），其他可选列:
            opt_code, exercise_price, call_put, maturity_date, opt_multiplier

    Returns:
        写入行数
    """
    columns = ['ts_code', 'opt_code', 'exercise_price', 'call_put', 'maturity_date', 'opt_multiplier']
    return _upsert(conn, 'opt_basic_cache', columns, df)


# ============================================================
# 函数3: write_opt_daily
# ============================================================

def write_opt_daily(conn: sqlite3.Connection, df: pd.DataFrame) -> int:
    """写入期权日线到 opt_daily_cache (UPSERT)

    Args:
        conn: 数据库连接
        df: 需包含 ts_code, trade_date 列（复合主键），其他可选列:
            close, vol, oi, amount

    Returns:
        写入行数
    """
    columns = ['ts_code', 'trade_date', 'close', 'vol', 'oi', 'amount']
    return _upsert(conn, 'opt_daily_cache', columns, df)


# ============================================================
# 函数4: write_shibor
# ============================================================

def write_shibor(conn: sqlite3.Connection, df: pd.DataFrame) -> int:
    """写入Shibor到 shibor_cache (UPSERT)

    Args:
        conn: 数据库连接
        df: 需包含 date 列（主键），其他可选列:
            on, 1w, 2w, 1m, 3m, 6m, 9m, 1y

    Returns:
        写入行数
    """
    columns = ['date', 'on', '1w', '2w', '1m', '3m', '6m', '9m', '1y']
    return _upsert(conn, 'shibor_cache', columns, df)


# ============================================================
# 函数5: write_vix_daily
# ============================================================

def write_vix_daily(conn: sqlite3.Connection, df: pd.DataFrame) -> int:
    """写入VIX/VXN到 vix_daily_cache (UPSERT)

    支持两种DataFrame格式:
    - 标准格式: 包含 trade_date, symbol, value 列
    - yfinance宽格式: 列名为 VIX, VXN 等（自动转换为 symbol 列）

    Args:
        conn: 数据库连接
        df: VIX数据

    Returns:
        写入行数
    """
    columns = ['trade_date', 'symbol', 'value']

    if df is None or df.empty:
        return 0

    df = df.copy()

    # 检测yfinance宽格式: 如果没有 symbol 列但有 VIX/VXN 等列
    if 'symbol' not in df.columns:
        vix_cols = [c for c in df.columns if c.upper() in ('VIX', 'VXN', 'RVX', 'VXD', 'VSTOXX')]
        if vix_cols and 'trade_date' in df.columns:
            # 宽格式转长格式
            df = df.melt(
                id_vars='trade_date',
                value_vars=vix_cols,
                var_name='symbol',
                value_name='value'
            )
        else:
            # 尝试使用第一列作为日期，其余列作为 symbol
            non_date_cols = [c for c in df.columns if c != 'trade_date' and c != 'date']
            if non_date_cols:
                df = df.rename(columns={'date': 'trade_date'}) if 'date' in df.columns else df
                df = df.melt(
                    id_vars='trade_date',
                    value_vars=non_date_cols,
                    var_name='symbol',
                    value_name='value'
                )

    # 确保symbol大写（先做类型保护）
    if 'symbol' in df.columns:
        df['symbol'] = df['symbol'].astype(str).str.upper()

    return _upsert(conn, 'vix_daily_cache', columns, df)


# ============================================================
# 函数6: write_iv_ratio_history
# ============================================================

def write_iv_ratio_history(conn: sqlite3.Connection, df: pd.DataFrame) -> int:
    """写入IV比值历史到 iv_ratio_history (UPSERT)

    Args:
        conn: 数据库连接
        df: 需包含 trade_date 列（主键），其他可选列:
            iv_kechuang, iv_hs300, iv_50etf, iv_ratio

    Returns:
        写入行数
    """
    columns = ['trade_date', 'iv_kechuang', 'iv_hs300', 'iv_50etf', 'iv_ratio']
    return _upsert(conn, 'iv_ratio_history', columns, df)


# ============================================================
# 函数7: write_signal_history
# ============================================================

def write_signal_history(conn: sqlite3.Connection, df: pd.DataFrame) -> int:
    """写入信号历史到 signal_history (UPSERT)

    Args:
        conn: 数据库连接
        df: 需包含 trade_date, signal_type, etf_code 列（复合主键），其他可选列:
            signal_level, value

    Returns:
        写入行数
    """
    columns = ['trade_date', 'signal_type', 'signal_level', 'value', 'etf_code']
    return _upsert(conn, 'signal_history', columns, df)


# ============================================================
# 函数8: read_vol_table
# ============================================================

# 日期列名映射：部分表用 date 而非 trade_date
_DATE_COL_MAP = {
    'shibor_cache': 'date',
}

def read_vol_table(
    conn: sqlite3.Connection,
    table: str,
    start_date: str = None,
    end_date: str = None,
    ts_code: str = None,
) -> pd.DataFrame:
    """通用读取波动率缓存表

    Args:
        conn: 数据库连接
        table: 表名 (opt_basic_cache, opt_daily_cache, shibor_cache,
               vix_daily_cache, iv_ratio_history, signal_history)
        start_date: 起始日期过滤（含），按 trade_date 或 date 列
        end_date: 截止日期过滤（含），按 trade_date 或 date 列
        ts_code: 合约代码过滤（仅对含 ts_code 列的表有效）

    Returns:
        pd.DataFrame，空表返回空 DataFrame
    """
    # 表名白名单校验
    if table not in _TABLE_DDL:
        logger.warning(f"read_vol_table: 表名 '{table}' 不在白名单中，返回空 DataFrame")
        return pd.DataFrame()

    # 确定日期列名
    date_col = _DATE_COL_MAP.get(table, 'trade_date')

    query = f'SELECT * FROM "{table}" WHERE 1=1'
    params = []

    if start_date:
        query += f' AND "{date_col}" >= ?'
        params.append(start_date)
    if end_date:
        query += f' AND "{date_col}" <= ?'
        params.append(end_date)
    if ts_code:
        # 检查表是否有 ts_code 列，避免SQL错误
        query += ' AND ts_code = ?'
        params.append(ts_code)

    query += f' ORDER BY "{date_col}" LIMIT 5000'

    try:
        cursor = conn.execute(query, params)
        rows = cursor.fetchall()
        if not rows:
            return pd.DataFrame()
        columns = [desc[0] for desc in cursor.description]
        result = pd.DataFrame(rows, columns=columns)
        # LIMIT 截断提示：数据量达到上限且未指定 start_date 时
        if len(result) >= 5000 and start_date is None:
            logger.info(
                f"read_vol_table: 表 '{table}' 查询结果达到 LIMIT 5000，"
                f"数据可能被截断，建议指定 start_date 缩小范围"
            )
        return result
    except Exception as e:
        logger.error(f"读取 {table} 失败: {e}")
        return pd.DataFrame()


# ============================================================
# 函数9: write_cn_vix_daily
# ============================================================

def write_cn_vix_daily(conn: sqlite3.Connection, df: pd.DataFrame) -> int:
    """写入中国VIX日线到 cn_vix_daily (UPSERT)

    Args:
        conn: 数据库连接
        df: 需包含 trade_date, etf_code 列（复合主键），其他可选列:
            cn_vix, vix_near, vix_next, forward_price, risk_free_rate,
            total_weighted_vega, cn_skew, n_contracts

    Returns:
        写入行数
    """
    columns = [
        'trade_date', 'etf_code', 'cn_vix', 'vix_near', 'vix_next',
        'forward_price', 'risk_free_rate', 'total_weighted_vega',
        'cn_skew', 'n_contracts',
    ]
    return _upsert(conn, 'cn_vix_daily', columns, df)


# ============================================================
# 函数10: write_cn_vix_composite
# ============================================================

def write_cn_vix_composite(conn: sqlite3.Connection, df: pd.DataFrame) -> int:
    """写入中国VIX合成指数到 cn_vix_composite (UPSERT)

    Args:
        conn: 数据库连接
        df: 需包含 trade_date 列（主键），cn_vix 列（NOT NULL），
            其他可选列: kechuang_vix, hs300_vix, etf50_vix, weights

    Returns:
        写入行数
    """
    columns = [
        'trade_date', 'cn_vix', 'kechuang_vix', 'hs300_vix', 'etf50_vix',
        'weights',
    ]
    return _upsert(conn, 'cn_vix_composite', columns, df)


# ============================================================
# 函数11: write_linkage_daily
# ============================================================

def write_linkage_daily(conn: sqlite3.Connection, df: pd.DataFrame) -> int:
    """写入中美VIX联动数据到 linkage_daily (UPSERT)

    Args:
        conn: 数据库连接
        df: 需包含 trade_date 列（主键），其他可选列:
            cn_vix, us_vix, cn_vix_weekly_chg, us_vix_weekly_chg,
            corr_60d, corr_120d, regime, divergence_type

    Returns:
        写入行数
    """
    columns = [
        'trade_date', 'cn_vix', 'us_vix', 'cn_vix_weekly_chg',
        'us_vix_weekly_chg', 'corr_60d', 'corr_120d', 'regime',
        'divergence_type',
    ]
    return _upsert(conn, 'linkage_daily', columns, df)

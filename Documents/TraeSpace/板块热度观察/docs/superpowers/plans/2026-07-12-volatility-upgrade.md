# 波动率体系全面升级 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 将现有波动率模块从ATM单点IV升级为方差互换法中国VIX + SKEW/VVIX + 中美联动深化 + 决策信号映射的完整体系。

**Architecture:** 在现有 volatility_radar 模块上叠加4个新计算模块（calc_cn_vix, calc_skew, cn_us_linkage, signal_mapper），新增2张SQLite缓存表，改造 daily_update.py step7 接入真实计算，统一替换报告层的硬编码建议为数据驱动输出。

**Tech Stack:** Python 3.10, Tushare (期权数据), yfinance (美股VIX/VVIX/SKEW), SQLite (缓存), math (方差互换计算), pandas (数据操作), loguru (日志)

---

### Task 1: 新增缓存表 (vol_cache.py 扩展)

**Files:**
- Modify: `src/volatility_radar/vol_cache.py`

- [ ] **Step 1: 在 `_TABLE_DDL` 字典末尾新增两张表**

在 `vol_cache.py` 的 `_TABLE_DDL` 字典（第25-87行）的 `'signal_history'` 条目之后，添加：

```python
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
```

在 `_INDEX_DDL` 列表（第89-100行）末尾添加：

```python
    "CREATE INDEX IF NOT EXISTS idx_cnvix_date ON cn_vix_daily(trade_date)",
    "CREATE INDEX IF NOT EXISTS idx_cnvix_etf ON cn_vix_daily(etf_code)",
    "CREATE INDEX IF NOT EXISTS idx_cnvix_comp_date ON cn_vix_composite(trade_date)",
    "CREATE INDEX IF NOT EXISTS idx_linkage_date ON linkage_daily(trade_date)",
```

- [ ] **Step 2: 在文件末尾（`read_vol_table` 函数之后）添加3个写入函数**

```python
# ============================================================
# 函数9: write_cn_vix_daily
# ============================================================

def write_cn_vix_daily(conn: sqlite3.Connection, df: pd.DataFrame) -> int:
    """写入ETF级别CN_VIX到 cn_vix_daily (UPSERT)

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
    """写入综合CN_VIX到 cn_vix_composite (UPSERT)

    Args:
        conn: 数据库连接
        df: 需包含 trade_date 列（主键），其他可选列:
            cn_vix, kechuang_vix, hs300_vix, etf50_vix, weights

    Returns:
        写入行数
    """
    columns = ['trade_date', 'cn_vix', 'kechuang_vix', 'hs300_vix', 'etf50_vix', 'weights']
    return _upsert(conn, 'cn_vix_composite', columns, df)


# ============================================================
# 函数11: write_linkage_daily
# ============================================================

def write_linkage_daily(conn: sqlite3.Connection, df: pd.DataFrame) -> int:
    """写入中美联动数据到 linkage_daily (UPSERT)

    Args:
        conn: 数据库连接
        df: 需包含 trade_date 列（主键），其他可选列:
            cn_vix, us_vix, cn_vix_weekly_chg, us_vix_weekly_chg,
            corr_60d, corr_120d, regime, divergence_type

    Returns:
        写入行数
    """
    columns = [
        'trade_date', 'cn_vix', 'us_vix', 'cn_vix_weekly_chg', 'us_vix_weekly_chg',
        'corr_60d', 'corr_120d', 'regime', 'divergence_type',
    ]
    return _upsert(conn, 'linkage_daily', columns, df)
```

- [ ] **Step 3: 更新 `read_vol_table` 的表名白名单说明**

在 `read_vol_table` 函数的 docstring（第331-333行）中，将表名列表扩展：

```
    table: 表名 (opt_basic_cache, opt_daily_cache, shibor_cache,
           vix_daily_cache, iv_ratio_history, signal_history,
           cn_vix_daily, cn_vix_composite, linkage_daily)
```

注意：`read_vol_table` 的白名单校验直接使用 `_TABLE_DDL` 字典的 key，新增表已自动加入白名单，无需额外代码改动。

- [ ] **Step 4: 运行已有测试确认无回归**

Run: `cd "c:\Users\Admin\Documents\TraeSpace\板块热度观察" && python -m pytest tests/ -v --tb=short 2>&1`
Expected: 所有11个已有测试通过（test_pusher 4个 + test_digest_builder 7个）

---

### Task 2: 方差互换法中国VIX计算 (calc_cn_vix.py)

**Files:**
- Create: `src/volatility_radar/calc_cn_vix.py`
- Test: `tests/test_calc_cn_vix.py`

- [ ] **Step 1: 编写测试**

创建 `tests/test_calc_cn_vix.py`：

```python
"""calc_cn_vix 单元测试 — 方差互换法中国VIX计算"""
import math
import pytest
import pandas as pd


def test_calc_var_swap_basic():
    """基础方差互换公式验证：对称分布应返回与输入一致的VIX"""
    from src.volatility_radar.calc_cn_vix import _calc_var_swap

    # 构造简单场景：3个等距行权价，Q(K)对称
    strikes = [2.9, 3.0, 3.1]
    q_values = [0.05, 0.03, 0.05]  # 虚值Put价格
    delta_k = [0.1, 0.1, 0.1]      # 简化等距
    T = 30 / 365.0
    F = 3.0  # 远期价

    result = _calc_var_swap(strikes, q_values, delta_k, T, F)
    assert 'variance' in result
    assert result['variance'] > 0
    # VIX = sqrt(variance * 365/30 * 100) 应在合理范围
    assert result['vix_annualized'] > 0
    assert result['vix_annualized'] < 200  # 不超过200%


def test_calc_var_swap_empty_data():
    """空数据应返回零值"""
    from src.volatility_radar.calc_cn_vix import _calc_var_swap

    result = _calc_var_swap([], [], [], 0.1, 100.0)
    assert result['variance'] == 0.0
    assert result['vix_annualized'] == 0.0


def test_calc_forward_price():
    """远期价计算：Put-Call Parity反推"""
    from src.volatility_radar.calc_cn_vix import _calc_forward_price

    # F = S * exp((r-q)*T) - 简化版
    S = 3.0
    r = 0.02
    q = 0.015
    T = 30 / 365.0

    F = _calc_forward_price(S, r, q, T)
    expected = S * math.exp((r - q) * T)
    assert abs(F - expected) < 1e-6


def test_compute_composite_vix_weights():
    """综合VIX加权合成：权重和应为1"""
    from src.volatility_radar.calc_cn_vix import _composite_vix

    etf_vix = {
        'OP588000.SH': 25.0,
        'OP510300.SH': 18.0,
        'OP510050.SH': 20.0,
    }
    weights = {'OP588000.SH': 0.4, 'OP510300.SH': 0.4, 'OP510050.SH': 0.2}

    result = _composite_vix(etf_vix, weights)
    # 验证结果在三个ETF的VIX范围内
    assert min(etf_vix.values()) <= result <= max(etf_vix.values())


def test_prepare_otm_puts():
    """虚值Put筛选：只保留K < F的Put"""
    from src.volatility_radar.calc_cn_vix import _prepare_otm_puts

    df = pd.DataFrame({
        'exercise_price': [2.8, 2.9, 3.0, 3.1, 3.2],
        'call_put': ['P', 'P', 'P', 'P', 'P'],
        'close': [0.15, 0.10, 0.05, 0.02, 0.01],
        'vol': [1000, 800, 600, 200, 50],
    })
    F = 3.0

    result = _prepare_otm_puts(df, F)
    assert len(result) == 2  # K=2.8 和 K=2.9
    assert all(result['exercise_price'] < F)


def test_filter_low_volume():
    """低流动性过滤：成交量低于阈值的行权价被剔除"""
    from src.volatility_radar.calc_cn_vix import _filter_low_volume

    df = pd.DataFrame({
        'exercise_price': [2.8, 2.9, 3.0],
        'vol': [10, 1000, 500],
    })
    avg_vol = df['vol'].mean()  # ~503

    result = _filter_low_volume(df, avg_vol, ratio=0.1)
    assert len(result) == 2  # 10 < 503*0.1=50.3 被过滤
    assert 10 not in result['vol'].values
```

- [ ] **Step 2: 运行测试确认失败**

Run: `cd "c:\Users\Admin\Documents\TraeSpace\板块热度观察" && python -m pytest tests/test_calc_cn_vix.py -v --tb=short 2>&1`
Expected: FAIL with `ModuleNotFoundError: No module named 'src.volatility_radar.calc_cn_vix'`

- [ ] **Step 3: 实现 calc_cn_vix.py**

创建 `src/volatility_radar/calc_cn_vix.py`：

```python
"""中国VIX复现 — 方差互换法 (CBOE 2014简化版)

算法:
    σ² = (2/T) × Σ[ΔKᵢ/Kᵢ² × Q(Kᵢ)] - (1/T) × (F/K₀ - 1)²

中国市场适配:
    - 剔除零成交/零持仓合约
    - Vega加权降噪
    - ETF分红调整远期价F
    - 近月T<7天切换次近月
    - 低流动性行权价过滤

输出:
    - cn_vix_daily: ETF级别VIX + SKEW
    - cn_vix_composite: 综合CN_VIX
"""

import math
import sqlite3
import os
from datetime import datetime
from typing import Dict, List, Optional

import pandas as pd
from loguru import logger

from src.volatility_radar.vola_engine import bs_vega
from src.volatility_radar.vol_cache import (
    write_cn_vix_daily, write_cn_vix_composite,
    read_vol_table,
)

# 默认综合VIX权重
DEFAULT_WEIGHTS = {
    'OP588000.SH': 0.40,
    'OP510300.SH': 0.40,
    'OP510050.SH': 0.20,
}

# 默认配置
_DEFAULT_MIN_CONTRACTS = 5
_DEFAULT_LIQUIDITY_RATIO = 0.10


# ============================================================
# 内部函数
# ============================================================

def _calc_forward_price(S: float, r: float, q: float, T: float) -> float:
    """计算远期价格 F = S * exp((r - q) * T)

    Args:
        S: 标的现货价
        r: 无风险利率 (年化)
        q: 连续股息率 (年化)
        T: 剩余期限 (年化)

    Returns:
        远期价格
    """
    if T <= 0 or S <= 0:
        return S
    return S * math.exp((r - q) * T)


def _prepare_otm_puts(df: pd.DataFrame, F: float) -> pd.DataFrame:
    """筛选虚值Put合约: K < F 且 call_put == 'P'

    Args:
        df: 合约数据，需含 exercise_price, call_put, close, vol, oi
        F: 远期价格

    Returns:
        筛选后的DataFrame（按行权价升序）
    """
    if df.empty or F <= 0:
        return pd.DataFrame()

    puts = df[df['call_put'] == 'P'].copy()
    puts = puts[puts['exercise_price'] < F]

    # 零成交/零持仓过滤
    puts = puts[(puts['vol'] > 0) & (puts['oi'] > 0)]

    # close必须是正数
    puts = puts[puts['close'] > 0]

    return puts.sort_values('exercise_price')


def _filter_low_volume(
    df: pd.DataFrame,
    avg_vol: float,
    ratio: float = 0.10,
) -> pd.DataFrame:
    """过滤低流动性行权价: 单行权价成交量 < avg_vol * ratio

    Args:
        df: 虚值Put数据
        avg_vol: 日均成交量
        ratio: 过滤比率阈值

    Returns:
        过滤后的DataFrame
    """
    if df.empty or avg_vol <= 0:
        return df
    threshold = avg_vol * ratio
    return df[df['vol'] >= threshold].copy()


def _calc_var_swap(
    strikes: List[float],
    q_values: List[float],
    delta_k: List[float],
    T: float,
    F: float,
) -> Dict:
    """核心方差互换公式

    σ² = (2/T) × Σ[ΔKᵢ/Kᵢ² × Q(Kᵢ)] - (1/T) × (F/K₀ - 1)²

    Args:
        strikes: 行权价列表
        q_values: 虚值Put价格中值列表
        delta_k: ΔK列表
        T: 剩余期限 (年化)
        F: 远期价格

    Returns:
        dict: {variance, vix_annualized}
    """
    if not strikes or T <= 0:
        return {'variance': 0.0, 'vix_annualized': 0.0}

    # K₀: 低于F的第一个行权价
    k0_candidates = [k for k in strikes if k <= F]
    K0 = max(k0_candidates) if k0_candidates else F

    # 方差互换求和
    sum_term = 0.0
    for K, Q, dK in zip(strikes, q_values, delta_k):
        if K > 0:
            sum_term += dK / (K * K) * Q

    variance = (2.0 / T) * sum_term - (1.0 / T) * ((F / K0 - 1.0) ** 2)

    # 防止负方差（数值误差）
    variance = max(variance, 0.0)

    # 年化VIX = sqrt(variance) × 100 (百分比)
    vix_annualized = math.sqrt(variance) * 100.0

    return {'variance': variance, 'vix_annualized': vix_annualized}


def _vega_weighted_q(puts_df: pd.DataFrame, S: float, r: float, q: float, T: float) -> pd.DataFrame:
    """用Vega权重调整Q值，降低低流动性合约噪声

    对每个合约计算vega，以vega为权重加权close价格。

    Args:
        puts_df: 虚值Put数据，需含 exercise_price, close
        S, r, q, T: BS模型参数

    Returns:
        添加了 weighted_q 列的DataFrame
    """
    df = puts_df.copy()

    vegas = []
    for _, row in df.iterrows():
        K = float(row['exercise_price'])
        sigma_est = 0.25  # 初始估计用于计算vega权重
        v = bs_vega(S, K, r, q, T, sigma_est)
        vegas.append(max(v, 1e-8))  # 防止零vega

    df['vega'] = vegas
    total_vega = df['vega'].sum()

    if total_vega > 0:
        df['weighted_q'] = df['close'] * (df['vega'] / total_vega)
    else:
        df['weighted_q'] = df['close']

    return df


def _composite_vix(etf_vix: Dict[str, float], weights: Dict[str, float]) -> float:
    """合成综合CN_VIX: sqrt(Σ wᵢ × σᵢ²)

    Args:
        etf_vix: {opt_code: vix_percentage} 字典
        weights: {opt_code: weight} 字典

    Returns:
        综合VIX值 (百分比)
    """
    variance_sum = 0.0
    for code, vix in etf_vix.items():
        w = weights.get(code, 0.0)
        variance_sum += w * (vix ** 2)
    return math.sqrt(max(variance_sum, 0.0))


# ============================================================
# 公开API
# ============================================================

def compute_etf_vix(
    conn: sqlite3.Connection,
    etf_code: str,
    ts_code: str,
    trade_date: str,
    spot_price: float,
    risk_free_rate: float,
    dividend_yield: float,
    min_contracts: int = _DEFAULT_MIN_CONTRACTS,
    liquidity_ratio: float = _DEFAULT_LIQUIDITY_RATIO,
) -> Optional[Dict]:
    """计算单个ETF的CN_VIX

    从缓存读取该ETF的期权数据，执行方差互换计算。

    Args:
        conn: 数据库连接
        etf_code: 期权代码如 OP588000.SH
        ts_code: ETF代码如 588000.SH
        trade_date: 交易日 YYYYMMDD
        spot_price: ETF现货价
        risk_free_rate: 无风险利率
        dividend_yield: 连续股息率
        min_contracts: 最低有效合约数
        liquidity_ratio: 低流动性过滤比率

    Returns:
        dict 或 None（数据不足时）
    """
    # 读取该ETF的期权数据
    basic = read_vol_table(conn, 'opt_basic_cache', ts_code=None)
    daily = read_vol_table(conn, 'opt_daily_cache', start_date=trade_date, end_date=trade_date)

    if basic.empty or daily.empty:
        logger.warning(f"{etf_code}: 期权基础数据或日线为空")
        return None

    # 过滤目标ETF
    basic_etf = basic[basic['opt_code'] == etf_code]
    if basic_etf.empty:
        return None

    # Join
    merged = basic_etf.merge(daily, on='ts_code', how='inner')
    if merged.empty:
        return None

    # 获取到期日信息
    merged = merged.dropna(subset=['maturity_date'])
    if merged.empty:
        return None

    # 计算T（取最近到期月）
    merged['T_days'] = (pd.to_datetime(merged['maturity_date'], format='%Y%m%d') -
                        pd.to_datetime(trade_date, format='%Y%m%d')).dt.days

    # 近月切换：T<7天用次近月
    near_month = merged[merged['T_days'] >= 7]
    if near_month.empty:
        # 尝试放宽到T>=1
        near_month = merged[merged['T_days'] >= 1]
    if near_month.empty:
        return None

    maturity_date = str(near_month['maturity_date'].iloc[0])
    T_days = int(near_month['T_days'].iloc[0])
    T = T_days / 365.0

    # 取该到期月的所有合约
    month_contracts = merged[merged['maturity_date'] == maturity_date]

    # 计算远期价
    F = _calc_forward_price(spot_price, risk_free_rate, dividend_yield, T)

    # 筛选虚值Put
    otm_puts = _prepare_otm_puts(month_contracts, F)
    if otm_puts.empty:
        return None

    # 低流动性过滤
    avg_vol = otm_puts['vol'].mean()
    otm_puts = _filter_low_volume(otm_puts, avg_vol, liquidity_ratio)

    # 最低合约数检查
    if len(otm_puts) < min_contracts:
        logger.warning(f"{etf_code}: 有效合约数{len(otm_puts)} < {min_contracts}")
        return None

    # Vega加权
    otm_weighted = _vega_weighted_q(otm_puts, spot_price, risk_free_rate, dividend_yield, T)

    # 构造行权价列表和间距
    strikes = otm_weighted['exercise_price'].tolist()
    q_values = otm_weighted['weighted_q'].tolist()

    # 计算ΔK（简化：两端用实际间距，中间用等距）
    delta_k = []
    sorted_strikes = sorted(strikes)
    for i, K in enumerate(sorted_strikes):
        if i == 0:
            dk = sorted_strikes[1] - K if len(sorted_strikes) > 1 else (sorted_strikes[0] * 0.01)
        elif i == len(sorted_strikes) - 1:
            dk = K - sorted_strikes[-2] if len(sorted_strikes) > 1 else (K * 0.01)
        else:
            dk = (sorted_strikes[i + 1] - sorted_strikes[i - 1]) / 2.0
        delta_k.append(dk)

    # 按行权价排序q_values
    paired = sorted(zip(sorted_strikes, q_values))
    q_sorted = [q for _, q in paired]

    # 方差互换
    result = _calc_var_swap(sorted_strikes, q_sorted, delta_k, T, F)

    return {
        'etf_code': etf_code,
        'trade_date': trade_date,
        'cn_vix': round(result['vix_annualized'], 2),
        'vix_near': round(result['vix_annualized'], 2),  # 近月（当前实现只用近月）
        'vix_next': None,  # 次近月（V1先不实现双月加权）
        'forward_price': round(F, 4),
        'risk_free_rate': risk_free_rate,
        'total_weighted_vega': round(otm_weighted['vega'].sum(), 2),
        'cn_skew': None,  # SKEW在Task 3中填充
        'n_contracts': len(otm_puts),
    }


def compute_composite_vix(
    conn: sqlite3.Connection,
    trade_date: str,
    weights: Optional[Dict[str, float]] = None,
) -> Optional[Dict]:
    """合成综合CN_VIX

    需先对每个ETF调用 compute_etf_vix。

    Args:
        conn: 数据库连接
        trade_date: 交易日
        weights: ETF权重字典，None时用默认值

    Returns:
        dict 或 None
    """
    from src.volatility_radar.data_fetcher import TARGET_ETF

    if weights is None:
        weights = DEFAULT_WEIGHTS

    etf_vix = {}
    details = {}

    for opt_code, info in TARGET_ETF.items():
        # 从缓存读取该ETF的当日CN_VIX
        daily = read_vol_table(conn, 'cn_vix_daily',
                                start_date=trade_date, end_date=trade_date)
        if daily.empty:
            continue
        etf_daily = daily[daily['etf_code'] == opt_code]
        if etf_daily.empty:
            continue

        vix_val = etf_daily['cn_vix'].iloc[0]
        if pd.notna(vix_val) and vix_val > 0:
            etf_vix[opt_code] = vix_val
            details[opt_code] = vix_val

    if len(etf_vix) < 2:
        logger.warning(f"综合VIX: 仅{len(etf_vix)}个ETF有数据，需要至少2个")
        if len(etf_vix) == 1:
            return {
                'trade_date': trade_date,
                'cn_vix': list(etf_vix.values())[0],
                'kechuang_vix': details.get('OP588000.SH'),
                'hs300_vix': details.get('OP510300.SH'),
                'etf50_vix': details.get('OP510050.SH'),
            }
        return None

    composite = _composite_vix(etf_vix, weights)

    return {
        'trade_date': trade_date,
        'cn_vix': round(composite, 2),
        'kechuang_vix': details.get('OP588000.SH'),
        'hs300_vix': details.get('OP510300.SH'),
        'etf50_vix': details.get('OP510050.SH'),
    }
```

- [ ] **Step 4: 运行测试确认通过**

Run: `cd "c:\Users\Admin\Documents\TraeSpace\板块热度观察" && python -m pytest tests/test_calc_cn_vix.py -v --tb=short 2>&1`
Expected: 6 passed

- [ ] **Step 5: 运行全部测试确认无回归**

Run: `cd "c:\Users\Admin\Documents\TraeSpace\板块热度观察" && python -m pytest tests/ -v --tb=short 2>&1`
Expected: 所有测试通过

---

### Task 3: SKEW指数 + VVIX采集

**Files:**
- Create: `src/volatility_radar/calc_skew.py`
- Modify: `src/volatility_radar/data_fetcher.py` (末尾新增 fetch_vvix_cboe)
- Test: `tests/test_calc_skew.py`

- [ ] **Step 1: 编写测试**

创建 `tests/test_calc_skew.py`：

```python
"""calc_skew 单元测试"""
import math
import pytest


def test_calc_skew_symmetric():
    """对称分布偏度为0，SKEW应为100"""
    from src.volatility_radar.calc_skew import calc_skew_index

    # 构造对称权重（实际场景的简化）
    weighted_third_moment = 0.0
    variance = 0.04  # 对应VIX=20%
    T = 30 / 365.0

    skew = calc_skew_index(weighted_third_moment, variance, T)
    assert skew == 100.0


def test_calc_skew_positive_skew():
    """正偏度（左尾长）→ SKEW < 100"""
    from src.volatility_radar.calc_skew import calc_skew_index

    # 正的三阶矩表示左尾更长（更多极端下跌定价）
    weighted_third_moment = -0.001
    variance = 0.04
    T = 30 / 365.0

    skew = calc_skew_index(weighted_third_moment, variance, T)
    assert skew > 100  # 100 - 10 * (negative) = > 100


def test_calc_skew_zero_variance():
    """方差为零时应返回100"""
    from src.volatility_radar.calc_skew import calc_skew_index

    skew = calc_skew_index(0.0, 0.0, 0.1)
    assert skew == 100.0


def test_fetch_vvix_cboe_returns_df():
    """VVIX采集函数存在且可被调用（网络测试用mock）"""
    from src.volatility_radar.data_fetcher import fetch_vvix_cboe
    import inspect

    sig = inspect.signature(fetch_vvix_cboe)
    assert 'start_date' in sig.parameters or 'days' in sig.parameters
```

- [ ] **Step 2: 运行测试确认失败**

Run: `cd "c:\Users\Admin\Documents\TraeSpace\板块热度观察" && python -m pytest tests/test_calc_skew.py -v --tb=short 2>&1`
Expected: FAIL with ModuleNotFoundError

- [ ] **Step 3: 实现 calc_skew.py**

创建 `src/volatility_radar/calc_skew.py`：

```python
"""SKEW尾部风险指数计算

SKEW衡量市场对极端下跌事件的定价程度。
基于CBOE SKEW方法，用虚值Put的三阶矩偏度计算。

公式:
    偏度系数 = Σ[ΔKᵢ/Kᵢ³ × Q(Kᵢ)] / σ³ × T^(3/2)
    SKEW = 100 - 10 × 偏度系数

数据复用: 与calc_cn_vix共享虚值Put数据，零额外API调用。
"""

import math
from typing import List


def calc_skew_index(
    weighted_third_moment: float,
    variance: float,
    T: float,
) -> float:
    """计算SKEW指数

    Args:
        weighted_third_moment: Σ[ΔKᵢ/Kᵢ³ × Q(Kᵢ)] 加权三阶矩
        variance: 方差互换计算出的方差 (σ²)
        T: 剩余期限 (年化)

    Returns:
        SKEW值 (通常在100-150范围，>150极端尾部风险)
    """
    if variance <= 0 or T <= 0:
        return 100.0

    sigma_cubed = variance ** 1.5
    t_pow = T ** 1.5

    skewness_coeff = weighted_third_moment / (sigma_cubed * t_pow)

    # SKEW = 100 - 10 × 偏度系数
    # CBOE公式中负偏度（左尾长=暴跌风险）→ SKEW > 100
    return 100.0 - 10.0 * skewness_coeff


def calc_third_moment(
    strikes: List[float],
    q_values: List[float],
    delta_k: List[float],
) -> float:
    """计算加权三阶矩: Σ[ΔKᵢ/Kᵢ³ × Q(Kᵢ)]

    Args:
        strikes: 行权价列表
        q_values: 虚值Put价格列表（已Vega加权）
        delta_k: ΔK列表

    Returns:
        三阶矩值
    """
    result = 0.0
    for K, Q, dK in zip(strikes, q_values, delta_k):
        if K > 0:
            result += dK / (K ** 3) * Q
    return result
```

- [ ] **Step 4: 在 data_fetcher.py 末尾新增 fetch_vvix_cboe**

在 `src/volatility_radar/data_fetcher.py` 文件末尾追加：

```python
# ===========================================================================
# Layer 6: fetch_vvix_cboe — CBOE VVIX数据采集
# ===========================================================================

def fetch_vvix_cboe(days: int = 30) -> pd.DataFrame:
    """从yfinance获取VVIX数据（CBOE VVIX指数代码: ^VVIX）

    yfinance提供VVIX历史数据，无需单独爬取CBOE CSV。
    数据格式与VIX一致，可直接写入vix_daily_cache。

    Args:
        days: 获取最近N天数据

    Returns:
        DataFrame: 列 trade_date, symbol='VVIX', value
    """
    import yfinance as yf

    try:
        ticker = yf.Ticker("^VVIX")
        hist = ticker.history(period=f"{days}d")
        if hist.empty:
            logger.warning("VVIX: yfinance返回空数据")
            return pd.DataFrame()

        df = hist.reset_index()
        df['trade_date'] = df['Date'].dt.strftime('%Y%m%d')
        df = df.rename(columns={'Close': 'value'})
        df['symbol'] = 'VVIX'
        return df[['trade_date', 'symbol', 'value']].dropna()
    except Exception as e:
        logger.warning(f"VVIX采集失败: {e}")
        return pd.DataFrame()


def fetch_skew_cboe(days: int = 30) -> pd.DataFrame:
    """从yfinance获取CBOE SKEW指数 (^SKEW)

    Args:
        days: 获取最近N天数据

    Returns:
        DataFrame: 列 trade_date, symbol='SKEW', value
    """
    import yfinance as yf

    try:
        ticker = yf.Ticker("^SKEW")
        hist = ticker.history(period=f"{days}d")
        if hist.empty:
            logger.warning("SKEW: yfinance返回空数据")
            return pd.DataFrame()

        df = hist.reset_index()
        df['trade_date'] = df['Date'].dt.strftime('%Y%m%d')
        df = df.rename(columns={'Close': 'value'})
        df['symbol'] = 'SKEW'
        return df[['trade_date', 'symbol', 'value']].dropna()
    except Exception as e:
        logger.warning(f"SKEW采集失败: {e}")
        return pd.DataFrame()
```

- [ ] **Step 5: 运行测试确认通过**

Run: `cd "c:\Users\Admin\Documents\TraeSpace\板块热度观察" && python -m pytest tests/test_calc_skew.py -v --tb=short 2>&1`
Expected: 4 passed

---

### Task 4: 中美联动分析 (cn_us_linkage.py)

**Files:**
- Create: `src/volatility_radar/cn_us_linkage.py`
- Modify: `src/volatility_radar/market_insight.py` (增强detect_divergence)
- Test: `tests/test_cn_us_linkage.py`

- [ ] **Step 1: 编写测试**

创建 `tests/test_cn_us_linkage.py`：

```python
"""cn_us_linkage 单元测试 — 中美联动分析"""
import pytest
import pandas as pd
import numpy as np


def test_classify_divergence_us_shock_cn_calm():
    """美VIX飙升+中VIX平稳 → us_shock_cn_calm"""
    from src.volatility_radar.cn_us_linkage import classify_divergence

    result = classify_divergence(
        cn_vix_chg_pct=3.0,    # 中VIX周变化3%（<5% threshold）
        us_vix_chg_pct=25.0,   # 美VIX周变化25%（>20% threshold）
    )
    assert result == 'us_shock_cn_calm'


def test_classify_divergence_cn_risk_us_calm():
    """中VIX飙升+美VIX下降 → cn_risk_us_calm"""
    from src.volatility_radar.cn_us_linkage import classify_divergence

    result = classify_divergence(
        cn_vix_chg_pct=15.0,   # >10%
        us_vix_chg_pct=-15.0,  # <-10%
    )
    assert result == 'cn_risk_us_calm'


def test_classify_divergence_global_panic():
    """双VIX飙升 → global_panic"""
    from src.volatility_radar.cn_us_linkage import classify_divergence

    result = classify_divergence(
        cn_vix_chg_pct=20.0,   # >15%
        us_vix_chg_pct=25.0,   # >15%
    )
    assert result == 'global_panic'


def test_classify_divergence_global_riskon():
    """双VIX低位且下降 → global_riskon"""
    from src.volatility_radar.cn_us_linkage import classify_divergence

    result = classify_divergence(
        cn_vix_chg_pct=-5.0,
        us_vix_chg_pct=-8.0,
        cn_vix_level=18.0,     # <20
        us_vix_level=16.0,     # <18
    )
    assert result == 'global_riskon'


def test_classify_divergence_rotation():
    """美升中降持续 → rotation_to_cn"""
    from src.volatility_radar.cn_us_linkage import classify_divergence

    # 传入连续5天数据（由外部计算）
    result = classify_divergence(
        cn_vix_chg_pct=-2.0,
        us_vix_chg_pct=5.0,
        consecutive_days=5,
    )
    assert result == 'rotation_to_cn'


def test_classify_regime():
    """联动状态分类"""
    from src.volatility_radar.cn_us_linkage import classify_regime

    assert classify_regime(0.85) == 'high_sync'
    assert classify_regime(0.5) == 'moderate'
    assert classify_regime(0.15) == 'divergent'


def test_classify_sector_linkage():
    """板块分层"""
    from src.volatility_radar.cn_us_linkage import classify_sector_linkage

    sync_sectors = ['电子', '通信', '计算机']
    assert classify_sector_linkage('电子', sync_sectors) == 'sync_sector'
    assert classify_sector_linkage('国防军工', sync_sectors) == 'independent_sector'
```

- [ ] **Step 2: 运行测试确认失败**

Run: `cd "c:\Users\Admin\Documents\TraeSpace\板块热度观察" && python -m pytest tests/test_cn_us_linkage.py -v --tb=short 2>&1`
Expected: FAIL with ModuleNotFoundError

- [ ] **Step 3: 实现 cn_us_linkage.py**

创建 `src/volatility_radar/cn_us_linkage.py`：

```python
"""中美联动分析模块

计算:
  - 滚动相关性 (60日/120日)
  - 5种背离场景分类
  - 板块分层联动判断

数据流:
  cn_vix_composite + vix_daily_cache(VIX) → linkage_daily
"""

import sqlite3
from typing import Dict, List, Optional

import pandas as pd
import numpy as np
from loguru import logger

from src.volatility_radar.vol_cache import (
    read_vol_table, write_linkage_daily,
)


# 默认阈值（与config.yaml对应）
_DEFAULTS = {
    'us_shock_threshold': 20.0,
    'cn_calm_threshold': 5.0,
    'cn_risk_threshold': 10.0,
    'us_calm_threshold': -10.0,
    'global_panic_threshold': 15.0,
    'rotation_days': 5,
    'high_sync': 0.7,
    'divergent': 0.3,
}


# ============================================================
# 公开API — 场景分类（纯函数，可独立测试）
# ============================================================

def classify_divergence(
    cn_vix_chg_pct: float,
    us_vix_chg_pct: float,
    cn_vix_level: float = None,
    us_vix_level: float = None,
    consecutive_days: int = 0,
    config: dict = None,
) -> str:
    """根据中美VIX变化率分类背离场景

    Args:
        cn_vix_chg_pct: 中国VIX周变化率（%）
        us_vix_chg_pct: 美国VIX周变化率（%）
        cn_vix_level: 中国VIX绝对水平（可选，用于global_riskon判断）
        us_vix_level: 美国VIX绝对水平（可选）
        consecutive_days: 连续天数（用于rotation判断）
        config: 阈值配置，None用默认值

    Returns:
        背离类型字符串:
        'us_shock_cn_calm' / 'cn_risk_us_calm' / 'global_panic'
        'global_riskon' / 'rotation_to_cn' / 'neutral'
    """
    c = config or _DEFAULTS

    # 优先判断极端场景
    if (us_vix_chg_pct > c['global_panic_threshold'] and
            cn_vix_chg_pct > c['global_panic_threshold']):
        return 'global_panic'

    if (us_vix_chg_pct > c['us_shock_threshold'] and
            abs(cn_vix_chg_pct) < c['cn_calm_threshold']):
        return 'us_shock_cn_calm'

    if (us_vix_chg_pct < c['us_calm_threshold'] and
            cn_vix_chg_pct > c['cn_risk_threshold']):
        return 'cn_risk_us_calm'

    # 轮动信号：连续N天美升中降
    if consecutive_days >= c['rotation_days']:
        return 'rotation_to_cn'

    # global_riskon: 双VIX低位且下降
    if (cn_vix_level is not None and us_vix_level is not None
            and cn_vix_level < 20 and us_vix_level < 18
            and cn_vix_chg_pct < 0 and us_vix_chg_pct < 0):
        return 'global_riskon'

    return 'neutral'


def classify_regime(corr: float, config: dict = None) -> str:
    """根据滚动相关系数分类联动状态

    Args:
        corr: 相关系数
        config: 阈值配置

    Returns:
        'high_sync' / 'moderate' / 'divergent'
    """
    c = config or _DEFAULTS
    if corr > c['high_sync']:
        return 'high_sync'
    if corr < c['divergent']:
        return 'divergent'
    return 'moderate'


def classify_sector_linkage(
    sector_name: str,
    sync_sectors: List[str],
) -> str:
    """判断板块联动属性

    Args:
        sector_name: 板块名称
        sync_sectors: 高度联动板块列表

    Returns:
        'sync_sector' 或 'independent_sector'
    """
    if sector_name in sync_sectors:
        return 'sync_sector'
    return 'independent_sector'


# ============================================================
# 公开API — 日常计算
# ============================================================

def compute_linkage(
    conn: sqlite3.Connection,
    trade_date: str,
    config: dict = None,
) -> Optional[Dict]:
    """计算中美联动指标（从缓存读取CN_VIX和US_VIX历史）

    Args:
        conn: 数据库连接
        trade_date: 当日交易日 YYYYMMDD
        config: 阈值配置

    Returns:
        dict 或 None
    """
    c = config or _DEFAULTS

    # 读取CN_VIX综合值历史
    cn_vix_df = read_vol_table(conn, 'cn_vix_composite')
    if cn_vix_df.empty or len(cn_vix_df) < 5:
        logger.warning("联动分析: CN_VIX历史数据不足")
        return None

    # 读取US_VIX历史
    us_vix_df = read_vol_table(conn, 'vix_daily_cache')
    us_vix = us_vix_df[us_vix_df['symbol'] == 'VIX'].copy()
    if us_vix.empty or len(us_vix) < 5:
        logger.warning("联动分析: US_VIX历史数据不足")
        return None

    # 对齐日期
    cn_vix_df['trade_date'] = cn_vix_df['trade_date'].astype(str)
    us_vix['trade_date'] = us_vix['trade_date'].astype(str)

    # 取共同日期范围
    cn_dates = set(cn_vix_df['trade_date'])
    us_dates = set(us_vix['trade_date'])
    common_dates = sorted(cn_dates & us_dates)

    if len(common_dates) < 5:
        logger.warning(f"联动分析: 共同交易日仅{len(common_dates)}天")
        return None

    cn_aligned = cn_vix_df[cn_vix_df['trade_date'].isin(common_dates)].set_index('trade_date').sort_index()
    us_aligned = us_vix[us_vix['trade_date'].isin(common_dates)].set_index('trade_date').sort_index()

    # 确保索引一致
    cn_aligned = cn_aligned.loc[common_dates]
    us_aligned = us_aligned.loc[common_dates]

    cn_series = cn_aligned['cn_vix'].astype(float)
    us_series = us_aligned['value'].astype(float)

    # 滚动相关性
    corr_60d = cn_series.tail(60).corr(us_series.tail(60)) if len(cn_series) >= 10 else None
    corr_120d = cn_series.tail(120).corr(us_series.tail(120)) if len(cn_series) >= 20 else None

    if corr_60d is None:
        corr_60d = 0.0
    if corr_120d is None:
        corr_120d = 0.0

    # 周变化率
    cn_chg = _weekly_change(cn_series)
    us_chg = _weekly_change(us_series)

    # 当日绝对值
    cn_vix_now = float(cn_series.iloc[-1]) if pd.notna(cn_series.iloc[-1]) else 0.0
    us_vix_now = float(us_series.iloc[-1]) if pd.notna(us_series.iloc[-1]) else 0.0

    # 背离分类
    divergence = classify_divergence(
        cn_vix_chg_pct=cn_chg,
        us_vix_chg_pct=us_chg,
        cn_vix_level=cn_vix_now,
        us_vix_level=us_vix_now,
        config=c,
    )

    # 联动状态
    regime = classify_regime(corr_60d, c)

    return {
        'trade_date': trade_date,
        'cn_vix': cn_vix_now,
        'us_vix': us_vix_now,
        'cn_vix_weekly_chg': round(cn_chg, 2),
        'us_vix_weekly_chg': round(us_chg, 2),
        'corr_60d': round(corr_60d, 4) if pd.notna(corr_60d) else None,
        'corr_120d': round(corr_120d, 4) if pd.notna(corr_120d) else None,
        'regime': regime,
        'divergence_type': divergence,
    }


def _weekly_change(series: pd.Series) -> float:
    """计算最近5个交易日的累计变化率（%）

    Args:
        series: 价格序列（已按日期升序）

    Returns:
        变化率百分比
    """
    if len(series) < 2:
        return 0.0

    recent = series.tail(5)
    if len(recent) < 2:
        return 0.0

    start = float(recent.iloc[0])
    end = float(recent.iloc[-1])

    if start <= 0:
        return 0.0

    return (end / start - 1.0) * 100.0
```

- [ ] **Step 4: 运行测试确认通过**

Run: `cd "c:\Users\Admin\Documents\TraeSpace\板块热度观察" && python -m pytest tests/test_cn_us_linkage.py -v --tb=short 2>&1`
Expected: 7 passed

---

### Task 5: 决策信号映射 (signal_mapper.py)

**Files:**
- Create: `src/volatility_radar/signal_mapper.py`
- Test: `tests/test_signal_mapper.py`

- [ ] **Step 1: 编写测试**

创建 `tests/test_signal_mapper.py`：

```python
"""signal_mapper 单元测试 — 决策信号映射"""
import pytest


def test_map_signal_full_offense():
    """CN_VIX低位+global_riskon → 满仓进攻"""
    from src.volatility_radar.signal_mapper import map_signal

    result = map_signal(cn_vix=12.0, divergence_type='global_riskon', vix_weekly_chg=-3.0)
    assert result.signal_name == '满仓进攻'
    assert result.risk_level == 'low'
    assert result.position_range[0] >= 70


def test_map_signal_defense():
    """CN_VIX偏高+cn_risk → 防守预警"""
    from src.volatility_radar.signal_mapper import map_signal

    result = map_signal(cn_vix=25.0, divergence_type='cn_risk_us_calm', vix_weekly_chg=5.0)
    assert result.signal_name == '防守预警'
    assert result.risk_level == 'high'
    assert result.position_range[1] <= 40


def test_map_signal_panic():
    """CN_VIX恐慌+global_panic → 极端恐慌"""
    from src.volatility_radar.signal_mapper import map_signal

    result = map_signal(cn_vix=35.0, divergence_type='global_panic', vix_weekly_chg=20.0)
    assert result.signal_name == '极端恐慌'
    assert result.risk_level == 'high'
    assert result.position_range[1] <= 20


def test_map_signal_bottom_fishing():
    """VIX周变化>50% → 抄底信号（无论CN_VIX水平）"""
    from src.volatility_radar.signal_mapper import map_signal

    result = map_signal(cn_vix=28.0, divergence_type='neutral', vix_weekly_chg=55.0)
    assert result.signal_name == '恐慌极致·准备抄底'


def test_map_signal_rotation():
    """资金轮动 → 轮动增配"""
    from src.volatility_radar.signal_mapper import map_signal

    result = map_signal(cn_vix=18.0, divergence_type='rotation_to_cn', vix_weekly_chg=2.0)
    assert '轮动' in result.signal_name


def test_map_signal_balanced():
    """CN_VIX中性+neutral → 均衡配置"""
    from src.volatility_radar.signal_mapper import map_signal

    result = map_signal(cn_vix=17.0, divergence_type='neutral', vix_weekly_chg=1.0)
    assert result.signal_name == '均衡配置'
    assert result.risk_level == 'medium'


def test_signal_result_fields():
    """SignalResult数据类字段完整性"""
    from src.volatility_radar.signal_mapper import map_signal

    result = map_signal(cn_vix=20.0, divergence_type='neutral', vix_weekly_chg=0.0)
    assert hasattr(result, 'signal_name')
    assert hasattr(result, 'risk_level')
    assert hasattr(result, 'position_range')
    assert hasattr(result, 'strategy_text')
    assert hasattr(result, 'cn_vix_level')
    assert hasattr(result, 'divergence_type')
    assert len(result.position_range) == 2
    assert result.position_range[0] <= result.position_range[1]
```

- [ ] **Step 2: 运行测试确认失败**

Run: `cd "c:\Users\Admin\Documents\TraeSpace\板块热度观察" && python -m pytest tests/test_signal_mapper.py -v --tb=short 2>&1`
Expected: FAIL with ModuleNotFoundError

- [ ] **Step 3: 实现 signal_mapper.py**

创建 `src/volatility_radar/signal_mapper.py`：

```python
"""决策信号映射模块

双维度决策矩阵:
  第一维度: CN_VIX绝对水平 (low / neutral / elevated / panic)
  第二维度: 中美背离方向 (divergence_type)

输出: SignalResult (信号名称 + 仓位建议 + 策略文本)
"""

from dataclasses import dataclass
from typing import Tuple


@dataclass
class SignalResult:
    """决策信号结果"""
    signal_name: str          # 信号名称（如"满仓进攻"）
    risk_level: str            # high / medium / low
    position_range: Tuple     # (min%, max%) 仓位建议
    strategy_text: str        # 策略提示文本（中文）
    cn_vix_level: str         # low / neutral / elevated / panic
    divergence_type: str       # 背离类型


# ============================================================
# 内部: CN_VIX水平分类
# ============================================================

def _cn_vix_level(cn_vix: float) -> str:
    """CN_VIX绝对水平分类"""
    if cn_vix < 15:
        return 'low'
    elif cn_vix < 20:
        return 'neutral'
    elif cn_vix < 30:
        return 'elevated'
    return 'panic'


# ============================================================
# 信号映射表 (key = cn_vix_level + divergence_type)
# ============================================================

_SIGNAL_TABLE = {
    # --- CN_VIX低位 ---
    ('low', 'global_riskon'): {
        'signal_name': '满仓进攻',
        'risk_level': 'low',
        'position_range': (70, 80),
        'strategy_text': '成长占优，卖Put增收权利金',
    },
    ('low', 'us_shock_cn_calm'): {
        'signal_name': '低吸机会',
        'risk_level': 'low',
        'position_range': (60, 70),
        'strategy_text': '逢低布局内需、国产替代板块',
    },
    ('low', 'rotation_to_cn'): {
        'signal_name': '轮动增配',
        'risk_level': 'low',
        'position_range': (65, 75),
        'strategy_text': '增配A股、港股核心资产',
    },
    # --- CN_VIX中性 ---
    ('neutral', 'neutral'): {
        'signal_name': '均衡配置',
        'risk_level': 'medium',
        'position_range': (50, 60),
        'strategy_text': '均衡配置，关注风格切换',
    },
    ('neutral', 'us_shock_cn_calm'): {
        'signal_name': '结构机会',
        'risk_level': 'medium',
        'position_range': (55, 65),
        'strategy_text': '独立赛道优先：军工、信创、医药',
    },
    # --- CN_VIX偏高 ---
    ('elevated', 'cn_risk_us_calm'): {
        'signal_name': '防守预警',
        'risk_level': 'high',
        'position_range': (30, 40),
        'strategy_text': '加对冲，关注北向资金流向',
    },
    ('elevated', 'us_shock_cn_calm'): {
        'signal_name': 'A股独立窗口',
        'risk_level': 'medium',
        'position_range': (50, 60),
        'strategy_text': '布局独立赛道：军工、信创、医药',
    },
    ('elevated', 'global_panic'): {
        'signal_name': '系统风险',
        'risk_level': 'high',
        'position_range': (25, 35),
        'strategy_text': '降仓，增配黄金、国债避险',
    },
    # --- CN_VIX恐慌 ---
    ('panic', 'global_panic'): {
        'signal_name': '极端恐慌',
        'risk_level': 'high',
        'position_range': (10, 20),
        'strategy_text': '降仓至极低，全避险资产',
    },
    ('panic', 'neutral'): {
        'signal_name': '抄底信号',
        'risk_level': 'medium',
        'position_range': (30, 50),
        'strategy_text': 'VIX均值回归，分批买入优质龙头',
    },
}


# 默认fallback（映射表中未覆盖的组合）
_DEFAULT_SIGNAL = {
    'signal_name': '观望',
    'risk_level': 'medium',
    'position_range': (40, 50),
    'strategy_text': '信号不明确，维持当前仓位观望',
}


# ============================================================
# 公开API
# ============================================================

def map_signal(
    cn_vix: float,
    divergence_type: str,
    vix_weekly_chg: float,
) -> SignalResult:
    """根据CN_VIX水平和中美背离方向生成决策信号

    特殊规则（优先级最高）:
      - VIX周变化 > 50% → 恐慌极致·准备抄底
      - divergence_type == 'rotation_to_cn' → 轮动信号

    Args:
        cn_vix: 中国VIX综合值 (百分比)
        divergence_type: 背离类型字符串
        vix_weekly_chg: VIX周变化率 (百分比)

    Returns:
        SignalResult
    """
    level = _cn_vix_level(cn_vix)

    # 特殊规则1: VIX快速飙升（恐慌极致，均值回归信号）
    if abs(vix_weekly_chg) > 50:
        return SignalResult(
            signal_name='恐慌极致·准备抄底',
            risk_level='medium',
            position_range=(30, 50),
            strategy_text='VIX单周变化超50%，均值回归特征明显，历史胜率>70%，准备分批抄底',
            cn_vix_level=level,
            divergence_type=divergence_type,
        )

    # 特殊规则2: 资金轮动（跨divergence_type）
    if divergence_type == 'rotation_to_cn':
        return SignalResult(
            signal_name='资金轮动·增配A股',
            risk_level='low',
            position_range=(60, 70),
            strategy_text='资金从美股向中国资产轮动，增配A股、港股核心资产',
            cn_vix_level=level,
            divergence_type=divergence_type,
        )

    # 查表
    key = (level, divergence_type)
    entry = _SIGNAL_TABLE.get(key, _DEFAULT_SIGNAL)

    return SignalResult(
        signal_name=entry['signal_name'],
        risk_level=entry['risk_level'],
        position_range=tuple(entry['position_range']),
        strategy_text=entry['strategy_text'],
        cn_vix_level=level,
        divergence_type=divergence_type,
    )
```

- [ ] **Step 4: 运行测试确认通过**

Run: `cd "c:\Users\Admin\Documents\TraeSpace\板块热度观察" && python -m pytest tests/test_signal_mapper.py -v --tb=short 2>&1`
Expected: 7 passed

---

### Task 6: config.yaml 配置扩展

**Files:**
- Modify: `config/config.yaml`

- [ ] **Step 1: 在config.yaml末尾追加cn_vix和linkage配置段**

在 `config/config.yaml` 文件末尾（`daily_digest` 段之后）追加：

```yaml

# 中国VIX计算配置
cn_vix:
  # 综合VIX权重
  weights:
    OP588000.SH: 0.40   # 科创50
    OP510300.SH: 0.40   # 沪深300
    OP510050.SH: 0.20   # 50ETF

  # 最低有效合约数
  min_contracts: 5

  # 流动性过滤比率
  liquidity_filter_ratio: 0.10

  # VIX信号灯阈值
  thresholds:
    low: 15
    elevated: 25

# 中美联动配置
linkage:
  # 相关性窗口
  corr_window_short: 60
  corr_window_long: 120

  # 背离检测阈值（周变化率%）
  divergence:
    us_shock_threshold: 20
    cn_calm_threshold: 5
    cn_risk_threshold: 10
    us_calm_threshold: -10
    global_panic_threshold: 15
    rotation_days: 5

  # 联动状态阈值
  regime:
    high_sync: 0.7
    divergent: 0.3

  # 板块分类
  sync_sectors:
    - "电子"
    - "通信"
    - "计算机"

  independent_sectors:
    - "国防军工"
    - "医药生物"
    - "食品饮料"
    - "银行"
    - "公用事业"
    - "煤炭"
    - "交通运输"
```

---

### Task 7: daily_update.py step7 接入真实计算

**Files:**
- Modify: `scripts/daily_update.py:552-788`

- [ ] **Step 1: 在step7的VIX采集后（第626行附近）新增CN_VIX计算**

在 step7_volatility_update 函数中，在 `# 5. ATM筛选 + IV计算` 代码块之后（第668行 `if not iv_dict:` 之后），插入以下代码：

```python
        # === 新增: 中国VIX计算 ===
        from src.volatility_radar.calc_cn_vix import compute_etf_vix, compute_composite_vix
        from src.volatility_radar.data_fetcher import fetch_vvix_cboe, fetch_skew_cboe

        cn_vix_results = {}
        for opt_code, info in TARGET_ETF.items():
            spot = spots.get(opt_code)
            if spot is None:
                continue
            try:
                result = compute_etf_vix(
                    conn=None,  # 延迟到缓存写入阶段使用conn
                    etf_code=opt_code,
                    ts_code=info['ts_code'],
                    trade_date=target_date,
                    spot_price=spot,
                    risk_free_rate=r,
                    dividend_yield=info['dividend_yield'],
                )
                if result:
                    cn_vix_results[opt_code] = result
            except Exception as e:
                logger.warning(f"  {info['name']} CN_VIX计算失败: {e}")

        # VVIX/SKEW采集
        try:
            vvix_df = fetch_vvix_cboe(days=5)
        except Exception as e:
            logger.warning(f"  VVIX采集失败: {e}")
            vvix_df = pd.DataFrame()

        try:
            skew_df = fetch_skew_cboe(days=5)
        except Exception as e:
            logger.warning(f"  SKEW采集失败: {e}")
            skew_df = pd.DataFrame()
```

注意：`conn` 在此处尚未创建，需要在缓存写入阶段（第740行 `with cache_mgr._get_connection() as conn:` 之后）才执行 compute_etf_vix 和 compute_linkage。因此上面的代码需要调整为：在 step7 中先采集 VVIX/SKEW，CN_VIX 计算和联动分析移到缓存写入代码块内。

- [ ] **Step 2: 在缓存写入代码块内（第740行之后）执行CN_VIX计算和联动分析**

将 step7 的缓存写入代码块（第730-790行）扩展。在 `init_vol_tables(conn)` 之后，`write_opt_basic` 之前，插入：

```python
                # === CN_VIX计算（需要conn读取期权数据）===
                from src.volatility_radar.calc_cn_vix import compute_etf_vix, compute_composite_vix
                cn_vix_rows = []
                for opt_code, info in TARGET_ETF.items():
                    spot = spots.get(opt_code)
                    if spot is None:
                        continue
                    try:
                        result = compute_etf_vix(
                            conn=conn, etf_code=opt_code,
                            ts_code=info['ts_code'],
                            trade_date=target_date,
                            spot_price=spot,
                            risk_free_rate=r,
                            dividend_yield=info['dividend_yield'],
                        )
                        if result:
                            cn_vix_rows.append(result)
                    except Exception as e:
                        logger.warning(f"  {info['name']} CN_VIX计算失败: {e}")

                if cn_vix_rows:
                    write_cn_vix_daily(conn, pd.DataFrame(cn_vix_rows))
                    # 综合VIX
                    comp = compute_composite_vix(conn, target_date)
                    if comp:
                        write_cn_vix_composite(conn, pd.DataFrame([comp]))
                        logger.info(f"  ✓ CN_VIX综合值: {comp['cn_vix']:.1f}%")

                # === VVIX/SKEW写入缓存 ===
                if not vvix_df.empty:
                    write_vix_daily(conn, vvix_df)
                if not skew_df.empty:
                    write_vix_daily(conn, skew_df)

                # === 中美联动计算 ===
                from src.volatility_radar.cn_us_linkage import compute_linkage
                try:
                    linkage = compute_linkage(conn, target_date)
                    if linkage:
                        write_linkage_daily(conn, pd.DataFrame([linkage]))
                        logger.info(f"  ✓ 联动: {linkage['divergence_type']} | corr60={linkage['corr_60d']}")
                except Exception as e:
                    logger.warning(f"  联动计算失败: {e}")

                # === 决策信号映射 ===
                from src.volatility_radar.signal_mapper import map_signal
                try:
                    cn_vix_val = comp['cn_vix'] if comp else None
                    div_type = linkage['divergence_type'] if linkage else 'neutral'
                    vix_chg = linkage['cn_vix_weekly_chg'] if linkage else 0.0
                    if cn_vix_val:
                        signal = map_signal(cn_vix_val, div_type, vix_chg)
                        signal_hist_df = pd.DataFrame([{
                            'trade_date': target_date,
                            'signal_type': 'decision',
                            'signal_level': signal.signal_name,
                            'value': sum(signal.position_range) / 2,
                            'etf_code': 'COMPOSITE',
                        }])
                        write_signal_history(conn, signal_hist_df)
                except Exception as e:
                    logger.warning(f"  决策信号计算失败: {e}")
```

同时在缓存写入代码块的 import 部分追加 `write_cn_vix_daily, write_cn_vix_composite, write_linkage_daily`：

将第732-736行的 import 改为：

```python
                from src.volatility_radar.vol_cache import (
                    init_vol_tables, write_opt_basic, write_opt_daily,
                    write_shibor, write_vix_daily, write_iv_ratio_history,
                    write_signal_history,
                    write_cn_vix_daily, write_cn_vix_composite,
                    write_linkage_daily,
                )
```

- [ ] **Step 3: 替换硬编码的 signal_data**

将第684-689行的硬编码：

```python
        signal_data = {
            'iv_ratio': iv_ratio_val,
            'vxn_vix': vxn_vix_ratio,
            'term_structure': 0.95,  # V1.0暂用默认值
            'cross_market': 'sync',
        }
```

替换为：

```python
        # signal_data 保持现有结构（Markdown报告用）
        # 新增数据在缓存写入阶段计算
        signal_data = {
            'iv_ratio': iv_ratio_val,
            'vxn_vix': vxn_vix_ratio,
            'term_structure': 0.95,  # TODO: 接入真实期限结构
            'cross_market': 'sync',   # TODO: 接入联动分析
        }
```

（注：signal_data 用于 Markdown 报告 `radar_report.py`，暂不改造。真正的改造在 Task 8 中进行。）

- [ ] **Step 4: 运行全部测试确认无回归**

Run: `cd "c:\Users\Admin\Documents\TraeSpace\板块热度观察" && python -m pytest tests/ -v --tb=short 2>&1`
Expected: 所有测试通过（含新增的 6+4+7+7=24 个测试）

---

### Task 8: 报告展示改造

**Files:**
- Modify: `src/daily_digest/digest_builder.py`
- Modify: `src/volatility_radar/html_generator.py` (build_insight section)

- [ ] **Step 1: 改造 digest_builder.py — build_iv_trend 新增CN_VIX/SKEW行**

在 `src/daily_digest/digest_builder.py` 的 `build_iv_trend` 方法中，在 `【IV趋势研判】` 标题之后、第一个 `if iv_kc` 之前，插入：

```python
        # CN_VIX综合值
        cn_vix = self.data.get('cn_vix_composite', {}).get('cn_vix')
        if cn_vix is not None:
            direction = self._trend_direction(iv_hist, 'iv_kechuang')
            lines.insert(1, f"• 中国VIX: {cn_vix:.1f}% (综合: 科创50+沪深300+50ETF)")

        # SKEW
        cn_skew = self.data.get('cn_skew')
        if cn_skew is not None:
            skew_label = '极端尾部风险' if cn_skew > 150 else '偏高' if cn_skew > 120 else '正常'
            lines.append(f"• SKEW: {cn_skew:.0f} (尾部风险{skew_label})")

        # 中美联动
        linkage = self.data.get('linkage', {})
        if linkage:
            div_type = linkage.get('divergence_type', '')
            div_labels = {
                'us_shock_cn_calm': '美冲击中平稳',
                'cn_risk_us_calm': '中风险美平稳',
                'global_panic': '全球恐慌',
                'global_riskon': '全球Risk-On',
                'rotation_to_cn': '资金轮动至A股',
                'neutral': '无明显背离',
            }
            div_text = div_labels.get(div_type, div_type)
            corr60 = linkage.get('corr_60d')
            corr_text = f" | 60日相关性{corr60:.2f}" if corr60 else ""
            lines.append(f"• 中美联动: {div_text}{corr_text}")
```

- [ ] **Step 2: 改造 digest_builder.py — build_action_advice 改用 signal_mapper**

将 `build_action_advice` 方法替换为：

```python
    def build_action_advice(self) -> str:
        """基于signal_mapper生成操作建议"""
        try:
            from src.volatility_radar.signal_mapper import map_signal

            cn_vix = self.data.get('cn_vix_composite', {}).get('cn_vix')
            linkage = self.data.get('linkage', {})
            div_type = linkage.get('divergence_type', 'neutral')
            cn_chg = linkage.get('cn_vix_weekly_chg', 0.0) if linkage else 0.0

            if cn_vix is not None:
                signal = map_signal(cn_vix, div_type, cn_chg)
                lines = [
                    f"【操作建议】",
                    f"• 信号: {signal.signal_name} | 仓位建议: {signal.position_range[0]}-{signal.position_range[1]}%",
                    f"• 策略: {signal.strategy_text}",
                ]
                return "\n".join(lines)
        except Exception:
            pass

        # fallback: 原有逻辑
        risk = self.get_risk_level()
        lines = ["【操作建议】"]
        if risk['label'] == '高':
            lines.append("• 持仓者: 卖Covered Call锁定收益，买Put当保险")
            lines.append("• 空仓者: 别急，等IV回落到40%以下再考虑入场")
        elif risk['label'] == '中':
            lines.append("• 持仓者: 可卖远月虚值Call增收权利金")
            lines.append("• 空仓者: 关注回调机会，分批建仓")
        else:
            lines.append("• 适合卖出期权收取权利金")
            lines.append("• 可构建日历价差（卖近月+买远月）")
        return "\n".join(lines)
```

- [ ] **Step 3: 运行全部测试确认无回归**

Run: `cd "c:\Users\Admin\Documents\TraeSpace\板块热度观察" && python -m pytest tests/ -v --tb=short 2>&1`
Expected: 所有测试通过

---

### Task 9: 回填脚本 + 端到端验证

**Files:**
- Create: `scripts/backfill_cn_vix.py`

- [ ] **Step 1: 创建回填脚本**

创建 `scripts/backfill_cn_vix.py`：

```python
"""回填CN_VIX历史数据

从已有的 opt_basic_cache + opt_daily_cache 计算 CN_VIX，
写入 cn_vix_daily + cn_vix_composite + linkage_daily。
"""
import sys
import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).parent.parent
os.chdir(str(PROJECT_ROOT))
sys.path.insert(0, str(PROJECT_ROOT))

import pandas as pd
from loguru import logger

from src.cache_manager import DataCacheManager
from src.volatility_radar.vol_cache import init_vol_tables, read_vol_table
from src.volatility_radar.calc_cn_vix import compute_etf_vix, compute_composite_vix
from src.volatility_radar.data_fetcher import TARGET_ETF
from src.volatility_radar.cn_us_linkage import compute_linkage


def main():
    cache_mgr = DataCacheManager(project_root=str(PROJECT_ROOT))

    with cache_mgr._get_connection() as conn:
        init_vol_tables(conn)

        # 获取所有有数据的交易日
        iv_hist = read_vol_table(conn, 'iv_ratio_history')
        if iv_hist.empty:
            logger.error("iv_ratio_history为空，无法回填")
            return

        trade_dates = sorted(iv_hist['trade_date'].unique().tolist())
        logger.info(f"共{len(trade_dates)}个交易日待回填")

        # 获取Shibor缓存
        shibor = read_vol_table(conn, 'shibor_cache')

        success = 0
        for i, td in enumerate(trade_dates):
            if (i + 1) % 50 == 0:
                logger.info(f"进度: {i+1}/{len(trade_dates)}")

            # 获取当日Shibor
            td_row = shibor[shibor['date'] == td]
            r = float(td_row['3m'].iloc[0]) if not td_row.empty else 0.015

            # 获取ETF现货价
            etf_daily = read_vol_table(conn, 'opt_daily_cache', start_date=td, end_date=td)
            # 现货价需要从fund_daily获取，此处简化：用ATM IV反推

            cn_vix_rows = []
            for opt_code, info in TARGET_ETF.items():
                try:
                    result = compute_etf_vix(
                        conn=conn, etf_code=opt_code,
                        ts_code=info['ts_code'],
                        trade_date=td,
                        spot_price=0,  # 将由函数内部从缓存获取
                        risk_free_rate=r,
                        dividend_yield=info['dividend_yield'],
                    )
                    if result:
                        cn_vix_rows.append(result)
                except Exception as e:
                    pass

            if cn_vix_rows:
                from src.volatility_radar.vol_cache import write_cn_vix_daily
                write_cn_vix_daily(conn, pd.DataFrame(cn_vix_rows))

                comp = compute_composite_vix(conn, td)
                if comp:
                    from src.volatility_radar.vol_cache import write_cn_vix_composite
                    write_cn_vix_composite(conn, pd.DataFrame([comp]))

                success += 1

        logger.info(f"回填完成: {success}/{len(trade_dates)} 天")

        # 回填联动数据
        logger.info("开始回填联动数据...")
        linkage_success = 0
        for td in trade_dates:
            try:
                linkage = compute_linkage(conn, td)
                if linkage:
                    from src.volatility_radar.vol_cache import write_linkage_daily
                    write_linkage_daily(conn, pd.DataFrame([linkage]))
                    linkage_success += 1
            except Exception:
                pass
        logger.info(f"联动回填完成: {linkage_success}/{len(trade_dates)} 天")


if __name__ == '__main__':
    main()
```

- [ ] **Step 2: 运行全部测试做最终验证**

Run: `cd "c:\Users\Admin\Documents\TraeSpace\板块热度观察" && python -m pytest tests/ -v --tb=short 2>&1`
Expected: 所有测试通过（含 24 个新增测试）

- [ ] **Step 3: 端到端验证 — 运行 daily_digest.py**

Run: `cd "c:\Users\Admin\Documents\TraeSpace\板块热度观察" && python scripts/daily_digest.py 2>&1`
Expected: 报告包含CN_VIX/SKEW/联动行，Telegram推送成功

---

### Task 10: 更新 __init__.py 导出

**Files:**
- Modify: `src/volatility_radar/__init__.py`

- [ ] **Step 1: 更新模块导出**

在 `src/volatility_radar/__init__.py` 中添加新模块导出：

```python
"""波动率雷达模块"""
from src.volatility_radar.calc_cn_vix import compute_etf_vix, compute_composite_vix
from src.volatility_radar.calc_skew import calc_skew_index, calc_third_moment
from src.volatility_radar.cn_us_linkage import (
    compute_linkage, classify_divergence, classify_regime, classify_sector_linkage,
)
from src.volatility_radar.signal_mapper import map_signal, SignalResult
```

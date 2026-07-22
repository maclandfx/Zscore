"""
中美VIX联动分析模块

提供纯函数（classify_divergence, classify_regime, classify_sector_linkage）
和数据库依赖函数（compute_linkage）。

纯函数不依赖数据库，可独立进行单元测试。
数据库函数从 cn_vix_composite 和 vix_daily_cache 读取历史数据，
计算滚动相关系数和周变化率，返回联动分析结果。
"""

from __future__ import annotations

from typing import Dict, List, Optional

import numpy as np
import pandas as pd
from loguru import logger

from volatility_radar.vol_cache import read_vol_table, write_linkage_daily


# ============================================================
# 默认阈值配置
# ============================================================

_DEFAULTS: Dict[str, float] = {
    'us_shock_threshold': 20.0,
    'cn_calm_threshold': 5.0,
    'cn_risk_threshold': 10.0,
    'us_calm_threshold': -10.0,
    'global_panic_threshold': 15.0,
    'rotation_days': 5,
    'high_sync': 0.7,
    'divergent': 0.3,
}


def _merge_config(config: Optional[Dict] = None) -> Dict[str, float]:
    """合并用户配置与默认配置，用户配置优先"""
    merged = _DEFAULTS.copy()
    if config:
        merged.update(config)
    return merged


# ============================================================
# 纯函数：分化类型分类
# ============================================================

def classify_divergence(
    cn_vix_chg_pct: float,
    us_vix_chg_pct: float,
    cn_vix_level: Optional[float] = None,
    us_vix_level: Optional[float] = None,
    consecutive_days: int = 0,
    config: Optional[Dict] = None,
) -> str:
    """根据中美VIX变化率判断分化类型

    判断优先级:
    1. global_panic:      两者变化均 > global_panic_threshold (15%)
    2. us_shock_cn_calm:  美VIX变化 > 20% 且 中VIX绝对变化 < 5%
    3. cn_risk_us_calm:   美VIX变化 < -10% 且 中VIX变化 > 10%
    4. rotation_to_cn:    consecutive_days >= rotation_days (5)
    5. global_riskon:     cn_vix_level < 20 且 us_vix_level < 18 且两者变化均 < 0
    6. neutral:           默认

    Args:
        cn_vix_chg_pct: 中国VIX变化率（百分比）
        us_vix_chg_pct: 美国VIX变化率（百分比）
        cn_vix_level: 中国VIX绝对水平（可选，用于global_riskon判断）
        us_vix_level: 美国VIX绝对水平（可选，用于global_riskon判断）
        consecutive_days: 连续轮动天数（可选，用于rotation_to_cn判断）
        config: 自定义阈值配置（可选）

    Returns:
        str: 分化类型标识
    """
    cfg = _merge_config(config)
    panic_thr = cfg['global_panic_threshold']
    us_shock_thr = cfg['us_shock_threshold']
    cn_calm_thr = cfg['cn_calm_threshold']
    cn_risk_thr = cfg['cn_risk_threshold']
    us_calm_thr = cfg['us_calm_threshold']
    rot_days = int(cfg['rotation_days'])

    # 1. global_panic: 两者变化均 > panic_threshold
    if abs(cn_vix_chg_pct) > panic_thr and abs(us_vix_chg_pct) > panic_thr:
        return 'global_panic'

    # 2. us_shock_cn_calm: 美VIX变化 > 20% 且 中VIX绝对变化 < 5%
    if abs(us_vix_chg_pct) > us_shock_thr and abs(cn_vix_chg_pct) < cn_calm_thr:
        return 'us_shock_cn_calm'

    # 3. cn_risk_us_calm: 美VIX变化 < -10% 且 中VIX变化 > 10%
    if us_vix_chg_pct < us_calm_thr and cn_vix_chg_pct > cn_risk_thr:
        return 'cn_risk_us_calm'

    # 4. rotation_to_cn: 连续轮动天数 >= rotation_days
    if consecutive_days >= rot_days:
        return 'rotation_to_cn'

    # 5. global_riskon: 需要绝对水平数据，且两者变化均 < 0
    if cn_vix_level is not None and us_vix_level is not None:
        if cn_vix_level < 20 and us_vix_level < 18 and cn_vix_chg_pct < 0 and us_vix_chg_pct < 0:
            return 'global_riskon'

    # 6. neutral: 默认
    return 'neutral'


# ============================================================
# 纯函数：联动状态分类
# ============================================================

def classify_regime(
    corr: float,
    config: Optional[Dict] = None,
) -> str:
    """根据相关系数判断联动状态

    Args:
        corr: 相关系数
        config: 自定义阈值配置（可选，支持 'high_sync' 和 'divergent' 键）

    Returns:
        str: 'high_sync' (> 0.7), 'divergent' (< 0.3), 否则 'moderate'
    """
    cfg = _merge_config(config)
    high_sync_thr = cfg['high_sync']
    divergent_thr = cfg['divergent']

    if corr > high_sync_thr:
        return 'high_sync'
    elif corr < divergent_thr:
        return 'divergent'
    else:
        return 'moderate'


# ============================================================
# 纯函数：板块分层分类
# ============================================================

def classify_sector_linkage(
    sector_name: str,
    sync_sectors: List[str],
) -> str:
    """判断板块是否为联动板块

    Args:
        sector_name: 板块名称
        sync_sectors: 联动板块名称列表

    Returns:
        str: 'sync_sector' 或 'independent_sector'
    """
    if sector_name in sync_sectors:
        return 'sync_sector'
    return 'independent_sector'


# ============================================================
# 数据库依赖函数：计算联动
# ============================================================

def _weekly_change(series: pd.Series) -> float:
    """计算最近5个交易日的累计变化率百分比

    Args:
        series: 价格/指数序列（需按日期升序）

    Returns:
        float: 累计变化率百分比，数据不足返回 NaN
    """
    if series is None or len(series) < 5:
        logger.warning("_weekly_change: 数据不足5条，无法计算周变化率")
        return float('nan')

    recent_5 = series.iloc[-5:]
    start_val = recent_5.iloc[0]
    end_val = recent_5.iloc[-1]

    if pd.isna(start_val) or pd.isna(end_val) or start_val == 0:
        logger.warning("_weekly_change: 起始值或终止值无效")
        return float('nan')

    return (end_val - start_val) / start_val * 100.0


def compute_linkage(
    conn,
    trade_date: str,
    config: Optional[Dict] = None,
) -> Optional[Dict]:
    """计算指定交易日期的中美VIX联动数据

    从 cn_vix_composite 和 vix_daily_cache(symbol='VIX') 读取历史数据，
    对齐日期后计算 60 日 / 120 日滚动 Pearson 相关系数，
    并调用 classify_divergence 和 classify_regime 生成分类结果。

    Args:
        conn: SQLite 数据库连接
        trade_date: 交易日期 (YYYYMMDD 格式)
        config: 自定义阈值配置（可选）

    Returns:
        Optional[dict]: 包含以下键的字典:
            - trade_date
            - cn_vix: 当日中国VIX
            - us_vix: 当日美国VIX
            - cn_vix_weekly_chg: 中国VIX周变化率
            - us_vix_weekly_chg: 美国VIX周变化率
            - corr_60d: 60日滚动相关系数
            - corr_120d: 120日滚动相关系数
            - regime: 联动状态
            - divergence_type: 分化类型
            数据不足时返回 None
    """
    # 读取中国VIX合成数据（需要至少120个交易日的历史）
    cn_df = read_vol_table(conn, 'cn_vix_composite', start_date=None, end_date=trade_date)
    if cn_df is None or cn_df.empty:
        logger.warning(f"compute_linkage: cn_vix_composite 无数据 (trade_date={trade_date})")
        return None

    # 读取美国VIX数据
    us_df = read_vol_table(conn, 'vix_daily_cache', start_date=None, end_date=trade_date)
    if us_df is None or us_df.empty:
        logger.warning(f"compute_linkage: vix_daily_cache 无数据 (trade_date={trade_date})")
        return None

    # 过滤VIX symbol
    us_vix_df = us_df[us_df['symbol'] == 'VIX'].copy() if 'symbol' in us_df.columns else us_df.copy()
    if us_vix_df.empty:
        logger.warning(f"compute_linkage: VIX symbol 无数据 (trade_date={trade_date})")
        return None

    # 确保日期格式一致并升序排列
    cn_df['trade_date'] = cn_df['trade_date'].astype(str).str.strip()
    us_vix_df['trade_date'] = us_vix_df['trade_date'].astype(str).str.strip()
    cn_df = cn_df.sort_values('trade_date').reset_index(drop=True)
    us_vix_df = us_vix_df.sort_values('trade_date').reset_index(drop=True)

    # 内连接对齐日期
    merged = pd.merge(cn_df[['trade_date', 'cn_vix']], us_vix_df[['trade_date', 'value']], on='trade_date', how='inner')
    merged = merged.rename(columns={'value': 'us_vix'})
    merged = merged.dropna(subset=['cn_vix', 'us_vix'])

    if len(merged) < 5:
        logger.warning(f"compute_linkage: 对齐后数据不足5条 (trade_date={trade_date}, n={len(merged)})")
        return None

    # 获取当日值
    last_row = merged.iloc[-1]
    cn_vix_val = float(last_row['cn_vix'])
    us_vix_val = float(last_row['us_vix'])

    # 周变化率
    cn_weekly_chg = _weekly_change(merged['cn_vix'])
    us_weekly_chg = _weekly_change(merged['us_vix'])

    # 滚动相关系数
    cn_series = merged['cn_vix']
    us_series = merged['us_vix']

    if len(merged) >= 60:
        corr_60d = float(cn_series.iloc[-60:].corr(us_series.iloc[-60:]))
    else:
        corr_60d = float('nan')
        logger.warning(f"compute_linkage: 数据不足60条，corr_60d 为 NaN (n={len(merged)})")

    if len(merged) >= 120:
        corr_120d = float(cn_series.iloc[-120:].corr(us_series.iloc[-120:]))
    else:
        corr_120d = float('nan')
        logger.warning(f"compute_linkage: 数据不足120条，corr_120d 为 NaN (n={len(merged)})")

    # 使用60日相关系数进行 regime 分类（有值则用60d，否则用120d，否则用0.5中性值）
    regime_corr = corr_60d if not pd.isna(corr_60d) else (corr_120d if not pd.isna(corr_120d) else 0.5)
    regime = classify_regime(regime_corr, config=config)

    # 计算连续轮动天数（美升中降持续天数）
    consecutive_days = 0
    for i in range(len(merged) - 1, -1, -1):
        if i < 1:
            break
        curr_cn = merged.iloc[i]['cn_vix']
        curr_us = merged.iloc[i]['us_vix']
        prev_cn = merged.iloc[i - 1]['cn_vix']
        prev_us = merged.iloc[i - 1]['us_vix']
        if pd.notna(curr_cn) and pd.notna(curr_us) and pd.notna(prev_cn) and pd.notna(prev_us):
            cn_chg = (curr_cn - prev_cn) / prev_cn if prev_cn != 0 else 0
            us_chg = (curr_us - prev_us) / prev_us if prev_us != 0 else 0
            if cn_chg < 0 and us_chg > 0:
                consecutive_days += 1
            else:
                break

    divergence_type = classify_divergence(
        cn_vix_chg_pct=cn_weekly_chg,
        us_vix_chg_pct=us_weekly_chg,
        cn_vix_level=cn_vix_val,
        us_vix_level=us_vix_val,
        consecutive_days=consecutive_days,
        config=config,
    )

    result = {
        'trade_date': trade_date,
        'cn_vix': cn_vix_val,
        'us_vix': us_vix_val,
        'cn_vix_weekly_chg': cn_weekly_chg,
        'us_vix_weekly_chg': us_weekly_chg,
        'corr_60d': corr_60d,
        'corr_120d': corr_120d,
        'regime': regime,
        'divergence_type': divergence_type,
    }

    return result

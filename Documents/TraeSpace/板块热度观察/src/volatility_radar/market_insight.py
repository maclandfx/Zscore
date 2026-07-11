"""
市场洞察层 (market_insight.py)

职责:
  - 信号分级 (grade_signal): normal / elevated / extreme
  - 背离检测 (detect_divergence): 风格切换 + 跨市场背离
  - 滞后相关分析 (lag_correlation): A股IV是否跟随美股VIX

冷启动期(history_days<20 或 percentile_85=None)用固定阈值;
正常期优先用分位数, fallback 到固定阈值。
"""

import pandas as pd
import numpy as np
from typing import List, Dict, Optional


# ---------------------------------------------------------------------------
# 常量: 固定阈值
# ---------------------------------------------------------------------------
FIXED_THRESHOLDS = {
    'iv_ratio':       {'elevated': 1.3, 'extreme': 1.5},
    'vxn_vix':        {'elevated': 1.2, 'extreme': 1.3},
    'kechuang_vix':   {'elevated': 1.5, 'extreme': 2.0},
    'term_structure': {'elevated': 1.0, 'extreme': 1.1},
}


# ---------------------------------------------------------------------------
# 函数1: grade_signal
# ---------------------------------------------------------------------------
def grade_signal(
    signal_type: str,
    value: float,
    history_days: int = 0,
    percentile_70: Optional[float] = None,
    percentile_85: Optional[float] = None,
    percentile_95: Optional[float] = None,
) -> str:
    """
    信号分级: normal / elevated / extreme

    冷启动期 (history_days < 20 或 percentile_85 is None):
        用 FIXED_THRESHOLDS 中的固定阈值
    正常期:
        优先用分位数 (percentile_70 -> elevated, percentile_95 -> extreme)
        若某分位数为 None, fallback 到固定阈值

    Args:
        signal_type:  信号类型 (iv_ratio / vxn_vix / kechuang_vix / term_structure)
        value:        当前信号值
        history_days: 历史数据天数
        percentile_70: 历史70分位值
        percentile_85: 历史85分位值 (None 视为冷启动)
        percentile_95: 历史95分位值

    Returns:
        'normal' / 'elevated' / 'extreme'
    """
    # 获取固定阈值, 未知类型 fallback 到 iv_ratio
    fixed = FIXED_THRESHOLDS.get(signal_type, FIXED_THRESHOLDS['iv_ratio'])

    # 冷启动判断
    is_cold_start = (history_days < 20) or (percentile_85 is None)

    if is_cold_start:
        elevated_thr = fixed['elevated']
        extreme_thr = fixed['extreme']
    else:
        # 正常期: 优先用分位数, fallback 到固定阈值
        elevated_thr = percentile_70 if percentile_70 is not None else fixed['elevated']
        extreme_thr = percentile_95 if percentile_95 is not None else fixed['extreme']

    if value >= extreme_thr:
        return 'extreme'
    elif value >= elevated_thr:
        return 'elevated'
    else:
        return 'normal'


# ---------------------------------------------------------------------------
# 函数2: detect_divergence
# ---------------------------------------------------------------------------
def _max_consecutive(bool_series: pd.Series) -> int:
    """
    计算布尔序列中连续 True 的最大长度 (NaN/False 重置计数)。

    Args:
        bool_series: 布尔值序列 (可能含 NaN)

    Returns:
        最大连续 True 的天数
    """
    max_count = 0
    current = 0
    for val in bool_series:
        if val == True:  # noqa: E712  -- 显式比较, 避免 numpy.bool_ 真值歧义
            current += 1
            if current > max_count:
                max_count = current
        else:
            current = 0
    return max_count


def detect_divergence(
    history_df: pd.DataFrame,
    lookback_days: int = 5,
    min_days_style: int = 3,
    min_days_cross: int = 2,
) -> List[Dict]:
    """
    检测背离信号, 返回信号列表。

    背离类型:
      - style_switch: 科创50ΔIV 和 沪深300ΔIV 方向相反持续 >= min_days_style 天
      - cross_market: A股ΔIV 和 VIXΔIV 方向相反持续 >= min_days_cross 天

    用 diff() 计算日变化率, 乘积 < 0 表示方向相反。

    Args:
        history_df:    历史数据, 列: trade_date, iv_kechuang, iv_hs300,
                       可选 iv_a_share, vix
        lookback_days: 回看天数
        min_days_style: style_switch 最小持续天数
        min_days_cross: cross_market 最小持续天数

    Returns:
        背离信号列表, 每项: {'type': str, 'desc': str, 'days': int}
    """
    signals = []

    # 空数据保护
    if history_df is None or history_df.empty:
        return signals

    # 取最近 lookback_days 天
    df = history_df.tail(lookback_days).copy()
    if len(df) < 2:
        return signals

    # --- 风格切换: 科创50 vs 沪深300 ---
    if 'iv_kechuang' in df.columns and 'iv_hs300' in df.columns:
        d_kechuang = df['iv_kechuang'].diff()
        d_hs300 = df['iv_hs300'].diff()
        # 乘积 < 0 表示方向相反
        style_opposite = (d_kechuang * d_hs300) < 0
        max_style = _max_consecutive(style_opposite)
        if max_style >= min_days_style:
            signals.append({
                'type': 'style_switch',
                'desc': '科创50IV与沪深300IV方向相反',
                'days': max_style,
            })

    # --- 跨市场背离: A股 vs VIX ---
    if 'iv_a_share' in df.columns and 'vix' in df.columns:
        d_a_share = df['iv_a_share'].diff()
        d_vix = df['vix'].diff()
        cross_opposite = (d_a_share * d_vix) < 0
        max_cross = _max_consecutive(cross_opposite)
        if max_cross >= min_days_cross:
            signals.append({
                'type': 'cross_market',
                'desc': 'A股IV与VIX方向相反',
                'days': max_cross,
            })

    return signals


# ---------------------------------------------------------------------------
# 函数3: lag_correlation
# ---------------------------------------------------------------------------
def lag_correlation(
    iv_ratio_series: pd.Series,
    vix_series: pd.Series,
    max_lag: int = 3,
    min_data: int = 20,
) -> Dict:
    """
    计算 IV_Ratio(t) 与 VIX(t-k) 的滞后相关系数。

    返回:
        {
            'peak_lag': int,       # 相关性最大的滞后天数
            'peak_corr': float,    # 峰值相关系数
            'direction': str,      # 'following' / 'sync' / 'independent' / 'insufficient_data'
        }

    判断逻辑:
        - 数据量 < min_data  -> {'direction': 'insufficient_data'}
        - peak_lag=0, corr>0.5 -> 'sync' (同步联动)
        - peak_lag>0           -> 'following' (A股跟随美股)
        - corr<0.3             -> 'independent' (独立行情)
    """
    # 数据量检查
    n = min(len(iv_ratio_series), len(vix_series))
    if n < min_data:
        return {'direction': 'insufficient_data'}

    # 对齐: 取最后 n 个值, 重置索引
    iv = iv_ratio_series.iloc[-n:].reset_index(drop=True)
    vix = vix_series.iloc[-n:].reset_index(drop=True)

    best_lag = 0
    best_corr = 0.0

    for lag in range(max_lag + 1):
        # VIX.shift(lag) 将 VIX(t-lag) 对齐到位置 t
        shifted_vix = vix.shift(lag) if lag > 0 else vix
        corr = iv.corr(shifted_vix)

        if pd.notna(corr) and abs(corr) > abs(best_corr):
            best_corr = corr
            best_lag = lag

    # 方向判断
    if abs(best_corr) < 0.3:
        direction = 'independent'
    elif best_lag > 0:
        direction = 'following'
    elif best_corr > 0.5:
        direction = 'sync'
    else:
        # peak_lag=0 但 0.3 <= corr <= 0.5, 视为独立
        direction = 'independent'

    return {
        'peak_lag': best_lag,
        'peak_corr': round(best_corr, 4),
        'direction': direction,
    }

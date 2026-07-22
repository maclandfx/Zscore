"""
宏观Regime模块 - 简化版经济周期分类器
使用代理指标替代PMI/CPI等宏观数据

原理: 基于美林时钟框架，使用沪深300涨跌作为经济增长代理，
创业板/上证50比值变化作为风险偏好代理，利率方向通过国债收益率变化判定。

四象限对应:
- 过热期(Overheat): 经济增长+利率上行 → 利好周期/金融
- 扩张期(Expansion): 经济增长+利率下行 → 利好成长/消费
- 放缓期(Slowdown): 经济下行+利率下行 → 利好防御/红利
- 收缩期(Contraction): 经济下行+利率上行 → 利好现金/债券
"""

import pandas as pd
import numpy as np
from loguru import logger


# 各regime下的板块映射
REGIME_SECTOR_MAP = {
    'overheat': {
        'name_cn': '过热期',
        'favored': ['有色金属', '煤炭', '钢铁', '银行', '非银金融', '建筑材料', '机械设备'],
        'avoid': ['医药生物', '食品饮料', '公用事业', '农林牧渔'],
        'description': '经济增长+利率上行 → 利好周期/金融'
    },
    'expansion': {
        'name_cn': '扩张期',
        'favored': ['电子', '计算机', '通信', '电力设备', '食品饮料', '家用电器'],
        'avoid': ['银行', '公用事业', '交通运输', '建筑装饰'],
        'description': '经济增长+利率下行 → 利好成长/消费'
    },
    'slowdown': {
        'name_cn': '放缓期',
        'favored': ['医药生物', '食品饮料', '公用事业', '交通运输', '农林牧渔'],
        'avoid': ['有色金属', '煤炭', '钢铁', '房地产', '建筑材料'],
        'description': '经济下行+利率下行 → 利好防御/红利'
    },
    'contraction': {
        'name_cn': '收缩期',
        'favored': ['银行', '公用事业', '交通运输', '建筑装饰', '石油石化'],
        'avoid': ['电子', '计算机', '有色金属', '房地产', '电力设备'],
        'description': '经济下行+利率上行 → 利好现金/债券'
    }
}


def classify_macro_regime(
    hs300_return_20d: float,
    cyb_to_sz50_ratio_change: float,
    commodity_return_20d: float = None,
    bond_yield_change: float = None
) -> dict:
    """
    分类当前宏观regime (使用代理指标)

    Args:
        hs300_return_20d: 沪深300近20日收益率 (经济增长代理)
        cyb_to_sz50_ratio_change: 创业板指/上证50比值变化 (风险偏好代理)
        commodity_return_20d: 商品指数近20日收益率 (可选，通胀代理)
        bond_yield_change: 国债收益率变化 (可选，利率代理)。若为None则使用风险偏好反推。

    Returns:
        {
            'regime': str,
            'regime_cn': str,
            'favored_sectors': list,
            'avoid_sectors': list,
            'description': str,
            'growth_signal': bool,
            'rates_rising': bool,
            'risk_high': bool
        }
    """
    # 经济增长信号
    growth = hs300_return_20d > 0

    # 风险偏好信号 (创业板/上证50比值上升 = 风险偏好高)
    risk_high = cyb_to_sz50_ratio_change > 0

    # 利率方向判定
    if bond_yield_change is not None:
        # 有真实利率数据：直接使用
        rates_rising = bond_yield_change > 0
    else:
        # 无利率数据：使用风险偏好反推
        # 风险偏好高(创业板跑赢上证50) → 通常利率下行/宽松环境
        # 风险偏好低(上证50跑赢创业板) → 通常利率上行/紧缩环境
        rates_rising = not risk_high
        logger.debug(f"利率方向由风险偏好反推: risk_high={risk_high} → rates_rising={rates_rising}")

    # 四象限分类（基于美林时钟框架）
    if growth and rates_rising:
        regime_key = 'overheat'      # 过热期: 经济好+利率上行
    elif growth and not rates_rising:
        regime_key = 'expansion'     # 扩张期: 经济好+利率下行
    elif not growth and not rates_rising:
        regime_key = 'slowdown'      # 放缓期: 经济差+利率下行
    else:
        regime_key = 'contraction'   # 收缩期: 经济差+利率上行

    regime_info = REGIME_SECTOR_MAP[regime_key]

    return {
        'regime': regime_key,
        'regime_cn': regime_info['name_cn'],
        'favored_sectors': regime_info['favored'],
        'avoid_sectors': regime_info['avoid'],
        'description': regime_info['description'],
        'growth_signal': growth,
        'rates_rising': rates_rising,
        'risk_high': risk_high
    }


def calc_macro_match_score(sector_name: str, regime_info: dict) -> float:
    """
    计算板块与当前宏观regime的匹配度

    Returns:
        0-100分
    """
    favored = regime_info.get('favored_sectors', [])
    avoid = regime_info.get('avoid_sectors', [])

    if sector_name in favored:
        return 100.0
    elif sector_name in avoid:
        return 0.0

    # 部分匹配 (如 "医药" 在 "医药生物" 中)
    for f in favored:
        if f in sector_name or sector_name in f:
            return 80.0
    for a in avoid:
        if a in sector_name or sector_name in a:
            return 20.0

    return 50.0


def get_regime_from_market_data(
    index_daily_df: pd.DataFrame
) -> dict:
    """
    从市场指数数据自动推断当前regime

    Args:
        index_daily_df: 指数日线DataFrame，需包含:
            - 000300.SH (沪深300)
            - 399006.SZ (创业板指)
            - 000016.SH (上证50)

    Returns:
        regime dict
    """
    if index_daily_df is None or index_daily_df.empty:
        return classify_macro_regime(0, 0)

    # 计算近20日收益率
    def calc_return(ts_code):
        df = index_daily_df[index_daily_df['ts_code'] == ts_code]
        if len(df) < 20:
            return 0.0
        df = df.sort_values('trade_date')
        return (df['close'].iloc[-1] / df['close'].iloc[-20] - 1) * 100

    hs300_ret = calc_return('000300.SH')

    # 计算创业板/上证50比值变化
    cyb = index_daily_df[index_daily_df['ts_code'] == '399006.SZ']
    sz50 = index_daily_df[index_daily_df['ts_code'] == '000016.SH']

    ratio_change = 0.0
    if len(cyb) >= 20 and len(sz50) >= 20:
        cyb = cyb.sort_values('trade_date')
        sz50 = sz50.sort_values('trade_date')
        ratio_now = cyb['close'].iloc[-1] / sz50['close'].iloc[-1]
        ratio_prev = cyb['close'].iloc[-20] / sz50['close'].iloc[-20]
        ratio_change = (ratio_now / ratio_prev - 1) * 100

    return classify_macro_regime(hs300_ret, ratio_change)

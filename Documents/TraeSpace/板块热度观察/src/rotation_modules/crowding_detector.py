"""
拥挤度检测模块 - 基于华泰金工门限回归筛选的3指标模型
参考: 华泰金工林晓明团队《拥挤度指标在行业配置中的应用》(2020)

筛选出的3个核心指标:
1. comp_turn_kurtosis_10: 成分股10日收益率峰度 (阈值95%)
2. turn_20: 过去20日平均换手率 (阈值90%)
3. corr_amount_close_40: 40日成交额收盘价相关系数 (阈值95%)
"""

import pandas as pd
import numpy as np
from scipy import stats
from loguru import logger


def calc_component_kurtosis(stock_returns: pd.DataFrame, window: int = 10) -> pd.Series:
    """
    成分股收益率峰度 (comp_turn_kurtosis_10)
    峰度越高 -> 成分股收益率分化度越大 -> 不拥挤
    峰度越低 -> 成分股无差别上涨 -> 拥挤
    """
    # 对每行（每个交易日）计算所有成分股收益率的峰度
    kurt = stock_returns.rolling(window=window, min_periods=5).apply(
        lambda x: stats.kurtosis(x.dropna(), fisher=False), raw=False
    )
    # 取最近值
    return kurt.iloc[-1] if len(kurt) > 0 else pd.Series(dtype=float)


def calc_avg_turnover(turnover: pd.Series, window: int = 20) -> float:
    """过去N日平均换手率 (turn_20)"""
    return float(turnover.tail(window).mean())


def calc_amount_close_corr(amount: pd.Series, close: pd.Series, window: int = 40) -> float:
    """成交额收盘价相关系数 (corr_amount_close_40)"""
    if len(amount) < window or len(close) < window:
        return np.nan
    return float(amount.tail(window).corr(close.tail(window)))


def calc_crowding_score(
    stock_returns: pd.DataFrame = None,
    sector_turnover: pd.Series = None,
    sector_amount: pd.Series = None,
    sector_close: pd.Series = None,
    historical_kurtosis: pd.Series = None,
    historical_turnover: pd.Series = None,
    historical_corr: pd.Series = None
) -> dict:
    """
    计算复合拥挤度评分

    Args:
        stock_returns: 成分股日收益率 DataFrame (日期 x 成分股)
        sector_turnover: 行业指数换手率 Series
        sector_amount: 行业指数成交额 Series
        sector_close: 行业指数收盘价 Series
        historical_kurtosis: 历史峰度值 Series (用于计算分位数)
        historical_turnover: 历史换手率 Series
        historical_corr: 历史相关系数 Series

    Returns:
        {
            'comp_kurtosis_score': float,  # 0-100 历史分位
            'turnover_score': float,
            'corr_score': float,
            'composite_level': str,  # 'none'/'mild'/'moderate'/'high'
            'triggered_indicators': list
        }
    """
    triggered = []

    # 指标1: 成分股收益率峰度
    kurt_score = 50  # 默认中值
    if stock_returns is not None and not stock_returns.empty:
        latest_kurt = calc_component_kurtosis(stock_returns)
        if historical_kurtosis is not None and len(historical_kurtosis) > 30:
            # 峰度越低越拥挤，计算低于历史值的比例
            kurt_score = (historical_kurtosis <= latest_kurt).mean() * 100
        else:
            # 无历史数据时使用启发式阈值
            # 峰度~3=正态分布(不拥挤), 峰度<1=低峰度(拥挤), 峰度>6=高峰度(分化)
            if not pd.isna(latest_kurt):
                kurt_score = min(100, max(0, latest_kurt / 6 * 100))
            else:
                kurt_score = 50

        if kurt_score <= 5:  # 峰度极低 -> 拥挤
            triggered.append('comp_kurtosis')

    # 指标2: 平均换手率
    turn_score = 50
    if sector_turnover is not None and len(sector_turnover) > 0:
        latest_turn = calc_avg_turnover(sector_turnover, window=20)
        if historical_turnover is not None and len(historical_turnover) > 30:
            turn_score = (historical_turnover <= latest_turn).mean() * 100
        else:
            # 无历史数据：turnover已归一化到0-1, 直接映射
            # 0.0→0分(不活跃), 0.5→50分, 1.0→100分(极活跃=拥挤)
            turn_score = min(100, max(0, latest_turn * 100)) if not pd.isna(latest_turn) else 50

        if turn_score >= 90:
            triggered.append('turnover')

    # 指标3: 成交额收盘价相关系数
    corr_score = 50
    if (sector_amount is not None and sector_close is not None and
            len(sector_amount) >= 40 and len(sector_close) >= 40):
        latest_corr = calc_amount_close_corr(sector_amount, sector_close, window=40)
        if historical_corr is not None and len(historical_corr) > 30:
            corr_score = (historical_corr <= latest_corr).mean() * 100
        else:
            corr_score = (latest_corr + 1) / 2 * 100 if not pd.isna(latest_corr) else 50

        if corr_score >= 95:
            triggered.append('amount_close_corr')

    # 复合等级
    n = len(triggered)
    level_map = {0: 'none', 1: 'mild', 2: 'moderate'}
    level = level_map.get(n, 'high')

    return {
        'comp_kurtosis_score': round(float(kurt_score), 1),
        'turnover_score': round(float(turn_score), 1),
        'corr_score': round(float(corr_score), 1),
        'composite_level': level,
        'triggered_indicators': triggered
    }


def calc_batch_crowding(
    sector_data_dict: dict
) -> pd.DataFrame:
    """
    批量计算多个板块的拥挤度

    Args:
        sector_data_dict: {
            'sector_name': {
                'stock_returns': DataFrame,
                'turnover': Series,
                'amount': Series,
                'close': Series
            }
        }

    Returns:
        DataFrame with columns [sector, kurt_score, turnover_score, corr_score, level]
    """
    results = []
    for sector, data in sector_data_dict.items():
        score = calc_crowding_score(
            stock_returns=data.get('stock_returns'),
            sector_turnover=data.get('turnover'),
            sector_amount=data.get('amount'),
            sector_close=data.get('close')
        )
        results.append({
            'sector': sector,
            'kurt_score': score['comp_kurtosis_score'],
            'turnover_score': score['turnover_score'],
            'corr_score': score['corr_score'],
            'level': score['composite_level'],
            'triggered': ','.join(score['triggered_indicators']) if score['triggered_indicators'] else ''
        })

    return pd.DataFrame(results)

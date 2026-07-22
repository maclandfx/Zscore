"""
增强分析模块
整合RPS相对强度、风险预警、板块阶段分类、改进选股策略
参考: D:\ReasonixSpace\热板选股 + D:\ReasonixSpace\轮动监测
"""

import numpy as np
import pandas as pd
from loguru import logger


# ============================================================
# RPS 相对强度计算
# ============================================================

def calc_rps(close_series: pd.Series, period: int = 20) -> float:
    """
    计算单只股票/板块的RPS（Relative Price Strength）
    RPS = 当前N日涨幅在全市场中的百分位排名 (0-100)
    """
    if len(close_series) < period + 1:
        return np.nan
    pct = (close_series.iloc[-1] / close_series.iloc[-period] - 1) * 100
    return pct


def calc_rps_batch(close_matrix: pd.DataFrame, period: int = 20) -> pd.Series:
    """
    批量计算RPS：close_matrix 为 日期 x 代码 的收盘价矩阵
    返回每个代码的RPS百分位 (0-100)
    """
    if close_matrix.empty or len(close_matrix) < period + 1:
        return pd.Series(dtype=float)

    # 计算N日涨幅
    pct_chg = close_matrix.iloc[-1] / close_matrix.iloc[-period] - 1

    # 百分位排名
    rps = pct_chg.rank(pct=True) * 100
    return rps


def get_rps_grade(rps_value: float) -> tuple:
    """
    RPS等级划分 -> (等级, 建议仓位%)
    """
    if pd.isna(rps_value):
        return ('N/A', 0)
    if rps_value >= 95:
        return ('S', 5)
    elif rps_value >= 90:
        return ('A', 3)
    elif rps_value >= 85:
        return ('B', 2)
    elif rps_value >= 80:
        return ('C', 1)
    else:
        return ('D', 0)


# ============================================================
# 风险预警信号
# ============================================================

def check_risk_warnings(close: np.ndarray, vol: np.ndarray,
                        dif: np.ndarray = None) -> tuple:
    """
    检测4项风险预警信号
    返回: (is_risk: bool, signals: list[str])
    """
    signals = []
    n = len(close)
    if n < 60:
        return (False, signals)

    # 信号1: MACD顶背离（价格创新高但DIF降低）
    if dif is not None and len(dif) >= 60:
        recent_high_idx = np.argmax(close[-60:])
        if recent_high_idx >= len(close) - 10:  # 近10日内创新高
            recent_dif = dif[-1]
            peak_dif = np.max(dif[-60:])
            if recent_dif < peak_dif * 0.9:
                signals.append("MACD顶背离")

    # 信号2: 放量滞涨（成交量>60日均量1.5倍，但涨跌幅<1%）
    if n >= 60:
        avg_vol_60 = np.mean(vol[-60:])
        avg_vol_20 = np.mean(vol[-20:]) if n >= 20 else avg_vol_60
        if vol[-1] > avg_vol_20 * 1.5:
            pct_today = (close[-1] / close[-2] - 1) * 100 if n >= 2 else 0
            if abs(pct_today) < 1.0:
                signals.append("放量滞涨")

    # 信号3: 缩量新高（价格创20日新高，但成交量<20日均量0.8倍）
    if n >= 20:
        recent_high = np.max(close[-20:])
        if close[-1] >= recent_high * 0.99:
            avg_vol_20 = np.mean(vol[-20:])
            if vol[-1] < avg_vol_20 * 0.8:
                signals.append("缩量新高")

    # 信号4: 放量破60日线（收盘<MA60，成交量>20日均量1.2倍）
    if n >= 60:
        ma60 = np.mean(close[-60:])
        avg_vol_20 = np.mean(vol[-20:])
        if close[-1] < ma60 and vol[-1] > avg_vol_20 * 1.2:
            signals.append("放量破位")

    return (len(signals) >= 1, signals)


def calc_macd(close: np.ndarray, fast: int = 12, slow: int = 26, signal: int = 9):
    """计算MACD指标，返回 (DIF, DEA, MACD柱)"""
    if len(close) < slow + signal:
        return np.array([]), np.array([]), np.array([])

    # EMA计算
    def ema(data, period):
        result = np.zeros_like(data)
        result[0] = data[0]
        k = 2 / (period + 1)
        for i in range(1, len(data)):
            result[i] = data[i] * k + result[i-1] * (1 - k)
        return result

    ema_fast = ema(close, fast)
    ema_slow = ema(close, slow)
    dif = ema_fast - ema_slow
    dea = ema(dif, signal)
    macd_bar = (dif - dea) * 2

    return dif, dea, macd_bar


# ============================================================
# 板块阶段分类（6阶段生命周期）
# ============================================================

def classify_sector_phase(close: np.ndarray, vol: np.ndarray,
                          rps_value: float = None,
                          z_score: float = None) -> str:
    """
    6阶段分类：强势/高位/转强/弱势/转弱/观望
    基于 RPS + MACD + MA50 三框架融合
    """
    n = len(close)
    if n < 50:
        return "观望"

    # 计算MACD
    dif, dea, macd_bar = calc_macd(close)
    macd_bullish = len(dif) > 0 and dif[-1] > 0 and dea[-1] > 0
    macd_cross_up = len(dif) > 1 and dif[-1] > dea[-1] and dif[-2] <= dea[-2]
    macd_cross_down = len(dif) > 1 and dif[-1] < dea[-1] and dif[-2] >= dea[-2]

    # MA50位置
    ma50 = np.mean(close[-50:])
    above_ma50 = close[-1] > ma50

    # 量比
    vol_ratio = vol[-1] / np.mean(vol[-5:]) if n >= 5 else 1.0

    # 动量（5日涨幅）
    momentum_5d = (close[-1] / close[-5] - 1) * 100 if n >= 5 else 0

    # RPS判断（如果有的话）
    rps_high = rps_value is not None and rps_value >= 85
    rps_mid = rps_value is not None and rps_value >= 70
    rps_low = rps_value is not None and rps_value <= 30

    # Z-Score判断
    z_low = z_score is not None and z_score < -1.0
    z_high = z_score is not None and z_score > 1.5

    # 6阶段判断
    if rps_high and macd_bullish and above_ma50:
        return "强势"
    elif rps_mid and (macd_cross_down or (len(macd_bar) > 0 and macd_bar[-1] < 0)):
        return "高位"
    elif rps_low and (macd_cross_up or vol_ratio > 1.3) and momentum_5d > 0:
        return "转强"
    elif rps_low and not macd_bullish and not above_ma50 and momentum_5d < 0:
        return "弱势"
    elif rps_mid and rps_low and (macd_cross_down or momentum_5d < -3):
        return "转弱"
    else:
        return "观望"


def get_phase_color(phase: str) -> str:
    """阶段对应的颜色"""
    colors = {
        '强势': '#ef4444',  # 红色
        '高位': '#f97316',  # 橙色
        '转强': '#22c55e',  # 绿色
        '弱势': '#6b7280',  # 灰色
        '转弱': '#eab308',  # 黄色
        '观望': '#94a3b8',  # 浅灰
    }
    return colors.get(phase, '#94a3b8')


# ============================================================
# 改进选股策略（参考热板选股双轨筛选）
# ============================================================

def screen_stock_enhanced(close: np.ndarray, vol: np.ndarray,
                          turnover: float = None,
                          pct_chg: float = None,
                          sector_pct: float = None,
                          strict: bool = True) -> dict:
    """
    增强版个股筛选
    strict=True: 严格池（高标准）
    strict=False: 观察池（放宽条件）
    返回: dict with keys: passed, reasons, score
    """
    n = len(close)
    reasons = []
    score = 0

    if n < 20:
        return {'passed': False, 'reasons': ['数据不足20天'], 'score': 0}

    # 均线计算
    ma5 = np.mean(close[-5:])
    ma10 = np.mean(close[-10:])
    ma20 = np.mean(close[-20:])

    # 条件1: 领涨板块
    if pct_chg is not None and sector_pct is not None:
        if strict:
            if sector_pct > 0 and pct_chg > sector_pct:
                score += 20
            else:
                reasons.append('非领涨')
        else:
            if sector_pct > -0.5 and pct_chg >= sector_pct * 0.8:
                score += 15
            else:
                reasons.append('非领涨(宽松)')

    # 条件2: 均线多头
    if strict:
        if close[-1] > ma5 > ma10 > ma20:
            score += 25
        else:
            reasons.append('均线非多头')
    else:
        if close[-1] >= ma5 * 0.98 and ma5 > ma10 > ma20:
            score += 20
        else:
            reasons.append('均线非多头(宽松)')

    # 条件3: 量能健康（动态sigma）
    if n >= 20:
        vol_mean = np.mean(vol[-20:])
        vol_std = np.std(vol[-20:])
        vol_lower = max(vol_mean - 1.5 * vol_std, vol_mean * 0.5)
        vol_upper = vol_mean + (1.5 if strict else 2.0) * vol_std

        if vol_lower <= vol[-1] <= vol_upper:
            score += 15
        else:
            reasons.append('量能异常')

    # 条件4: 换手率
    if turnover is not None:
        t_min, t_max = (5, 15) if strict else (3, 20)
        if t_min <= turnover <= t_max:
            score += 15
        else:
            reasons.append(f'换手率{turnover:.1f}%不在{t_min}-{t_max}%')

    # 条件5: 位置安全（距60日低点涨幅<20%）
    if n >= 60:
        low_60 = np.min(close[-60:])
        gain_from_low = (close[-1] / low_60 - 1) * 100
        if gain_from_low < 20:
            score += 10
        else:
            reasons.append(f'距60日低点涨幅{gain_from_low:.1f}%>=20%')

    # 条件6: 无爆量
    if n >= 5:
        avg_vol_5 = np.mean(vol[-5:])
        if vol[-1] < avg_vol_5 * 2:
            score += 10
        else:
            reasons.append('爆量')

    # 条件7: 风险预警
    is_risk, risk_signals = check_risk_warnings(close, vol)
    if not is_risk:
        score += 5
    elif strict:
        reasons.append(f'风险预警: {", ".join(risk_signals)}')

    passed = len(reasons) == 0 or (not strict and len(reasons) <= 1)
    return {
        'passed': passed,
        'reasons': reasons,
        'score': score,
    }

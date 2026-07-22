"""
残差动量模块 - 剔除风格因子后的纯alpha动量
参考: 华泰金工《量化行业轮动的"崎岖之路"》

原理: 通过滚动回归剔除市场因子(MKT)、规模因子(SMB)、价值因子(HML)后，
捕捉产业政策、技术进步等无法被结构化数据描述的驱动力。
"""

import pandas as pd
import numpy as np
from loguru import logger


def calc_residual_momentum(
    sector_returns: pd.DataFrame,
    market_return: pd.Series,
    smb_return: pd.Series,
    hml_return: pd.Series,
    lookback: int = 252,
    momentum_window: int = 20,
    min_nobs: int = 60
) -> pd.Series:
    """
    计算残差动量

    Args:
        sector_returns: 行业日收益率 DataFrame (日期 x 行业)
        market_return: 市场因子日收益率 (沪深300)
        smb_return: 规模因子日收益率 (中证1000 - 沪深300)
        hml_return: 价值因子日收益率
        lookback: 滚动回归窗口
        momentum_window: 动量计算窗口
        min_nobs: 最小观测数

    Returns:
        各行业残差动量得分 (标准化到0-100)
    """
    # 构建因子矩阵
    factors = pd.DataFrame({
        'MKT': market_return,
        'SMB': smb_return,
        'HML': hml_return
    }).dropna()

    # 对齐数据
    common_idx = sector_returns.index.intersection(factors.index)
    sector_returns = sector_returns.loc[common_idx]
    factors = factors.loc[common_idx]

    if len(common_idx) < min_nobs:
        logger.warning(f"残差动量: 共同观测数 {len(common_idx)} < {min_nobs}，返回空")
        return pd.Series(dtype=float)

    residuals = {}

    for sector in sector_returns.columns:
        y = sector_returns[sector].values
        X = np.column_stack([np.ones(len(y)), factors['MKT'].values,
                             factors['SMB'].values, factors['HML'].values])

        # 手动实现滚动OLS（避免statsmodels依赖）
        resid_series = np.full(len(y), np.nan)

        for t in range(lookback, len(y) + 1):
            y_window = y[t - lookback:t]
            X_window = X[t - lookback:t]

            # 检查是否有足够非NaN值
            valid = ~np.isnan(y_window)
            if valid.sum() < min_nobs:
                continue

            y_valid = y_window[valid]
            X_valid = X_window[valid]

            try:
                # OLS: β = (X'X)^(-1) X'y
                XtX = X_valid.T @ X_valid
                if np.linalg.cond(XtX) > 1e10:
                    continue
                beta = np.linalg.solve(XtX, X_valid.T @ y_valid)
                fitted = X_window[-1] @ beta
                resid_series[t - 1] = y[t - 1] - fitted
            except Exception:
                continue

        residuals[sector] = resid_series

    resid_df = pd.DataFrame(residuals, index=sector_returns.index)

    # 计算残差动量 (过去momentum_window日残差和 / 残差标准差)
    resid_sum = resid_df.rolling(momentum_window).sum()
    resid_std = resid_df.rolling(momentum_window).std()
    resid_mom = resid_sum / resid_std.replace(0, np.nan)

    # 取最新值并标准化到0-100
    latest = resid_mom.iloc[-1]
    score = latest.rank(pct=True) * 100
    return score


def calc_residual_momentum_simple(
    sector_close: pd.DataFrame,
    benchmark_close: pd.Series,
    lookback: int = 252,
    momentum_window: int = 20
) -> pd.Series:
    """
    简化版残差动量 - 仅剔除市场因子 (向量化版本)

    Args:
        sector_close: 行业收盘价 DataFrame (日期 x 行业)
        benchmark_close: 基准收盘价 Series
        lookback: 滚动beta计算窗口
        momentum_window: 动量计算窗口

    Returns:
        各行业残差动量得分 (标准化到0-100)
    """
    # 计算日收益率
    sector_returns = np.log(sector_close / sector_close.shift(1))
    benchmark_return = np.log(benchmark_close / benchmark_close.shift(1))

    # 对齐
    common_idx = sector_returns.index.intersection(benchmark_return.index)
    if len(common_idx) < momentum_window + 10:
        logger.warning(f"残差动量: 共同日期 {len(common_idx)} 不足")
        return pd.Series(50, index=sector_close.columns)

    sector_returns = sector_returns.loc[common_idx]
    benchmark_return = benchmark_return.loc[common_idx]

    # 向量化计算: 对每个板块计算 beta-hedged 残差收益
    scores = {}
    for sector in sector_returns.columns:
        sr = sector_returns[sector].dropna()
        br = benchmark_return.reindex(sr.index).dropna()
        # 确保严格对齐
        common = sr.index.intersection(br.index)
        sr = sr.loc[common]
        br = br.loc[common]

        if len(sr) < 20:
            scores[sector] = 50.0
            continue

        if len(sr) < lookback:
            # 使用全量数据计算简单beta
            if len(sr) < 20:
                scores[sector] = 50.0
                continue

            # 简单线性回归: beta = cov(sr, br) / var(br)
            cov = np.cov(sr.values, br.values)[0, 1]
            var = np.var(br.values)
            beta = cov / var if var > 1e-10 else 1.0

            # 残差收益 = 原始收益 - beta * 基准收益
            hedged = sr - beta * br
        else:
            # 滚动beta计算
            hedged = pd.Series(index=sr.index, dtype=float)
            for t in range(lookback, len(sr) + 1):
                s_win = sr.iloc[t - lookback:t]
                b_win = br.iloc[t - lookback:t]
                cov = np.cov(s_win, b_win)[0, 1]
                var = np.var(b_win)
                beta = cov / var if var > 1e-10 else 1.0
                hedged.iloc[t - 1] = sr.iloc[t - 1] - beta * br.iloc[t - 1]

        hedged = hedged.dropna()
        if len(hedged) < momentum_window:
            scores[sector] = 50.0
            continue

        # 残差动量 = 最近N日 hedged return 总和 / std
        recent = hedged.tail(momentum_window)
        mom = recent.sum() / (recent.std() + 1e-10)
        scores[sector] = float(mom)

    result = pd.Series(scores)
    # 标准化到0-100
    result = result.fillna(50).astype(float)
    min_s, max_s = result.min(), result.max()
    if max_s > min_s:
        result = (result - min_s) / (max_s - min_s) * 100
    else:
        result[:] = 50
    return result

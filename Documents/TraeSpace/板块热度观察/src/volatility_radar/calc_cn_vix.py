"""
中国VIX计算模块 (calc_cn_vix)
=============================

基于方差互换法 (Variance Swap Method) 计算中国市场的隐含波动率指数。

算法原理:
    CBOE VIX 的核心思想是利用期权市场信息反推未来30天预期波动率。
    方差互换公式:
        sigma^2 = (2/T) * sum(Q_i / delta_K_i) - (F/K_0 - 1)^2 / T^2
    其中 Q_i = P_i * delta_K_i 为Vega加权中期权价格的积分。

中国市场适配:
    - 标的: ETF期权 (科创50/沪深300/上证50)
    - 数据源: Tushare opt_basic + opt_daily
    - 远期价: F = S * exp((r-q)*T)
    - 无风险利率: 使用Shibor或固定值
    - 股息率: ETF跟踪指数的连续股息率
    - 流动性过滤: 基于成交量均值的比例阈值
    - Vega加权: 用 bs_vega 加权期权价格以提高精度

公开API:
    - compute_etf_vix:      计算单个ETF的VIX
    - compute_composite_vix: 加权合成综合VIX
"""

import math
from typing import Optional

import pandas as pd
from loguru import logger

from volatility_radar.vola_engine import bs_vega
from volatility_radar.vol_cache import (
    write_cn_vix_daily,
    write_cn_vix_composite,
    read_vol_table,
)


# ============================================================
# 内部函数1: _calc_forward_price — 远期价格计算
# ============================================================

def _calc_forward_price(S: float, r: float, q: float, T: float) -> float:
    """计算远期价格 F = S * exp((r - q) * T)

    根据持有成本模型 (Cost-of-Carry Model)，远期价格由现货价格、
    无风险利率和连续股息率决定。

    Parameters
    ----------
    S : float
        标的资产现货价格 (如科创50ETF价格)
    r : float
        无风险利率 (年化, 如 0.02)
    q : float
        连续股息率 (年化, 如 0.015)
    T : float
        到期时间 (年化, 如 30/365)

    Returns
    -------
    float
        远期价格 F
    """
    return S * math.exp((r - q) * T)


# ============================================================
# 内部函数2: _prepare_otm_puts — 虚值Put筛选
# ============================================================

def _prepare_otm_puts(df: pd.DataFrame, F: float) -> pd.DataFrame:
    """筛选虚值Put合约: K < F 且满足基本质量条件

    筛选条件:
        1. call_put == 'P' (仅Put)
        2. exercise_price < F (虚值, K < 远期价)
        3. vol > 0 (有成交量)
        4. oi > 0 (有持仓量)
        5. close > 0 (有有效价格)

    Parameters
    ----------
    df : pd.DataFrame
        期权日线数据, 需含 exercise_price, call_put, close, vol, oi 列
    F : float
        远期价格

    Returns
    -------
    pd.DataFrame
        筛选后的虚值Put合约, 按行权价降序排列
    """
    if df is None or df.empty:
        return pd.DataFrame()

    # 确保 oi 列存在; 若不存在则默认填 0 (不筛选oi)
    if 'oi' not in df.columns:
        df = df.copy()
        df['oi'] = 1  # 所有合约默认 oi=1, 使 oi>0 始终通过

    mask = (
        (df['call_put'] == 'P') &
        (df['exercise_price'] < F) &
        (df['vol'] > 0) &
        (df['oi'] > 0) &
        (df['close'] > 0)
    )
    result = df.loc[mask].copy()
    result = result.sort_values('exercise_price', ascending=False).reset_index(drop=True)
    logger.debug(f"_prepare_otm_puts: 输入{len(df)}条 -> 筛选{len(result)}条虚值Put (F={F:.4f})")
    return result


# ============================================================
# 内部函数3: _filter_low_volume — 低流动性过滤
# ============================================================

def _filter_low_volume(df: pd.DataFrame, avg_vol: float, ratio: float = 0.10) -> pd.DataFrame:
    """过滤成交量低于均值指定比例的合约

    移除 vol < avg_vol * ratio 的合约, 避免低流动性数据
    导致VIX计算偏差。

    Parameters
    ----------
    df : pd.DataFrame
        期权数据, 需含 vol 列
    avg_vol : float
        成交量均值 (基准)
    ratio : float
        最低成交量比例阈值 (默认 0.10 = 10%)

    Returns
    -------
    pd.DataFrame
        过滤后的DataFrame
    """
    if df is None or df.empty:
        return pd.DataFrame()

    threshold = avg_vol * ratio
    mask = df['vol'] >= threshold
    result = df.loc[mask].copy().reset_index(drop=True)
    logger.debug(
        f"_filter_low_volume: 输入{len(df)}条, 阈值={threshold:.1f}, "
        f"过滤后{len(result)}条"
    )
    return result


# ============================================================
# 内部函数4: _calc_var_swap — 核心方差互换公式
# ============================================================

def _calc_var_swap(
    strikes: list,
    q_values: list,
    delta_k: list,
    T: float,
    F: float,
) -> dict:
    """核心方差互换公式: 从期权价格计算方差和年化VIX

    CBOE VIX 白皮书离散化公式:
        variance = (2/T) * sum(delta_K_i / K_i^2 * Q_i)
    其中:
        Q_i = 期权价格 (Put或Call的中值)
        K_i = 行权价
        delta_K_i = 行权价区间宽度
        K_0 = 最接近F且 <= F 的行权价 (调整项, 此处省略)

    Parameters
    ----------
    strikes : list[float]
        行权价列表
    q_values : list[float]
        各行权价对应的期权价格 Q_i
    delta_k : list[float]
        各行权价区间的宽度 delta_K_i
    T : float
        到期时间 (年化)
    F : float
        远期价格

    Returns
    -------
    dict
        {'variance': float, 'vix_annualized': float}
        空数据时返回 {'variance': 0.0, 'vix_annualized': 0.0}
    """
    if not strikes or not q_values or not delta_k or T <= 0:
        return {'variance': 0.0, 'vix_annualized': 0.0}

    # 核心求和项: sum(delta_K_i / K_i^2 * Q_i)
    total = 0.0
    for K, qi, dk in zip(strikes, q_values, delta_k):
        if dk > 0 and K > 0:
            total += (dk / (K * K)) * qi

    # 方差 = 2/T * total
    variance = (2.0 / T) * total

    # 防止负方差 (数值误差)
    if variance < 0:
        logger.warning(f"_calc_var_swap: 负方差={variance:.6f}, 截断为0")
        variance = 0.0

    # VIX = sqrt(variance) * 100 (年化百分比)
    vix_annualized = math.sqrt(variance) * 100.0

    return {'variance': variance, 'vix_annualized': vix_annualized}


# ============================================================
# 内部函数5: _vega_weighted_q — Vega加权Q值
# ============================================================

def _vega_weighted_q(
    puts_df: pd.DataFrame,
    S: float,
    r: float,
    q: float,
    T: float,
    sigma_init: float = 0.20,
) -> pd.DataFrame:
    """用 bs_vega 加权期权价格, 生成方差互换所需的Q值

    步骤:
        1. 用初始sigma计算每份合约的Vega
        2. 用Newton-Raphson求解IV (如果有价格数据)
        3. Q_i = close * delta_K_i * (vega / sum_vega)
           或简化为: Q_i = close * delta_K_i (不做额外vega权重归一)

    Parameters
    ----------
    puts_df : pd.DataFrame
        虚值Put数据, 需含 exercise_price, close 列
    S : float
        标的现货价格
    r : float
        无风险利率
    q : float
        连续股息率
    T : float
        到期时间 (年化)
    sigma_init : float
        初始波动率估计 (用于Vega计算, 默认 0.20)

    Returns
    -------
    pd.DataFrame
        增加 vega, q_value 列的DataFrame
    """
    if puts_df is None or puts_df.empty:
        return pd.DataFrame()

    result = puts_df.copy()
    result['vega'] = 0.0
    result['q_value'] = 0.0

    total_vega = 0.0

    # 计算每份合约的Vega
    for idx, row in result.iterrows():
        K = row['exercise_price']
        v = bs_vega(S, K, r, q, T, sigma_init)
        result.at[idx, 'vega'] = v
        total_vega += v

    # 计算delta_K (相邻行权价差)
    result = result.sort_values('exercise_price', ascending=False).reset_index(drop=True)
    n = len(result)
    delta_ks = []
    for i in range(n):
        if i == 0:
            # 最高行权价: delta_K = K_{i} - K_{i+1} (或 K_i * 0.01 作为最小值)
            if n > 1:
                dk = result.at[i, 'exercise_price'] - result.at[i + 1, 'exercise_price']
            else:
                dk = result.at[i, 'exercise_price'] * 0.01
        elif i == n - 1:
            # 最低行权价: delta_K = K_{i-1} - K_{i}
            dk = result.at[i - 1, 'exercise_price'] - result.at[i, 'exercise_price']
        else:
            # 中间: 取上下行权价差的均值
            dk = (result.at[i - 1, 'exercise_price'] - result.at[i + 1, 'exercise_price']) / 2.0
        delta_ks.append(max(dk, 1e-10))  # 防止零宽度

    result['delta_k'] = delta_ks

    # Q_i = close (期权价格; _calc_var_swap 内部会乘以 delta_K / K^2)
    # Vega加权: 若total_vega>0, 用vega权重调整价格
    for idx, row in result.iterrows():
        close = row['close']
        vega = row['vega']

        if total_vega > 0 and vega > 0:
            vega_weight = vega / total_vega
            q_val = close * vega_weight
        else:
            q_val = close

        result.at[idx, 'q_value'] = q_val

    logger.debug(
        f"_vega_weighted_q: {n}份合约, total_vega={total_vega:.4f}"
    )
    return result


# ============================================================
# 内部函数6: _composite_vix — 综合VIX加权合成
# ============================================================

def _composite_vix(etf_vix: dict, weights: dict) -> float:
    """加权合成综合VIX: sqrt(sum(w_i * sigma_i^2))

    使用方差加权 (variance weighting) 而非线性加权,
    符合CBOE VIX的方法论。

    Parameters
    ----------
    etf_vix : dict
        {etf_code: vix_value} 各ETF的VIX值
    weights : dict
        {etf_code: weight} 各ETF的权重 (应求和为1)

    Returns
    -------
    float
        合成VIX值; 输入无效时返回 0.0
    """
    if not etf_vix or not weights:
        return 0.0

    total_var = 0.0
    total_weight = 0.0

    for code, vix in etf_vix.items():
        if vix is None or vix <= 0:
            continue
        w = weights.get(code, 0.0)
        total_var += w * (vix ** 2)
        total_weight += w

    if total_var <= 0 or total_weight <= 0:
        return 0.0

    return math.sqrt(total_var)


# ============================================================
# 公开API1: compute_etf_vix — 计算单个ETF的VIX
# ============================================================

def compute_etf_vix(
    conn,
    etf_code: str,
    ts_code: str,
    trade_date: str,
    spot_price: float,
    risk_free_rate: float,
    dividend_yield: float,
    min_contracts: int = 5,
    liquidity_ratio: float = 0.10,
) -> Optional[dict]:
    """计算单个ETF的中国VIX

    完整流程:
        1. 从缓存读取 opt_basic_cache + opt_daily_cache
        2. 按opt_code过滤对应ETF期权
        3. 选取近月合约 (T >= 7天)
        4. 计算远期价格 F
        5. 筛选OTM Put
        6. 过滤低流动性
        7. Vega加权
        8. 方差互换计算
        9. 写入 cn_vix_daily 缓存

    Parameters
    ----------
    conn : sqlite3.Connection
        数据库连接
    etf_code : str
        ETF代码标识 (如 'OP588000.SH')
    ts_code : str
        ETF标的代码 (如 '588000.SH')
    trade_date : str
        交易日期 (如 '20260711')
    spot_price : float
        标的现货价格
    risk_free_rate : float
        无风险利率 (年化)
    dividend_yield : float
        连续股息率 (年化)
    min_contracts : int
        最少合约数阈值 (低于此数返回None, 默认5)
    liquidity_ratio : float
        低流动性过滤比例阈值 (默认 0.10)

    Returns
    -------
    dict | None
        成功时返回:
            {
                'etf_code': str,
                'trade_date': str,
                'cn_vix': float,
                'vix_near': float,
                'vix_next': float | None,
                'forward_price': float,
                'risk_free_rate': float,
                'total_weighted_vega': float,
                'cn_skew': None,
                'n_contracts': int,
            }
        数据不足时返回 None
    """
    try:
        # Step 1: 从缓存读取期权基础数据
        opt_basic = read_vol_table(conn, 'opt_basic_cache')
        if opt_basic.empty:
            logger.warning(f"compute_etf_vix [{etf_code}]: opt_basic_cache 为空")
            return None

        # Step 2: 过滤 opt_code -> 取近月 (T >= 7天)
        # 筛选属于该ETF的期权合约 (opt_code 前缀匹配)
        if 'opt_code' not in opt_basic.columns:
            logger.warning(f"compute_etf_vix [{etf_code}]: opt_basic 缺少 opt_code 列")
            return None

        etf_opts = opt_basic[opt_basic['opt_code'] == etf_code].copy()
        if etf_opts.empty:
            logger.warning(f"compute_etf_vix [{etf_code}]: 无匹配期权合约")
            return None

        # 读取当日期权日线
        opt_daily = read_vol_table(conn, 'opt_daily_cache', start_date=trade_date, end_date=trade_date)
        if opt_daily.empty:
            logger.warning(f"compute_etf_vix [{etf_code}]: opt_daily_cache 当日无数据")
            return None

        # 合并基础数据和日线数据
        merged = etf_opts.merge(opt_daily, on='ts_code', how='inner')
        if merged.empty:
            logger.warning(f"compute_etf_vix [{etf_code}]: 基础与日线合并后为空")
            return None

        # 计算到期时间T
        if 'maturity_date' not in merged.columns:
            logger.warning(f"compute_etf_vix [{etf_code}]: 缺少 maturity_date 列")
            return None

        merged['maturity_date'] = pd.to_datetime(merged['maturity_date'])
        merged['trade_dt'] = pd.to_datetime(trade_date, format='%Y%m%d')
        merged['T_days'] = (merged['maturity_date'] - merged['trade_dt']).dt.days
        merged['T'] = merged['T_days'] / 365.0

        # 取近月: T >= 7天 的合约
        merged = merged[merged['T_days'] >= 7].copy()
        if merged.empty:
            logger.warning(f"compute_etf_vix [{etf_code}]: 无T>=7天的合约")
            return None

        # 取最近的到期月份
        nearest_expiry = merged['T_days'].min()
        near_month = merged[merged['T_days'] == nearest_expiry].copy()

        # Step 3: 计算远期价F
        T_near = nearest_expiry / 365.0
        F = _calc_forward_price(spot_price, risk_free_rate, dividend_yield, T_near)
        logger.info(f"compute_etf_vix [{etf_code}]: F={F:.4f}, T={T_near:.4f}, S={spot_price:.4f}")

        # Step 4: 筛选OTM Put
        otm_puts = _prepare_otm_puts(near_month, F)
        if len(otm_puts) < min_contracts:
            logger.warning(
                f"compute_etf_vix [{etf_code}]: 虚值Put仅{len(otm_puts)}条, "
                f"不足min_contracts={min_contracts}"
            )
            return None

        # Step 5: 过滤低流动性
        avg_vol = otm_puts['vol'].mean()
        otm_puts = _filter_low_volume(otm_puts, avg_vol, ratio=liquidity_ratio)
        if len(otm_puts) < 3:
            logger.warning(
                f"compute_etf_vix [{etf_code}]: 流动性过滤后仅{len(otm_puts)}条, 不足3条"
            )
            return None

        # Step 6: Vega加权
        weighted = _vega_weighted_q(otm_puts, spot_price, risk_free_rate, dividend_yield, T_near)
        if weighted.empty:
            return None

        total_weighted_vega = weighted['vega'].sum()

        # Step 7: 方差互换计算
        strikes = weighted['exercise_price'].tolist()
        q_values = weighted['q_value'].tolist()
        delta_ks = weighted['delta_k'].tolist()

        var_result = _calc_var_swap(strikes, q_values, delta_ks, T_near, F)
        cn_vix = var_result['vix_annualized']

        # 次月合约 (可选)
        vix_next = None
        next_expiries = merged[merged['T_days'] > nearest_expiry]
        if not next_expiries.empty:
            next_expiry = next_expiries['T_days'].min()
            next_month = merged[merged['T_days'] == next_expiry].copy()
            T_next = next_expiry / 365.0
            F_next = _calc_forward_price(spot_price, risk_free_rate, dividend_yield, T_next)
            next_puts = _prepare_otm_puts(next_month, F_next)
            if len(next_puts) >= min_contracts:
                avg_vol_next = next_puts['vol'].mean()
                next_puts = _filter_low_volume(next_puts, avg_vol_next, ratio=liquidity_ratio)
                if len(next_puts) >= 3:
                    w_next = _vega_weighted_q(next_puts, spot_price, risk_free_rate, dividend_yield, T_next)
                    if not w_next.empty:
                        next_result = _calc_var_swap(
                            w_next['exercise_price'].tolist(),
                            w_next['q_value'].tolist(),
                            w_next['delta_k'].tolist(),
                            T_next, F_next,
                        )
                        vix_next = next_result['vix_annualized']

        result = {
            'etf_code': etf_code,
            'trade_date': trade_date,
            'cn_vix': round(cn_vix, 4),
            'vix_near': round(cn_vix, 4),
            'vix_next': round(vix_next, 4) if vix_next is not None else None,
            'forward_price': round(F, 6),
            'risk_free_rate': risk_free_rate,
            'total_weighted_vega': round(total_weighted_vega, 4),
            'cn_skew': None,
            'n_contracts': len(weighted),
        }

        # Step 8: 写入缓存
        try:
            write_df = pd.DataFrame([result])
            write_cn_vix_daily(conn, write_df)
            logger.info(f"compute_etf_vix [{etf_code}]: cn_vix={cn_vix:.2f}, 写入cn_vix_daily成功")
        except Exception as e:
            logger.error(f"compute_etf_vix [{etf_code}]: 写入缓存失败: {e}")

        return result

    except Exception as e:
        logger.error(f"compute_etf_vix [{etf_code}] 异常: {e}", exc_info=True)
        return None


# ============================================================
# 公开API2: compute_composite_vix — 加权合成综合VIX
# ============================================================

# 默认权重: 科创50=0.4, 沪深300=0.4, 上证50=0.2
_DEFAULT_WEIGHTS = {
    'OP588000.SH': 0.4,
    'OP510300.SH': 0.4,
    'OP510050.SH': 0.2,
}

# ETF代码 -> 列名映射
_ETF_CODE_MAP = {
    'OP588000.SH': 'kechuang_vix',
    'OP510300.SH': 'hs300_vix',
    'OP510050.SH': 'etf50_vix',
}


def compute_composite_vix(
    conn,
    trade_date: str,
    weights: dict = None,
) -> Optional[dict]:
    """加权合成综合中国VIX

    从 cn_vix_daily 读取各ETF当日VIX, 使用方差加权法合成。

    Parameters
    ----------
    conn : sqlite3.Connection
        数据库连接
    trade_date : str
        交易日期 (如 '20260711')
    weights : dict | None
        各ETF权重字典; 为None时使用默认权重

    Returns
    -------
    dict | None
        成功时返回:
            {
                'trade_date': str,
                'cn_vix': float,
                'kechuang_vix': float | None,
                'hs300_vix': float | None,
                'etf50_vix': float | None,
            }
        数据不足时返回 None
    """
    try:
        if weights is None:
            weights = _DEFAULT_WEIGHTS

        # 从cn_vix_daily读取当日数据
        cn_vix_df = read_vol_table(conn, 'cn_vix_daily', start_date=trade_date, end_date=trade_date)
        if cn_vix_df.empty:
            logger.warning(f"compute_composite_vix: cn_vix_daily 当日无数据 ({trade_date})")
            return None

        # 提取各ETF VIX
        etf_vix = {}
        component_vix = {}
        for etf_code, col_name in _ETF_CODE_MAP.items():
            row = cn_vix_df[cn_vix_df['etf_code'] == etf_code]
            if not row.empty and len(row) > 0:
                vix_val = row.iloc[0].get('cn_vix')
                if vix_val is not None and vix_val > 0:
                    etf_vix[etf_code] = vix_val
                    component_vix[col_name] = round(vix_val, 4)
                else:
                    component_vix[col_name] = None
            else:
                component_vix[col_name] = None

        if len(etf_vix) < 2:
            logger.warning(
                f"compute_composite_vix: 有效ETF仅{len(etf_vix)}个, 不足2个"
            )
            return None

        # 加权合成
        cn_vix = _composite_vix(etf_vix, weights)

        if cn_vix <= 0:
            logger.warning("compute_composite_vix: 合成VIX<=0, 返回None")
            return None

        result = {
            'trade_date': trade_date,
            'cn_vix': round(cn_vix, 4),
            'kechuang_vix': component_vix.get('kechuang_vix'),
            'hs300_vix': component_vix.get('hs300_vix'),
            'etf50_vix': component_vix.get('etf50_vix'),
        }

        # 写入缓存
        try:
            weights_str = ','.join([str(weights.get(k, 0)) for k in _DEFAULT_WEIGHTS.keys()])
            write_data = result.copy()
            write_data['weights'] = weights_str
            write_df = pd.DataFrame([write_data])
            write_cn_vix_composite(conn, write_df)
            logger.info(
                f"compute_composite_vix: 综合VIX={cn_vix:.2f}, "
                f"kechuang={component_vix.get('kechuang_vix')}, "
                f"hs300={component_vix.get('hs300_vix')}, "
                f"etf50={component_vix.get('etf50_vix')}"
            )
        except Exception as e:
            logger.error(f"compute_composite_vix: 写入缓存失败: {e}")

        return result

    except Exception as e:
        logger.error(f"compute_composite_vix 异常: {e}", exc_info=True)
        return None

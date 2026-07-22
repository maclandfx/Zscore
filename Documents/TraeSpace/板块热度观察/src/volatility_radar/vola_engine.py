"""
波动率引擎 (vola_engine)
=========================
Merton模型期权定价 + Newton-Raphson隐含波动率求解 + Put-Call Parity校验 + IV比值计算

核心公式:
    Call: C = S*e^(-qT)*N(d1) - K*e^(-rT)*N(d2)
    Put:  P = K*e^(-rT)*N(-d2) - S*e^(-qT)*N(-d1)
    d1 = [ln(S/K) + (r - q + sigma^2/2)*T] / (sigma*sqrt(T))
    d2 = d1 - sigma*sqrt(T)

性能优化:
    - 用 math.erf 实现 _norm_cdf (比 scipy.stats.norm.cdf 快约10x)
    - 纯标量运算, 无 numpy/scipy 依赖
"""
import math

__all__ = [
    'bs_price',
    'bs_vega',
    'solve_iv',
    'check_put_call_parity',
    'compute_iv_ratio',
]

_SQRT_2PI = math.sqrt(2.0 * math.pi)
_SQRT_2 = math.sqrt(2.0)


# ============================================================
# 内部辅助函数: 正态分布CDF/PDF
# ============================================================

def _norm_cdf(x: float) -> float:
    """标准正态分布累积分布函数 (CDF)

    用 math.erf 实现, 比 scipy.stats.norm.cdf 快约10倍:
        N(x) = 0.5 * (1 + erf(x / sqrt(2)))
    """
    return 0.5 * (1.0 + math.erf(x / _SQRT_2))


def _norm_pdf(x: float) -> float:
    """标准正态分布概率密度函数 (PDF)

        phi(x) = exp(-0.5 * x^2) / sqrt(2*pi)
    """
    return math.exp(-0.5 * x * x) / _SQRT_2PI


# ============================================================
# 函数1: bs_price — Merton模型期权定价
# ============================================================

def bs_price(S, K, r, q, T, sigma, option_type='put'):
    """
    Merton模型期权定价（含连续股息率q）

    Call: C = S*e^(-qT)*N(d1) - K*e^(-rT)*N(d2)
    Put:  P = K*e^(-rT)*N(-d2) - S*e^(-qT)*N(-d1)

    d1 = [ln(S/K) + (r - q + sigma^2/2)*T] / (sigma*sqrt(T))
    d2 = d1 - sigma*sqrt(T)

    Parameters
    ----------
    S : float
        标的资产现货价格
    K : float
        行权价
    r : float
        无风险利率 (年化)
    q : float
        连续股息率 (年化)
    T : float
        到期时间 (年化, 如 0.25 = 3个月)
    sigma : float
        波动率 (年化)
    option_type : str
        期权类型, 'call' 或 'put' (默认 'put')

    Returns
    -------
    float
        期权理论价格; T<=0 时返回内在价值
    """
    # S<=0 或 K<=0: 无法计算对数, 返回内在价值
    if S <= 0 or K <= 0:
        if option_type == 'call':
            return max(S - K, 0.0) if S > 0 else 0.0
        else:
            return max(K - S, 0.0) if K > 0 else 0.0

    # T<=0: 到期, 返回内在价值
    if T <= 0:
        if option_type == 'call':
            return max(S - K, 0.0)
        else:
            return max(K - S, 0.0)

    sqrt_T = math.sqrt(T)
    d1 = (math.log(S / K) + (r - q + 0.5 * sigma * sigma) * T) / (sigma * sqrt_T)
    d2 = d1 - sigma * sqrt_T

    if option_type == 'call':
        return S * math.exp(-q * T) * _norm_cdf(d1) - K * math.exp(-r * T) * _norm_cdf(d2)
    else:  # put
        return K * math.exp(-r * T) * _norm_cdf(-d2) - S * math.exp(-q * T) * _norm_cdf(-d1)


# ============================================================
# 函数2: bs_vega — Vega计算
# ============================================================

def bs_vega(S, K, r, q, T, sigma):
    """
    计算Vega = S*e^(-qT)*phi(d1)*sqrt(T)

    Vega是期权价格对波动率的偏导数, 对Call和Put相同。

    Parameters
    ----------
    S, K, r, q, T, sigma : float
        同 bs_price

    Returns
    -------
    float
        Vega值; T<=0 时返回 0.0
    """
    if S <= 0 or K <= 0 or T <= 0:
        return 0.0

    sqrt_T = math.sqrt(T)
    d1 = (math.log(S / K) + (r - q + 0.5 * sigma * sigma) * T) / (sigma * sqrt_T)
    return S * math.exp(-q * T) * _norm_pdf(d1) * sqrt_T


# ============================================================
# 函数3: solve_iv — Newton-Raphson隐含波动率求解
# ============================================================

def _solve_iv_bisection(option_price, S, K, r, q, T, option_type,
                         low=0.01, high=5.0, tolerance=1e-6, max_iter=100):
    """
    二分法求解隐含波动率 (Newton-Raphson失效时的fallback)

    当vega趋近于0时(深度价内/价外或临近到期), Newton-Raphson除法不稳定,
    切换到二分法保证数值稳定性。

    Parameters
    ----------
    option_price : float
        目标期权价格
    S, K, r, q, T : float
        同 bs_price
    option_type : str
        'call' 或 'put'
    low, high : float
        二分法搜索区间下限/上限
    tolerance : float
        价格收敛容差
    max_iter : int
        最大迭代次数

    Returns
    -------
    tuple(float, bool)
        (iv, converged)
    """
    # 确保区间端点的BS价格包含目标价格
    price_low = bs_price(S, K, r, q, T, low, option_type)
    price_high = bs_price(S, K, r, q, T, high, option_type)

    # 如果目标价格不在区间内, 尝试返回端点
    if option_price <= price_low:
        return (low, True)
    if option_price >= price_high:
        return (high, False)

    mid = (low + high) / 2.0
    for _ in range(max_iter):
        mid = (low + high) / 2.0
        price = bs_price(S, K, r, q, T, mid, option_type)

        if abs(price - option_price) < tolerance:
            return (mid, True)

        # BS价格是sigma的增函数
        if price < option_price:
            low = mid
        else:
            high = mid

    return (mid, False)


def solve_iv(option_price, S, K, r, q, T, option_type='put',
             max_iter=100, tolerance=1e-6, iv_min=0.01, iv_max=5.0,
             vega_threshold=1e-8):
    """
    Newton-Raphson求解隐含波动率

    算法:
        1. 初始值: Brenner-Subrahmanyam近似
              sigma0 ≈ sqrt(2*pi/T) * (option_price / S)
        2. 迭代: sigma_{n+1} = sigma_n - (BS_price(sigma_n) - target) / vega(sigma_n)
        3. vega < vega_threshold 时切换到二分法 _solve_iv_bisection
        4. T <= 0.003 (< 1天) 时返回 (0.0, False)
        5. 未收敛返回最后值 + converged=False

    Parameters
    ----------
    option_price : float
        目标期权价格 (市场价)
    S, K, r, q, T : float
        同 bs_price
    option_type : str
        'call' 或 'put' (默认 'put')
    max_iter : int
        Newton-Raphson最大迭代次数
    tolerance : float
        价格收敛容差
    iv_min, iv_max : float
        IV裁剪范围
    vega_threshold : float
        vega低于此值时切换二分法

    Returns
    -------
    tuple(float, bool)
        (iv, converged)
    """
    # option_price无效: 无法反推IV
    if option_price is None or option_price <= 0:
        return (0.0, False)

    # S或K无效: 无法计算
    if S <= 0 or K <= 0:
        return (0.0, False)

    # T极小: 内在价值无法反推IV, 直接返回
    if T <= 0.003:
        return (0.0, False)

    # Brenner-Subrahmanyam初始值
    sigma = math.sqrt(2.0 * math.pi / T) * (option_price / S)
    sigma = max(iv_min, min(iv_max, sigma))

    for _ in range(max_iter):
        price = bs_price(S, K, r, q, T, sigma, option_type)
        vega = bs_vega(S, K, r, q, T, sigma)

        diff = price - option_price

        # 价格收敛
        if abs(diff) < tolerance:
            return (max(iv_min, min(iv_max, sigma)), True)

        # vega过小: Newton-Raphson除法不稳定, 切换二分法
        if vega < vega_threshold:
            return _solve_iv_bisection(
                option_price, S, K, r, q, T, option_type,
                low=iv_min, high=iv_max, tolerance=tolerance,
                max_iter=max_iter)

        # Newton-Raphson步进
        sigma = sigma - diff / vega
        sigma = max(iv_min, min(iv_max, sigma))

    # 未收敛
    return (max(iv_min, min(iv_max, sigma)), False)


# ============================================================
# 函数4: check_put_call_parity — Put-Call Parity校验
# ============================================================

def check_put_call_parity(C, P, K, S, r, q, T):
    """
    检验Put-Call Parity: C - P = S*e^(-qT) - K*e^(-rT)

    返回偏差百分比: |实际(C-P) - 理论| / S * 100

    偏差范围参考:
        < 2%   -> 高质量, 正常使用
        2-5%   -> 中等, 使用但标记
        > 5%   -> 低质量, 标记不可信

    Parameters
    ----------
    C : float
        Call期权价格
    P : float
        Put期权价格
    K : float
        行权价
    S : float
        标的资产价格
    r : float
        无风险利率
    q : float
        连续股息率
    T : float
        到期时间 (年化)

    Returns
    -------
    float
        偏差百分比 (始终非负)
    """
    # S<=0: 无法计算偏差百分比, 返回无穷大表示极端偏离
    if S <= 0:
        return float('inf')

    theoretical = S * math.exp(-q * T) - K * math.exp(-r * T)
    actual = C - P
    return abs(actual - theoretical) / S * 100.0


# ============================================================
# 函数5: compute_iv_ratio — IV比值计算
# ============================================================

def compute_iv_ratio(iv_dict, numerator, denominator, min_denominator=0.05):
    """
    计算IV比值 (如 科创50IV / 沪深300IV)

    分母保护: 分母IV < min_denominator 时标记 low_confidence=True, 不输出比值。

    Parameters
    ----------
    iv_dict : dict
        {code: iv_value} 字典, 如 {'588000': 0.285, '510300': 0.162}
    numerator : str
        分母的key (如 '588000')
    denominator : str
        分母的key (如 '510300')
    min_denominator : float
        分母IV下限保护阈值 (默认0.05=5%)

    Returns
    -------
    dict
        {'ratio': float|None, 'low_confidence': bool}
    """
    iv_num = iv_dict.get(numerator)
    iv_den = iv_dict.get(denominator)

    # 分子或分母缺失
    if iv_num is None or iv_den is None:
        return {'ratio': None, 'low_confidence': True}

    # 分母过小, 标记低置信度
    if iv_den < min_denominator:
        return {'ratio': None, 'low_confidence': True}

    return {'ratio': iv_num / iv_den, 'low_confidence': False}

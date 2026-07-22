"""SKEW尾部风险指数计算

公式:
    偏度系数 = Σ[ΔKᵢ/Kᵢ³ × Q(Kᵢ)] / σ³ × T^(3/2)
    SKEW = 100 - 10 × 偏度系数
"""
import math
from typing import List


def calc_skew_index(weighted_third_moment: float, variance: float, T: float) -> float:
    """计算SKEW指数

    Args:
        weighted_third_moment: Σ[ΔKᵢ/Kᵢ³ × Q(Kᵢ)]
        variance: 方差 (σ²)
        T: 剩余期限 (年化)

    Returns:
        SKEW值 (通常100-150)
    """
    if variance <= 0 or T <= 0:
        return 100.0
    sigma_cubed = variance ** 1.5
    t_pow = T ** 1.5
    skewness_coeff = weighted_third_moment / (sigma_cubed * t_pow)
    return 100.0 - 10.0 * skewness_coeff


def calc_third_moment(strikes: List[float], q_values: List[float], delta_k: List[float]) -> float:
    """计算加权三阶矩"""
    result = 0.0
    for K, Q, dK in zip(strikes, q_values, delta_k):
        if K > 0:
            result += dK / (K ** 3) * Q
    return result

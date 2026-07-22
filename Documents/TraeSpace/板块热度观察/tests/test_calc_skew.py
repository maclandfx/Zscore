"""calc_skew 单元测试"""
import math
import pytest


def test_calc_skew_symmetric():
    """对称分布偏度为0，SKEW应为100"""
    from src.volatility_radar.calc_skew import calc_skew_index
    weighted_third_moment = 0.0
    variance = 0.04
    T = 30 / 365.0
    skew = calc_skew_index(weighted_third_moment, variance, T)
    assert skew == 100.0


def test_calc_skew_positive_skew():
    """正偏度（左尾长）→ SKEW > 100"""
    from src.volatility_radar.calc_skew import calc_skew_index
    weighted_third_moment = -0.001
    variance = 0.04
    T = 30 / 365.0
    skew = calc_skew_index(weighted_third_moment, variance, T)
    assert skew > 100


def test_calc_skew_zero_variance():
    """方差为零时应返回100"""
    from src.volatility_radar.calc_skew import calc_skew_index
    skew = calc_skew_index(0.0, 0.0, 0.1)
    assert skew == 100.0


def test_fetch_vvix_cboe_exists():
    """VVIX采集函数存在且可被调用"""
    from src.volatility_radar.data_fetcher import fetch_vvix_cboe, fetch_skew_cboe
    import inspect
    assert callable(fetch_vvix_cboe)
    assert callable(fetch_skew_cboe)

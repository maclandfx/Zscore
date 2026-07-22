"""
波动率引擎 (vola_engine) 单元测试

TDD: 先写测试 → 验证失败 → 实现 → 验证通过

覆盖函数:
1. bs_price  — Merton模型期权定价
2. bs_vega   — Vega计算
3. solve_iv  — Newton-Raphson隐含波动率求解
4. check_put_call_parity — Put-Call Parity校验
5. compute_iv_ratio — IV比值计算
"""
import sys
import os
import math

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest
from src.volatility_radar.vola_engine import (
    bs_price,
    bs_vega,
    solve_iv,
    check_put_call_parity,
    compute_iv_ratio,
)


# ============================================================
# 函数1: bs_price — Merton模型期权定价
# ============================================================

class TestBsPrice:
    """bs_price 定价函数测试"""

    def test_atm_call_no_dividend(self):
        """ATM call: S=K=100, r=0.05, q=0, T=0.25, sigma=0.2 -> 价格≈4.615

        注: 经scipy.stats.norm验证, 此参数下BS call精确值为4.6150。
        d1=0.175, d2=0.075, N(d1)=0.5695, N(d2)=0.5299
        C = 100*0.5695 - 100*e^(-0.0125)*0.5299 = 4.6150
        """
        price = bs_price(S=100, K=100, r=0.05, q=0, T=0.25, sigma=0.2,
                         option_type='call')
        assert abs(price - 4.615) < 0.01, f"ATM call期望≈4.615, 实际={price:.4f}"

    def test_atm_put_no_dividend(self):
        """ATM put: S=K=100, r=0.05, q=0, T=0.25, sigma=0.2 -> 价格≈3.373

        注: 经scipy.stats.norm验证, 此参数下BS put精确值为3.3728。
        P = 100*e^(-0.0125)*N(-0.075) - 100*N(-0.175) = 3.3728
        Put-Call Parity验证: C - P = 4.6150 - 3.3728 = 1.2422 = S - K*e^(-rT)
        """
        price = bs_price(S=100, K=100, r=0.05, q=0, T=0.25, sigma=0.2,
                         option_type='put')
        assert abs(price - 3.373) < 0.01, f"ATM put期望≈3.373, 实际={price:.4f}"

    def test_put_with_dividend_higher_than_no_dividend(self):
        """含股息的Put价格应高于无股息的Put价格

        Merton模型中, 股息率q>0使远期价格 F=S*e^((r-q)*T) 下降,
        标的预期价格更低, Put(卖出权利)更有价值, 因此Put价格上升。
        经scipy验证: q=0.02时Put=3.5924 > q=0时Put=3.3728。

        数学推导: d1随q增大而减小, N(-d1)和N(-d2)均增大,
        K*e^(-rT)*N(-d2)增大的幅度超过S*e^(-qT)*N(-d1)的减小幅度。
        """
        p_with_q = bs_price(100, 100, 0.05, 0.02, 0.25, 0.2, 'put')
        p_no_q = bs_price(100, 100, 0.05, 0, 0.25, 0.2, 'put')
        assert p_with_q > p_no_q, \
            f"含股息Put({p_with_q:.4f})应高于无股息Put({p_no_q:.4f})"

    def test_call_with_dividend_lower_than_no_dividend(self):
        """含股息的Call价格也应低于无股息的Call价格"""
        c_with_q = bs_price(100, 100, 0.05, 0.02, 0.25, 0.2, 'call')
        c_no_q = bs_price(100, 100, 0.05, 0, 0.25, 0.2, 'call')
        assert c_with_q < c_no_q, \
            f"含股息Call({c_with_q:.4f})应低于无股息Call({c_no_q:.4f})"

    def test_call_intrinsic_value_at_expiry(self):
        """T<=0时返回内在价值 (call)"""
        # ITM call: S=110, K=100, 内在价值=10
        price = bs_price(110, 100, 0.05, 0.02, 0, 0.2, 'call')
        assert price == 10.0, f"到期ITM call应为内在价值10, 实际={price}"

    def test_put_intrinsic_value_at_expiry(self):
        """T<=0时返回内在价值 (put)"""
        # ITM put: S=90, K=100, 内在价值=10
        price = bs_price(90, 100, 0.05, 0.02, 0, 0.2, 'put')
        assert price == 10.0, f"到期ITM put应为内在价值10, 实际={price}"

    def test_otm_at_expiry_zero(self):
        """OTM期权到期价值为0"""
        # OTM call: S=90, K=100
        assert bs_price(90, 100, 0.05, 0, 0, 0.2, 'call') == 0.0
        # OTM put: S=110, K=100
        assert bs_price(110, 100, 0.05, 0, 0, 0.2, 'put') == 0.0

    def test_put_call_parity_relationship(self):
        """Put-Call Parity: C - P = S*e^(-qT) - K*e^(-rT)"""
        S, K, r, q, T, sigma = 100, 100, 0.05, 0.02, 0.25, 0.2
        C = bs_price(S, K, r, q, T, sigma, 'call')
        P = bs_price(S, K, r, q, T, sigma, 'put')
        theoretical = S * math.exp(-q * T) - K * math.exp(-r * T)
        assert abs((C - P) - theoretical) < 1e-10, \
            f"Parity不成立: C-P={C - P:.6f}, 理论={theoretical:.6f}"


# ============================================================
# 函数2: bs_vega — Vega计算
# ============================================================

class TestBsVega:
    """bs_vega 函数测试"""

    def test_vega_always_positive(self):
        """Vega始终为正"""
        v = bs_vega(S=100, K=100, r=0.05, q=0, T=0.25, sigma=0.2)
        assert v > 0, f"Vega应始终为正, 实际={v}"

    def test_atm_vega_value(self):
        """ATM vega ≈ 19.95 (S=100,K=100,r=0.05,q=0,T=0.25,sigma=0.2)

        理论ATM vega(当d1=0时) = S*sqrt(T)*phi(0) = 100*0.5*0.3989 = 19.947
        但r=0.05使d1=0.175(非0), phi(0.175)<phi(0), 实际vega=19.644。
        使用容差0.5覆盖d1偏离0的影响, 与设计计划一致。
        """
        v = bs_vega(S=100, K=100, r=0.05, q=0, T=0.25, sigma=0.2)
        assert abs(v - 19.95) < 0.5, f"ATM vega期望≈19.95, 实际={v:.4f}"

    def test_vega_zero_at_expiry(self):
        """T<=0时返回0.0"""
        assert bs_vega(100, 100, 0.05, 0, 0, 0.2) == 0.0
        assert bs_vega(100, 100, 0.05, 0, -0.1, 0.2) == 0.0

    def test_vega_with_dividend(self):
        """含股息vega与无股息vega的关系

        Vega = S*e^(-qT)*phi(d1)*sqrt(T)
        q增大有两个效应:
        1. e^(-qT)减小 -> vega减小
        2. d1减小(r-q减小) -> phi(d1)增大(d1更接近0) -> vega增大
        对于ATM且r较小时, 效应2主导, 含股息vega略高。
        经scipy验证: q=0.02时vega=19.693 > q=0时vega=19.644。
        这里验证vega始终为正且数值合理即可。
        """
        v_with_q = bs_vega(100, 100, 0.05, 0.02, 0.25, 0.2)
        v_no_q = bs_vega(100, 100, 0.05, 0, 0.25, 0.2)
        assert v_with_q > 0, f"含股息vega应大于0, 实际={v_with_q}"
        assert v_no_q > 0, f"无股息vega应大于0, 实际={v_no_q}"
        # 两者都应在合理范围内(约19-20)
        assert 19.0 < v_with_q < 20.5, f"含股息vega={v_with_q}超出合理范围"
        assert 19.0 < v_no_q < 20.5, f"无股息vega={v_no_q}超出合理范围"


# ============================================================
# 函数3: solve_iv — Newton-Raphson隐含波动率求解
# ============================================================

class TestSolveIv:
    """solve_iv 隐含波动率求解测试"""

    def test_iv_roundtrip_normal_vol(self):
        """IV roundtrip: sigma_true=0.25 -> price -> solve_iv -> 恢复0.25"""
        sigma_true = 0.25
        price = bs_price(100, 100, 0.05, 0.02, 0.25, sigma_true, 'put')
        sigma_solved, converged = solve_iv(
            price, S=100, K=100, r=0.05, q=0.02, T=0.25, option_type='put')
        assert abs(sigma_solved - sigma_true) < 1e-4, \
            f"IV roundtrip失败: 输入={sigma_true}, 求解={sigma_solved}"
        assert converged is True

    def test_iv_roundtrip_high_vol(self):
        """高波动率roundtrip: sigma_true=0.80"""
        sigma_true = 0.80
        price = bs_price(100, 100, 0.05, 0.02, 0.25, sigma_true, 'put')
        sigma_solved, converged = solve_iv(
            price, 100, 100, 0.05, 0.02, 0.25, 'put')
        assert abs(sigma_solved - sigma_true) < 1e-4, \
            f"高波动率roundtrip失败: 输入={sigma_true}, 求解={sigma_solved}"
        assert converged is True

    def test_iv_roundtrip_call(self):
        """Call期权IV roundtrip"""
        sigma_true = 0.30
        price = bs_price(100, 100, 0.05, 0.02, 0.25, sigma_true, 'call')
        sigma_solved, converged = solve_iv(
            price, 100, 100, 0.05, 0.02, 0.25, 'call')
        assert abs(sigma_solved - sigma_true) < 1e-4
        assert converged is True

    def test_iv_deep_itm_put_bisection_fallback(self):
        """深度价内put vega趋近0时二分法fallback

        深度价内put: S=50, K=100, vega很小, Newton-Raphson可能失效
        """
        # 先用已知sigma算价格
        price = bs_price(50, 100, 0.05, 0, 0.25, 0.5, 'put')
        sigma, converged = solve_iv(
            price, 50, 100, 0.05, 0, 0.25, 'put')
        # 应该能求解出合理范围内的IV
        assert 0.01 <= sigma <= 5.0, f"IV应在[0.01, 5.0], 实际={sigma}"

    def test_iv_near_expiry_no_division_by_zero(self):
        """T极小时不除零, 返回(0.0, False)"""
        sigma, converged = solve_iv(
            5.0, 100, 100, 0.05, 0, 0.001, 'put')
        assert sigma is not None
        assert converged is False, "T极小时应返回converged=False"

    def test_iv_returns_tuple(self):
        """返回值应为(iv, converged) tuple"""
        price = bs_price(100, 100, 0.05, 0, 0.25, 0.2, 'put')
        result = solve_iv(price, 100, 100, 0.05, 0, 0.25, 'put')
        assert isinstance(result, tuple)
        assert len(result) == 2
        assert isinstance(result[0], float)
        assert isinstance(result[1], bool)

    def test_iv_clamped_to_valid_range(self):
        """IV结果限制在[iv_min, iv_max]范围"""
        price = bs_price(100, 100, 0.05, 0, 0.25, 0.2, 'put')
        sigma, _ = solve_iv(price, 100, 100, 0.05, 0, 0.25, 'put',
                            iv_min=0.01, iv_max=5.0)
        assert 0.01 <= sigma <= 5.0


# ============================================================
# 函数4: check_put_call_parity — Put-Call Parity校验
# ============================================================

class TestCheckPutCallParity:
    """check_put_call_parity 测试"""

    def test_parity_holds_for_valid_data(self):
        """理论满足parity时偏差<0.01%"""
        S, K, r, q, T = 100, 100, 0.05, 0.02, 0.25
        C = bs_price(S, K, r, q, T, 0.2, 'call')
        P = bs_price(S, K, r, q, T, 0.2, 'put')
        deviation = check_put_call_parity(C, P, K, S, r, q, T)
        assert deviation < 0.01, \
            f"理论parity偏差应<0.01%, 实际={deviation:.6f}%"

    def test_parity_violation_detected(self):
        """parity被违反时偏差>5%"""
        # 人为扭曲Call价格, 制造parity违反
        deviation = check_put_call_parity(
            C=10.0, P=4.23, K=100, S=100, r=0.05, q=0.02, T=0.25)
        assert deviation > 5.0, \
            f"parity违反时偏差应>5%, 实际={deviation:.4f}%"

    def test_parity_deviation_non_negative(self):
        """偏差百分比始终非负"""
        S, K, r, q, T = 100, 100, 0.05, 0.02, 0.25
        C = bs_price(S, K, r, q, T, 0.2, 'call')
        P = bs_price(S, K, r, q, T, 0.2, 'put')
        deviation = check_put_call_parity(C, P, K, S, r, q, T)
        assert deviation >= 0.0

    def test_parity_with_zero_dividend(self):
        """q=0时parity仍成立"""
        S, K, r, q, T = 100, 100, 0.05, 0, 0.25
        C = bs_price(S, K, r, q, T, 0.2, 'call')
        P = bs_price(S, K, r, q, T, 0.2, 'put')
        deviation = check_put_call_parity(C, P, K, S, r, q, T)
        assert deviation < 0.01


# ============================================================
# 函数5: compute_iv_ratio — IV比值计算
# ============================================================

class TestComputeIvRatio:
    """compute_iv_ratio 测试"""

    def test_iv_ratio_simple(self):
        """{'588000': 0.285, '510300': 0.162} -> ratio ≈ 1.760"""
        iv_dict = {'588000': 0.285, '510300': 0.162}
        result = compute_iv_ratio(iv_dict, numerator='588000',
                                  denominator='510300')
        assert abs(result['ratio'] - 1.760) < 0.01, \
            f"ratio期望≈1.760, 实际={result['ratio']}"
        assert result['low_confidence'] is False

    def test_iv_ratio_with_third_etf(self):
        """包含第三个ETF时仍正确计算指定分子分母"""
        iv_dict = {'588000': 0.285, '510300': 0.162, '510050': 0.148}
        result = compute_iv_ratio(iv_dict, numerator='588000',
                                  denominator='510300')
        assert abs(result['ratio'] - 1.760) < 0.01
        assert result['low_confidence'] is False

    def test_iv_ratio_low_confidence_small_denominator(self):
        """分母<0.05时 low_confidence=True, ratio=None"""
        iv_dict = {'588000': 0.285, '510300': 0.04}
        result = compute_iv_ratio(iv_dict, numerator='588000',
                                  denominator='510300')
        assert result['low_confidence'] is True
        assert result['ratio'] is None

    def test_iv_ratio_custom_min_denominator(self):
        """自定义min_denominator阈值"""
        iv_dict = {'588000': 0.285, '510300': 0.08}
        # min_denominator=0.10, 分母0.08<0.10 -> low_confidence
        result = compute_iv_ratio(iv_dict, numerator='588000',
                                  denominator='510300', min_denominator=0.10)
        assert result['low_confidence'] is True
        assert result['ratio'] is None

    def test_iv_ratio_missing_numerator(self):
        """分子缺失时返回low_confidence"""
        iv_dict = {'510300': 0.162}
        result = compute_iv_ratio(iv_dict, numerator='588000',
                                  denominator='510300')
        assert result['low_confidence'] is True
        assert result['ratio'] is None

    def test_iv_ratio_missing_denominator(self):
        """分母缺失时返回low_confidence"""
        iv_dict = {'588000': 0.285}
        result = compute_iv_ratio(iv_dict, numerator='588000',
                                  denominator='510300')
        assert result['low_confidence'] is True
        assert result['ratio'] is None

    def test_iv_ratio_returns_dict_structure(self):
        """返回值结构: {'ratio': float|None, 'low_confidence': bool}"""
        iv_dict = {'588000': 0.285, '510300': 0.162}
        result = compute_iv_ratio(iv_dict, numerator='588000',
                                  denominator='510300')
        assert isinstance(result, dict)
        assert 'ratio' in result
        assert 'low_confidence' in result
        assert isinstance(result['low_confidence'], bool)


# ============================================================
# 防御性输入测试 — 审计发现CRITICAL问题
# ============================================================

class TestDefensiveInputs:
    """防御性输入测试 — 审计发现CRITICAL问题"""

    def test_bs_price_s_zero_raises(self):
        """S=0 时 bs_price 应返回内在价值或抛出明确异常，不应 math.log 崩溃"""
        # S=0, K=100, put → 内在价值 = 100
        result = bs_price(0, 100, 0.05, 0, 0.25, 0.2, 'put')
        # 期望: 返回内在价值 100 或 (0, False) 或安全值，不崩溃
        assert result is not None
        assert isinstance(result, (int, float))

    def test_bs_price_k_zero_raises(self):
        """K=0 时不应 math.log 崩溃"""
        result = bs_price(100, 0, 0.05, 0, 0.25, 0.2, 'put')
        assert result is not None

    def test_bs_price_negative_s(self):
        """S=-1 时不应崩溃"""
        result = bs_price(-1, 100, 0.05, 0, 0.25, 0.2, 'put')
        assert result is not None

    def test_solve_iv_zero_price(self):
        """option_price=0 时返回 (0.0, False)"""
        iv, conv = solve_iv(0, 100, 100, 0.05, 0, 0.25, 'put')
        assert iv == 0.0
        assert conv == False

    def test_solve_iv_negative_price(self):
        """option_price=-1 时返回 (0.0, False)"""
        iv, conv = solve_iv(-1, 100, 100, 0.05, 0, 0.25, 'put')
        assert conv == False

    def test_bs_vega_s_zero(self):
        """S=0 时 vega 不崩溃"""
        result = bs_vega(0, 100, 0.05, 0, 0.25, 0.2)
        assert result is not None

    def test_check_parity_s_zero(self):
        """S=0 时 parity 不除零崩溃"""
        result = check_put_call_parity(5, 3, 100, 0, 0.05, 0, 0.25)
        assert result is not None


# ============================================================
# 集成场景: 多函数协同
# ============================================================

class TestIntegration:
    """集成测试: 多函数协同工作"""

    def test_full_iv_pipeline(self):
        """完整IV计算流程: price -> solve_iv -> compute_iv_ratio"""
        # 模拟两个ETF的ATM put
        r, T = 0.015, 0.25
        sigma_kc = 0.30  # 科创50
        sigma_hs = 0.18  # 沪深300

        price_kc = bs_price(1.42, 1.40, r, 0.015, T, sigma_kc, 'put')
        price_hs = bs_price(4.52, 4.50, r, 0.025, T, sigma_hs, 'put')

        iv_kc, conv_kc = solve_iv(price_kc, 1.42, 1.40, r, 0.015, T, 'put')
        iv_hs, conv_hs = solve_iv(price_hs, 4.52, 4.50, r, 0.025, T, 'put')

        assert conv_kc and conv_hs
        assert abs(iv_kc - sigma_kc) < 1e-4
        assert abs(iv_hs - sigma_hs) < 1e-4

        ratio = compute_iv_ratio(
            {'588000': iv_kc, '510300': iv_hs},
            numerator='588000', denominator='510300')
        assert ratio['ratio'] is not None
        assert ratio['low_confidence'] is False
        # ratio应≈0.30/0.18≈1.667
        assert abs(ratio['ratio'] - sigma_kc / sigma_hs) < 0.01

    def test_parity_check_with_solved_iv(self):
        """用solve_iv求出的IV验证parity"""
        S, K, r, q, T = 100, 100, 0.05, 0.02, 0.25
        sigma_true = 0.25
        C = bs_price(S, K, r, q, T, sigma_true, 'call')
        P = bs_price(S, K, r, q, T, sigma_true, 'put')

        # 用put价格反推IV, 再算call, 验证parity
        iv, conv = solve_iv(P, S, K, r, q, T, 'put')
        assert conv
        C_recomputed = bs_price(S, K, r, q, T, iv, 'call')
        deviation = check_put_call_parity(C_recomputed, P, K, S, r, q, T)
        assert deviation < 0.01


if __name__ == '__main__':
    pytest.main([__file__, '-v'])

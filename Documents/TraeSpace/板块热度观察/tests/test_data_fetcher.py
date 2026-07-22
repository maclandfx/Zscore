"""数据获取层 (data_fetcher) 单元测试

测试覆盖五层可测试管道：
  1. filter_contracts       - 按 opt_code 过滤目标ETF期权
  2. join_basic_daily       - daily ← basic left join
  3. select_atm_option      - ATM筛选 + 近月切换
  4. get_risk_free_rate     - 3M Shibor 无风险利率
  5. fetch_vix_with_fallback - VIX三级降级链

注意：全部使用 mock 数据和 lambda 函数，不调用真实 API。
"""
import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

import pytest
import pandas as pd
import numpy as np

from volatility_radar import data_fetcher
from volatility_radar.data_fetcher import (
    TARGET_ETF,
    filter_contracts,
    join_basic_daily,
    select_atm_option,
    get_risk_free_rate,
    fetch_vix_with_fallback,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def reset_vix_state():
    """每个测试前重置 VIX 全局状态，保证测试隔离"""
    data_fetcher._vix_fail_count = 0
    data_fetcher._vix_last_good = None
    yield
    data_fetcher._vix_fail_count = 0
    data_fetcher._vix_last_good = None


# ===========================================================================
# 1. filter_contracts
# ===========================================================================

class TestFilterContracts:
    """按 opt_code 过滤目标ETF期权"""

    def test_filters_target_etfs(self):
        """输入含4个opt_code（3个目标+1个非目标），过滤后返回3行"""
        df = pd.DataFrame({
            'opt_code': ['OP588000.SH', 'OP510300.SH', 'OP510050.SH', 'OP999999.SH'],
            'ts_code': ['10000001.SH', '10000002.SH', '10000003.SH', '10000004.SH'],
        })
        result = filter_contracts(df)
        assert len(result) == 3
        assert set(result['opt_code']) == {'OP588000.SH', 'OP510300.SH', 'OP510050.SH'}

    def test_empty_dataframe(self):
        """空DataFrame返回空"""
        result = filter_contracts(pd.DataFrame())
        assert result.empty

    def test_no_opt_code_column(self):
        """没有opt_code列时返回空DataFrame"""
        df = pd.DataFrame({'ts_code': ['000001.SZ', '000002.SZ']})
        result = filter_contracts(df)
        assert result.empty

    def test_none_input(self):
        """None输入返回空DataFrame"""
        result = filter_contracts(None)
        assert result.empty


# ===========================================================================
# 2. join_basic_daily
# ===========================================================================

class TestJoinBasicDaily:
    """daily ← basic ON ts_code, left join"""

    def test_filters_unmatched_rows(self):
        """basic有2行，daily有3行(含1行不在basic中)，join后返回2行"""
        basic_df = pd.DataFrame({
            'ts_code': ['10000001.SH', '10000002.SH'],
            'opt_code': ['OP588000.SH', 'OP510300.SH'],
            'exercise_price': [1.40, 1.50],
            'call_put': ['P', 'P'],
            'opt_multiplier': [10000, 10000],
        })
        daily_df = pd.DataFrame({
            'ts_code': ['10000001.SH', '10000002.SH', '10000099.SH'],
            'close': [0.050, 0.060, 0.070],
            'vol': [100, 200, 300],
            'oi': [50, 60, 70],
        })
        result = join_basic_daily(basic_df, daily_df)
        assert len(result) == 2
        # 结果包含exercise_price（来自basic）和close（来自daily）
        assert 'exercise_price' in result.columns
        assert 'close' in result.columns
        # 不应包含不在basic中的ts_code
        assert '10000099.SH' not in result['ts_code'].values

    def test_empty_basic(self):
        """空basic返回空DataFrame"""
        daily_df = pd.DataFrame({'ts_code': ['A'], 'close': [1.0]})
        result = join_basic_daily(pd.DataFrame(), daily_df)
        assert result.empty

    def test_empty_daily(self):
        """空daily返回空DataFrame"""
        basic_df = pd.DataFrame({'ts_code': ['A'], 'opt_code': ['OP588000.SH']})
        result = join_basic_daily(basic_df, pd.DataFrame())
        assert result.empty

    def test_fillna_opt_multiplier(self):
        """opt_multiplier为NaN时填充为10000"""
        basic_df = pd.DataFrame({
            'ts_code': ['10000001.SH'],
            'opt_code': ['OP588000.SH'],
            'exercise_price': [1.40],
            'call_put': ['P'],
            'opt_multiplier': [np.nan],
        })
        daily_df = pd.DataFrame({
            'ts_code': ['10000001.SH'],
            'close': [0.05],
            'vol': [100],
            'oi': [50],
        })
        result = join_basic_daily(basic_df, daily_df)
        assert len(result) == 1
        assert result['opt_multiplier'].iloc[0] == 10000


# ===========================================================================
# 3. select_atm_option
# ===========================================================================

class TestSelectAtmOption:
    """ATM筛选：零成交量过滤 + 平手规则 + 近月切换"""

    def test_tie_breaker_put_selects_lower_strike(self):
        """平手时Put选低strike（spot=1.45, strikes=[1.40,1.50] → 选1.40）"""
        df = pd.DataFrame({
            'opt_code': ['OP588000.SH', 'OP588000.SH'],
            'call_put': ['P', 'P'],
            'exercise_price': [1.40, 1.50],
            'vol': [100, 100],
            'oi': [50, 50],
            'maturity_date': ['20260820', '20260820'],
        })
        result = select_atm_option(df, spot=1.45, trade_date='20260710')
        assert len(result) == 1
        assert result['exercise_price'].iloc[0] == 1.40

    def test_tie_breaker_call_selects_higher_strike(self):
        """平手时Call选高strike（spot=1.45, strikes=[1.40,1.50] → 选1.50）"""
        df = pd.DataFrame({
            'opt_code': ['OP588000.SH', 'OP588000.SH'],
            'call_put': ['C', 'C'],
            'exercise_price': [1.40, 1.50],
            'vol': [100, 100],
            'oi': [50, 50],
            'maturity_date': ['20260820', '20260820'],
        })
        result = select_atm_option(df, spot=1.45, trade_date='20260710')
        assert len(result) == 1
        assert result['exercise_price'].iloc[0] == 1.50

    def test_filter_zero_volume(self):
        """零成交量被过滤（vol=0,oi=0的行被排除）"""
        df = pd.DataFrame({
            'opt_code': ['OP588000.SH', 'OP588000.SH'],
            'call_put': ['P', 'P'],
            'exercise_price': [1.40, 1.50],
            'vol': [0, 100],
            'oi': [0, 50],
            'maturity_date': ['20260820', '20260820'],
        })
        result = select_atm_option(df, spot=1.45, trade_date='20260710')
        assert len(result) == 1
        # 只有非零成交量的行保留
        assert result['exercise_price'].iloc[0] == 1.50

    def test_all_zero_volume_returns_empty(self):
        """全部零成交量返回空DataFrame"""
        df = pd.DataFrame({
            'opt_code': ['OP588000.SH'],
            'call_put': ['P'],
            'exercise_price': [1.40],
            'vol': [0],
            'oi': [0],
            'maturity_date': ['20260820'],
        })
        result = select_atm_option(df, spot=1.45, trade_date='20260710')
        assert result.empty

    def test_near_expiry_switch_to_far_month(self):
        """T_days < near_expiry_days时近月被过滤，用下月替换"""
        df = pd.DataFrame({
            'opt_code': ['OP588000.SH', 'OP588000.SH'],
            'call_put': ['P', 'P'],
            'exercise_price': [1.45, 1.50],
            'vol': [100, 100],
            'oi': [50, 50],
            # 近月 20260715 (T=5天 < 7), 下月 20260820 (T=41天 >= 7)
            'maturity_date': ['20260715', '20260820'],
        })
        # spot=1.45: 近月1.45距离=0 (更近), 但T<7被过滤
        # 远月1.50距离=0.05, 被选中
        result = select_atm_option(df, spot=1.45, trade_date='20260710', near_expiry_days=7)
        assert len(result) == 1
        assert result['exercise_price'].iloc[0] == 1.50

    def test_multiple_groups(self):
        """多组（多个opt_code + call_put）各选一个ATM"""
        df = pd.DataFrame({
            'opt_code': ['OP588000.SH', 'OP588000.SH', 'OP510300.SH', 'OP510300.SH'],
            'call_put': ['P', 'P', 'P', 'P'],
            'exercise_price': [1.40, 1.50, 2.00, 2.10],
            'vol': [100, 100, 100, 100],
            'oi': [50, 50, 50, 50],
            'maturity_date': ['20260820'] * 4,
        })
        result = select_atm_option(df, spot=1.45, trade_date='20260710')
        assert len(result) == 2  # 两个 opt_code 各选一个

    def test_empty_input(self):
        """空输入返回空DataFrame"""
        result = select_atm_option(pd.DataFrame(), spot=1.45, trade_date='20260710')
        assert result.empty


# ===========================================================================
# 4. get_risk_free_rate
# ===========================================================================

class TestGetRiskFreeRate:
    """获取3M Shibor作为无风险利率"""

    def test_exact_date_match(self):
        """df={'date':['20260710'], '3m':[1.4279]} → rate=0.014279"""
        shibor_df = pd.DataFrame({'date': ['20260710'], '3m': [1.4279]})
        rate = get_risk_free_rate('20260710', shibor_df=shibor_df)
        assert abs(rate - 0.014279) < 1e-6

    def test_non_trading_day_lookback(self):
        """非交易日回退：trade_date='20260711'(周六)→回退到20260710的值"""
        shibor_df = pd.DataFrame({'date': ['20260710'], '3m': [1.4279]})
        rate = get_risk_free_rate('20260711', shibor_df=shibor_df)
        assert abs(rate - 0.014279) < 1e-6

    def test_none_shibor_df(self):
        """shibor_df为None时返回默认0.015"""
        rate = get_risk_free_rate('20260710', shibor_df=None)
        assert rate == 0.015

    def test_empty_shibor_df(self):
        """shibor_df为空时返回默认0.015"""
        rate = get_risk_free_rate('20260710', shibor_df=pd.DataFrame())
        assert rate == 0.015

    def test_lookback_exhausted(self):
        """回退超过lookback_days仍未找到时返回默认0.015"""
        shibor_df = pd.DataFrame({'date': ['20260701'], '3m': [1.5]})
        # trade_date='20260710', lookback_days=3, 最近数据是20260701 (差9天)
        rate = get_risk_free_rate('20260710', shibor_df=shibor_df, lookback_days=3)
        assert rate == 0.015

    def test_field_name_lowercase_3m(self):
        """字段名为小写 '3m'，不是 '3M'"""
        # 只有 '3M' (大写) 时应返回默认值
        shibor_df = pd.DataFrame({'date': ['20260710'], '3M': [1.4279]})
        rate = get_risk_free_rate('20260710', shibor_df=shibor_df)
        assert rate == 0.015


# ===========================================================================
# 5. fetch_vix_with_fallback
# ===========================================================================

class TestFetchVixWithFallback:
    """VIX三级降级链"""

    def test_primary_success(self):
        """主源成功时 source='primary', staleness=False"""
        primary_fn = lambda: pd.DataFrame({'close': [15.0]})
        fallback_fn = lambda: pd.DataFrame({'close': [16.0]})
        result = fetch_vix_with_fallback(primary_fn, fallback_fn)
        assert result['source'] == 'primary'
        assert result['staleness'] is False
        assert result['data'] is not None

    def test_primary_fail_switch_to_fallback(self):
        """主源连续失败3次后切换到fallback，source='fallback'"""
        primary_fn = lambda: None  # 模拟主源始终失败
        fallback_df = pd.DataFrame({'close': [16.0]})
        fallback_fn = lambda: fallback_df

        # 第1次调用：primary失败, count=1, 未达阈值, 返回cache
        r1 = fetch_vix_with_fallback(primary_fn, fallback_fn, max_failures=3)
        assert r1['source'] == 'cache'

        # 第2次调用：primary失败, count=2, 未达阈值, 返回cache
        r2 = fetch_vix_with_fallback(primary_fn, fallback_fn, max_failures=3)
        assert r2['source'] == 'cache'

        # 第3次调用：primary失败, count=3, 达到阈值, 切换到fallback
        r3 = fetch_vix_with_fallback(primary_fn, fallback_fn, max_failures=3)
        assert r3['source'] == 'fallback'
        assert r3['staleness'] is False
        assert r3['data'] is not None

    def test_all_fail_returns_cache(self):
        """全部失败 → 返回缓存值 {'source': 'cache', 'staleness': True}"""
        primary_fn = lambda: None
        fallback_fn = lambda: None
        # 预设缓存值
        data_fetcher._vix_last_good = pd.DataFrame({'close': [14.0]})

        # 连续调用直到fallback也被尝试
        result = None
        for _ in range(3):
            result = fetch_vix_with_fallback(primary_fn, fallback_fn, max_failures=3)

        assert result['source'] == 'cache'
        assert result['staleness'] is True
        assert result['data'] is not None

    def test_primary_exception_counts_as_failure(self):
        """主源抛异常也算失败"""
        def failing_primary():
            raise ConnectionError("network error")

        fallback_fn = lambda: pd.DataFrame({'close': [16.0]})

        # 连续失败3次
        for _ in range(2):
            fetch_vix_with_fallback(failing_primary, fallback_fn, max_failures=3)

        # 第3次应切换到fallback
        r3 = fetch_vix_with_fallback(failing_primary, fallback_fn, max_failures=3)
        assert r3['source'] == 'fallback'

    def test_primary_success_resets_fail_count(self):
        """主源成功后重置失败计数器"""
        primary_fail = lambda: None
        primary_ok = lambda: pd.DataFrame({'close': [15.0]})
        fallback_fn = lambda: pd.DataFrame({'close': [16.0]})

        # 失败2次
        fetch_vix_with_fallback(primary_fail, fallback_fn, max_failures=3)
        fetch_vix_with_fallback(primary_fail, fallback_fn, max_failures=3)
        assert data_fetcher._vix_fail_count == 2

        # 成功1次 → 重置
        result = fetch_vix_with_fallback(primary_ok, fallback_fn, max_failures=3)
        assert result['source'] == 'primary'
        assert data_fetcher._vix_fail_count == 0

        # 再失败1次, count=1, 不会切换到fallback
        result = fetch_vix_with_fallback(primary_fail, fallback_fn, max_failures=3)
        assert result['source'] == 'cache'


# ===========================================================================
# 常量验证
# ===========================================================================

class TestConstants:
    """常量定义验证"""

    def test_target_etf_keys(self):
        """TARGET_ETF 包含三个目标ETF的opt_code"""
        assert set(TARGET_ETF.keys()) == {'OP588000.SH', 'OP510300.SH', 'OP510050.SH'}

    def test_target_etf_fields(self):
        """每个ETF包含name, ts_code, dividend_yield"""
        for key, val in TARGET_ETF.items():
            assert 'name' in val
            assert 'ts_code' in val
            assert 'dividend_yield' in val

    def test_dividend_yields(self):
        """股息率符合设计文档"""
        assert TARGET_ETF['OP588000.SH']['dividend_yield'] == 0.015
        assert TARGET_ETF['OP510300.SH']['dividend_yield'] == 0.025
        assert TARGET_ETF['OP510050.SH']['dividend_yield'] == 0.020


# ===========================================================================
# 6. fetch_vix_akshare — VXN 数据造假修复
# ===========================================================================

class TestFetchVixAkshare:
    """fetch_vix_akshare VXN 应为 NaN 而非等于 VIX"""

    def test_akshare_vxn_is_nan(self, monkeypatch):
        """akshare fallback 返回的 VXN 是 NaN 而非等于 VIX"""
        import math

        # mock akshare 模拟成功返回
        mock_df = pd.DataFrame({'close': [15.03], 'date': ['2026-07-10']})

        # 使用 unittest.mock 替代直接 import akshare
        import unittest.mock as um
        with um.patch.dict('sys.modules', {'akshare': um.MagicMock()}):
            import akshare as ak
            ak.index_us_stock_sina = lambda symbol: mock_df
            # 重新加载 fetch_vix_akshare 使用的 akshare
            result = data_fetcher.fetch_vix_akshare()
            assert len(result) == 1
            assert result['VIX'].iloc[0] == 15.03
            # VXN 应为 NaN，而非等于 VIX
            assert math.isnan(result['VXN'].iloc[0])

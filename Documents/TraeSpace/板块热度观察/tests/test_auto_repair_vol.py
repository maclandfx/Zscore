# tests/test_auto_repair_vol.py
"""auto_repair 波动率扩展测试 — harness模式

验证：
1. 波动率4张表添加到 TABLE_REPAIR_MAP（配置正确性）
2. 4张波动率表共用同一个 repair_func（step7_volatility_update）
3. repair() 方法中 called_funcs 去重逻辑：同一函数只调用一次
4. repair() 方法对不同函数的映射能独立调用

不调用真实API，用mock替代step7函数和HealthChecker。
"""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

import pytest
from unittest.mock import MagicMock, patch

# 在顶层统一导入，避免模块被不同路径重复加载导致 is 比较失败
from scripts.auto_repair import DataAutoRepair


# ============================================================
# 测试：修复触发逻辑（配置正确性）
# ============================================================
class TestRepairTrigger:
    """波动率数据异常时正确触发修复"""

    def test_red_opt_daily_triggers_repair(self):
        """opt_daily_cache=red -> 应调用 step7"""
        assert 'opt_daily_cache' in DataAutoRepair.TABLE_REPAIR_MAP
        assert DataAutoRepair.TABLE_REPAIR_MAP['opt_daily_cache']['name'] == '期权日线'

    def test_red_vix_triggers_repair(self):
        """vix_daily_cache=red -> 应调用 step7"""
        assert 'vix_daily_cache' in DataAutoRepair.TABLE_REPAIR_MAP

    def test_vol_tables_have_repair_entry(self):
        """所有4个波动率表都在 repair map 中"""
        vol_tables = ['opt_daily_cache', 'shibor_cache', 'vix_daily_cache', 'etf_daily_cache']
        for t in vol_tables:
            assert t in DataAutoRepair.TABLE_REPAIR_MAP, f"{t} 不在 repair map 中"


# ============================================================
# 测试：波动率表映射到同一个 repair_func
# ============================================================
class TestVolTablesShareRepairFunc:
    """4张波动率表都映射到 step7_volatility_update"""

    def test_all_vol_tables_share_same_repair_func(self):
        """4张波动率表的 repair_func 是同一个函数对象"""
        vol_tables = ['opt_daily_cache', 'shibor_cache', 'vix_daily_cache', 'etf_daily_cache']
        funcs = [
            DataAutoRepair.TABLE_REPAIR_MAP[t]['repair_func']
            for t in vol_tables
        ]
        # 所有函数引用同一个对象（id相同）
        func_ids = [id(f) for f in funcs]
        assert len(set(func_ids)) == 1, (
            f"波动率表的 repair_func 不一致，func_ids={func_ids}"
        )

    def test_vol_tables_point_to_step7(self):
        """波动率表的 repair_func 是 step7_volatility_update（通过函数名验证）"""
        vol_tables = ['opt_daily_cache', 'shibor_cache', 'vix_daily_cache', 'etf_daily_cache']
        step7 = DataAutoRepair.TABLE_REPAIR_MAP['opt_daily_cache']['repair_func']
        for t in vol_tables:
            func = DataAutoRepair.TABLE_REPAIR_MAP[t]['repair_func']
            assert func is step7, (
                f"{t} 的 repair_func 与 opt_daily_cache 的不是同一对象"
            )
            assert func.__name__ == 'step7_volatility_update', (
                f"{t} 的 repair_func 名称不是 step7_volatility_update，而是 {func.__name__}"
            )


# ============================================================
# 测试：repair() 方法的 called_funcs 去重逻辑
# ============================================================
class TestRepairDedup:
    """测试 repair() 方法中 called_funcs 去重机制

    核心逻辑（auto_repair.py 第141-158行）：
        called_funcs = set()
        ...
        func_id = id(repair_info['repair_func'])
        if func_id in called_funcs:
            continue  # 已调用过，跳过
        called_funcs.add(func_id)

    当4张波动率表全部red时，因为它们的 repair_func 是同一个函数对象，
    repair() 只应调用一次 step7_volatility_update。
    """

    def _make_repairer(self):
        """创建 DataAutoRepair 实例，mock掉重依赖的 __init__"""
        with patch('scripts.auto_repair.load_config', return_value={}), \
             patch('scripts.auto_repair.setup_logger'), \
             patch('scripts.auto_repair.HealthChecker') as mock_hc, \
             patch('scripts.auto_repair.ZScoreCalculator'), \
             patch('scripts.auto_repair.DataCacheManager'):
            repairer = DataAutoRepair()
        return repairer

    def test_duplicate_step7_not_called_twice(self):
        """4张波动率表都red时，step7只调用一次（去重逻辑）"""
        call_count = {'n': 0}

        def mock_step7(td):
            call_count['n'] += 1
            return True

        vol_tables = ['opt_daily_cache', 'shibor_cache', 'vix_daily_cache', 'etf_daily_cache']
        # 保存原始函数引用
        original_funcs = {k: DataAutoRepair.TABLE_REPAIR_MAP[k]['repair_func'] for k in vol_tables}

        # 用同一个函数对象替换4张波动率表的 repair_func
        for key in vol_tables:
            DataAutoRepair.TABLE_REPAIR_MAP[key]['repair_func'] = mock_step7

        try:
            repairer = self._make_repairer()

            # Mock health.check 返回4张波动率表全部red
            # ZScoreScheduler 是 repair() 内延迟 import 的，patch 'scheduler.ZScoreScheduler'
            with patch.object(repairer.health, 'check', return_value={
                'freshness': [
                    {'table': 'opt_daily_cache', 'status': 'red', 'latest_date': '20260701', 'table_cn': '期权日线'},
                    {'table': 'shibor_cache', 'status': 'red', 'latest_date': '20260701', 'table_cn': 'Shibor利率'},
                    {'table': 'vix_daily_cache', 'status': 'red', 'latest_date': '20260701', 'table_cn': 'VIX数据'},
                    {'table': 'etf_daily_cache', 'status': 'red', 'latest_date': '20260701', 'table_cn': 'ETF现货'},
                ],
                'zscore_quality': {},
            }), \
            patch('scheduler.ZScoreScheduler'):
                repairer.repair('20260710')

            assert call_count['n'] == 1, (
                f"step7被调用了{call_count['n']}次，期望1次（called_funcs去重应生效）"
            )
        finally:
            # 恢复原始函数引用
            for key in vol_tables:
                DataAutoRepair.TABLE_REPAIR_MAP[key]['repair_func'] = original_funcs[key]

    def test_different_funcs_called_independently(self):
        """不同 repair_func 的表都red时，各自独立调用"""
        call_log = []

        def mock_func_a(td):
            call_log.append('func_a')
            return True

        def mock_func_b(td):
            call_log.append('func_b')
            return True

        # 替换两张不同函数的表
        original_a = DataAutoRepair.TABLE_REPAIR_MAP['sw_daily']['repair_func']
        original_b = DataAutoRepair.TABLE_REPAIR_MAP['opt_daily_cache']['repair_func']

        DataAutoRepair.TABLE_REPAIR_MAP['sw_daily']['repair_func'] = mock_func_a
        DataAutoRepair.TABLE_REPAIR_MAP['opt_daily_cache']['repair_func'] = mock_func_b

        try:
            repairer = self._make_repairer()

            with patch.object(repairer.health, 'check', return_value={
                'freshness': [
                    {'table': 'sw_daily', 'status': 'red', 'latest_date': '20260701', 'table_cn': '申万行业'},
                    {'table': 'opt_daily_cache', 'status': 'red', 'latest_date': '20260701', 'table_cn': '期权日线'},
                ],
                'zscore_quality': {},
            }), \
            patch('scheduler.ZScoreScheduler'):
                repairer.repair('20260710')

            assert call_log == ['func_a', 'func_b'], (
                f"期望 ['func_a', 'func_b']，实际 {call_log}（不同函数应独立调用）"
            )
        finally:
            DataAutoRepair.TABLE_REPAIR_MAP['sw_daily']['repair_func'] = original_a
            DataAutoRepair.TABLE_REPAIR_MAP['opt_daily_cache']['repair_func'] = original_b

    def test_green_table_not_called(self):
        """green状态的表不触发修复调用"""
        call_count = {'n': 0}

        def mock_step7(td):
            call_count['n'] += 1
            return True

        vol_tables = ['opt_daily_cache', 'shibor_cache', 'vix_daily_cache', 'etf_daily_cache']
        original_funcs = {k: DataAutoRepair.TABLE_REPAIR_MAP[k]['repair_func'] for k in vol_tables}
        for key in vol_tables:
            DataAutoRepair.TABLE_REPAIR_MAP[key]['repair_func'] = mock_step7

        try:
            repairer = self._make_repairer()

            # 所有波动率表都是 green，不触发修复
            with patch.object(repairer.health, 'check', return_value={
                'freshness': [
                    {'table': 'opt_daily_cache', 'status': 'green', 'latest_date': '20260710', 'table_cn': '期权日线'},
                    {'table': 'shibor_cache', 'status': 'green', 'latest_date': '20260710', 'table_cn': 'Shibor利率'},
                    {'table': 'vix_daily_cache', 'status': 'green', 'latest_date': '20260710', 'table_cn': 'VIX数据'},
                    {'table': 'etf_daily_cache', 'status': 'green', 'latest_date': '20260710', 'table_cn': 'ETF现货'},
                ],
                'zscore_quality': {},
            }), \
            patch('scheduler.ZScoreScheduler'):
                repairer.repair('20260710')

            assert call_count['n'] == 0, (
                f"green状态不应触发修复，但 step7 被调用了{call_count['n']}次"
            )
        finally:
            for key in vol_tables:
                DataAutoRepair.TABLE_REPAIR_MAP[key]['repair_func'] = original_funcs[key]

    def test_partial_red_only_calls_once(self):
        """4张波动率表中只有2张red，step7仍只调用一次"""
        call_count = {'n': 0}

        def mock_step7(td):
            call_count['n'] += 1
            return True

        vol_tables = ['opt_daily_cache', 'shibor_cache', 'vix_daily_cache', 'etf_daily_cache']
        original_funcs = {k: DataAutoRepair.TABLE_REPAIR_MAP[k]['repair_func'] for k in vol_tables}
        for key in vol_tables:
            DataAutoRepair.TABLE_REPAIR_MAP[key]['repair_func'] = mock_step7

        try:
            repairer = self._make_repairer()

            # 只有 opt_daily_cache 和 vix_daily_cache 是 red
            with patch.object(repairer.health, 'check', return_value={
                'freshness': [
                    {'table': 'opt_daily_cache', 'status': 'red', 'latest_date': '20260701', 'table_cn': '期权日线'},
                    {'table': 'shibor_cache', 'status': 'green', 'latest_date': '20260710', 'table_cn': 'Shibor利率'},
                    {'table': 'vix_daily_cache', 'status': 'red', 'latest_date': '20260701', 'table_cn': 'VIX数据'},
                    {'table': 'etf_daily_cache', 'status': 'green', 'latest_date': '20260710', 'table_cn': 'ETF现货'},
                ],
                'zscore_quality': {},
            }), \
            patch('scheduler.ZScoreScheduler'):
                repairer.repair('20260710')

            assert call_count['n'] == 1, (
                f"2张red表共享同一函数，step7应只调用1次，实际{call_count['n']}次"
            )
        finally:
            for key in vol_tables:
                DataAutoRepair.TABLE_REPAIR_MAP[key]['repair_func'] = original_funcs[key]

"""组合管理器单元测试"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent / 'src'))

import pytest
import pandas as pd
from portfolio.portfolio_manager import PortfolioManager


@pytest.fixture
def pm(tmp_path):
    """创建临时组合管理器"""
    return PortfolioManager(project_root=str(tmp_path))


@pytest.fixture
def sample_signals():
    """样例信号数据"""
    return pd.DataFrame([
        {'sector_name': '有色金属', 'signal': '进场', 'z_composite': 1.5,
         'etfs': ['512400.SH'], 'position': '60%', 'reason': '趋势启动'},
        {'sector_name': '半导体', 'signal': '加仓', 'z_composite': 1.8,
         'etfs': ['512480.SH'], 'position': '80%', 'reason': '趋势强劲'},
        {'sector_name': '医药', 'signal': '减仓', 'z_composite': 2.1,
         'etfs': ['512010.SH'], 'position': '30%', 'reason': '过热风险'},
    ])


def test_signal_levels(pm):
    """测试信号等级映射顺序"""
    assert pm.SIGNAL_LEVELS['加仓'] > pm.SIGNAL_LEVELS['进场']
    assert pm.SIGNAL_LEVELS['进场'] > pm.SIGNAL_LEVELS['持有']
    assert pm.SIGNAL_LEVELS['减仓'] < pm.SIGNAL_LEVELS['持有']


def test_initial_cash(pm):
    """测试初始现金为 500000"""
    assert pm._get_cash() == 500000


def test_empty_holdings(pm):
    """测试空持仓"""
    holdings = pm._get_holdings()
    assert holdings.empty


def test_summary_empty(pm):
    """测试空组合摘要"""
    summary = pm._get_summary()
    assert summary['total_asset'] == 500000
    assert summary['cash'] == 500000
    assert summary['num_holdings'] == 0
    assert summary['return_pct'] == 0


def test_rebalance_rules_exist(pm):
    """测试调仓规则覆盖所有关键路径"""
    for target in ['进场', '加仓', '持有', '关注', '减仓', '出场']:
        assert ('进场', target) in pm.REBALANCE_RULES
    for target in ['加仓', '持有', '减仓', '出场']:
        assert ('加仓', target) in pm.REBALANCE_RULES
    for target in ['持有', '减仓', '出场']:
        assert ('持有', target) in pm.REBALANCE_RULES


def test_run_with_empty_signals(pm):
    """测试空信号输入不崩溃"""
    result = pm.run(pd.DataFrame(), '20260714')
    assert result['actions'] == []
    assert result['event_messages'] == []
    assert 'portfolio_summary' in result

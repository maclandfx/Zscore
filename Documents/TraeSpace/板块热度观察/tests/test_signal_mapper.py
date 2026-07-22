"""signal_mapper 单元测试 — 决策信号映射"""
import pytest


def test_map_signal_full_offense():
    """CN_VIX低位+global_riskon → 满仓进攻"""
    from src.volatility_radar.signal_mapper import map_signal
    result = map_signal(cn_vix=12.0, divergence_type='global_riskon', vix_weekly_chg=-3.0)
    assert result.signal_name == '满仓进攻'
    assert result.risk_level == 'low'
    assert result.position_range[0] >= 70


def test_map_signal_defense():
    """CN_VIX偏高+cn_risk → 防守预警"""
    from src.volatility_radar.signal_mapper import map_signal
    result = map_signal(cn_vix=25.0, divergence_type='cn_risk_us_calm', vix_weekly_chg=5.0)
    assert result.signal_name == '防守预警'
    assert result.risk_level == 'high'
    assert result.position_range[1] <= 40


def test_map_signal_panic():
    """CN_VIX恐慌+global_panic → 极端恐慌"""
    from src.volatility_radar.signal_mapper import map_signal
    result = map_signal(cn_vix=35.0, divergence_type='global_panic', vix_weekly_chg=20.0)
    assert result.signal_name == '极端恐慌'
    assert result.risk_level == 'high'
    assert result.position_range[1] <= 20


def test_map_signal_bottom_fishing():
    """VIX周变化>50% → 抄底信号"""
    from src.volatility_radar.signal_mapper import map_signal
    result = map_signal(cn_vix=28.0, divergence_type='neutral', vix_weekly_chg=55.0)
    assert result.signal_name == '恐慌极致·准备抄底'


def test_map_signal_rotation():
    """资金轮动 → 轮动增配"""
    from src.volatility_radar.signal_mapper import map_signal
    result = map_signal(cn_vix=18.0, divergence_type='rotation_to_cn', vix_weekly_chg=2.0)
    assert '轮动' in result.signal_name


def test_map_signal_balanced():
    """CN_VIX中性+neutral → 均衡配置"""
    from src.volatility_radar.signal_mapper import map_signal
    result = map_signal(cn_vix=17.0, divergence_type='neutral', vix_weekly_chg=1.0)
    assert result.signal_name == '均衡配置'
    assert result.risk_level == 'medium'


def test_signal_result_fields():
    """SignalResult数据类字段完整性"""
    from src.volatility_radar.signal_mapper import map_signal
    result = map_signal(cn_vix=20.0, divergence_type='neutral', vix_weekly_chg=0.0)
    assert hasattr(result, 'signal_name')
    assert hasattr(result, 'risk_level')
    assert hasattr(result, 'position_range')
    assert hasattr(result, 'strategy_text')
    assert hasattr(result, 'cn_vix_level')
    assert hasattr(result, 'divergence_type')
    assert len(result.position_range) == 2
    assert result.position_range[0] <= result.position_range[1]

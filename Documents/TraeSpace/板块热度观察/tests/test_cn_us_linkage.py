"""cn_us_linkage 单元测试 — 中美联动分析"""
import pytest
import pandas as pd
import numpy as np


def test_classify_divergence_us_shock_cn_calm():
    """美VIX飙升+中VIX平稳 → us_shock_cn_calm"""
    from src.volatility_radar.cn_us_linkage import classify_divergence
    result = classify_divergence(cn_vix_chg_pct=3.0, us_vix_chg_pct=25.0)
    assert result == 'us_shock_cn_calm'

def test_classify_divergence_cn_risk_us_calm():
    """中VIX飙升+美VIX下降 → cn_risk_us_calm"""
    from src.volatility_radar.cn_us_linkage import classify_divergence
    result = classify_divergence(cn_vix_chg_pct=15.0, us_vix_chg_pct=-15.0)
    assert result == 'cn_risk_us_calm'

def test_classify_divergence_global_panic():
    """双VIX飙升 → global_panic"""
    from src.volatility_radar.cn_us_linkage import classify_divergence
    result = classify_divergence(cn_vix_chg_pct=20.0, us_vix_chg_pct=25.0)
    assert result == 'global_panic'

def test_classify_divergence_global_riskon():
    """双VIX低位且下降 → global_riskon"""
    from src.volatility_radar.cn_us_linkage import classify_divergence
    result = classify_divergence(
        cn_vix_chg_pct=-5.0, us_vix_chg_pct=-8.0,
        cn_vix_level=18.0, us_vix_level=16.0,
    )
    assert result == 'global_riskon'

def test_classify_divergence_rotation():
    """美升中降持续 → rotation_to_cn"""
    from src.volatility_radar.cn_us_linkage import classify_divergence
    result = classify_divergence(
        cn_vix_chg_pct=-2.0, us_vix_chg_pct=5.0,
        consecutive_days=5,
    )
    assert result == 'rotation_to_cn'

def test_classify_regime():
    """联动状态分类"""
    from src.volatility_radar.cn_us_linkage import classify_regime
    assert classify_regime(0.85) == 'high_sync'
    assert classify_regime(0.5) == 'moderate'
    assert classify_regime(0.15) == 'divergent'

def test_classify_sector_linkage():
    """板块分层"""
    from src.volatility_radar.cn_us_linkage import classify_sector_linkage
    sync_sectors = ['电子', '通信', '计算机']
    assert classify_sector_linkage('电子', sync_sectors) == 'sync_sector'
    assert classify_sector_linkage('国防军工', sync_sectors) == 'independent_sector'

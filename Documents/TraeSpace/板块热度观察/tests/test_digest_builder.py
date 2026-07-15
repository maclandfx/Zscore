import pytest
import pandas as pd
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent / 'src'))
from daily_digest.digest_builder import DigestBuilder


def _make_builder(mock_data=None):
    b = DigestBuilder.__new__(DigestBuilder)
    b.data = mock_data or {}
    b.sector_data = {}
    return b


def test_risk_level_extreme():
    b = _make_builder({'iv_ratio': 2.83, 'iv_kechuang': 59.98, 'vix': 15.0})
    level = b.get_risk_level()
    assert level['emoji'] == '🔴'
    assert level['label'] == '高'


def test_risk_level_moderate():
    b = _make_builder({'iv_ratio': 1.4, 'iv_kechuang': 30.0, 'vix': 18.0})
    level = b.get_risk_level()
    assert level['emoji'] == '🟡'
    assert level['label'] == '中'


def test_risk_level_safe():
    b = _make_builder({'iv_ratio': 1.0, 'iv_kechuang': 20.0, 'vix': 15.0})
    level = b.get_risk_level()
    assert level['emoji'] == '🟢'
    assert level['label'] == '低'


def test_build_key_point():
    b = _make_builder({'iv_ratio': 2.83, 'iv_kechuang': 59.98, 'vix': 15.0, 'term_slope': -0.006})
    text = b.build_key_point()
    assert '科创' in text
    assert len(text) < 200


def test_iv_trend_section():
    b = _make_builder({
        'iv_kechuang': 59.98, 'iv_hs300': 21.19, 'iv_50etf': 20.99,
        'iv_ratio': 2.83, 'vix': 15.0, 'vxn': 24.89,
        'iv_history': pd.DataFrame([
            {'trade_date': '20260701', 'iv_kechuang': 0.50, 'iv_hs300': 0.24, 'iv_ratio': 2.08},
            {'trade_date': '20260710', 'iv_kechuang': 0.60, 'iv_hs300': 0.21, 'iv_ratio': 2.86},
        ])
    })
    text = b.build_iv_trend()
    assert 'IV_Ratio' in text
    assert 'CN_VIX' in text
    assert '2.83' in text


def test_sector_section():
    b = _make_builder()
    b.sector_data = {
        'ffc_top3': [('半导体', 0.95), ('AI', 0.88), ('新能源', 0.75)],
        'flow_top3': [('半导体', -192), ('电力设备', -46), ('有色金属', -30)],
    }
    text = b.build_sector_brief()
    assert '半导体' in text
    assert '资金强度' in text


def test_full_digest():
    b = _make_builder({
        'iv_ratio': 2.83, 'iv_kechuang': 59.98, 'iv_hs300': 21.19,
        'iv_50etf': 20.99, 'vix': 15.0, 'vxn': 24.89,
        'trade_date': '20260710', 'term_slope': -0.006,
        'iv_history': pd.DataFrame()
    })
    b.sector_data = {'ffc_top3': [], 'flow_top3': []}
    text = b.build_full_digest()
    assert '智能晨报' in text
    assert '今日结论' in text
    assert '操作建议' in text

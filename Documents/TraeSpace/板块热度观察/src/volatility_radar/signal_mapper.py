"""决策信号映射模块

双维度决策矩阵:
  第一维度: CN_VIX绝对水平 (low / neutral / elevated / panic)
  第二维度: 中美背离方向 (divergence_type)
"""

from dataclasses import dataclass
from typing import Tuple


@dataclass
class SignalResult:
    """决策信号结果"""
    signal_name: str
    risk_level: str
    position_range: Tuple
    strategy_text: str
    cn_vix_level: str
    divergence_type: str


def _cn_vix_level(cn_vix: float) -> str:
    """CN_VIX绝对水平分类"""
    if cn_vix < 15:
        return 'low'
    elif cn_vix < 20:
        return 'neutral'
    elif cn_vix < 30:
        return 'elevated'
    return 'panic'


_SIGNAL_TABLE = {
    ('low', 'global_riskon'): {
        'signal_name': '满仓进攻',
        'risk_level': 'low',
        'position_range': (70, 80),
        'strategy_text': '成长占优，卖Put增收权利金',
    },
    ('low', 'us_shock_cn_calm'): {
        'signal_name': '低吸机会',
        'risk_level': 'low',
        'position_range': (60, 70),
        'strategy_text': '逢低布局内需、国产替代板块',
    },
    ('low', 'rotation_to_cn'): {
        'signal_name': '轮动增配',
        'risk_level': 'low',
        'position_range': (65, 75),
        'strategy_text': '增配A股、港股核心资产',
    },
    ('neutral', 'neutral'): {
        'signal_name': '均衡配置',
        'risk_level': 'medium',
        'position_range': (50, 60),
        'strategy_text': '均衡配置，关注风格切换',
    },
    ('neutral', 'us_shock_cn_calm'): {
        'signal_name': '结构机会',
        'risk_level': 'medium',
        'position_range': (55, 65),
        'strategy_text': '独立赛道优先：军工、信创、医药',
    },
    ('elevated', 'cn_risk_us_calm'): {
        'signal_name': '防守预警',
        'risk_level': 'high',
        'position_range': (30, 40),
        'strategy_text': '加对冲，关注北向资金流向',
    },
    ('elevated', 'us_shock_cn_calm'): {
        'signal_name': 'A股独立窗口',
        'risk_level': 'medium',
        'position_range': (50, 60),
        'strategy_text': '布局独立赛道：军工、信创、医药',
    },
    ('elevated', 'global_panic'): {
        'signal_name': '系统风险',
        'risk_level': 'high',
        'position_range': (25, 35),
        'strategy_text': '降仓，增配黄金、国债避险',
    },
    ('panic', 'global_panic'): {
        'signal_name': '极端恐慌',
        'risk_level': 'high',
        'position_range': (10, 20),
        'strategy_text': '降仓至极低，全避险资产',
    },
    ('panic', 'neutral'): {
        'signal_name': '抄底信号',
        'risk_level': 'medium',
        'position_range': (30, 50),
        'strategy_text': 'VIX均值回归，分批买入优质龙头',
    },
}

_DEFAULT_SIGNAL = {
    'signal_name': '观望',
    'risk_level': 'medium',
    'position_range': (40, 50),
    'strategy_text': '信号不明确，维持当前仓位观望',
}


def map_signal(cn_vix: float, divergence_type: str, vix_weekly_chg: float) -> SignalResult:
    """根据CN_VIX水平和中美背离方向生成决策信号

    特殊规则（优先级最高）:
      - VIX周变化 > 50% → 恐慌极致·准备抄底
      - divergence_type == 'rotation_to_cn' → 轮动信号
    """
    level = _cn_vix_level(cn_vix)

    # 特殊规则1: VIX快速飙升
    if abs(vix_weekly_chg) > 50:
        return SignalResult(
            signal_name='恐慌极致·准备抄底',
            risk_level='medium',
            position_range=(30, 50),
            strategy_text='VIX单周变化超50%，均值回归特征明显，历史胜率>70%，准备分批抄底',
            cn_vix_level=level,
            divergence_type=divergence_type,
        )

    # 特殊规则2: 资金轮动
    if divergence_type == 'rotation_to_cn':
        return SignalResult(
            signal_name='资金轮动·增配A股',
            risk_level='low',
            position_range=(60, 70),
            strategy_text='资金从美股向中国资产轮动，增配A股、港股核心资产',
            cn_vix_level=level,
            divergence_type=divergence_type,
        )

    # 查表
    key = (level, divergence_type)
    entry = _SIGNAL_TABLE.get(key, _DEFAULT_SIGNAL)

    return SignalResult(
        signal_name=entry['signal_name'],
        risk_level=entry['risk_level'],
        position_range=tuple(entry['position_range']),
        strategy_text=entry['strategy_text'],
        cn_vix_level=level,
        divergence_type=divergence_type,
    )

"""
ETF交易信号生成器
基于Z-Score位置生成进出场、加减仓信号
"""

import pandas as pd
import numpy as np
from typing import Dict, List, Optional, Tuple
from loguru import logger
from utils import load_config


# ETF映射表（板块→ETF代码）
ETF_MAPPING = {
    "半导体": ["512480.SH", "159801.SZ"],
    "银行": ["512800.SH", "159887.SZ"],
    "有色金属": ["512400.SH", "159880.SZ"],
    "医药": ["512010.SH", "159929.SZ"],
    "食品饮料": ["512170.SH", "159843.SZ"],
    "新能源": ["516160.SH", "159875.SZ"],
    "军工": ["512660.SH", "159611.SZ"],
    "计算机": ["512720.SH", "159998.SZ"],
    "通信": ["515880.SH", "159695.SZ"],
    "电子": ["512760.SH", "159997.SZ"],
    "传媒": ["512980.SH", "159805.SZ"],
    "房地产": ["512200.SH", "159707.SZ"],
    "券商": ["512000.SH", "159841.SZ"],
    "保险": ["515330.SH", "159841.SZ"],
    "煤炭": ["515220.SH", "159611.SZ"],
    "钢铁": ["515210.SH", "159619.SZ"],
    "化工": ["516020.SH", "159870.SZ"],
    "建筑材料": ["516650.SH", "159745.SZ"],
    "建筑装饰": ["516950.SH", "159645.SZ"],
    "电力": ["159611.SZ", "560580.SH"],
    "公用事业": ["159301.SZ", "560580.SH"],
    "交通运输": ["159666.SZ", "516650.SH"],
    "汽车": ["516110.SH", "159742.SZ"],
    "机械设备": ["159886.SZ", "516960.SH"],
    "农林牧渔": ["159825.SZ", "516670.SH"],
    "纺织服饰": ["516610.SH", "159656.SZ"],
    "商贸零售": ["516950.SH", "159666.SZ"],
    "社会服务": ["516630.SH", "159636.SZ"],
    "美容护理": ["516950.SH", "159636.SZ"],
    "轻工制造": ["516610.SH", "159656.SZ"],
    "环保": ["516500.SH", "159621.SZ"],
    "综合": ["516960.SH", "159636.SZ"],
}


class ETFSignalGenerator:
    """ETF交易信号生成器"""
    
    def __init__(self, config: dict = None):
        self.config = config or load_config()
        self.thresholds = self.config['zscore']['thresholds']
    
    def find_etf(self, sector_name: str) -> List[str]:
        """根据板块名称查找对应ETF"""
        etfs = []
        for key, codes in ETF_MAPPING.items():
            if key in sector_name or sector_name in key:
                etfs.extend(codes)
        return etfs if etfs else ["未找到对应ETF"]
    
    def compute_trend_direction(self, zscore_series: pd.Series) -> float:
        """
        计算Z-Score趋势方向（近3日变化率）
        正值=上升，负值=下降
        """
        if len(zscore_series) < 3:
            return 0.0
        recent = zscore_series.dropna().tail(3)
        if len(recent) < 2:
            return 0.0
        # 线性回归斜率
        x = np.arange(len(recent))
        slope = np.polyfit(x, recent.values, 1)[0]
        return slope
    
    def generate_signal(self, sector_name: str, z_composite: float,
                        z_price: float, z_vol: float,
                        z_history: pd.Series = None) -> Dict:
        """
        生成单个板块的交易信号
        
        Returns:
            dict: {
                'signal': str,           # 信号类型
                'action': str,           # 操作建议
                'position': str,         # 建议仓位
                'strength': int,         # 信号强度 1-5
                'reason': str,           # 信号理由
                'etfs': List[str],       # 对应ETF
            }
        """
        signal = "观望"
        action = "维持空仓或观望"
        position = "0%"
        strength = 1
        reason = ""
        
        # 趋势方向
        trend = self.compute_trend_direction(z_history) if z_history is not None else 0
        
        # 极度过热 (>2.5) → 出场
        if z_composite > self.thresholds['extreme_hot']:
            signal = "出场"
            action = "清仓离场"
            position = "0%"
            strength = 5
            reason = f"Z-Score={z_composite:.2f}>极度过热线{self.thresholds['extreme_hot']}，板块严重超买"
        
        # 过热预警 (2.0~2.5) → 减仓
        elif z_composite > self.thresholds['hot_warning']:
            signal = "减仓"
            action = "大幅减仓"
            position = "30%"
            strength = 4
            reason = f"Z-Score={z_composite:.2f}>过热预警线{self.thresholds['hot_warning']}，建议锁定利润"
            if trend < -0.1:
                reason += "，且趋势开始回落"
                strength = 5
        
        # 正常强势 (1.0~2.0) → 持有/加仓
        elif z_composite > self.thresholds['normal_strong']:
            if trend > 0.1:
                signal = "加仓"
                action = "择机加仓"
                position = "80%"
                strength = 4
                reason = f"Z-Score={z_composite:.2f}处于强势区间，趋势向上"
            else:
                signal = "持有"
                action = "维持仓位"
                position = "60%"
                strength = 3
                reason = f"Z-Score={z_composite:.2f}处于强势区间，趋势平稳"
        
        # 震荡区间 (-0.5~1.0) → 观望
        elif z_composite > self.thresholds['launching']:
            if trend > 0.2 and z_price > 0.5:
                signal = "关注"
                action = "纳入观察池"
                position = "20%"
                strength = 2
                reason = f"Z-Score={z_composite:.2f}开始回升，价格强度{z_price:.2f}>0.5"
            else:
                signal = "观望"
                action = "暂不操作"
                position = "0%"
                strength = 1
                reason = f"Z-Score={z_composite:.2f}处于震荡区间，等待明确信号"
        
        # 底部区间 (-2.0~-0.5) → 进场
        elif z_composite > self.thresholds['extreme_cold']:
            if trend > 0.1:
                signal = "进场"
                action = "建立底仓"
                position = "40%"
                strength = 4
                reason = f"Z-Score={z_composite:.2f}处于底部区间，趋势开始转暖"
            else:
                signal = "关注"
                action = "密切关注"
                position = "10%"
                strength = 2
                reason = f"Z-Score={z_composite:.2f}处于底部区间，但趋势尚未确认"
        
        # 极度低迷 (<-2.0) → 抄底
        else:
            if trend > 0.1:
                signal = "进场"
                action = "积极建仓"
                position = "60%"
                strength = 5
                reason = f"Z-Score={z_composite:.2f}<极度低迷线{self.thresholds['extreme_cold']}，超跌反弹概率高"
            else:
                signal = "关注"
                action = "密切关注"
                position = "10%"
                strength = 3
                reason = f"Z-Score={z_composite:.2f}<极度低迷线{self.thresholds['extreme_cold']}，等待企稳信号"
        
        return {
            'sector_name': sector_name,
            'signal': signal,
            'action': action,
            'position': position,
            'strength': strength,
            'reason': reason,
            'z_composite': round(z_composite, 2),
            'z_price': round(z_price, 2) if not pd.isna(z_price) else None,
            'z_vol': round(z_vol, 2) if not pd.isna(z_vol) else None,
            'trend': round(trend, 3) if trend else 0,
            'etfs': self.find_etf(sector_name),
        }
    
    def generate_all_signals(self, zscore_df: pd.DataFrame) -> pd.DataFrame:
        """
        为所有板块生成交易信号
        
        Args:
            zscore_df: 包含z_composite, z_price, z_vol的DataFrame
        
        Returns:
            DataFrame: 包含所有信号的DataFrame
        """
        latest_date = zscore_df['trade_date'].max()
        latest_df = zscore_df[zscore_df['trade_date'] == latest_date].copy()
        
        signals = []
        for _, row in latest_df.iterrows():
            sector_name = row.get('sector_name', '')
            z_composite = row.get('z_composite', 0)
            z_price = row.get('z_price', 0)
            z_vol = row.get('z_vol', 0)
            
            # 获取该板块的历史Z-Score
            sector_history = zscore_df[zscore_df['sector_name'] == sector_name]['z_composite']
            
            signal = self.generate_signal(
                sector_name, z_composite, z_price, z_vol, sector_history
            )
            signals.append(signal)
        
        signals_df = pd.DataFrame(signals)
        
        # 按信号强度排序
        signal_priority = {"出场": 5, "减仓": 4, "进场": 3, "加仓": 2, "持有": 1, "关注": 0, "观望": -1}
        signals_df['signal_priority'] = signals_df['signal'].map(signal_priority)
        signals_df = signals_df.sort_values(['signal_priority', 'strength'], ascending=[False, False])
        
        logger.info(f"生成ETF交易信号完成: {len(signals_df)}个板块")
        return signals_df


def get_signal_color(signal: str) -> str:
    """信号对应的颜色"""
    colors = {
        "出场": "#dc2626",    # 红色
        "减仓": "#f97316",    # 橙色
        "进场": "#16a34a",    # 绿色
        "加仓": "#22c55e",    # 浅绿
        "持有": "#3b82f6",    # 蓝色
        "关注": "#eab308",    # 黄色
        "观望": "#9ca3af",    # 灰色
    }
    return colors.get(signal, "#9ca3af")


def get_position_pct(position_str: str) -> int:
    """将仓位字符串转为百分比数字"""
    try:
        return int(position_str.replace('%', ''))
    except:
        return 0

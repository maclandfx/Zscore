"""资金流轮动预测模块 (B4)"""

import sys
from pathlib import Path
from datetime import datetime, timedelta
from typing import Dict, List
from loguru import logger
import pandas as pd
import numpy as np

project_root = Path(__file__).parent.parent.parent.absolute()
src_path = project_root / 'src'
if str(src_path) not in sys.path:
    sys.path.insert(0, str(src_path))

from cache_manager import DataCacheManager
from utils import load_config, _get_last_trade_date


class FlowPredictor:
    """资金流轮动预测器"""

    def __init__(self, config: dict = None):
        self.config = config or load_config()
        self.cache = DataCacheManager()

    def predict(self, target_date: str = None) -> dict:
        """
        执行资金流预测

        Returns:
            {
                'inflow_accel': DataFrame,   # 4.1 流入加速TOP5
                'outflow_converge': DataFrame, # 4.2 流出收敛TOP5
                'migration': str,             # 4.3 资金迁移方向文字
                'cross_signals': DataFrame,   # 4.4 交叉信号
                'has_data': bool,
            }
        """
        if target_date is None:
            target_date = _get_last_trade_date()

        logger.info(f"资金流预测: target_date={target_date}")

        # 读取近15日板块资金流数据
        start = (datetime.strptime(target_date, '%Y%m%d') - timedelta(days=15)).strftime('%Y%m%d')
        flow_df = self.cache.read_data('sector_flow_daily', start_date=start, end_date=target_date)

        if flow_df.empty or 'main_net' not in flow_df.columns:
            logger.warning("无资金流数据，跳过资金流预测")
            return {'has_data': False}

        # 只取industry类型
        flow_df = flow_df[flow_df['sector_type'] == 'industry'].copy()
        if flow_df.empty:
            return {'has_data': False}

        # 按板块分组
        sectors = flow_df['sector_name'].unique()

        inflow_accel = self._inflow_acceleration(flow_df, sectors)
        outflow_converge = self._outflow_convergence(flow_df, sectors)
        migration = self._migration_direction(flow_df, target_date)
        cross_signals = self._cross_signals(flow_df, target_date)

        return {
            'inflow_accel': inflow_accel,
            'outflow_converge': outflow_converge,
            'migration': migration,
            'cross_signals': cross_signals,
            'has_data': True,
        }

    def _calc_acceleration(self, series: pd.Series) -> float:
        """计算环比变化率: (最近1日 - 前N日均值) / |前N日均值|"""
        if len(series) < 2:
            return 0.0
        latest = series.iloc[-1]
        mean_prev = series.iloc[:-1].mean()
        if mean_prev == 0:
            return 0.0
        return (latest - mean_prev) / abs(mean_prev)

    def _inflow_acceleration(self, flow_df: pd.DataFrame, sectors: np.ndarray) -> pd.DataFrame:
        """4.1: 资金流入加速TOP5"""
        results = []
        for sector in sectors:
            df = flow_df[flow_df['sector_name'] == sector].sort_values('trade_date')
            if len(df) < 5:
                continue
            net_series = df['main_net'].fillna(0)
            if net_series.iloc[-1] <= 0:
                continue  # 最近一日必须是净流入
            accel = self._calc_acceleration(net_series.tail(5))
            results.append({
                'sector': sector,
                'avg_5d': round(net_series.tail(5).mean(), 2),
                'latest': round(net_series.iloc[-1], 2),
                'acceleration': round(accel, 4),
                'trend': '加速流入' if accel > 0.1 else '温和流入',
            })

        if not results:
            return pd.DataFrame()
        df = pd.DataFrame(results).sort_values('acceleration', ascending=False)
        return df.head(5).reset_index(drop=True)

    def _outflow_convergence(self, flow_df: pd.DataFrame, sectors: np.ndarray) -> pd.DataFrame:
        """4.2: 资金流出收敛TOP5（流出绝对值减小 + Z-Score底部）"""
        results = []
        for sector in sectors:
            df = flow_df[flow_df['sector_name'] == sector].sort_values('trade_date')
            if len(df) < 5:
                continue
            net_series = df['main_net'].fillna(0)
            # 最近5日平均为负（净流出）
            if net_series.tail(5).mean() >= 0:
                continue
            # 流出收敛：最近1日比前4日均值更接近0
            latest = net_series.iloc[-1]
            prev_mean = net_series.iloc[:-1].tail(4).mean()
            converge_rate = (abs(prev_mean) - abs(latest)) / abs(prev_mean) if prev_mean != 0 else 0
            if converge_rate > 0:  # 流出在收敛
                results.append({
                    'sector': sector,
                    'converge_rate': round(converge_rate, 4),
                    'latest_net': round(latest, 2),
                    'avg_5d': round(net_series.tail(5).mean(), 2),
                })

        if not results:
            return pd.DataFrame()
        df = pd.DataFrame(results).sort_values('converge_rate', ascending=False)
        return df.head(5).reset_index(drop=True)

    def _migration_direction(self, flow_df: pd.DataFrame, target_date: str) -> str:
        """4.3: 资金迁移方向"""
        # 取最近2日对比
        dates = sorted(flow_df['trade_date'].unique())
        if len(dates) < 2:
            return "数据不足，无法判断资金迁移方向"

        d1, d2 = dates[-2], dates[-1]
        df1 = flow_df[flow_df['trade_date'] == d1].set_index('sector_name')['main_net'].fillna(0)
        df2 = flow_df[flow_df['trade_date'] == d2].set_index('sector_name')['main_net'].fillna(0)

        # 找出流入增加最多的板块
        diff = (df2 - df1).sort_values(ascending=False)
        top_in = diff.head(3).index.tolist()
        top_out = diff.tail(3).index.tolist()

        return f"资金从{'、'.join(top_out)}流出 → 流向{'、'.join(top_in)}"

    def _cross_signals(self, flow_df: pd.DataFrame, target_date: str) -> pd.DataFrame:
        """4.4: 资金面+Z-Score交叉信号"""
        # 读取Z-Score数据
        zscore_path = project_root / 'data' / 'processed' / f'comparison_matrix_{target_date}.csv'
        if not zscore_path.exists():
            return pd.DataFrame()

        try:
            matrix = pd.read_csv(zscore_path, index_col=0)
        except Exception:
            return pd.DataFrame()

        results = []
        latest_flow = flow_df[flow_df['trade_date'] == flow_df['trade_date'].max()]

        for _, row in latest_flow.iterrows():
            sector = row['sector_name']
            net = row.get('main_net', 0)
            z_val = matrix.loc[sector, 'z_composite'] if sector in matrix.index else np.nan

            # 处理 z_val 可能是 Series 的情况
            if isinstance(z_val, pd.Series):
                z_val = z_val.iloc[0]
            z = z_val

            if pd.isna(z):
                continue

            # 强进场: 资金流入 + Z-Score底部
            if net > 0 and -2.0 <= z <= -0.5:
                results.append({
                    'sector': sector,
                    'signal': '强进场',
                    'z_composite': round(z, 2),
                    'main_net': round(net, 2),
                    'logic': '资金流入 + Z-Score底部',
                })
            # 强出场: 资金流出 + Z-Score高位
            elif net < 0 and z > 2.0:
                results.append({
                    'sector': sector,
                    'signal': '强出场',
                    'z_composite': round(z, 2),
                    'main_net': round(net, 2),
                    'logic': '资金流出 + Z-Score高位',
                })

        return pd.DataFrame(results)

"""
FFC (Fund Flow Coefficient) 资金流量系数计算引擎
四因子：FI(强度) / FS(持续性) / FF(效率) / FD(方向)
"""
import numpy as np
import pandas as pd
from typing import Optional, Dict
from loguru import logger


class FFCCalculator:
    """FFC四因子计算引擎"""

    def __init__(self, config: dict = None):
        self.config = config or {}
        self.ffc_cfg = self.config.get('ffc', {})
        self.fs_window = self.ffc_cfg.get('fs_window', 5)
        self.total_amount_fallback = self.ffc_cfg.get('total_amount_fallback', 100.0)
        self.weights = self.ffc_cfg.get('weights', {
            'fi': 0.30, 'fs': 0.20, 'ff': 0.30, 'fd': 0.20
        })

    # ========== 单因子计算 ==========

    def compute_fi(self, df: pd.DataFrame) -> pd.Series:
        """
        FI (强度系数) = net_inflow / total_amount
        衡量资金流入相对于成交额的强度
        """
        net_inflow = df.get('net_inflow', pd.Series(np.nan, index=df.index))
        total_amount = df.get('total_amount', pd.Series(np.nan, index=df.index))

        # 如果total_amount缺失，尝试用sw_daily.amount估算
        # 支持通过sector_name关联的amount_y合并列
        if total_amount.isna().all():
            if 'amount' in df.columns:
                total_amount = df['amount'] / 1e8  # 元 -> 亿元
            elif 'amount_y' in df.columns:
                total_amount = df['amount_y'] / 1e8

        # 兜底：使用fallback值避免除零
        total_amount = total_amount.fillna(self.total_amount_fallback)
        total_amount = total_amount.replace(0, self.total_amount_fallback)

        fi = net_inflow / total_amount
        return fi.fillna(0)

    def compute_fs(self, df: pd.DataFrame, window: int = None) -> pd.Series:
        """
        FS (持续性系数) = rolling_std / rolling_mean of net_inflow (变异系数CV)
        越小代表资金流入越稳定、持续性越好
        需要对历史多日线数据按板块分组计算
        """
        window = window or self.fs_window
        if len(df) == 0:
            return pd.Series(dtype=float)

        # 必须包含 trade_date 和 ts_code/sector_name 用于分组
        required = ['trade_date', 'net_inflow']
        for col in required:
            if col not in df.columns:
                logger.warning(f"FS计算缺少列 {col}，返回空")
                return pd.Series(np.nan, index=df.index)

        # 按板块分组计算rolling CV
        group_col = 'ts_code' if 'ts_code' in df.columns else 'sector_name'

        def _calc_cv(group: pd.DataFrame) -> pd.Series:
            group = group.sort_values('trade_date')
            net = group['net_inflow']
            rolling_mean = net.rolling(window=window, min_periods=2).mean()
            rolling_std = net.rolling(window=window, min_periods=2).std()
            cv = rolling_std / rolling_mean.replace(0, np.nan)
            # CV越小越好，但返回原始CV值，方向处理在综合评分时做
            return cv.fillna(999)  # 历史不足时标记为极不稳定

        # 使用循环避免 groupby.apply 的 FutureWarning 和 index 对齐问题
        result = pd.Series(999.0, index=df.index)
        for name, group in df.groupby(group_col):
            cv = _calc_cv(group)
            result.loc[cv.index] = cv
        return result.fillna(999)

    def compute_ff(self, df: pd.DataFrame) -> pd.Series:
        """
        FF (效率系数) = pct_chg / FI
        衡量单位资金强度带来的价格变动效率
        """
        fi = self.compute_fi(df)
        pct_chg = df.get('pct_chg', pd.Series(0, index=df.index))

        # pct_chg可能是百分比形式(2.5)或小数形式(0.025)，统一为小数
        if pct_chg.abs().max() > 1:
            pct_chg = pct_chg / 100

        ff = pct_chg / fi.replace(0, np.nan)
        return ff.fillna(0).clip(-100, 100)

    def compute_fd(self, df: pd.DataFrame) -> pd.Series:
        """
        FD (方向系数) = main_inflow / abs(net_inflow)
        取值范围 [-1, 1]，越接近1代表主力方向越明确（主力主导流入）
        """
        main_inflow = df.get('main_net', pd.Series(np.nan, index=df.index))

        # net_inflow = main + medium + small
        net_inflow = df.get('net_inflow', pd.Series(np.nan, index=df.index))
        if net_inflow.isna().all():
            medium = df.get('medium_net', pd.Series(0, index=df.index))
            small = df.get('small_net', pd.Series(0, index=df.index))
            net_inflow = main_inflow.fillna(0) + medium.fillna(0) + small.fillna(0)

        net_safe = net_inflow.replace(0, np.nan)
        fd = main_inflow / net_safe
        return fd.fillna(0).clip(-1, 1)

    # ========== 综合计算 ==========

    def compute_all_factors(self, flow_df: pd.DataFrame) -> pd.DataFrame:
        """
        计算全部四因子并返回增强DataFrame
        输入：多日期sector_flow数据（用于FS滚动计算）
        输出：增加 fi, fs, ff, fd 列
        """
        if flow_df is None or flow_df.empty:
            logger.warning("FFC输入数据为空")
            return pd.DataFrame()

        result = flow_df.copy()

        # 计算net_inflow（如果缺失）
        if 'net_inflow' not in result.columns or result['net_inflow'].isna().all():
            main = result.get('main_net', pd.Series(0, index=result.index))
            medium = result.get('medium_net', pd.Series(0, index=result.index))
            small = result.get('small_net', pd.Series(0, index=result.index))
            result['net_inflow'] = main.fillna(0) + medium.fillna(0) + small.fillna(0)

        # 计算各因子
        result['fi'] = self.compute_fi(result)
        result['fs'] = self.compute_fs(result)
        result['ff'] = self.compute_ff(result)
        result['fd'] = self.compute_fd(result)

        # 计算综合评分（截面标准化后加权）
        result = self._compute_composite_score(result)

        return result

    def _compute_composite_score(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        计算FFC综合评分
        综合分 = FI×0.30 + (-FS)×0.20 + FF×0.30 + FD×0.20
        各因子先做截面min-max标准化到[0,1]
        """
        result = df.copy()
        factors = ['fi', 'fs', 'ff', 'fd']

        # 检查因子是否存在
        for f in factors:
            if f not in result.columns:
                result[f] = 0

        # 截面标准化（按trade_date分组）
        def _normalize(group: pd.DataFrame) -> pd.DataFrame:
            for f in factors:
                col = group[f]
                min_val = col.min()
                max_val = col.max()
                if max_val > min_val:
                    group[f'{f}_norm'] = (col - min_val) / (max_val - min_val)
                else:
                    group[f'{f}_norm'] = 0.5
            return group

        if 'trade_date' in result.columns and result['trade_date'].notna().any():
            # 使用循环避免 groupby.apply 的 FutureWarning
            for _td, group in result.groupby('trade_date'):
                for f in factors:
                    col = group[f]
                    min_val = col.min()
                    max_val = col.max()
                    if max_val > min_val:
                        result.loc[col.index, f'{f}_norm'] = (col - min_val) / (max_val - min_val)
                    else:
                        result.loc[col.index, f'{f}_norm'] = 0.5
        else:
            # 单日截面
            for f in factors:
                col = result[f]
                min_val = col.min()
                max_val = col.max()
                if max_val > min_val:
                    result[f'{f}_norm'] = (col - min_val) / (max_val - min_val)
                else:
                    result[f'{f}_norm'] = 0.5

        # FS越小越好，标准化后取反向
        result['fs_norm'] = 1 - result['fs_norm']

        # 加权综合
        w = self.weights
        result['ffc_composite'] = (
            result['fi_norm'] * w.get('fi', 0.30) +
            result['fs_norm'] * w.get('fs', 0.20) +
            result['ff_norm'] * w.get('ff', 0.30) +
            result['fd_norm'] * w.get('fd', 0.20)
        )

        # 排名
        result['ffc_rank'] = result['ffc_composite'].rank(ascending=False, method='min')

        return result

    def build_ffc_matrix(self, ffc_df: pd.DataFrame, trade_date: str = None) -> pd.DataFrame:
        """
        构建指定日期的FFC因子矩阵，用于展示
        返回：包含四因子原始值和标准化值的宽表
        """
        if trade_date:
            df = ffc_df[ffc_df['trade_date'] == trade_date].copy()
        else:
            df = ffc_df.copy()

        if df.empty:
            return pd.DataFrame()

        cols = ['ts_code', 'sector_name', 'trade_date', 'sector_type',
                'fi', 'fs', 'ff', 'fd', 'ffc_composite', 'ffc_rank',
                'net_inflow', 'main_net', 'total_amount', 'pct_chg']
        available = [c for c in cols if c in df.columns]
        return df[available].sort_values('ffc_composite', ascending=False)

    def generate_signals(self, ffc_df: pd.DataFrame) -> pd.DataFrame:
        """
        基于FFC评分生成交易信号
        """
        result = ffc_df.copy()

        # 信号阈值
        thresholds = self.ffc_cfg.get('thresholds', {})
        fi_strong = thresholds.get('fi_strong', 0.05)
        fs_stable = thresholds.get('fs_stable', 0.50)
        ff_efficient = thresholds.get('ff_efficient', 10.0)
        fd_mainforce = thresholds.get('fd_mainforce', 0.60)

        conditions = [
            # 强烈买入：高FI + 稳定FS + 高FF + 高FD
            (
                (result['fi'] > fi_strong) &
                (result['fs'] < fs_stable) &
                (result['ff'].abs() > ff_efficient) &
                (result['fd'] > fd_mainforce)
            ),
            # 买入：综合评分高
            (result['ffc_composite'] > result['ffc_composite'].quantile(0.8)),
        ]
        choices = ['强烈买入', '买入']

        result['ffc_signal'] = np.select(conditions, choices, default='中性')
        return result

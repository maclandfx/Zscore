"""
板块轮动预测主引擎 - 整合6大模块

使用方式:
    from rotation_predictor import RotationPredictor
    predictor = RotationPredictor(cache_manager, tushare_pro)
    result = predictor.predict(sector_type='industry')
"""

import pandas as pd
import numpy as np
from loguru import logger

from rotation_modules.residual_momentum import calc_residual_momentum_simple
from rotation_modules.rrg_chart import calc_rrg
from rotation_modules.crowding_detector import calc_crowding_score
from rotation_modules.etf_fund_flow import fetch_etf_flow_akshare, calc_sector_etf_flow, DEFAULT_SECTOR_ETF_MAP
from rotation_modules.macro_regime import get_regime_from_market_data, calc_macro_match_score
from rotation_modules.multi_factor_ensemble import batch_ensemble
from utils import load_sectors_config

# 31个申万一级行业名称列表
_SECTORS_CONFIG = load_sectors_config()
_SW_PRIMARY_SECTORS = [s['name'] for s in _SECTORS_CONFIG.get('sw_industry_level1', [])]
logger.debug(f"加载申万一级行业: {len(_SW_PRIMARY_SECTORS)} 个: {_SW_PRIMARY_SECTORS[:5]}...")


class RotationPredictor:
    """板块轮动预测器 - 整合6大预测模块"""

    def __init__(self, cache_manager, tushare_pro=None):
        """
        Args:
            cache_manager: DataCacheManager实例
            tushare_pro: Tushare pro_api实例 (可选)
        """
        self.cache = cache_manager
        self.pro = tushare_pro

    def predict(self, sector_type: str = 'industry', weights: dict = None,
               weight_mode: str = 'equal') -> dict:
        """
        执行完整轮动预测

        Args:
            sector_type: 'industry' (申万行业) 或 'concept' (概念板块)
            weights: 自定义因子权重
            weight_mode: 权重模式 ('equal'/'pca'/'ic')

        Returns:
            {
                'ensemble_df': DataFrame,  # 综合评分结果
                'rrg_df': DataFrame,       # RRG坐标
                'regime_info': dict,       # 宏观regime
                'crowding_df': DataFrame,  # 拥挤度结果
                'etf_flow': Series,        # ETF资金流得分
                'residual_mom': Series,    # 残差动量得分
            }
        """
        logger.info(f"开始板块轮动预测: sector_type={sector_type}")

        # 1. 获取数据
        sector_df, index_df = self._load_data(sector_type)
        if sector_df is None or sector_df.empty:
            logger.error("无板块数据，预测失败")
            return {}

        # 2. 计算各模块
        # 2.1 残差动量
        residual_mom = self._calc_residual_momentum(sector_df, index_df)

        # 2.2 RRG
        rrg_df = self._calc_rrg(sector_df, index_df)

        # 2.3 宏观Regime
        regime_info = get_regime_from_market_data(index_df)
        logger.info(f"当前宏观Regime: {regime_info['regime_cn']}")

        # 2.4 ETF资金流
        etf_flow = self._calc_etf_flow()

        # 2.5 拥挤度 (简化版：使用换手率代理)
        crowding_df = self._calc_crowding(sector_df)

        # 3. 多因子集成（只用31个申万一级行业）
        if sector_type == 'industry':
            sectors = _SW_PRIMARY_SECTORS
        else:
            sectors = sector_df['name'].unique().tolist() if 'name' in sector_df.columns else []
            if not sectors and 'sector_name' in sector_df.columns:
                sectors = sector_df['sector_name'].unique().tolist()

        ensemble_df = batch_ensemble(
            sectors=sectors,
            residual_mom_scores=residual_mom,
            rrg_df=rrg_df,
            etf_flow_scores=etf_flow,
            crowding_df=crowding_df,
            regime_info=regime_info,
            weights=weights,
            weight_mode=weight_mode
        )

        return {
            'ensemble_df': ensemble_df,
            'rrg_df': rrg_df,
            'regime_info': regime_info,
            'crowding_df': crowding_df,
            'etf_flow': etf_flow,
            'residual_mom': residual_mom
        }

    def _load_data(self, sector_type: str) -> tuple:
        """加载板块和指数数据"""
        try:
            if sector_type == 'industry':
                sector_df = self.cache.read_data('sw_daily')
                # 过滤仅31个申万一级行业
                if sector_df is not None and 'name' in sector_df.columns:
                    sector_df = sector_df[sector_df['name'].isin(_SW_PRIMARY_SECTORS)]
                    logger.info(f"sw_daily 过滤后: {len(sector_df)} 条, {sector_df['name'].nunique()} 个行业")
            else:
                sector_df = self.cache.read_data('ths_daily')

            index_df = self.cache.read_data('index_daily')
            logger.info(f"index_daily: {len(index_df) if index_df is not None else 0} 条")
            return sector_df, index_df
        except Exception as e:
            logger.error(f"数据加载失败: {e}")
            return None, None

    def _calc_residual_momentum(self, sector_df: pd.DataFrame, index_df: pd.DataFrame) -> pd.Series:
        """计算残差动量"""
        try:
            if sector_df is None or sector_df.empty:
                return pd.Series(dtype=float)

            # 构建收盘价矩阵
            if 'name' in sector_df.columns:
                pivot = sector_df.pivot_table(
                    index='trade_date', columns='name', values='close'
                )
            elif 'sector_name' in sector_df.columns:
                pivot = sector_df.pivot_table(
                    index='trade_date', columns='sector_name', values='close'
                )
            else:
                return pd.Series(dtype=float)

            # 获取沪深300作为基准
            hs300 = index_df[index_df['ts_code'] == '000300.SH'] if index_df is not None else None
            if hs300 is None or hs300.empty:
                logger.warning("无沪深300数据，残差动量使用简化版动量")
                # 用行业自身动量替代
                rets = pivot.pct_change().dropna(how='all')
                mom = rets.tail(20).mean()
                mom = mom.fillna(0)
                return mom.rank(pct=True) * 100

            hs300_close = hs300.set_index('trade_date')['close']
            score = calc_residual_momentum_simple(pivot, hs300_close)
            if score is None or score.empty:
                return pd.Series(dtype=float)
            return score
        except Exception as e:
            logger.warning(f"残差动量计算失败: {e}")
            # fallback: 简单动量
            try:
                if 'pivot' in dir() and pivot is not None:
                    rets = pivot.pct_change().tail(20).mean().fillna(0)
                    return rets.rank(pct=True) * 100
            except:
                pass
            return pd.Series(dtype=float)

    def _calc_rrg(self, sector_df: pd.DataFrame, index_df: pd.DataFrame) -> pd.DataFrame:
        """计算RRG"""
        try:
            if sector_df is None or sector_df.empty:
                return pd.DataFrame()

            # 构建收盘价矩阵
            if 'name' in sector_df.columns:
                pivot = sector_df.pivot_table(
                    index='trade_date', columns='name', values='close'
                )
            elif 'sector_name' in sector_df.columns:
                pivot = sector_df.pivot_table(
                    index='trade_date', columns='sector_name', values='close'
                )
            else:
                return pd.DataFrame()

            # 获取基准
            benchmark = index_df[index_df['ts_code'] == '000300.SH'] if index_df is not None else None
            if benchmark is None or benchmark.empty:
                logger.warning("无基准数据，RRG使用等权平均")
                benchmark_close = pivot.mean(axis=1)
            else:
                benchmark_close = benchmark.set_index('trade_date')['close']

            rrg_df = calc_rrg(pivot, benchmark_close)
            return rrg_df
        except Exception as e:
            logger.warning(f"RRG计算失败: {e}")
            return pd.DataFrame()

    def _calc_etf_flow(self) -> pd.Series:
        """计算ETF资金流"""
        try:
            etf_df = fetch_etf_flow_akshare()
            if etf_df is None or etf_df.empty:
                logger.warning("ETF数据获取失败，返回空")
                return pd.Series(dtype=float)

            scores = calc_sector_etf_flow(etf_df, DEFAULT_SECTOR_ETF_MAP)
            return scores
        except Exception as e:
            logger.warning(f"ETF资金流计算失败: {e}")
            return pd.Series(dtype=float)

    def _calc_crowding(self, sector_df: pd.DataFrame) -> pd.DataFrame:
        """计算拥挤度 (简化版)"""
        try:
            if sector_df is None or sector_df.empty:
                return pd.DataFrame()

            results = []
            if 'name' in sector_df.columns:
                group_col = 'name'
            elif 'sector_name' in sector_df.columns:
                group_col = 'sector_name'
            else:
                return pd.DataFrame()

            for sector, df in sector_df.groupby(group_col):
                df = df.sort_values('trade_date')

                # 使用成交额/收盘价作为活跃度代理，并归一化到0-1
                if 'amount' in df.columns and 'close' in df.columns:
                    raw_activity = df['amount'] / df['close']  # 近似成交量(股数)
                    close = df['close']
                    amount = df['amount']
                    # 归一化：除以自身60日滚动最大值，使值在0-1之间
                    if len(raw_activity) >= 60:
                        max_activity = raw_activity.tail(60).max()
                        turnover = raw_activity / max(max_activity, 1)
                    else:
                        # 数据不足，用中位数归一化
                        med = raw_activity.median()
                        turnover = raw_activity / max(med, 1)
                else:
                    continue

                score = calc_crowding_score(
                    sector_turnover=turnover,
                    sector_amount=amount,
                    sector_close=close
                )

                results.append({
                    'sector': sector,
                    'level': score['composite_level'],
                    'kurt_score': score['comp_kurtosis_score'],
                    'turnover_score': score['turnover_score'],
                    'corr_score': score['corr_score']
                })

            return pd.DataFrame(results)
        except Exception as e:
            logger.warning(f"拥挤度计算失败: {e}")
            return pd.DataFrame()

"""交易信号分析模块 (Part B: B1-B3)"""

import sys
from pathlib import Path
from datetime import datetime
from typing import Dict, List, Optional
from loguru import logger
import pandas as pd
import numpy as np

project_root = Path(__file__).parent.parent.parent.absolute()
src_path = project_root / 'src'
if str(src_path) not in sys.path:
    sys.path.insert(0, str(src_path))

from cache_manager import DataCacheManager
from zscore_calculator import ZScoreCalculator
from etf_signal_generator import ETFSignalGenerator
from rotation_predictor import RotationPredictor
from utils import load_config, _get_last_trade_date


class SignalAnalyzer:
    """信号分析器"""

    def __init__(self, config: dict = None):
        self.config = config or load_config()
        self.cache = DataCacheManager()
        self.zcalc = ZScoreCalculator(self.config)
        self.etf_gen = ETFSignalGenerator(self.config)

    def analyze(self, target_date: str = None) -> dict:
        """
        执行信号分析

        Returns:
            {
                'market_overview': {...},  # B1 市场全景
                'zscore_ranking': DataFrame, # B2 完整排名
                'etf_signals': {...},      # B3 ETF信号
                'has_data': bool,
            }
        """
        if target_date is None:
            target_date = _get_last_trade_date()

        logger.info(f"信号分析: target_date={target_date}")

        # 读取Z-Score数据（优先从CSV，否则重新计算）
        zscore_df, matrix = self._load_zscore_data(target_date)

        if zscore_df is None or zscore_df.empty:
            logger.warning("无Z-Score数据，跳过信号分析")
            return {'has_data': False}

        market_overview = self._analyze_market_overview(matrix, target_date)
        zscore_ranking = self._build_ranking(zscore_df, matrix, target_date)
        etf_signals = self._analyze_etf_signals(zscore_df, matrix, target_date)

        return {
            'market_overview': market_overview,
            'zscore_ranking': zscore_ranking,
            'etf_signals': etf_signals,
            'has_data': True,
        }

    def _load_zscore_data(self, target_date: str) -> tuple:
        """加载Z-Score数据"""
        # 1. 尝试读取已保存的CSV
        zscore_path = project_root / 'data' / 'processed' / f'zscore_data_{target_date}.csv'

        if zscore_path.exists():
            try:
                zscore_df = pd.read_csv(zscore_path)
                # 直接从zscore_df重建matrix，避免matrix CSV缺少sector_name的问题
                latest_date = zscore_df['trade_date'].max()
                matrix = self.zcalc.build_comparison_matrix(zscore_df, str(latest_date))
                if matrix is not None:
                    logger.info(f"从CSV加载Z-Score数据: {len(zscore_df)}条")
                    return zscore_df, matrix
            except Exception as e:
                logger.warning(f"读取Z-Score CSV失败: {e}")

        # 2. 重新计算
        logger.info("重新计算Z-Score...")
        try:
            sector_daily = self.cache.read_data('sw_daily')
            benchmark_daily = self.cache.read_data('index_daily', ts_code='000001.SH')

            if sector_daily.empty:
                return None, None

            # 列名标准化：缓存中的 sw_daily 使用 ts_code/name，需要转换为 sector_code/sector_name
            # 以与 data_fetcher._process_sw_daily 的输出保持一致
            if 'sector_code' not in sector_daily.columns and 'ts_code' in sector_daily.columns:
                sector_daily['sector_code'] = sector_daily['ts_code']
            if 'sector_name' not in sector_daily.columns and 'name' in sector_daily.columns:
                sector_daily['sector_name'] = sector_daily['name']

            # 获取资金流数据
            latest_date_str = str(sector_daily['trade_date'].max())
            lookback_start = (pd.Timestamp(latest_date_str) - pd.DateOffset(days=90)).strftime('%Y%m%d')
            flow_hist = self.cache.read_data('sector_flow_daily', start_date=lookback_start, end_date=latest_date_str)
            flow_df = None
            if not flow_hist.empty:
                flow_hist = flow_hist[flow_hist['sector_type'] == 'industry']
                if 'main_net' in flow_hist.columns:
                    flow_df = flow_hist[['sector_name', 'trade_date', 'main_net']].copy()
                    flow_df = flow_df.rename(columns={'main_net': 'net_mf_vol'})

            # 获取换手率数据（从 stock_daily.turnover 列实时聚合）
            turnover_df = self._load_turnover_df(latest_date_str, lookback_start)

            zscore_df = self.zcalc.compute_all_zscores(
                sector_daily, flow_df=flow_df, turnover_df=turnover_df, benchmark_df=benchmark_daily
            )

            matrix = self.zcalc.build_comparison_matrix(zscore_df, latest_date_str)
            return zscore_df, matrix
        except Exception as e:
            logger.error(f"Z-Score计算失败: {e}")
            return None, None

    def _load_turnover_df(self, latest_date: str, lookback_start: str):
        """从 stock_daily.turnover 列实时聚合板块级换手率

        Args:
            latest_date: 最新交易日
            lookback_start: 回看起始日期

        Returns:
            DataFrame[sector_name, trade_date, avg_turnover_rate] 或 None
        """
        import sqlite3
        try:
            conn = sqlite3.connect(str(self.cache.db_path), timeout=30.0)
            conn.execute('PRAGMA busy_timeout=30000')

            # 读取板块成分股映射
            ss_df = pd.read_sql('SELECT sector_name, ts_code FROM sector_stocks', conn)
            if ss_df.empty:
                logger.warning("sector_stocks 表为空，z_turnover 将不可用")
                conn.close()
                return None

            # 读取 stock_daily 中的换手率数据
            stock_df = pd.read_sql(
                f"""SELECT ts_code, trade_date, turnover 
                    FROM stock_daily 
                    WHERE trade_date >= '{lookback_start}' AND trade_date <= '{latest_date}'
                    AND turnover IS NOT NULL""",
                conn
            )
            conn.close()

            if stock_df.empty:
                logger.warning("stock_daily 中无换手率数据，z_turnover 将不可用")
                return None

            logger.info(f"换手率数据: {len(stock_df)} 条, 成分股映射: {len(ss_df)} 条")

            # 合并并聚合
            ss_df['ts_code'] = ss_df['ts_code'].astype(str)
            stock_df['ts_code'] = stock_df['ts_code'].astype(str)

            merged = ss_df.merge(
                stock_df[['ts_code', 'trade_date', 'turnover']],
                on='ts_code',
                how='inner'
            )

            if merged.empty:
                logger.warning("成分股与换手率数据无交集")
                return None

            # 按板块+日期分组取均值
            result = merged.groupby(['sector_name', 'trade_date']).agg(
                avg_turnover_rate=('turnover', 'mean')
            ).reset_index()

            logger.info(f"板块级换手率聚合完成: {len(result)} 条")
            return result

        except Exception as e:
            logger.warning(f"换手率聚合失败: {e}")
            return None

    def _classify_regime(self, mean_z: float, overheat_count: int, oversold_count: int) -> str:
        """简化版Regime分类"""
        if mean_z > 1.5 and overheat_count > 3:
            return '过热'
        elif mean_z > 0.5:
            return '扩张'
        elif mean_z > -0.5:
            return '放缓'
        else:
            return '收缩'

    def _analyze_market_overview(self, matrix: pd.DataFrame, target_date: str) -> dict:
        """B1: 市场全景分析"""
        z_values = matrix['z_composite'].dropna()

        mean_z = z_values.mean()
        median_z = z_values.median()
        overheat_count = (z_values > 2.0).sum()
        oversold_count = (z_values < -2.0).sum()

        # 获取宏观Regime
        regime = '未知'
        try:
            predictor = RotationPredictor(self.cache)
            result = predictor.predict(sector_type='industry')
            regime = result.get('regime_info', {}).get('regime_cn', '未知')
        except Exception as e:
            logger.warning(f"获取Regime失败: {e}")

        # 找出超买超卖板块
        overheat_sectors = z_values[z_values > 2.0].sort_values(ascending=False).head(5).index.tolist()
        oversold_sectors = z_values[z_values < -2.0].sort_values(ascending=True).head(5).index.tolist()

        # 综合判断文字
        if mean_z > 1.0:
            bias = "强势"
        elif mean_z < -1.0:
            bias = "弱势"
        else:
            bias = "震荡"

        summary = (f"市场综合Z-Score均值为{mean_z:.2f}，偏向{bias}。"
                   f"Regime={regime}。"
                   f"超买{overheat_count}个板块{'（' + '、'.join(overheat_sectors) + '）' if overheat_sectors else ''}，"
                   f"超卖{oversold_count}个板块{'（' + '、'.join(oversold_sectors) + '）' if oversold_sectors else ''}。")

        return {
            'mean_z': mean_z,
            'median_z': median_z,
            'overheat_count': int(overheat_count),
            'oversold_count': int(oversold_count),
            'regime': regime,
            'overheat_sectors': overheat_sectors,
            'oversold_sectors': oversold_sectors,
            'summary': summary,
        }

    def _build_ranking(self, zscore_df: pd.DataFrame, matrix: pd.DataFrame,
                       target_date: str) -> pd.DataFrame:
        """B2: Z-Score排行榜"""
        # 取最新日期的数据
        latest = zscore_df[zscore_df['trade_date'] == zscore_df['trade_date'].max()].copy()

        # 如果 latest 中还没有 z_composite，则从 matrix 合并（matrix 的 index 是 sector_name）
        if 'z_composite' not in latest.columns and 'z_composite' in matrix.columns:
            latest = latest.merge(
                matrix[['z_composite']].reset_index(),
                on='sector_name', how='left'
            )

        # 生成信号
        signals = []
        for _, row in latest.iterrows():
            z_comp = row.get('z_composite', np.nan)
            z_price = row.get('z_price', np.nan)
            z_vol = row.get('z_vol', np.nan)
            if pd.notna(z_comp):
                sig = self.etf_gen.generate_signal(
                    row['sector_name'], z_comp, z_price or 0, z_vol or 0
                )
                signals.append(sig['signal'])
            else:
                signals.append('N/A')

        latest['signal'] = signals

        # 选择输出列
        cols = ['sector_name', 'z_composite', 'z_price', 'z_flow', 'z_vol', 'signal']
        available_cols = [c for c in cols if c in latest.columns]
        result = latest[available_cols].sort_values('z_composite', ascending=False, na_position='last')
        result = result.reset_index(drop=True)
        result['rank'] = range(1, len(result) + 1)
        return result

    def _analyze_etf_signals(self, zscore_df: pd.DataFrame, matrix: pd.DataFrame,
                             target_date: str) -> dict:
        """B3: ETF信号面板"""
        latest = zscore_df[zscore_df['trade_date'] == zscore_df['trade_date'].max()].copy()

        # 生成所有信号
        all_signals = {}
        signal_counts = {}
        entry_details = []

        for _, row in latest.iterrows():
            sector = row['sector_name']
            z_comp = row.get('z_composite', np.nan)
            z_price = row.get('z_price', np.nan)
            z_vol = row.get('z_vol', np.nan)

            if pd.notna(z_comp):
                sig = self.etf_gen.generate_signal(sector, z_comp, z_price or 0, z_vol or 0)
                sig_type = sig['signal']
                all_signals[sector] = sig
                signal_counts[sig_type] = signal_counts.get(sig_type, 0) + 1

                if sig_type in ['进场', '加仓']:
                    etfs = self.etf_gen.find_etf(sector)
                    entry_details.append({
                        'sector': sector,
                        'z_composite': round(z_comp, 2),
                        'position': sig['position'],
                        'etf': etfs[0] if etfs else 'N/A',
                        'reason': sig['reason'],
                    })

        # 按Z-Score排序进场信号
        entry_details = sorted(entry_details, key=lambda x: x['z_composite'], reverse=True)[:5]

        return {
            'signal_counts': signal_counts,
            'all_signals': all_signals,
            'entry_top5': entry_details,
        }

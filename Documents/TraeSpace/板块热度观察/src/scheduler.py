"""
调度模块
使用APScheduler实现定时任务调度
"""

import sys
from pathlib import Path
from datetime import datetime
from loguru import logger
import pandas as pd

# 添加src目录到路径
sys.path.insert(0, str(Path(__file__).parent.parent / 'src'))

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.events import EVENT_JOB_EXECUTED, EVENT_JOB_ERROR

from utils import load_config, setup_logger, save_data, PROJECT_ROOT
from data_fetcher import SectorDataFetcher
from zscore_calculator import ZScoreCalculator
from visualization import SectorHeatmap
from cache_manager import DataCacheManager


class ZScoreScheduler:
    """Z-Score更新调度器"""
    
    def __init__(self):
        """初始化调度器"""
        self.config = load_config()
        setup_logger(self.config)
        
        self.scheduler = BlockingScheduler()
        self.fetcher = SectorDataFetcher()
        self.calculator = ZScoreCalculator(self.config)
        self.heatmap = SectorHeatmap(self.config)
        
        # 配置事件监听
        self.scheduler.add_listener(self._job_success, EVENT_JOB_EXECUTED)
        self.scheduler.add_listener(self._job_error, EVENT_JOB_ERROR)
        
        logger.info("调度器初始化完成")
    
    def update_zscore_data(self):
        """
        执行数据更新任务
        """
        logger.info("=" * 50)
        logger.info(f"开始执行Z-Score数据更新任务 - {datetime.now()}")
        logger.info("=" * 50)
        
        try:
            # 步骤1：获取板块日线数据
            logger.info("步骤1: 获取板块日线数据...")
            sector_daily = self.fetcher.fetch_all_sector_daily(
                days=self.config['data']['history_days']
            )
            
            if sector_daily is None or len(sector_daily) == 0:
                logger.error("获取板块数据失败")
                return False
            
            logger.info(f"获取到 {len(sector_daily)} 条板块日线记录")
            
            # 步骤2：获取基准指数数据
            logger.info("步骤2: 获取基准指数数据...")
            benchmark_daily = self.fetcher.fetch_benchmark_daily(
                days=self.config['data']['history_days']
            )
            
            # 步骤2.5 + 步骤3前置：获取资金流和换手率数据
            logger.info("步骤2.5: 获取资金流数据...")
            flow_df = None
            turnover_df = None
            try:
                from cache_manager import DataCacheManager as _DCM
                _cache = _DCM()
                latest_date_str = str(sector_daily['trade_date'].max())
                lookback_start = (pd.Timestamp(latest_date_str) - pd.DateOffset(days=90)).strftime('%Y%m%d')
                flow_hist = _cache.read_data('sector_flow_daily', start_date=lookback_start, end_date=latest_date_str)
                if not flow_hist.empty:
                    flow_hist = flow_hist[flow_hist['sector_type'] == 'industry']
                    flow_df = flow_hist[['sector_name', 'trade_date', 'main_net']].copy()
                    flow_df = flow_df.rename(columns={'main_net': 'net_mf_vol'})
                    logger.info(f"获取资金流数据成功: {len(flow_df)}条")
                else:
                    logger.warning("无资金流缓存数据，z_flow将为NaN")

                # 步骤3前置：换手率聚合（复用 _cache 实例）
                # sector_stocks是静态表无trade_date列，用直接SQL读取
                logger.info("步骤2.6: 聚合换手率数据...")
                try:
                    import sqlite3 as _sqlite3
                    _db_path = _cache.db_path
                    _conn_ss = _sqlite3.connect(str(_db_path), timeout=30.0)
                    ss_df = pd.read_sql_query(
                        "SELECT sector_name, ts_code FROM sector_stocks WHERE sector_code LIKE '881%'",
                        _conn_ss
                    )
                    _conn_ss.close()
                    stock_df = _cache.read_data('stock_daily', start_date=lookback_start, end_date=latest_date_str)
                    if not ss_df.empty and not stock_df.empty:
                        if 'stock_name' in ss_df.columns:
                            ss_df = ss_df[['sector_name', 'ts_code']]
                        if 'turnover' in stock_df.columns:
                            stock_t = stock_df[['ts_code', 'trade_date', 'turnover']].dropna(subset=['turnover'])
                            if not stock_t.empty:
                                merged = ss_df.merge(stock_t, on='ts_code', how='inner')
                                if not merged.empty:
                                    turnover_df = merged.groupby(['sector_name', 'trade_date']).agg(
                                        avg_turnover_rate=('turnover', 'mean')
                                    ).reset_index()
                                    logger.info(f"换手率聚合: {len(turnover_df)} 条")
                except Exception as e:
                    logger.warning(f"换手率聚合失败: {e}")

                # 步骤2.7：读取两融数据
                logger.info("步骤2.7: 读取两融数据...")
                margin_df = None
                try:
                    margin_hist = _cache.read_data('margin_daily', start_date=lookback_start, end_date=latest_date_str)
                    if not margin_hist.empty:
                        margin_df = margin_hist
                        logger.info(f"获取两融数据成功: {len(margin_df)}条")
                    else:
                        logger.warning("无两融缓存数据，z_margin将为NaN")
                except Exception as e:
                    logger.warning(f"获取两融数据失败: {e}")

            except Exception as e:
                logger.warning(f"获取资金流数据失败: {e}")

            # 步骤3：计算Z-Score
            logger.info("步骤3: 计算Z-Score...")

            zscore_df = self.calculator.compute_all_zscores(
                sector_daily,
                flow_df=flow_df,
                turnover_df=turnover_df,
                benchmark_df=benchmark_daily,
                margin_df=margin_df
            )
            
            # 步骤4：构建比价矩阵
            logger.info("步骤4: 构建比价矩阵...")
            latest_date = zscore_df['trade_date'].max()
            matrix = self.calculator.build_comparison_matrix(zscore_df, latest_date)
            
            # 步骤5：保存数据
            logger.info("步骤5: 保存数据...")
            save_data(zscore_df, f"zscore_data_{latest_date}.csv", 'processed')
            # matrix的index是sector_name，reset_index()保存以避免信息丢失
            save_data(matrix.reset_index(), f"comparison_matrix_{latest_date}.csv", 'processed')
            
            # 步骤6：生成热力图
            logger.info("步骤6: 生成热力图...")
            fig = self.heatmap.create_heatmap(matrix)
            if fig:
                self.heatmap.save_heatmap(fig, f"heatmap_{latest_date}")
            
            # 步骤7：检测信号
            logger.info("步骤7: 检测信号...")
            top_sectors = self.calculator.get_top_sectors(matrix, 5)
            overheat_sectors = self.calculator.detect_overheat_signals(matrix)
            launching_sectors = self.calculator.detect_launching_signals(zscore_df)
            
            # 输出信号摘要
            logger.info("-" * 30)
            logger.info("信号摘要:")
            logger.info(f"强势板块TOP5: {top_sectors.index.tolist()}")
            if overheat_sectors is not None and len(overheat_sectors) > 0:
                logger.warning(f"过热板块: {overheat_sectors.index.tolist()}")
            if launching_sectors is not None and len(launching_sectors) > 0:
                logger.info(f"即将启动板块: {launching_sectors['sector'].tolist()}")
            logger.info("-" * 30)
            
            logger.info(f"数据更新完成 - {datetime.now()}")
            return True
            
        except Exception as e:
            logger.error(f"数据更新任务执行失败: {e}")
            raise
    
    def _job_success(self, event):
        """任务成功事件处理"""
        logger.info(f"任务执行成功: {event.job_id}")
    
    def _job_error(self, event):
        """任务失败事件处理"""
        logger.error(f"任务执行失败: {event.job_id}")
        logger.error(f"异常信息: {event.exception}")
    
    def setup_daily_job(self):
        """
        配置每日定时任务
        """
        # 解析执行时间
        time_str = self.config['scheduler']['daily_time']
        hour, minute = map(int, time_str.split(':'))
        
        # 创建触发器
        trigger = CronTrigger(
            hour=hour,
            minute=minute,
            day_of_week='mon-fri'  # 周一到周五
        )
        
        # 添加任务
        self.scheduler.add_job(
            self.update_zscore_data,
            trigger=trigger,
            id='zscore_daily_update',
            name='板块Z-Score每日更新',
            replace_existing=True,
            max_instances=1,
            coalesce=True,  # 合并错过的任务
            misfire_grace_time=3600  # 允许1小时的延迟执行
        )
        
        logger.info(f"定时任务已配置: 每日 {time_str} 执行（周一至周五）")
    
    def run(self):
        """
        启动调度器
        """
        logger.info("启动调度器...")
        
        # 配置任务
        self.setup_daily_job()
        
        # 启动
        try:
            self.scheduler.start()
        except (KeyboardInterrupt, SystemExit):
            logger.info("调度器已停止")
            self.scheduler.shutdown()
    
    def run_once(self):
        """
        手动执行一次更新任务
        """
        logger.info("手动执行更新任务...")
        return self.update_zscore_data()


def main():
    """
    主函数
    """
    import argparse
    
    parser = argparse.ArgumentParser(description='板块Z-Score调度器')
    parser.add_argument('--mode', choices=['schedule', 'once'], 
                        default='once', help='运行模式')
    parser.add_argument('--time', type=str, help='指定执行时间（仅schedule模式）')
    
    args = parser.parse_args()
    
    scheduler = ZScoreScheduler()
    
    if args.mode == 'schedule':
        if args.time:
            scheduler.config['scheduler']['daily_time'] = args.time
        scheduler.run()
    else:
        scheduler.run_once()


if __name__ == '__main__':
    main()
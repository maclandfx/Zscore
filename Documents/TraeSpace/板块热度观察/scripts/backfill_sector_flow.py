#!/usr/bin/env python3
"""
回填 sector_flow_daily 历史数据（通过 Tushare moneyflow_ind_dc 接口）

Usage:
    python scripts/backfill_sector_flow.py [DAYS]

Example:
    python scripts/backfill_sector_flow.py 60    # 回填60个交易日
    python scripts/backfill_sector_flow.py        # 默认60天
"""

import sys
from pathlib import Path

project_root = Path(__file__).parent.parent.absolute()
sys.path.insert(0, str(project_root / 'src'))

import tushare as ts
import pandas as pd
import sqlite3
from utils import load_config, setup_logger
from cache_manager import DataCacheManager

logger = setup_logger(load_config())


def get_trade_calendar(pro, start_date: str, end_date: str):
    """获取交易日历"""
    df = pro.trade_cal(exchange='SSE', start_date=start_date, end_date=end_date, is_open='1')
    return sorted(df['cal_date'].tolist()) if df is not None and not df.empty else []


def backfill(days: int = 60):
    """回填 sector_flow_daily 历史数据"""
    config = load_config()
    token = config.get('api', {}).get('tushare', {}).get('token')
    if not token:
        logger.error("未配置 Tushare token")
        return

    pro = ts.pro_api(token)
    cache = DataCacheManager()

    # 1. 确定回填范围
    conn = sqlite3.connect(str(cache.db_path), timeout=60.0)
    conn.execute('PRAGMA busy_timeout=60000')

    earliest = conn.execute(
        "SELECT MIN(trade_date) FROM sector_flow_daily WHERE sector_type='industry'"
    ).fetchone()[0]
    logger.info(f"当前最早日期: {earliest}")

    # 从最早日期往前推 days*2 个自然日（约 days 个交易日）
    start_date = (pd.Timestamp(earliest) - pd.Timedelta(days=days * 2)).strftime('%Y%m%d')
    end_date = earliest

    # 获取交易日历
    trade_dates = get_trade_calendar(pro, start_date, end_date)
    logger.info(f"回填范围: {start_date} ~ {end_date}, 共 {len(trade_dates)} 个交易日")

    # 2. 逐日拉取并写入
    total_written = 0
    failed_dates = []

    for i, date_str in enumerate(trade_dates):
        try:
            df = pro.moneyflow_ind_dc(trade_date=date_str, content_type='行业')
            if df is None or df.empty:
                logger.warning(f"  {date_str}: 无数据")
                failed_dates.append(date_str)
                continue

            # 列映射 + 单位转换
            df['sector_name'] = df['name']
            df['sector_type'] = 'industry'
            df['trade_date'] = df['trade_date'].astype(str)
            df['main_net'] = df['net_amount'] / 1e8  # 元 → 亿元
            df['super_net'] = df['buy_elg_amount'] / 1e8
            df['large_net'] = df['buy_lg_amount'] / 1e8
            df['medium_net'] = df['buy_md_amount'] / 1e8
            df['small_net'] = df['buy_sm_amount'] / 1e8

            # 先删除旧数据
            conn.execute(
                "DELETE FROM sector_flow_daily WHERE trade_date=? AND sector_type='industry'",
                (date_str,)
            )

            # 插入新数据
            for _, row in df.iterrows():
                conn.execute(
                    """INSERT OR REPLACE INTO sector_flow_daily
                       (sector_name, sector_type, trade_date, ts_code,
                        main_net, super_net, large_net, medium_net, small_net, pct_chg)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (row['sector_name'], row['sector_type'], row['trade_date'],
                     str(row.get('ts_code', '')),
                     float(row['main_net']) if pd.notna(row['main_net']) else None,
                     float(row['super_net']) if pd.notna(row['super_net']) else None,
                     float(row['large_net']) if pd.notna(row['large_net']) else None,
                     float(row['medium_net']) if pd.notna(row['medium_net']) else None,
                     float(row['small_net']) if pd.notna(row['small_net']) else None,
                     float(row['pct_change']) if pd.notna(row.get('pct_change')) else None)
                )

            conn.commit()
            total_written += len(df)
            logger.info(f"  [{i+1}/{len(trade_dates)}] {date_str}: {len(df)} 条 done")

        except Exception as e:
            logger.error(f"  [{i+1}/{len(trade_dates)}] {date_str}: 失败 - {e}")
            failed_dates.append(date_str)

    conn.close()

    # 3. 汇总
    logger.info("=" * 60)
    logger.info(f"回填完成: 共写入 {total_written} 条, {len(trade_dates) - len(failed_dates)}/{len(trade_dates)} 天成功")
    if failed_dates:
        logger.warning(f"失败日期: {failed_dates[:10]}...")

    # 验证
    cache2 = DataCacheManager()
    conn2 = sqlite3.connect(str(cache2.db_path), timeout=10)
    cnt = conn2.execute("SELECT COUNT(DISTINCT trade_date) FROM sector_flow_daily WHERE sector_type='industry'").fetchone()[0]
    earliest_new = conn2.execute("SELECT MIN(trade_date) FROM sector_flow_daily WHERE sector_type='industry'").fetchone()[0]
    latest_new = conn2.execute("SELECT MAX(trade_date) FROM sector_flow_daily WHERE sector_type='industry'").fetchone()[0]
    logger.info(f"验证: sector_flow_daily 现有 {cnt} 个交易日, 范围 {earliest_new} ~ {latest_new}")
    conn2.close()


if __name__ == '__main__':
    days = int(sys.argv[1]) if len(sys.argv) > 1 else 60
    backfill(days)

"""
每日盘后数据全量更新脚本
由定时任务（工作日 15:30）调用，执行以下步骤：
  1. 行情数据 → SQLite缓存：sw_daily, ths_daily, index_daily
  2. 资金流向 → SQLite缓存：sector_flow_daily (AKShare优先)
  3. 板块资金选股数据更新
  4. Z-Score 计算 + CSV导出 + 热力图
"""

import sys
import os
from pathlib import Path

# --- 工作目录与路径 ---
PROJECT_ROOT = Path(__file__).parent.parent
os.chdir(str(PROJECT_ROOT))
sys.path.insert(0, str(PROJECT_ROOT / 'src'))
sys.path.insert(0, str(PROJECT_ROOT / 'dashboard'))

from datetime import datetime, timedelta
from loguru import logger
from utils import load_config, setup_logger, PROJECT_ROOT, normalize_columns

# 加载配置获取Token
_config = load_config()
TUSHARE_TOKEN = _config['api']['tushare']['token']


def get_target_date() -> str:
    """获取目标交易日：盘后(≥15:30)用今日，否则用上一交易日
    
    注意：Tushare等数据源通常在收盘后1-2小时更新，
    所以即使过了15:00，数据可能仍未就绪。
    实际获取时会自动处理"目标日期 > 数据源最新日期"的情况。
    """
    now = datetime.now()
    today = now.date()
    
    # 周末回退到最近交易日
    if today.weekday() == 5:  # 周六
        today -= timedelta(days=1)
    elif today.weekday() == 6:  # 周日
        today -= timedelta(days=2)
    
    # 盘中（<15:30）用上一交易日，因为15:00收盘后数据尚未更新
    if now.hour < 15 or (now.hour == 15 and now.minute < 30):
        today -= timedelta(days=1)
        while today.weekday() >= 5:
            today -= timedelta(days=1)
    
    return today.strftime('%Y%m%d')


def get_actual_latest_date(target_date: str, api_fetch_fn) -> str:
    """
    查询数据源实际最新日期，处理目标日期 > 数据最新日期的情况
    
    Args:
        target_date: 目标交易日
        api_fetch_fn: API查询函数，接收start_date/end_date，返回DataFrame
    
    Returns:
        实际可获取的最新日期
    """
    import pandas as pd
    
    # 先尝试获取目标日期当天
    df = api_fetch_fn(start_date=target_date, end_date=target_date)
    if df is not None and len(df) > 0:
        return target_date
    
    # 回退查找最近有数据的日期
    for days_back in range(1, 10):
        check_date = (pd.Timestamp(target_date) - pd.Timedelta(days=days_back)).strftime('%Y%m%d')
        df = api_fetch_fn(start_date=check_date, end_date=check_date)
        if df is not None and len(df) > 0:
            return check_date
    
    return None


def step1_update_sw_daily(target_date: str) -> bool:
    """步骤1: 更新申万一级行业日线 → sw_daily 表"""
    import tushare as ts
    import pandas as pd
    from cache_manager import DataCacheManager

    logger.info("[1/5] 更新申万行业日线...")
    try:
        cache = DataCacheManager(project_root=str(PROJECT_ROOT))
        pro = ts.pro_api(TUSHARE_TOKEN)
        cached_latest = cache.get_latest_date('sw_daily')
        start_lookback = (pd.Timestamp(target_date) - pd.DateOffset(days=60)).strftime('%Y%m%d')

        if cached_latest and cached_latest >= target_date:
            logger.info(f"  申万数据已是最新 (缓存至 {cached_latest})，跳过")
            return True

        # 检查数据源实际最新日期（处理目标日期 > 数据最新日期的情况）
        actual_latest = get_actual_latest_date(
            target_date,
            lambda start_date, end_date: pro.sw_daily(start_date=start_date, end_date=end_date)
        )
        if actual_latest is None:
            logger.warning(f"  Tushare无可用数据，跳过")
            return True
        if actual_latest < target_date:
            logger.info(f"  数据源最新日期为 {actual_latest}，目标 {target_date} 尚未更新")

        fetch_start = cached_latest or start_lookback
        if cached_latest:
            fetch_start = (pd.Timestamp(cached_latest) + pd.Timedelta(days=1)).strftime('%Y%m%d')

        # 限制fetch_end不超过实际最新日期
        fetch_end = min(target_date, actual_latest)

        logger.info(f"  从Tushare获取: {fetch_start} ~ {fetch_end}")
        all_dfs = []
        current = pd.Timestamp(fetch_start)
        end = pd.Timestamp(fetch_end)
        while current <= end:
            batch_end = min(current + pd.DateOffset(months=1) - pd.DateOffset(days=1), end)
            df = pro.sw_daily(start_date=current.strftime('%Y%m%d'), end_date=batch_end.strftime('%Y%m%d'))
            if df is not None and len(df) > 0:
                all_dfs.append(df)
            current = batch_end + pd.DateOffset(days=1)

        if all_dfs:
            new_df = pd.concat(all_dfs, ignore_index=True)
            new_df = normalize_columns(new_df)
            n = cache.write_data('sw_daily', new_df)
            logger.info(f"  ✓ sw_daily 写入 {n} 条，最新日期: {actual_latest}")
            return True
        else:
            logger.warning(f"  无新数据（数据源最新: {actual_latest}）")
            return True
    except Exception as e:
        logger.error(f"  ✗ 申万日线更新失败: {e}")
        return False


def step2_update_ths_daily(target_date: str) -> bool:
    """步骤2: 更新同花顺概念板块日线 → ths_daily 表"""
    import tushare as ts
    import pandas as pd
    import time as _time
    from cache_manager import DataCacheManager
    from utils import load_sectors_config

    logger.info("[2/5] 更新概念板块日线...")
    try:
        cache = DataCacheManager(project_root=str(PROJECT_ROOT))
        pro = ts.pro_api(TUSHARE_TOKEN)
        hot_concepts = load_sectors_config().get('hot_concept_sectors', [])
        cached_latest = cache.get_latest_date('ths_daily')

        if cached_latest and cached_latest >= target_date:
            logger.info(f"  概念数据已是最新 (缓存至 {cached_latest})，跳过")
            return True

        # 构建 ts_code → name 映射
        name_map = {c['ths_code']: c['name'] for c in hot_concepts}

        all_new = []
        for concept in hot_concepts:
            ts_code = concept['ths_code']
            name = concept['name']
            try:
                df = pro.ths_daily(ts_code=ts_code, start_date=target_date, end_date=target_date)
                if df is not None and len(df) > 0:
                    df['sector_name'] = name  # 添加sector_name列
                    df['ts_code'] = ts_code   # 确保ts_code正确
                    all_new.append(df)
                _time.sleep(0.15)
            except Exception:
                continue

        if all_new:
            new_df = pd.concat(all_new, ignore_index=True)
            # 确保必需的列存在
            if 'sector_name' not in new_df.columns:
                new_df['sector_name'] = new_df['ts_code'].map(name_map)
            n = cache.write_data('ths_daily', new_df)
            logger.info(f"  ✓ ths_daily 写入 {n} 条")
        else:
            logger.warning("  无新概念数据")
        return True
    except Exception as e:
        logger.error(f"  ✗ 概念日线更新失败: {e}")
        return False


def step3_update_index_daily(target_date: str) -> bool:
    """步骤3: 更新市场指数日线 → index_daily 表（新功能）"""
    import tushare as ts
    import pandas as pd
    from cache_manager import DataCacheManager

    logger.info("[3/5] 更新市场指数日线...")
    try:
        cache = DataCacheManager(project_root=str(PROJECT_ROOT))
        pro = ts.pro_api(TUSHARE_TOKEN)

        # 如果表为空，自动回填2年历史数据
        cached_idx = cache.read_data('index_daily')
        idx_count = 0 if cached_idx.empty else len(cached_idx)
        if idx_count == 0:
            logger.info("  index_daily 为空，自动回填2年历史数据...")
            backfill_start = (datetime.strptime(target_date, '%Y%m%d') -
                              timedelta(days=730)).strftime('%Y%m%d')
        else:
            cached_latest = cache.get_latest_date('index_daily')
            if cached_latest and cached_latest >= target_date:
                logger.info(f"  指数数据已是最新 (缓存至 {cached_latest})，跳过")
                return True
            backfill_start = target_date

        # 8个核心市场指数
        indices = {
            '上证指数':    '000001.SH',
            '深证成指':    '399001.SZ',
            '沪深300':     '000300.SH',
            '上证50':      '000016.SH',
            '中证500':     '000905.SH',
            '中证1000':    '000852.SH',
            '科创50':      '000688.SH',
            '创业板指':    '399006.SZ',
        }

        all_dfs = []
        for name, ts_code in indices.items():
            try:
                df = pro.index_daily(ts_code=ts_code, start_date=backfill_start, end_date=target_date)
                if df is not None and len(df) > 0:
                    df['name'] = name
                    df['ts_code'] = ts_code
                    all_dfs.append(df)
            except Exception:
                continue

        if all_dfs:
            new_df = pd.concat(all_dfs, ignore_index=True)
            n = cache.write_data('index_daily', new_df)
            logger.info(f"  ✓ index_daily 写入 {n} 条 ({len(all_dfs)}个指数, {backfill_start}~{target_date})")
        else:
            logger.warning("  无新指数数据")
        return True
    except Exception as e:
        logger.error(f"  ✗ 指数日线更新失败: {e}")
        return False


def step3_5_update_moneyflow(target_date: str) -> bool:
    """步骤3.5: 更新个股资金流向 → moneyflow_daily 表（Tushare API）"""
    import tushare as ts
    import pandas as pd
    from cache_manager import DataCacheManager

    logger.info("[3.5/6] 更新个股资金流向 (Tushare)...")
    try:
        cache = DataCacheManager(project_root=str(PROJECT_ROOT))
        pro = ts.pro_api(TUSHARE_TOKEN)
        cached_latest = cache.get_latest_date('moneyflow_daily')

        if cached_latest and cached_latest >= target_date:
            logger.info(f"  个股资金流向已是最新 (缓存至 {cached_latest})，跳过")
            return True

        # 确定拉取起始日期
        if cached_latest:
            fetch_start = (pd.Timestamp(cached_latest) + pd.Timedelta(days=1)).strftime('%Y%m%d')
        else:
            fetch_start = (pd.Timestamp(target_date) - pd.Timedelta(days=3)).strftime('%Y%m%d')

        logger.info(f"  从Tushare获取个股资金流: {fetch_start} ~ {target_date}")

        # Tushare moneyflow 接口按交易日拉取
        all_dfs = []
        current = pd.Timestamp(fetch_start)
        end = pd.Timestamp(target_date)
        while current <= end:
            date_str = current.strftime('%Y%m%d')
            try:
                df = pro.moneyflow(trade_date=date_str)
                if df is not None and len(df) > 0:
                    all_dfs.append(df)
                    logger.info(f"    {date_str}: {len(df)} 条")
            except Exception as e:
                logger.warning(f"    {date_str} 获取失败: {e}")
            current = current + pd.Timedelta(days=1)

        if all_dfs:
            new_df = pd.concat(all_dfs, ignore_index=True)
            new_df = normalize_columns(new_df)

            if 'sector_name' not in new_df.columns:
                new_df['sector_name'] = ''
            else:
                new_df['sector_name'] = new_df['sector_name'].fillna('')

            n = cache.write_moneyflow(new_df)
            logger.info(f"  ✓ moneyflow_daily 写入 {n} 条，最新日期: {target_date}")
            return True
        else:
            logger.warning(f"  无新个股资金流数据")
            return True
    except Exception as e:
        logger.error(f"  ✗ 个股资金流向更新失败: {e}")
        return True  # 不阻塞后续步骤


def step3_6_update_turnover(target_date: str):
    """步骤3.6: 获取全市场换手率 → 写入 stock_daily.turnover → 聚合为板块级 turnover_df

    Returns:
        turnover_df: DataFrame[sector_name, trade_date, avg_turnover_rate]，失败时返回 None
    """
    import tushare as ts
    import pandas as pd
    from cache_manager import DataCacheManager
    import sqlite3

    logger.info("[3.6/7] 更新换手率数据 (Tushare daily_basic)...")
    try:
        cache = DataCacheManager(project_root=str(PROJECT_ROOT))
        pro = ts.pro_api(TUSHARE_TOKEN)

        # 1. 按交易日批量获取全市场换手率（一次API调用）
        logger.info(f"  获取 {target_date} 全市场换手率...")
        df = pro.daily_basic(
            trade_date=target_date,
            fields='ts_code,trade_date,turnover_rate'
        )

        if df is None or df.empty:
            logger.warning(f"  {target_date} 无换手率数据")
            return None

        logger.info(f"  获取到 {len(df)} 条换手率数据")

        # 2. 写入 stock_daily.turnover 列
        n = cache.write_turnover(df)
        logger.info(f"  ✓ stock_daily.turnover 更新 {n} 条")

        # 3. 读取板块成分股映射，聚合为板块级换手率
        turnover_df = _aggregate_sector_turnover(cache, df, target_date)

        if turnover_df is not None and not turnover_df.empty:
            logger.info(f"  ✓ 板块级换手率聚合完成: {len(turnover_df)} 个板块")
        else:
            logger.warning(f"  板块级换手率聚合失败（sector_stocks 表可能为空）")

        return turnover_df

    except Exception as e:
        logger.error(f"  ✗ 换手率更新失败: {e}")
        return None


def _aggregate_sector_turnover(cache, stock_turnover_df, target_date: str):
    """将个股换手率按板块成分股映射聚合为板块级平均换手率

    Args:
        cache: DataCacheManager 实例
        stock_turnover_df: 含 ts_code, turnover_rate 的 DataFrame
        target_date: 交易日期

    Returns:
        DataFrame[sector_name, trade_date, avg_turnover_rate]
    """
    import sqlite3
    import pandas as pd

    try:
        conn = sqlite3.connect(str(cache.db_path), timeout=30.0)
        conn.execute('PRAGMA busy_timeout=30000')

        # 读取板块成分股映射
        ss_df = pd.read_sql('SELECT sector_name, ts_code FROM sector_stocks', conn)
        conn.close()

        if ss_df.empty:
            logger.warning("  sector_stocks 表为空，无法聚合换手率")
            return None

        # 合并：成分股映射 × 换手率
        stock_turnover_df = stock_turnover_df.copy()
        stock_turnover_df['ts_code'] = stock_turnover_df['ts_code'].astype(str)
        ss_df['ts_code'] = ss_df['ts_code'].astype(str)

        merged = ss_df.merge(
            stock_turnover_df[['ts_code', 'turnover_rate']],
            on='ts_code',
            how='inner'
        )

        if merged.empty:
            logger.warning("  成分股与换手率数据无交集")
            return None

        # 按板块分组取均值
        result = merged.groupby('sector_name').agg(
            avg_turnover_rate=('turnover_rate', 'mean')
        ).reset_index()
        result['trade_date'] = target_date

        return result

    except Exception as e:
        logger.error(f"  板块换手率聚合失败: {e}")
        return None


def _run_step3_6(target_date: str, cache_dict: dict) -> bool:
    """运行 step3.6 并缓存 turnover_df"""
    turnover_df = step3_6_update_turnover(target_date)
    cache_dict['turnover_df'] = turnover_df
    return True  # 换手率失败不阻塞后续步骤


def step3_7_update_margin(target_date: str) -> bool:
    """步骤3.7: 更新板块级融资融券数据 → margin_daily 表（Tushare margin_detail 聚合）"""
    import tushare as ts
    import pandas as pd
    import time as _time
    from cache_manager import DataCacheManager

    logger.info("[3.7/8] 更新板块级融资融券数据 (Tushare)...")
    try:
        cache = DataCacheManager(project_root=str(PROJECT_ROOT))
        pro = ts.pro_api(TUSHARE_TOKEN)
        cached_latest = cache.get_latest_date('margin_daily')

        # 确定需要拉取的日期范围
        if cached_latest:
            fetch_start = (pd.Timestamp(cached_latest) + pd.Timedelta(days=1)).strftime('%Y%m%d')
        else:
            # 首次运行，回填60日历史
            fetch_start = (pd.Timestamp(target_date) - pd.Timedelta(days=90)).strftime('%Y%m%d')
            logger.info(f"  margin_daily 为空，回填历史数据从 {fetch_start} 开始")

        if fetch_start > target_date:
            logger.info(f"  两融数据已是最新 (缓存至 {cached_latest})，跳过")
            return True

        # 读取申万行业成分股映射（仅881前缀，sector_stocks是静态表无trade_date列，用直接SQL）
        try:
            import sqlite3
            _db_path = r'c:\Users\Admin\stock_cache\data\cache\sector_cache.db'
            # 优先使用cache_manager的路径发现
            try:
                from cache_manager import DataCacheManager as _DCM3
                _db_path = str(DataCacheManager(project_root=str(PROJECT_ROOT)).db_path)
            except Exception:
                pass
            conn = sqlite3.connect(_db_path, timeout=30.0)
            ss_df = pd.read_sql_query(
                "SELECT sector_code, sector_name, ts_code, stock_name FROM sector_stocks WHERE sector_code LIKE '881%'",
                conn
            )
            conn.close()
        except Exception as e:
            logger.warning(f"  读取sector_stocks失败: {e}")
            ss_df = pd.DataFrame()


        if ss_df.empty:
            logger.warning("  sector_stocks 无申万行业(881)数据，跳过两融更新")
            return True

        # 构建成分股代码集合（去重）
        stock_set = set(ss_df['ts_code'].astype(str).unique())
        # 构建个股→板块映射
        stock_to_sector = dict(zip(ss_df['ts_code'].astype(str), ss_df['sector_code']))
        stock_to_name = dict(zip(ss_df['ts_code'].astype(str), ss_df['sector_name']))
        # 构建板块代码→名称映射
        sector_name_map = dict(zip(ss_df['sector_code'], ss_df['sector_name']))

        logger.info(f"  成分股映射: {len(stock_set)} 只股票, {ss_df['sector_code'].nunique()} 个板块")

        # 按日拉取两融明细并聚合
        all_sector_daily = []
        current = pd.Timestamp(fetch_start)
        end = pd.Timestamp(target_date)
        day_count = 0

        while current <= end:
            date_str = current.strftime('%Y%m%d')
            # 跳过周末
            if current.weekday() >= 5:
                current += pd.Timedelta(days=1)
                continue

            try:
                df = pro.margin_detail(trade_date=date_str)
                if df is not None and len(df) > 0:
                    # 只保留成分股中的标的
                    df = df[df['ts_code'].isin(stock_set)].copy()

                    if len(df) > 0:
                        # 映射到板块
                        df['sector_code'] = df['ts_code'].map(stock_to_sector)
                        df['sector_name'] = df['ts_code'].map(stock_to_name)
                        df = df.dropna(subset=['sector_code'])

                        if len(df) > 0:
                            # 按板块聚合
                            agg = df.groupby('sector_code').agg(
                                rzye=('rzye', 'sum'),
                                rzmre=('rzmre', 'sum'),
                                rzche=('rzche', 'sum'),
                                rqye=('rqye', 'sum'),
                                stock_count=('ts_code', 'count'),
                                sector_name=('sector_name', 'first'),
                            ).reset_index()
                            agg['trade_date'] = date_str
                            agg['rzjme'] = agg['rzmre'] - agg['rzche']
                            agg = agg.rename(columns={'sector_code': 'ts_code'})
                            all_sector_daily.append(agg)
                            day_count += 1

                _time.sleep(0.2)  # Tushare 限流

            except Exception as e:
                logger.warning(f"    {date_str} 两融数据获取失败: {e}")

            current += pd.Timedelta(days=1)

        if all_sector_daily:
            new_df = pd.concat(all_sector_daily, ignore_index=True)
            # 选择需要写入的列
            write_cols = ['ts_code', 'sector_name', 'trade_date',
                          'rzye', 'rzmre', 'rzche', 'rzjme', 'rqye', 'stock_count']
            new_df = new_df[[c for c in write_cols if c in new_df.columns]]
            n = cache.write_data('margin_daily', new_df)
            logger.info(f"  ✓ margin_daily 写入 {n} 条 ({day_count} 个交易日, "
                        f"{fetch_start}~{target_date})")
        else:
            logger.warning(f"  无新两融数据可写入")

        return True

    except Exception as e:
        logger.error(f"  ✗ 两融数据更新失败: {e}")
        return True  # 不阻塞后续步骤


def step4_update_sector_flow(target_date: str) -> bool:
    """步骤4: 更新板块资金流向 → sector_flow_daily 表（AKShare优先）"""
    logger.info("[4/5] 更新板块资金流向 (AKShare→必盈fallback)...")
    try:
        from capital_flow_engine import get_sector_flow_aggregated
        from cache_manager import DataCacheManager

        cache = DataCacheManager(project_root=str(PROJECT_ROOT))
        source_industry = '?'
        source_concept = '?'

        for sector_type, label in [('industry', '行业'), ('concept', '概念')]:
            df, source = get_sector_flow_aggregated(sector_type, top_n=80, cache_manager=cache, use_cache=True)
            if sector_type == 'industry':
                source_industry = source
            else:
                source_concept = source
            logger.info(f"  {label}板块: {len(df)}条 (来源: {source})")

        logger.info(f"  ✓ 资金流向更新完成 (行业: {source_industry} / 概念: {source_concept})")
        return True
    except Exception as e:
        logger.error(f"  ✗ 资金流向更新失败: {e}")
        return False


def step5_update_zscore(target_date: str) -> bool:
    """步骤5: Z-Score 计算 + CSV/热力图导出"""
    logger.info("[5/6] Z-Score计算与导出...")
    try:
        from scheduler import ZScoreScheduler
        sched = ZScoreScheduler()
        ok = sched.run_once()
        if ok:
            logger.info("  ✓ Z-Score计算完成")
            return True
        else:
            logger.warning("  Z-Score计算返回False（可能无新数据）")
            return False
    except ImportError as e:
        logger.error(f"  ✗ APScheduler未安装，Z-Score计算失败: {e}")
        return False
    except Exception as e:
        logger.error(f"  ✗ Z-Score计算失败: {e}")
        return False


def step6_update_ffc(target_date: str) -> bool:
    """步骤6: FFC四因子计算与缓存"""
    import pandas as pd
    from cache_manager import DataCacheManager
    from ffc_calculator import FFCCalculator

    logger.info("[6/6] FFC四因子计算...")
    try:
        cache = DataCacheManager(project_root=str(PROJECT_ROOT))
        config = load_config()
        fs_window = config.get('ffc', {}).get('fs_window', 5)

        # 检查是否已更新
        latest_ffc = cache.get_latest_ffc_date('industry')
        if latest_ffc and latest_ffc >= target_date:
            logger.info(f"  FFC数据已是最新 (缓存至 {latest_ffc})，跳过")
            return True

        # 计算lookback起始日期
        lookback_start = (pd.Timestamp(target_date) - pd.DateOffset(days=fs_window + 15)).strftime('%Y%m%d')

        # 获取历史sector_flow数据
        industry_hist = cache.read_data('sector_flow_daily', start_date=lookback_start, end_date=target_date)
        concept_hist = cache.read_data('sector_flow_daily', start_date=lookback_start, end_date=target_date)

        # 获取sw_daily的amount数据用于total_amount
        sw_hist = cache.read_data('sw_daily', start_date=lookback_start, end_date=target_date)

        calculator = FFCCalculator(config)

        # 计算行业FFC
        if not industry_hist.empty:
            # 过滤行业类型
            if 'sector_type' in industry_hist.columns:
                industry_hist = industry_hist[industry_hist['sector_type'] == 'industry']

            # 合并sw_daily.amount作为total_amount
            if not sw_hist.empty and 'amount' in sw_hist.columns:
                sw_amount = sw_hist[['ts_code', 'trade_date', 'amount']].copy()
                sw_amount['amount'] = sw_amount['amount'] / 1e8  # 元 -> 亿元
                industry_hist = industry_hist.merge(
                    sw_amount, on=['ts_code', 'trade_date'], how='left'
                )
                industry_hist['total_amount'] = industry_hist['amount']

            # 显式合成 net_inflow（FFC计算所需）
            if 'net_inflow' not in industry_hist.columns:
                industry_hist['net_inflow'] = (
                    industry_hist['main_net'].fillna(0) +
                    industry_hist['medium_net'].fillna(0) +
                    industry_hist['small_net'].fillna(0)
                )

            industry_ffc = calculator.compute_all_factors(industry_hist)
            if not industry_ffc.empty:
                industry_ffc['sector_type'] = 'industry'
                n_ind = cache.write_ffc_daily(industry_ffc)
                logger.info(f"  ✓ 行业FFC写入 {n_ind} 条")

        # 计算概念FFC
        if not concept_hist.empty:
            if 'sector_type' in concept_hist.columns:
                concept_hist = concept_hist[concept_hist['sector_type'] == 'concept']

            # 显式合成 net_inflow（FFC计算所需）
            if 'net_inflow' not in concept_hist.columns:
                concept_hist['net_inflow'] = (
                    concept_hist['main_net'].fillna(0) +
                    concept_hist['medium_net'].fillna(0) +
                    concept_hist['small_net'].fillna(0)
                )

            concept_ffc = calculator.compute_all_factors(concept_hist)
            if not concept_ffc.empty:
                concept_ffc['sector_type'] = 'concept'
                n_con = cache.write_ffc_daily(concept_ffc)
                logger.info(f"  ✓ 概念FFC写入 {n_con} 条")

        return True
    except Exception as e:
        logger.error(f"  ✗ FFC计算失败: {e}")
        return False


def step7_volatility_update(target_date: str) -> bool:
    """步骤7: 波动率雷达数据更新

    获取期权合约+行情+Shibor → 过滤/Join/ATM筛选 → IV求解 → 报告生成
    """
    import pandas as pd
    logger.info("[7/8] 波动率雷达更新...")
    try:
        from volatility_radar.data_fetcher import (
            fetch_opt_basic_raw, fetch_opt_daily_raw, fetch_shibor_raw,
            fetch_etf_daily_raw, get_risk_free_rate, filter_contracts,
            join_basic_daily, select_atm_option, TARGET_ETF,
            fetch_vix_with_fallback, fetch_vix_yfinance, fetch_vix_akshare,
        )
        from volatility_radar.vola_engine import solve_iv, compute_iv_ratio
        from volatility_radar.market_insight import grade_signal
        from volatility_radar.radar_report import generate_signal_lights, generate_report

        # 1. 获取数据
        logger.info("  获取期权合约和行情数据...")
        try:
            basic_df = fetch_opt_basic_raw(exchange='SSE')
        except Exception as e:
            logger.warning(f"  获取opt_basic失败: {e}")
            basic_df = pd.DataFrame()

        try:
            daily_df = fetch_opt_daily_raw(target_date, exchange='SSE')
        except Exception as e:
            logger.warning(f"  获取opt_daily失败: {e}")
            daily_df = pd.DataFrame()

        # Shibor: 取最近7天
        shibor_start = (pd.Timestamp(target_date) - pd.Timedelta(days=7)).strftime('%Y%m%d')
        try:
            shibor_df = fetch_shibor_raw(shibor_start, target_date)
        except Exception as e:
            logger.warning(f"  获取Shibor失败: {e}")
            shibor_df = pd.DataFrame()

        if basic_df.empty or daily_df.empty:
            logger.warning("  期权数据为空，跳过波动率雷达")
            return True

        # 2. 过滤 + join
        filtered = filter_contracts(basic_df)
        merged = join_basic_daily(filtered, daily_df)

        if merged.empty:
            logger.warning("  过滤/join后无目标ETF期权数据")
            return True

        # 3. 获取ETF现货价格
        spots = {}
        for opt_code, info in TARGET_ETF.items():
            try:
                etf_df = fetch_etf_daily_raw(info['ts_code'], target_date)
                if not etf_df.empty:
                    spots[opt_code] = float(etf_df['close'].iloc[0])
            except Exception as e:
                logger.warning(f"  {info['name']}现货获取失败: {e}")

        # 4. 获取VIX/VXN
        vix_result = fetch_vix_with_fallback(
            primary_fn=fetch_vix_yfinance,
            fallback_fn=fetch_vix_akshare,
            max_failures=3,
        )
        vix_val = 0.0
        vxn_val = 0.0
        if vix_result['data'] is not None and not vix_result['data'].empty:
            vix_data = vix_result['data']
            vix_val = float(vix_data['VIX'].iloc[0])
            vxn_val = float(vix_data['VXN'].iloc[0]) if 'VXN' in vix_data.columns else 0.0

        # 5. ATM筛选 + IV计算
        r = get_risk_free_rate(target_date, shibor_df)
        iv_dict = {}
        atm_data = []
        for opt_code, info in TARGET_ETF.items():
            spot = spots.get(opt_code)
            if spot is None:
                continue

            etf_merged = merged[merged['opt_code'] == opt_code]
            atm = select_atm_option(etf_merged, spot, target_date)
            # 只取认沽(Put)合约，与VIX恐慌度量逻辑一致
            atm = atm[atm['call_put'] == 'P']
            if atm.empty:
                continue

            row = atm.iloc[0]
            maturity_date = str(row.get('maturity_date', ''))
            if not maturity_date:
                continue

            T_days = (pd.to_datetime(maturity_date, format='%Y%m%d') -
                      pd.to_datetime(target_date, format='%Y%m%d')).days
            T = T_days / 365.0

            iv, converged = solve_iv(
                float(row['close']), spot, float(row['exercise_price']),
                r, info['dividend_yield'], T, 'put'
            )

            ts_code_short = info['ts_code'].split('.')[0]
            iv_dict[ts_code_short] = iv
            atm_data.append({
                'etf': info['name'],
                'atm_put_iv': iv,
                'contract_month': maturity_date[:6] if len(maturity_date) >= 6 else '',
                't_days': T_days,
                'spot': spot,
                'strike': float(row['exercise_price']),
                'quality': '✓' if converged else '⚠',
            })

        if not iv_dict:
            logger.warning("  未能计算任何IV值")
            return True

        # 6. IV_Ratio
        ratio_result = compute_iv_ratio(iv_dict, '588000', '510300')

        # 7. 信号分级
        iv_ratio_val = ratio_result['ratio'] if ratio_result['ratio'] is not None else 1.0
        signal_level = grade_signal('iv_ratio', iv_ratio_val)

        import math
        vxn_vix_ratio = vxn_val / vix_val if (vix_val > 0 and vxn_val > 0) else float('nan')

        # 8. 报告生成
        signal_data = {
            'iv_ratio': iv_ratio_val,
            'vxn_vix': vxn_vix_ratio,
            'term_structure': 0.95,  # V1.0暂用默认值
            'cross_market': 'sync',
        }

        assessment_parts = []
        if signal_level == 'extreme':
            assessment_parts.append('🔴 IV_Ratio极端偏高，科技板块短期风险急剧上升')
        elif signal_level == 'elevated':
            assessment_parts.append('🟡 IV_Ratio偏高，科创50成长溢价扩大')
        else:
            assessment_parts.append('🟢 IV_Ratio正常区间')

        if vix_result['staleness']:
            assessment_parts.append('⚠ VIX数据不新鲜(stale)')

        report_data = {
            'trade_date': target_date,
            'signal_lights': generate_signal_lights(signal_data),
            'iv_matrix': atm_data,
            'iv_ratio': iv_ratio_val,
            'vix': vix_val,
            'vxn': vxn_val,
            'assessment': '；'.join(assessment_parts),
            'divergence_signals': [],
            'lag_analysis': {'direction': 'insufficient_data', 'peak_corr': 0.0},
            'freshness': [
                {'table': 'opt_daily', 'latest_date': target_date, 'status': 'green'},
                {'table': 'shibor', 'latest_date': target_date, 'status': 'green'},
            ],
        }

        report = generate_report(report_data)

        # 9. 保存报告
        report_dir = os.path.join(str(PROJECT_ROOT), 'output', 'reports')
        os.makedirs(report_dir, exist_ok=True)
        report_path = os.path.join(report_dir, f'volatility_radar_{target_date}.md')
        with open(report_path, 'w', encoding='utf-8') as f:
            f.write(report)

        logger.info(f"  ✓ 波动率雷达报告已保存: {report_path}")
        logger.info(f"    IV_Ratio={iv_ratio_val:.2f} ({signal_level}), VIX={vix_val:.1f}, VXN={vxn_val:.1f}")

        # 10. 写入缓存（安全隔离，不修改现有 write_data）
        try:
            from volatility_radar.vol_cache import (
                init_vol_tables, write_opt_basic, write_opt_daily,
                write_shibor, write_vix_daily, write_iv_ratio_history,
                write_signal_history,
                write_cn_vix_daily, write_cn_vix_composite,
                write_linkage_daily,
            )
            from cache_manager import DataCacheManager
            cache_mgr = DataCacheManager(project_root=str(PROJECT_ROOT))

            with cache_mgr._get_connection() as conn:
                init_vol_tables(conn)

                # 写入期权基础数据（过滤后的）
                if not filtered.empty:
                    write_opt_basic(conn, filtered[['ts_code', 'opt_code', 'exercise_price', 'call_put', 'maturity_date', 'opt_multiplier']])

                # 写入期权日线（合并后的）
                if not merged.empty:
                    write_opt_daily(conn, merged[['ts_code', 'trade_date', 'close', 'vol', 'oi', 'amount']])

                # 写入Shibor
                if not shibor_df.empty:
                    write_shibor(conn, shibor_df)

                # 写入VIX (宽格式转长格式)
                if vix_result['data'] is not None and not vix_result['data'].empty:
                    vix_wide = vix_result['data'].copy()
                    vix_rows = []
                    for col in ['VIX', 'VXN']:
                        if col in vix_wide.columns:
                            vix_rows.append({
                                'trade_date': target_date,
                                'symbol': col,
                                'value': float(vix_wide[col].iloc[0])
                            })
                    if vix_rows:
                        write_vix_daily(conn, pd.DataFrame(vix_rows))

                # 写入IV比值历史
                if iv_dict:
                    iv_hist_df = pd.DataFrame([{
                        'trade_date': target_date,
                        'iv_kechuang': iv_dict.get('588000'),
                        'iv_hs300': iv_dict.get('510300'),
                        'iv_50etf': iv_dict.get('510050'),
                        'iv_ratio': iv_ratio_val,
                    }])
                    write_iv_ratio_history(conn, iv_hist_df)

                # 写入信号历史
                signal_hist_df = pd.DataFrame([{
                    'trade_date': target_date,
                    'signal_type': 'iv_ratio',
                    'signal_level': signal_level,
                    'value': iv_ratio_val,
                    'etf_code': '588000.SH',
                }])
                write_signal_history(conn, signal_hist_df)

                # === CN_VIX计算 ===
                try:
                    from volatility_radar.calc_cn_vix import compute_etf_vix, compute_composite_vix
                    cn_vix_rows = []
                    for opt_code, info in TARGET_ETF.items():
                        spot = spots.get(opt_code)
                        if spot is None:
                            continue
                        try:
                            result = compute_etf_vix(
                                conn=conn, etf_code=opt_code,
                                ts_code=info['ts_code'],
                                trade_date=target_date,
                                spot_price=spot,
                                risk_free_rate=r,
                                dividend_yield=info['dividend_yield'],
                            )
                            if result:
                                cn_vix_rows.append(result)
                        except Exception as e:
                            logger.warning(f"  {info['name']} CN_VIX计算失败: {e}")

                    if cn_vix_rows:
                        write_cn_vix_daily(conn, pd.DataFrame(cn_vix_rows))
                        comp = compute_composite_vix(conn, target_date)
                        if comp:
                            write_cn_vix_composite(conn, pd.DataFrame([comp]))
                            logger.info(f"  ✓ CN_VIX综合值: {comp['cn_vix']:.1f}%")
                except Exception as e:
                    logger.warning(f"  CN_VIX计算异常: {e}")
                    comp = None

                # === VVIX/SKEW写入缓存 ===
                try:
                    from volatility_radar.data_fetcher import fetch_vvix_cboe, fetch_skew_cboe
                    vvix_df = fetch_vvix_cboe(days=5)
                    if not vvix_df.empty:
                        write_vix_daily(conn, vvix_df)
                    skew_df = fetch_skew_cboe(days=5)
                    if not skew_df.empty:
                        write_vix_daily(conn, skew_df)
                except Exception as e:
                    logger.warning(f"  VVIX/SKEW采集异常: {e}")

                # === 中美联动计算 ===
                try:
                    from volatility_radar.cn_us_linkage import compute_linkage
                    linkage = compute_linkage(conn, target_date)
                    if linkage:
                        write_linkage_daily(conn, pd.DataFrame([linkage]))
                        logger.info(f"  ✓ 联动: {linkage['divergence_type']} | corr60={linkage.get('corr_60d')}")
                except Exception as e:
                    logger.warning(f"  联动计算失败: {e}")
                    linkage = None

                # === 决策信号映射 ===
                try:
                    from volatility_radar.signal_mapper import map_signal
                    cn_vix_val = comp['cn_vix'] if comp else None
                    div_type = linkage['divergence_type'] if linkage else 'neutral'
                    vix_chg = linkage['cn_vix_weekly_chg'] if linkage else 0.0
                    if cn_vix_val:
                        signal = map_signal(cn_vix_val, div_type, vix_chg)
                        signal_hist_df2 = pd.DataFrame([{
                            'trade_date': target_date,
                            'signal_type': 'decision',
                            'signal_level': signal.signal_name,
                            'value': sum(signal.position_range) / 2,
                            'etf_code': 'COMPOSITE',
                        }])
                        write_signal_history(conn, signal_hist_df2)
                        logger.info(f"  ✓ 决策信号: {signal.signal_name} ({signal.position_range[0]}-{signal.position_range[1]}%)")
                except Exception as e:
                    logger.warning(f"  决策信号计算失败: {e}")

            logger.info("  ✓ 波动率数据已写入缓存")

            # 11. 生成HTML可视化报告（从缓存读取真实数据）
            try:
                from volatility_radar.html_generator import generate_html_report
                html_output = os.path.join(str(PROJECT_ROOT), 'dashboard', 'sector_heatmap_report.html')
                with cache_mgr._get_connection(readonly=True) as vol_conn_for_html:
                    html_path = generate_html_report(vol_conn_for_html, html_output)
                    logger.info(f"  ✓ HTML报告已生成: {html_path}")
            except Exception as html_err:
                logger.warning(f"  ⚠ HTML报告生成失败（不影响Markdown报告）: {html_err}")

        except Exception as cache_err:
            logger.warning(f"  ⚠ 缓存写入失败（不影响报告）: {cache_err}")

        return True

    except Exception as e:
        logger.error(f"  ✗ 波动率雷达更新失败: {e}", exc_info=True)
        return False


def validate_write_result(table: str, expected: int, actual: int,
                          tolerance: float = 0.05) -> bool:
    """校验写入数据完整性：对比预期行数与实际写入行数

    Args:
        table: 表名（用于日志）
        expected: API返回的DataFrame行数（预期写入行数）
        actual: write_data返回的实际写入行数
        tolerance: 允许的差异比例（默认5%）

    Returns:
        True: 通过校验（完全一致或在容差范围内）
        False: 校验失败（数据可能丢失或重复写入）
    """
    if actual is None:
        actual = 0
    if expected == 0 and actual == 0:
        return True
    if expected == actual:
        return True

    diff = abs(expected - actual)
    if expected > 0:
        diff_rate = diff / expected
        if diff_rate <= tolerance:
            logger.warning(
                f"  ⚠ {table} 写入行数校验: 预期{expected}条, 实际{actual}条, "
                f"差异{diff_rate*100:.1f}%（在{tolerance*100:.0f}%容差内）"
            )
            return True
        else:
            logger.error(
                f"  ✗ {table} 写入行数校验失败: 预期{expected}条, 实际{actual}条, "
                f"差异{diff_rate*100:.1f}%（超出{tolerance*100:.0f}%容差）"
            )
            return False
    else:
        logger.error(
            f"  ✗ {table} 写入行数校验失败: 预期{expected}条, 实际{actual}条"
        )
        return False


def run_step_with_retry(step_fn, name: str, max_retries: int = 0,
                         retry_interval: float = 0) -> bool:
    """执行单个步骤，支持失败/异常后的重试

    Args:
        step_fn: 步骤执行函数（无参，返回 bool）
        name: 步骤名称（用于日志）
        max_retries: 最大重试次数（0=不重试）
        retry_interval: 重试间隔（秒）

    Returns:
        True: 成功（任一 attempt 成功即返回）
        False: 失败（所有 attempt 均失败/异常）
    """
    attempts = max_retries + 1  # 初始1次 + 重试次数
    last_error = None

    for attempt in range(attempts):
        try:
            result = step_fn()
            if result:
                if attempt > 0:
                    logger.info(f"  ✓ {name} 第{attempt + 1}次尝试成功")
                return True
            else:
                last_error = "返回 False"
        except Exception as e:
            last_error = str(e)
            logger.warning(f"  {name} 第{attempt + 1}次尝试失败: {e}")

        if attempt < attempts - 1 and retry_interval > 0:
            import time
            logger.info(f"  {name} 等待 {retry_interval}s 后重试...")
            time.sleep(retry_interval)

    logger.error(f"  ✗ {name} 重试{max_retries}次后仍失败: {last_error}")
    return False


def main():
    """每日盘后数据全量更新主流程"""
    config = load_config()
    setup_logger(config)

    logger.info("=" * 60)
    logger.info(f"每日盘后数据全量更新开始 - {datetime.now()}")
    logger.info("=" * 60)

    target_date = get_target_date()
    logger.info(f"目标交易日: {target_date}")

    # 读取重试配置
    sched_cfg = config.get('scheduler', {})
    max_retries = sched_cfg.get('max_retries', 0)
    retry_interval = sched_cfg.get('retry_interval', 10) * 60  # 分钟 -> 秒

    results = {}
    # step3.6 的返回值（turnover_df）通过 cache_dict 传递给 scheduler
    turnover_df_cache = {}

    steps = [
        ('申万行业日线', lambda: step1_update_sw_daily(target_date)),
        ('概念板块日线', lambda: step2_update_ths_daily(target_date)),
        ('市场指数日线', lambda: step3_update_index_daily(target_date)),
        ('个股资金流向', lambda: step3_5_update_moneyflow(target_date)),
        ('换手率数据', lambda: _run_step3_6(target_date, turnover_df_cache)),
        ('融资融券数据', lambda: step3_7_update_margin(target_date)),
        ('板块资金流向', lambda: step4_update_sector_flow(target_date)),
        ('Z-Score计算',  lambda: step5_update_zscore(target_date)),
        ('FFC四因子计算', lambda: step6_update_ffc(target_date)),
        ('波动率雷达', lambda: step7_volatility_update(target_date)),
    ]

    for name, fn in steps:
        ok = run_step_with_retry(
            fn, name=name, max_retries=max_retries, retry_interval=retry_interval
        )
        results[name] = '✓' if ok else '✗'

    # 汇总
    logger.info("=" * 60)
    logger.info("更新结果汇总:")
    for name, status in results.items():
        logger.info(f"  {status} {name}")
    logger.info("=" * 60)

    all_ok = all(v == '✓' for v in results.values())
    logger.info(f"整体状态: {'全部成功' if all_ok else '部分失败，请检查日志'}")

    # ===== 自修复阶段：检查并修复数据问题 =====
    logger.info("\n" + "=" * 60)
    logger.info("启动数据自修复...")
    logger.info("=" * 60)
    try:
        # 动态导入避免循环依赖
        import importlib.util
        repair_script = Path(__file__).parent / 'auto_repair.py'
        spec = importlib.util.spec_from_file_location("auto_repair", repair_script)
        repair_module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(repair_module)
        repairer = repair_module.DataAutoRepair()
        repair_result = repairer.repair(target_date)
        logger.info(f"自修复结果: {repair_result['fixed_count']} 成功, {repair_result['failed_count']} 失败")
    except Exception as e:
        logger.error(f"自修复模块执行失败: {e}")

    logger.info(f"每日盘后数据更新完成 - {datetime.now()}")

    return 0 if all_ok else 1


if __name__ == '__main__':
    sys.exit(main())
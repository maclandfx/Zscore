"""
回填CN_VIX历史数据
=================

从已有的 opt_basic_cache + opt_daily_cache + ETF现货价 计算 CN_VIX，
写入 cn_vix_daily + cn_vix_composite + linkage_daily。

ETF现货价来源:
    1. 先尝试从数据库 index_daily 缓存
    2. 回退到 Tushare fund_daily API 批量获取
    3. 最终降级: 从期权ATM行权价近似

已知限制:
    - compute_etf_vix 中 opt_code 前缀匹配存在 bug
      (ts_code[:6]='588000' 无法匹配 opt_code='OP588000.SH')
    - 本脚本使用内联修复版本绕过该 bug
    - read_vol_table 有 5000 行 LIMIT，opt_basic_cache 可能被截断
      (本脚本使用直接 SQL 避免截断)

用法:
    python scripts/backfill_cn_vix.py [--start-date 20240701] [--end-date 20260712] [--dry-run]
"""

import sys
import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).parent.parent
os.chdir(str(PROJECT_ROOT))
sys.path.insert(0, str(PROJECT_ROOT))

import argparse
from typing import Optional

import time

import pandas as pd
from loguru import logger

from src.cache_manager import DataCacheManager
from src.volatility_radar.vol_cache import (
    init_vol_tables,
    read_vol_table,
    write_cn_vix_daily,
    write_cn_vix_composite,
    write_linkage_daily,
)
from src.volatility_radar.calc_cn_vix import (
    _calc_forward_price,
    _prepare_otm_puts,
    _filter_low_volume,
    _vega_weighted_q,
    _calc_var_swap,
    _composite_vix,
    _DEFAULT_WEIGHTS,
    _ETF_CODE_MAP,
)
from src.volatility_radar.data_fetcher import TARGET_ETF, get_risk_free_rate
from src.volatility_radar.cn_us_linkage import compute_linkage


# ============================================================
# ETF现货价获取
# ============================================================

def _build_spot_price_cache_from_api(
    trade_dates: list,
    ts_codes: list,
) -> dict:
    """通过 Tushare fund_daily API 批量获取ETF现货价

    使用 start_date/end_date 批量查询，避免逐日调用触发频率限制。

    Args:
        trade_dates: 交易日列表 ['20240701', ...]
        ts_codes: ETF代码列表 ['588000.SH', ...]

    Returns:
        dict: {(trade_date, ts_code): close_price}
    """
    import tushare as ts
    import yaml

    config_path = PROJECT_ROOT / 'config' / 'config.yaml'
    with open(config_path, 'r', encoding='utf-8') as f:
        config = yaml.safe_load(f)
    token = config['api']['tushare']['token']
    pro = ts.pro_api(token)

    cache = {}
    start_date = trade_dates[0]
    end_date = trade_dates[-1]
    date_set = set(trade_dates)

    for ts_code in ts_codes:
        logger.info(f"批量获取 {ts_code} 现货价 ({start_date} ~ {end_date})...")
        try:
            df = pro.fund_daily(ts_code=ts_code, start_date=start_date, end_date=end_date)
            time.sleep(0.3)  # 批量查询后等待，避免频率限制

            if df is not None and not df.empty:
                valid = 0
                for _, row in df.iterrows():
                    td = str(row['trade_date'])
                    if td in date_set:
                        close = float(row['close'])
                        if close > 0:
                            cache[(td, ts_code)] = close
                            valid += 1
                logger.info(f"  {ts_code}: 获取 {valid} 个有效价格 (总量 {len(df)} 行)")
            else:
                logger.warning(f"  {ts_code}: API返回空数据")
        except Exception as e:
            logger.warning(f"  {ts_code} 批量获取失败: {e}")
            time.sleep(5)  # 失败后等待更久

    return cache


def _estimate_spot_from_options(
    conn,
    trade_date: str,
    ts_code: str,
    etf_code: str,
) -> float:
    """从期权数据估算ETF现货价（用ATM行权价近似）

    当无法通过API获取ETF价格时的降级方案。
    选择成交量最大的合约组中的ATM行权价作为近似值。

    Args:
        conn: 数据库连接
        trade_date: 交易日
        ts_code: ETF代码 (如 '588000.SH')
        etf_code: 期权代码 (如 'OP588000.SH')

    Returns:
        float: 估算的现货价，失败返回 0.0
    """
    try:
        opt_daily = read_vol_table(
            conn, 'opt_daily_cache',
            start_date=trade_date, end_date=trade_date,
        )
        if opt_daily.empty:
            return 0.0

        # 用直接SQL获取该ETF的opt_basic (避免5000行截断)
        cursor = conn.execute(
            "SELECT ts_code, opt_code, exercise_price, call_put, maturity_date, opt_multiplier "
            "FROM opt_basic_cache WHERE opt_code = ?",
            (etf_code,),
        )
        rows = cursor.fetchall()
        if not rows:
            return 0.0

        opt_basic = pd.DataFrame(rows, columns=[
            'ts_code', 'opt_code', 'exercise_price', 'call_put',
            'maturity_date', 'opt_multiplier',
        ])

        merged = opt_basic.merge(opt_daily, on='ts_code', how='inner')
        if merged.empty:
            return 0.0

        spot_estimates = []
        for cp in ['C', 'P']:
            cp_opts = merged[merged['call_put'] == cp].copy()
            if cp_opts.empty:
                continue
            cp_opts = cp_opts.sort_values('vol', ascending=False).head(5)
            median_strike = cp_opts['exercise_price'].median()
            if median_strike > 0:
                spot_estimates.append(median_strike)

        if spot_estimates:
            return sum(spot_estimates) / len(spot_estimates)
        return 0.0

    except Exception as e:
        logger.debug(f"_estimate_spot_from_options [{etf_code}]: {e}")
        return 0.0


# ============================================================
# 修复版 compute_etf_vix — 绕过 opt_code 前缀匹配 bug
# ============================================================

def _backfill_compute_etf_vix(
    conn,
    etf_code: str,
    ts_code: str,
    trade_date: str,
    spot_price: float,
    risk_free_rate: float,
    dividend_yield: float,
    min_contracts: int = 5,
    liquidity_ratio: float = 0.10,
) -> Optional[dict]:
    """修复版 compute_etf_vix

    修复内容:
        1. 使用 opt_code 精确匹配（而非前缀匹配 ts_code[:6]）
        2. 通过直接 SQL 获取 opt_basic，避免 5000 行截断
        3. 不在内部调用 write_cn_vix_daily（由调用方控制写入）

    Args:
        conn: SQLite 数据库连接
        etf_code: 期权代码 (如 'OP588000.SH')
        ts_code: ETF标的代码 (如 '588000.SH')
        trade_date: 交易日 (如 '20260710')
        spot_price: ETF 现货价格
        risk_free_rate: 无风险利率 (年化)
        dividend_yield: 连续股息率 (年化)

    Returns:
        dict | None: VIX 计算结果
    """
    try:
        # Step 1: 通过直接 SQL 获取该 ETF 的 opt_basic（避免 5000 行截断）
        cursor = conn.execute(
            "SELECT ts_code, opt_code, exercise_price, call_put, maturity_date, opt_multiplier "
            "FROM opt_basic_cache WHERE opt_code = ?",
            (etf_code,),
        )
        rows = cursor.fetchall()
        if not rows:
            logger.debug(f"_backfill_compute_etf_vix [{etf_code}]: opt_basic_cache 无匹配行")
            return None

        etf_opts = pd.DataFrame(rows, columns=[
            'ts_code', 'opt_code', 'exercise_price', 'call_put',
            'maturity_date', 'opt_multiplier',
        ])
        logger.debug(f"_backfill_compute_etf_vix [{etf_code}]: opt_basic {len(etf_opts)} 条")

        # Step 2: 获取当日期权日线
        opt_daily = read_vol_table(
            conn, 'opt_daily_cache',
            start_date=trade_date, end_date=trade_date,
        )
        if opt_daily.empty:
            logger.debug(f"_backfill_compute_etf_vix [{etf_code}]: opt_daily_cache 当日无数据")
            return None

        # Step 3: 合并
        merged = etf_opts.merge(opt_daily, on='ts_code', how='inner')
        if merged.empty:
            logger.debug(f"_backfill_compute_etf_vix [{etf_code}]: basic与daily合并后为空")
            return None

        # Step 4: 计算到期时间 T
        merged['maturity_date'] = pd.to_datetime(merged['maturity_date'])
        merged['trade_dt'] = pd.to_datetime(trade_date, format='%Y%m%d')
        merged['T_days'] = (merged['maturity_date'] - merged['trade_dt']).dt.days
        merged['T'] = merged['T_days'] / 365.0

        # 取 T >= 7 天的合约
        merged = merged[merged['T_days'] >= 7].copy()
        if merged.empty:
            logger.debug(f"_backfill_compute_etf_vix [{etf_code}]: 无 T>=7 天的合约")
            return None

        # 取最近到期月
        nearest_expiry = merged['T_days'].min()
        near_month = merged[merged['T_days'] == nearest_expiry].copy()
        T_near = nearest_expiry / 365.0

        # Step 5: 远期价
        F = _calc_forward_price(spot_price, risk_free_rate, dividend_yield, T_near)
        logger.debug(
            f"_backfill_compute_etf_vix [{etf_code}]: "
            f"F={F:.4f}, T={T_near:.4f}, S={spot_price:.4f}"
        )

        # Step 6: 筛选 OTM Put
        otm_puts = _prepare_otm_puts(near_month, F)
        if len(otm_puts) < min_contracts:
            logger.debug(
                f"_backfill_compute_etf_vix [{etf_code}]: "
                f"虚值Put仅{len(otm_puts)}条, 不足{min_contracts}"
            )
            return None

        # Step 7: 过滤低流动性
        avg_vol = otm_puts['vol'].mean()
        otm_puts = _filter_low_volume(otm_puts, avg_vol, ratio=liquidity_ratio)
        if len(otm_puts) < 3:
            logger.debug(
                f"_backfill_compute_etf_vix [{etf_code}]: "
                f"流动性过滤后仅{len(otm_puts)}条, 不足3条"
            )
            return None

        # Step 8: Vega加权
        weighted = _vega_weighted_q(otm_puts, spot_price, risk_free_rate, dividend_yield, T_near)
        if weighted.empty:
            return None

        total_weighted_vega = weighted['vega'].sum()

        # Step 9: 方差互换计算
        strikes = weighted['exercise_price'].tolist()
        q_values = weighted['q_value'].tolist()
        delta_ks = weighted['delta_k'].tolist()

        var_result = _calc_var_swap(strikes, q_values, delta_ks, T_near, F)
        cn_vix = var_result['vix_annualized']

        # 次月合约 (可选)
        vix_next = None
        next_expiries = merged[merged['T_days'] > nearest_expiry]
        if not next_expiries.empty:
            next_expiry = next_expiries['T_days'].min()
            next_month = merged[merged['T_days'] == next_expiry].copy()
            T_next = next_expiry / 365.0
            F_next = _calc_forward_price(spot_price, risk_free_rate, dividend_yield, T_next)
            next_puts = _prepare_otm_puts(next_month, F_next)
            if len(next_puts) >= min_contracts:
                avg_vol_next = next_puts['vol'].mean()
                next_puts = _filter_low_volume(next_puts, avg_vol_next, ratio=liquidity_ratio)
                if len(next_puts) >= 3:
                    w_next = _vega_weighted_q(next_puts, spot_price, risk_free_rate, dividend_yield, T_next)
                    if not w_next.empty:
                        next_result = _calc_var_swap(
                            w_next['exercise_price'].tolist(),
                            w_next['q_value'].tolist(),
                            w_next['delta_k'].tolist(),
                            T_next, F_next,
                        )
                        vix_next = next_result['vix_annualized']

        result = {
            'etf_code': etf_code,
            'trade_date': trade_date,
            'cn_vix': round(cn_vix, 4),
            'vix_near': round(cn_vix, 4),
            'vix_next': round(vix_next, 4) if vix_next is not None else None,
            'forward_price': round(F, 6),
            'risk_free_rate': risk_free_rate,
            'total_weighted_vega': round(total_weighted_vega, 4),
            'cn_skew': None,
            'n_contracts': len(weighted),
        }

        logger.info(
            f"_backfill_compute_etf_vix [{etf_code}]: cn_vix={cn_vix:.2f}, "
            f"n_contracts={len(weighted)}"
        )
        return result

    except Exception as e:
        logger.warning(f"_backfill_compute_etf_vix [{etf_code}] 异常: {e}")
        return None


# ============================================================
# 修复版 compute_composite_vix — 修复 read_vol_table 参数 bug
# ============================================================

def _backfill_compute_composite_vix(
    conn,
    trade_date: str,
    cn_vix_rows: list,
) -> Optional[dict]:
    """修复版 compute_composite_vix

    修复内容:
        1. 直接从内存中的 cn_vix_rows 计算，不依赖数据库 read
        2. 不在内部调用 write_cn_vix_composite（由调用方控制写入）

    Args:
        conn: SQLite 数据库连接（未使用，保留接口一致性）
        trade_date: 交易日
        cn_vix_rows: 当日各ETF的VIX计算结果列表

    Returns:
        dict | None: 综合 VIX 结果
    """
    if not cn_vix_rows or len(cn_vix_rows) < 2:
        logger.debug(
            f"_backfill_compute_composite_vix: 有效ETF仅{len(cn_vix_rows)}个, 不足2个"
        )
        return None

    weights = _DEFAULT_WEIGHTS

    # 提取各ETF VIX
    etf_vix = {}
    component_vix = {}
    for row in cn_vix_rows:
        etf_code = row['etf_code']
        vix_val = row.get('cn_vix')
        if vix_val is not None and vix_val > 0:
            etf_vix[etf_code] = vix_val
            col_name = _ETF_CODE_MAP.get(etf_code)
            if col_name:
                component_vix[col_name] = round(vix_val, 4)

    if len(etf_vix) < 2:
        logger.debug(
            f"_backfill_compute_composite_vix: 有效ETF仅{len(etf_vix)}个, 不足2个"
        )
        return None

    # 加权合成
    cn_vix = _composite_vix(etf_vix, weights)

    if cn_vix <= 0:
        logger.debug("_backfill_compute_composite_vix: 合成VIX<=0")
        return None

    result = {
        'trade_date': trade_date,
        'cn_vix': round(cn_vix, 4),
        'kechuang_vix': component_vix.get('kechuang_vix'),
        'hs300_vix': component_vix.get('hs300_vix'),
        'etf50_vix': component_vix.get('etf50_vix'),
    }

    logger.info(
        f"_backfill_compute_composite_vix: 综合VIX={cn_vix:.2f}, "
        f"kechuang={component_vix.get('kechuang_vix')}, "
        f"hs300={component_vix.get('hs300_vix')}, "
        f"etf50={component_vix.get('etf50_vix')}"
    )
    return result


# ============================================================
# 主回填逻辑
# ============================================================

def main():
    parser = argparse.ArgumentParser(description='回填CN_VIX历史数据')
    parser.add_argument('--start-date', type=str, default=None, help='起始日期 YYYYMMDD')
    parser.add_argument('--end-date', type=str, default=None, help='结束日期 YYYYMMDD')
    parser.add_argument('--dry-run', action='store_true', help='仅检查数据可用性，不执行写入')
    args = parser.parse_args()

    cache_mgr = DataCacheManager(project_root=str(PROJECT_ROOT))

    with cache_mgr._get_connection() as conn:
        # 确保波动率表存在
        init_vol_tables(conn)

        # 获取所有有数据的交易日（从 iv_ratio_history 获取）
        iv_hist = read_vol_table(conn, 'iv_ratio_history')
        if iv_hist.empty:
            logger.error("iv_ratio_history为空，无法回填")
            return

        trade_dates = sorted(iv_hist['trade_date'].unique().tolist())

        # 应用日期过滤
        if args.start_date:
            trade_dates = [d for d in trade_dates if d >= args.start_date]
        if args.end_date:
            trade_dates = [d for d in trade_dates if d <= args.end_date]

        logger.info(
            f"共 {len(trade_dates)} 个交易日待回填"
            f" ({trade_dates[0] if trade_dates else 'N/A'} ~ "
            f"{trade_dates[-1] if trade_dates else 'N/A'})"
        )

        if not trade_dates:
            logger.warning("日期过滤后无交易日，退出")
            return

        # 获取 Shibor 缓存
        shibor = read_vol_table(conn, 'shibor_cache')
        if shibor.empty:
            logger.warning("shibor_cache为空，将使用默认利率 0.015")

        # 构建ETF现货价缓存
        ts_codes = [info['ts_code'] for info in TARGET_ETF.values()]
        etf_names = {info['ts_code']: info['name'] for info in TARGET_ETF.values()}

        # 先尝试从数据库 index_daily 获取
        spot_cache = {}
        with cache_mgr._get_connection(readonly=True) as ro_conn:
            for ts_code in ts_codes:
                try:
                    df = pd.read_sql_query(
                        "SELECT trade_date, close FROM index_daily WHERE ts_code = ?",
                        ro_conn, params=(ts_code,),
                    )
                    if not df.empty:
                        for _, row in df.iterrows():
                            spot_cache[(str(row['trade_date']), ts_code)] = float(row['close'])
                        logger.info(f"从 index_daily 加载 {ts_code} 现货价 {len(df)} 条")
                except Exception:
                    pass

        if not spot_cache:
            logger.warning("数据库中无ETF现货价历史数据，将通过 Tushare API 获取")
            logger.info(
                f"需要获取 {len(ts_codes)} 个ETF x {len(trade_dates)} 个交易日的数据"
            )
            logger.info("预计耗时较长（每个交易日需要单独API调用）...")

            if args.dry_run:
                logger.info("[DRY-RUN] 跳过API调用，将使用期权行权价近似")
            else:
                spot_cache = _build_spot_price_cache_from_api(trade_dates, ts_codes)

        # 统计缺失
        total_needed = len(ts_codes) * len(trade_dates)
        missing_count = total_needed - len(spot_cache)
        logger.info(f"现货价缓存: {len(spot_cache)}/{total_needed}, 缺失 {missing_count}")

        if args.dry_run:
            logger.info("[DRY-RUN] 模式，不执行写入")
            for td in trade_dates[:3]:
                for ts_code in ts_codes:
                    price = spot_cache.get((td, ts_code))
                    if price:
                        logger.info(f"  {td} {etf_names[ts_code]}: spot={price:.4f}")
                    else:
                        logger.info(f"  {td} {etf_names[ts_code]}: 无现货价 (将用行权价近似)")
            return

        # ============== 开始回填 CN_VIX ==============
        cn_vix_success = 0
        cn_vix_skip_no_spot = 0
        cn_vix_skip_no_data = 0

        for i, td in enumerate(trade_dates):
            if (i + 1) % 50 == 0 or i == 0:
                logger.info(f"CN_VIX进度: {i+1}/{len(trade_dates)} ({td})")

            # 获取当日 Shibor 利率
            r = get_risk_free_rate(td, shibor_df=shibor)

            cn_vix_rows = []
            for opt_code, info in TARGET_ETF.items():
                ts_code = info['ts_code']

                # 获取现货价
                spot = spot_cache.get((td, ts_code))

                if spot is None or spot <= 0:
                    # 降级：从期权行权价近似
                    spot = _estimate_spot_from_options(conn, td, ts_code, opt_code)
                    if spot <= 0:
                        logger.warning(
                            f"[{td}] {etf_names[ts_code]}: "
                            "无法获取现货价且期权近似失败, 跳过"
                        )
                        cn_vix_skip_no_spot += 1
                        continue

                try:
                    # 使用修复版函数（绕过 opt_code 前缀匹配 bug 和 5000 行截断）
                    result = _backfill_compute_etf_vix(
                        conn=conn,
                        etf_code=opt_code,
                        ts_code=ts_code,
                        trade_date=td,
                        spot_price=spot,
                        risk_free_rate=r,
                        dividend_yield=info['dividend_yield'],
                    )
                    if result:
                        cn_vix_rows.append(result)
                except Exception as e:
                    logger.warning(
                        f"[{td}] {etf_names[ts_code]}: compute_etf_vix 异常: {e}"
                    )

            if cn_vix_rows:
                # 写入 cn_vix_daily
                write_cn_vix_daily(conn, pd.DataFrame(cn_vix_rows))

                # 计算综合VIX（使用修复版函数）
                comp = _backfill_compute_composite_vix(conn, td, cn_vix_rows)
                if comp:
                    write_cn_vix_composite(conn, pd.DataFrame([comp]))
                    cn_vix_success += 1
            else:
                cn_vix_skip_no_data += 1

        logger.info(
            f"CN_VIX回填完成: 成功 {cn_vix_success}/{len(trade_dates)} 天, "
            f"无现货价跳过 {cn_vix_skip_no_spot}, 无数据跳过 {cn_vix_skip_no_data}"
        )

        if cn_vix_success == 0:
            logger.warning("CN_VIX回填全部失败，跳过联动回填")
            return

        # ============== 回填联动数据 ==============
        logger.info("开始回填联动数据...")
        linkage_success = 0
        linkage_skip = 0

        for td in trade_dates:
            try:
                linkage = compute_linkage(conn, td)
                if linkage:
                    write_linkage_daily(conn, pd.DataFrame([linkage]))
                    linkage_success += 1
                else:
                    linkage_skip += 1
            except Exception as e:
                logger.debug(f"[{td}] compute_linkage 异常: {e}")
                linkage_skip += 1

        logger.info(
            f"联动回填完成: 成功 {linkage_success}/{len(trade_dates)} 天, "
            f"跳过 {linkage_skip}"
        )


if __name__ == '__main__':
    main()

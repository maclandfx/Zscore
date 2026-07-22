"""
全球波动率雷达 — 数据获取层 (data_fetcher)

五层可测试管道：
  Layer 1: filter_contracts         按 opt_code 过滤目标ETF期权
  Layer 2: join_basic_daily         daily ← basic left join
  Layer 3: select_atm_option        ATM筛选 + 近月切换
  Layer 4: get_risk_free_rate       3M Shibor 无风险利率
  Layer 5: fetch_vix_with_fallback  VIX三级降级链

设计原则：
  - 每层函数纯数据处理，不耦合 API 调用，便于单元测试
  - 使用 opt_code（非 name）过滤，避免 name 格式混乱问题
  - Shibor 字段名为小写 '3m'
  - 零成交量硬过滤：vol > 0 AND oi > 0
"""

import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from loguru import logger

# ===========================================================================
# 常量定义
# ===========================================================================

TARGET_ETF = {
    'OP588000.SH': {'name': '科创50ETF', 'ts_code': '588000.SH', 'dividend_yield': 0.015},
    'OP510300.SH': {'name': '沪深300ETF', 'ts_code': '510300.SH', 'dividend_yield': 0.025},
    'OP510050.SH': {'name': '50ETF', 'ts_code': '510050.SH', 'dividend_yield': 0.020},
}

# 默认无风险利率（Shibor数据不可用时）
_DEFAULT_RISK_FREE_RATE = 0.015

# ===========================================================================
# 模块级全局变量 — VIX降级链状态跟踪
# ===========================================================================

_vix_fail_count: int = 0
_vix_last_good: pd.DataFrame = None


# ===========================================================================
# Layer 1: filter_contracts
# ===========================================================================

def filter_contracts(df: pd.DataFrame) -> pd.DataFrame:
    """
    按 opt_code 过滤目标ETF期权合约。

    使用 opt_code（而非 name）进行过滤，因为 Tushare 返回的 name 字段
    格式混乱（存在三种不同格式），不可靠。

    Args:
        df: 原始期权合约 DataFrame，需包含 'opt_code' 列

    Returns:
        过滤后的 DataFrame，仅保留 TARGET_ETF 中的 opt_code。
        若 df 为空或没有 opt_code 列，返回空 DataFrame。
    """
    if df is None or not isinstance(df, pd.DataFrame) or df.empty:
        return pd.DataFrame()

    if 'opt_code' not in df.columns:
        logger.warning("filter_contracts: DataFrame 缺少 'opt_code' 列")
        return pd.DataFrame()

    target_codes = list(TARGET_ETF.keys())
    filtered = df[df['opt_code'].isin(target_codes)].copy()
    filtered.reset_index(drop=True, inplace=True)

    logger.debug(f"filter_contracts: 输入 {len(df)} 行 → 过滤后 {len(filtered)} 行")
    return filtered


# ===========================================================================
# Layer 2: join_basic_daily
# ===========================================================================

def join_basic_daily(basic_df: pd.DataFrame, daily_df: pd.DataFrame) -> pd.DataFrame:
    """
    daily ← basic ON ts_code, left join。

    opt_daily 不含 exercise_price，必须 JOIN opt_basic 获取行权价和 call_put。
    join 后对丢失行（opt_code 为 NaN）记录 warning 并剔除，
    对 opt_multiplier 空值填充 10000 并记录 warning。

    Args:
        basic_df: opt_basic 数据（含 ts_code, opt_code, exercise_price, call_put, opt_multiplier）
        daily_df: opt_daily 数据（含 ts_code, close, vol, oi 等）

    Returns:
        join 后的 DataFrame，仅保留匹配成功的行。
    """
    if basic_df is None or basic_df.empty or daily_df is None or daily_df.empty:
        return pd.DataFrame()

    # left join: daily ← basic ON ts_code
    merged = daily_df.merge(basic_df, on='ts_code', how='left')

    # 记录 join 丢失的行（opt_code 为 NaN 说明 ts_code 不在 basic 中）
    if 'opt_code' in merged.columns:
        lost_mask = merged['opt_code'].isna()
        if lost_mask.any():
            lost_count = int(lost_mask.sum())
            lost_ts_codes = merged.loc[lost_mask, 'ts_code'].tolist()
            logger.warning(
                f"join_basic_daily: {lost_count} 行 ts_code 不在 basic 中，已剔除: {lost_ts_codes}"
            )
        # 只保留匹配成功的行
        merged = merged[~lost_mask].copy()

    # fillna opt_multiplier = 10000
    if 'opt_multiplier' in merged.columns:
        na_count = int(merged['opt_multiplier'].isna().sum())
        if na_count > 0:
            logger.warning(
                f"join_basic_daily: opt_multiplier 有 {na_count} 个空值，填充为 10000"
            )
        merged['opt_multiplier'] = merged['opt_multiplier'].fillna(10000)

    merged.reset_index(drop=True, inplace=True)
    return merged


# ===========================================================================
# Layer 3: select_atm_option
# ===========================================================================

def select_atm_option(
    df: pd.DataFrame,
    spot: float,
    trade_date: str,
    near_expiry_days: int = 7,
) -> pd.DataFrame:
    """
    ATM（平值）期权筛选。

    筛选规则：
      1. 硬过滤：vol > 0 AND oi > 0（剔除零成交量合约的虚假价格）
      2. 计算 T_days = maturity_date - trade_date
      3. T_days < near_expiry_days 的近月合约被剔除，优先使用远月合约
         （若全部为近月则保留近月，避免无合约可选）
      4. 按 opt_code + call_put 分组，选 |exercise_price - spot| 最小的合约
      5. 平手时（距离相等）：Put 选较低 strike，Call 选较高 strike

    Args:
        df: join 后的期权数据，需包含 opt_code, call_put, exercise_price,
            vol, oi, maturity_date 列
        spot: ETF 现货价格
        trade_date: 交易日，格式 'YYYYMMDD'
        near_expiry_days: 近月到期天数阈值，默认 7

    Returns:
        每个 opt_code + call_put 组合的 ATM 合约（每组一行）。
    """
    if df is None or not isinstance(df, pd.DataFrame) or df.empty:
        return pd.DataFrame()

    df = df.copy()

    # --- Step 1: 硬过滤 vol > 0 AND oi > 0 ---
    df = df[(df['vol'] > 0) & (df['oi'] > 0)]
    if df.empty:
        logger.warning("select_atm_option: 硬过滤后无数据（vol/oi 全为零）")
        return pd.DataFrame()

    # --- Step 2: 计算 T_days ---
    trade_date_dt = pd.to_datetime(trade_date, format='%Y%m%d')
    maturity_dt = pd.to_datetime(df['maturity_date'], format='%Y%m%d')
    df['T_days'] = (maturity_dt - trade_date_dt).dt.days

    # --- Step 3: 计算到 spot 的距离（round 避免浮点精度问题） ---
    df['dist'] = (df['exercise_price'] - spot).abs().round(8)

    # --- Step 4 & 5: 分组选 ATM ---
    results = []
    for (opt_code, call_put), group in df.groupby(['opt_code', 'call_put']):
        # 优先使用远月合约（T_days >= near_expiry_days）
        far_month = group[group['T_days'] >= near_expiry_days]
        if not far_month.empty:
            group = far_month

        # 排序：距离升序 + 平手规则
        if call_put == 'P':
            # Put: 距离升序, strike 升序（平手选低 strike）
            sorted_group = group.sort_values(['dist', 'exercise_price'])
        else:
            # Call: 距离升序, strike 降序（平手选高 strike）
            sorted_group = group.sort_values(
                ['dist', 'exercise_price'], ascending=[True, False]
            )

        # 取排名第一行作为 ATM
        results.append(sorted_group.iloc[[0]])

    if not results:
        return pd.DataFrame()

    result = pd.concat(results, ignore_index=True)

    # 清理临时列
    temp_cols = [c for c in ['T_days', 'dist'] if c in result.columns]
    if temp_cols:
        result = result.drop(columns=temp_cols)

    logger.debug(
        f"select_atm_option: spot={spot}, trade_date={trade_date}, "
        f"选出 {len(result)} 个 ATM 合约"
    )
    return result


# ===========================================================================
# Layer 4: get_risk_free_rate
# ===========================================================================

def get_risk_free_rate(
    trade_date: str,
    shibor_df: pd.DataFrame = None,
    lookback_days: int = 7,
) -> float:
    """
    获取 3M Shibor 作为无风险利率。

    - 字段名为小写 '3m'（Tushare Shibor 接口返回小写字段名）
    - 非交易日（周末/节假日）向前回退最多 lookback_days 天
    - 返回年化利率：r = 3m_shibor / 100
    - shibor_df 为 None 或空时返回默认值 0.015

    Args:
        trade_date: 交易日，格式 'YYYYMMDD'
        shibor_df: Shibor 利率 DataFrame，需包含 'date' 和 '3m' 列。
                   为 None 时返回默认利率。
        lookback_days: 非交易日向前回退的最大天数

    Returns:
        年化无风险利率（float）
    """
    if shibor_df is None or not isinstance(shibor_df, pd.DataFrame) or shibor_df.empty:
        logger.warning(
            f"get_risk_free_rate: shibor_df 为空，使用默认利率 {_DEFAULT_RISK_FREE_RATE}"
        )
        return _DEFAULT_RISK_FREE_RATE

    # 检查必需列
    if '3m' not in shibor_df.columns or 'date' not in shibor_df.columns:
        logger.warning(
            "get_risk_free_rate: shibor_df 缺少 '3m' 或 'date' 列，"
            f"使用默认利率 {_DEFAULT_RISK_FREE_RATE}"
        )
        return _DEFAULT_RISK_FREE_RATE

    # 向前回退查找
    trade_date_dt = pd.to_datetime(trade_date, format='%Y%m%d')

    for i in range(lookback_days + 1):
        check_date = (trade_date_dt - pd.Timedelta(days=i)).strftime('%Y%m%d')
        match = shibor_df[shibor_df['date'] == check_date]
        if not match.empty:
            shibor_3m = float(match['3m'].iloc[0])
            rate = shibor_3m / 100
            logger.debug(
                f"get_risk_free_rate: trade_date={trade_date}, "
                f"匹配日期={check_date} (回退{i}天), 3m={shibor_3m}, rate={rate}"
            )
            return rate

    logger.warning(
        f"get_risk_free_rate: trade_date={trade_date} 向前回退 {lookback_days} 天"
        f"仍未找到 Shibor 数据，使用默认利率 {_DEFAULT_RISK_FREE_RATE}"
    )
    return _DEFAULT_RISK_FREE_RATE


# ===========================================================================
# Layer 5: fetch_vix_with_fallback
# ===========================================================================

def fetch_vix_with_fallback(
    primary_fn,
    fallback_fn,
    max_failures: int = 3,
) -> dict:
    """
    VIX 数据获取三级降级链。

    降级逻辑：
      ① 主源（primary_fn）成功 → 重置失败计数器，返回 {'source': 'primary'}
      ② 主源连续失败 max_failures 次 → 切换到 fallback_fn
      ③ fallback 成功 → 返回 {'source': 'fallback'}
      ④ 全部失败 → 返回缓存值 {'source': 'cache', 'staleness': True}

    使用模块级全局变量 _vix_fail_count 和 _vix_last_good 跟踪状态。

    Args:
        primary_fn: 主数据源获取函数（无参数，返回 DataFrame 或 None/抛异常）
        fallback_fn: 备用数据源获取函数（无参数，返回 DataFrame 或 None/抛异常）
        max_failures: 主源连续失败多少次后切换到 fallback

    Returns:
        dict: {'data': DataFrame|None, 'source': str, 'staleness': bool}
              source ∈ {'primary', 'fallback', 'cache'}
    """
    global _vix_fail_count, _vix_last_good

    # --- ① 尝试主源（仅在失败次数未达阈值时） ---
    if _vix_fail_count < max_failures:
        try:
            df = primary_fn()
            if df is not None and not df.empty:
                # 主源成功 → 重置失败计数器，缓存数据
                _vix_fail_count = 0
                _vix_last_good = df
                logger.debug("fetch_vix: 主源成功")
                return {'data': df, 'source': 'primary', 'staleness': False}
            else:
                _vix_fail_count += 1
                logger.warning(
                    f"fetch_vix: 主源返回空数据, 失败计数={_vix_fail_count}/{max_failures}"
                )
        except Exception as e:
            _vix_fail_count += 1
            logger.warning(
                f"fetch_vix: 主源异常: {e}, 失败计数={_vix_fail_count}/{max_failures}"
            )

    # --- ②③ 主源失败次数达阈值 → 尝试 fallback ---
    if _vix_fail_count >= max_failures:
        try:
            df = fallback_fn()
            if df is not None and not df.empty:
                _vix_last_good = df
                logger.info("fetch_vix: 切换到 fallback 源成功")
                return {'data': df, 'source': 'fallback', 'staleness': False}
            else:
                logger.warning("fetch_vix: fallback 返回空数据")
        except Exception as e:
            logger.warning(f"fetch_vix: fallback 异常: {e}")

    # --- ④ 全部失败 → 返回缓存值 ---
    logger.warning(
        f"fetch_vix: 所有数据源均失败，返回缓存值 (staleness=True)"
    )
    return {'data': _vix_last_good, 'source': 'cache', 'staleness': True}


# ===========================================================================
# Layer 6: Raw API 调用函数（实际数据获取，非单元测试覆盖范围）
# ===========================================================================

_pro_instance = None


def _get_tushare_pro():
    """获取 Tushare Pro API 实例（懒加载单例）"""
    global _pro_instance
    if _pro_instance is not None:
        return _pro_instance
    import tushare as ts
    import yaml
    from pathlib import Path

    config_path = Path(__file__).parent.parent.parent / 'config' / 'config.yaml'
    with open(config_path, 'r', encoding='utf-8') as f:
        config = yaml.safe_load(f)
    token = config['api']['tushare']['token']
    _pro_instance = ts.pro_api(token)
    return _pro_instance


def get_latest_trade_date() -> str:
    """通过 trade_cal 获取最新交易日（不复用周一回退逻辑）"""
    from datetime import datetime, timedelta
    pro = _get_tushare_pro()
    today = datetime.today().strftime('%Y%m%d')
    start = (datetime.today() - timedelta(days=20)).strftime('%Y%m%d')
    cal = pro.trade_cal(exchange='SSE', start_date=start, end_date=today)
    open_dates = cal[cal['is_open'] == 1]['cal_date'].tolist()
    return open_dates[-1] if open_dates else None


def fetch_opt_basic_raw(exchange: str = 'SSE') -> pd.DataFrame:
    """获取期权合约信息原始数据（opt_basic）"""
    pro = _get_tushare_pro()
    df = pro.opt_basic(exchange=exchange)
    if df is not None and not df.empty:
        logger.info(f"fetch_opt_basic_raw: 获取 {len(df)} 条期权合约")
    return df if df is not None else pd.DataFrame()


def fetch_opt_daily_raw(trade_date: str, exchange: str = 'SSE') -> pd.DataFrame:
    """获取期权日线行情原始数据（opt_daily）"""
    pro = _get_tushare_pro()
    df = pro.opt_daily(trade_date=trade_date, exchange=exchange)
    if df is not None and not df.empty:
        logger.info(f"fetch_opt_daily_raw: {trade_date} 获取 {len(df)} 条")
    return df if df is not None else pd.DataFrame()


def fetch_shibor_raw(start_date: str, end_date: str) -> pd.DataFrame:
    """获取 Shibor 利率原始数据"""
    pro = _get_tushare_pro()
    df = pro.shibor(start_date=start_date, end_date=end_date)
    if df is not None and not df.empty:
        logger.info(f"fetch_shibor_raw: {start_date}~{end_date} 获取 {len(df)} 条")
    return df if df is not None else pd.DataFrame()


def fetch_etf_daily_raw(ts_code: str, trade_date: str) -> pd.DataFrame:
    """获取 ETF 现货日线数据（fund_daily）"""
    pro = _get_tushare_pro()
    df = pro.fund_daily(ts_code=ts_code, trade_date=trade_date)
    if df is not None and not df.empty:
        logger.info(f"fetch_etf_daily_raw: {ts_code} {trade_date} 获取 {len(df)} 条")
    return df if df is not None else pd.DataFrame()


def fetch_vix_yfinance() -> pd.DataFrame:
    """通过 yfinance 分别获取 VIX/VXN 数据，任一失败不影响另一个"""
    import yfinance as yf
    import math

    vix_val = None
    vxn_val = None

    # 分别获取，避免一个超时导致另一个也失败
    try:
        df_vix = yf.download('^VIX', period='5d', progress=False)
        if df_vix is not None and not df_vix.empty:
            close_val = df_vix['Close'].iloc[-1]
            # yfinance 新版本返回 Series，需取.iloc[0]
            if hasattr(close_val, 'iloc'):
                close_val = close_val.iloc[0]
            vix_val = float(close_val)
            if math.isnan(vix_val):
                vix_val = None
    except Exception as e:
        logger.warning(f"fetch_vix_yfinance: VIX获取失败: {e}")

    try:
        df_vxn = yf.download('^VXN', period='5d', progress=False)
        if df_vxn is not None and not df_vxn.empty:
            close_val = df_vxn['Close'].iloc[-1]
            if hasattr(close_val, 'iloc'):
                close_val = close_val.iloc[0]
            vxn_val = float(close_val)
            if math.isnan(vxn_val):
                vxn_val = None
    except Exception as e:
        logger.warning(f"fetch_vix_yfinance: VXN获取失败: {e}")

    # 只要VIX有效就返回（VXN可为空）
    if vix_val is not None:
        result = pd.DataFrame({'VIX': [vix_val]})
        if vxn_val is not None:
            result['VXN'] = [vxn_val]
        return result
    return pd.DataFrame()


def fetch_vix_history_yfinance(start_date: str, end_date: str = None) -> pd.DataFrame:
    """
    获取 VIX/VXN 历史日线数据 (支持多年范围)。

    Args:
        start_date: 起始日期, 格式 'YYYY-MM-DD'
        end_date: 结束日期, 格式 'YYYY-MM-DD' (可选, 默认今天)

    Returns:
        DataFrame[trade_date, symbol, value], trade_date 格式 YYYYMMDD
    """
    import yfinance as yf
    if end_date is None:
        end_date = pd.Timestamp.now().strftime('%Y-%m-%d')

    result_rows = []
    for symbol, name in [('^VIX', 'VIX'), ('^VXN', 'VXN')]:
        try:
            df = yf.download(symbol, start=start_date, end=end_date, progress=False)
            if df.empty:
                logger.warning(f"fetch_vix_history: {name} 返回空数据")
                continue
            # yfinance可能返回MultiIndex列(Close在第二级)，展平处理
            if isinstance(df.columns, pd.MultiIndex):
                df.columns = df.columns.droplevel(1)
            if isinstance(df, pd.Series):
                close_series = df
            else:
                close_series = df['Close']
            # 确保close_series是Series，处理可能的DataFrame情况
            if isinstance(close_series, pd.DataFrame):
                close_series = close_series.iloc[:, 0]
            for dt, val in close_series.items():
                if hasattr(dt, 'strftime'):
                    date_str = dt.strftime('%Y%m%d')
                elif isinstance(dt, str):
                    date_str = dt.replace('-', '')
                else:
                    date_str = str(dt)
                result_rows.append({
                    'trade_date': date_str,
                    'symbol': name,
                    'value': round(float(val), 4)
                })
        except Exception as e:
            logger.warning(f"fetch_vix_history: {name}获取失败: {e}")

    if not result_rows:
        return pd.DataFrame(columns=['trade_date', 'symbol', 'value'])

    return pd.DataFrame(result_rows)


def fetch_vix_akshare() -> pd.DataFrame:
    """通过 AKShare 获取 VIX 数据（fallback）"""
    try:
        import akshare as ak
        # AKShare 的 VIX 数据接口
        df = ak.index_us_stock_sina(symbol=".VIX")
        if df is not None and not df.empty:
            latest = df.tail(1)
            vix_val = float(latest.iloc[0]['close'])
            return pd.DataFrame({'VIX': [vix_val], 'VXN': [float('nan')]})
    except Exception as e:
        logger.warning(f"AKShare VIX获取失败: {e}")
    return pd.DataFrame()


def fetch_vvix_cboe(days: int = 30) -> pd.DataFrame:
    """从yfinance获取VVIX数据"""
    import yfinance as yf
    try:
        ticker = yf.Ticker("^VVIX")
        hist = ticker.history(period=f"{days}d")
        if hist.empty:
            logger.warning("VVIX: yfinance返回空数据")
            return pd.DataFrame()
        df = hist.reset_index()
        df['trade_date'] = df['Date'].dt.strftime('%Y%m%d')
        df = df.rename(columns={'Close': 'value'})
        df['symbol'] = 'VVIX'
        return df[['trade_date', 'symbol', 'value']].dropna()
    except Exception as e:
        logger.warning(f"VVIX采集失败: {e}")
        return pd.DataFrame()


def fetch_skew_cboe(days: int = 30) -> pd.DataFrame:
    """从yfinance获取CBOE SKEW指数"""
    import yfinance as yf
    try:
        ticker = yf.Ticker("^SKEW")
        hist = ticker.history(period=f"{days}d")
        if hist.empty:
            logger.warning("SKEW: yfinance返回空数据")
            return pd.DataFrame()
        df = hist.reset_index()
        df['trade_date'] = df['Date'].dt.strftime('%Y%m%d')
        df = df.rename(columns={'Close': 'value'})
        df['symbol'] = 'SKEW'
        return df[['trade_date', 'symbol', 'value']].dropna()
    except Exception as e:
        logger.warning(f"SKEW采集失败: {e}")
        return pd.DataFrame()

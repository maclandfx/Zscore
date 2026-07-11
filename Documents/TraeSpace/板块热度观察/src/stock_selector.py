"""
板块资金选股模块
基于"先板块后个股"策略：资金连续流入的强势板块 → 板块内强势个股
数据源：必盈数据白金版（Tushare 5000积分不足，moneyflow_cnt_ths需6000积分）
"""

import tushare as ts
import pandas as pd
import numpy as np
import time
import requests
import os
from pathlib import Path
from loguru import logger
from cache_manager import DataCacheManager
from utils import load_config, get_env_key

# 必盈数据配置（优先从环境变量 BIYING_LICENCE 读取）
BIYING_LICENCE = get_env_key('BIYING_LICENCE', 'B2723901-A91B-4041-A1FE-38F9D579AC2C')
_biying_session = requests.Session()
_biying_session.trust_env = False


def _get_pro():
    """获取Tushare Pro API实例"""
    config = load_config()
    token = config['api']['tushare']['token']
    return ts.pro_api(token)


# ============================================================
# 必盈数据 - 板块资金流向（替代Tushare moneyflow_cnt_ths）
# ============================================================

def _get_biying_sector_list(sector_type: str = 'concept') -> pd.DataFrame:
    """获取必盈板块列表"""
    url = f'https://api.biyingapi.com/hszg/list/{BIYING_LICENCE}'
    try:
        r = _biying_session.get(url, timeout=15)
        r.raise_for_status()
        data = r.json()

        if sector_type == 'industry':
            items = [item for item in data if item.get('type1') == 0 and item.get('type2') == 0 and item.get('isleaf') == 1]
        else:
            items = [item for item in data if item.get('type1') == 0 and item.get('type2') in (2, 3) and item.get('isleaf') == 1]

        records = []
        for item in items:
            name = item.get('name', '')
            for prefix in ['A股-申万行业-', 'A股-热门概念-', 'A股-概念板块-']:
                if name.startswith(prefix):
                    name = name.replace(prefix, '')
                    break
            records.append({'ts_code': item.get('code', ''), 'sector_name': name})
        return pd.DataFrame(records)
    except Exception as e:
        logger.error(f"获取必盈板块列表失败: {e}")
        return pd.DataFrame()


def _get_biying_sector_stocks(sector_code: str) -> list:
    """获取板块成分股（返回 [{dm, mc}, ...]）"""
    url = f'https://api.biyingapi.com/hszg/gg/{sector_code}/{BIYING_LICENCE}'
    try:
        r = _biying_session.get(url, timeout=10)
        r.raise_for_status()
        data = r.json()
        return [{'dm': item.get('dm', ''), 'mc': item.get('mc', '')}
                for item in data if item.get('dm')][:30]
    except Exception as e:
        logger.warning(f"获取板块{sector_code}成分股失败: {e}")
        return []


def _get_biying_stock_flow(stock_code: str) -> dict:
    """获取个股资金流向"""
    url = f'https://api.biyingapi.com/hsstock/history/transaction/{stock_code}/{BIYING_LICENCE}'
    try:
        r = _biying_session.get(url, timeout=10)
        r.raise_for_status()
        data = r.json()
        if not data:
            return {}
        latest = data[0]
        net = (latest.get('zmbtdcje', 0) - latest.get('zmstdcje', 0) +
               latest.get('zmbddcje', 0) - latest.get('zmsddcje', 0) +
               latest.get('zmbzdcje', 0) - latest.get('zmszdcje', 0) +
               latest.get('zmbxdcje', 0) - latest.get('zmsxdcje', 0))
        return {'net_inflow': net, 'stock_code': stock_code}
    except Exception as e:
        return {}


def _get_biying_sector_moneyflow(sector_type: str = 'concept', top_n: int = 30) -> pd.DataFrame:
    """通过必盈数据聚合板块资金流向"""
    sectors_df = _get_biying_sector_list(sector_type)
    if sectors_df.empty:
        return pd.DataFrame()

    results = []
    trade_date = pd.Timestamp.now().strftime('%Y%m%d')

    for _, sector in sectors_df.head(top_n).iterrows():
        sector_code = sector['ts_code']
        sector_name = sector['sector_name']

        stocks = _get_biying_sector_stocks(sector_code)
        if not stocks:
            continue

        total_inflow = 0
        count = 0
        for stock in stocks[:15]:
            flow = _get_biying_stock_flow(stock.get('dm', ''))
            if flow:
                total_inflow += flow.get('net_inflow', 0)
                count += 1

        if count > 0:
            results.append({
                'ts_code': sector_code,
                'sector_name': sector_name,
                'trade_date': trade_date,
                'net_inflow': total_inflow / 100000000,  # 转为亿元
                'large_net': 0,
                'medium_net': 0,
                'small_net': 0,
            })

    return pd.DataFrame(results)


def get_sector_moneyflow(cache: DataCacheManager, sector_type: str = 'concept',
                         start_date: str = None, end_date: str = None) -> pd.DataFrame:
    """
    获取板块资金流向数据（改用必盈数据，Tushare 5000积分不足）
    sector_type: 'concept' 概念板块 / 'industry' 行业板块
    """
    # 从缓存读取已有数据
    cached_df = cache.read_data('moneyflow_daily', start_date, end_date)
    cached_latest = cache.get_latest_date('moneyflow_daily')

    if cached_latest and end_date and cached_latest >= end_date:
        logger.info(f"资金流向数据完全命中缓存: {len(cached_df)} 条")
        return cached_df

    # 使用必盈数据获取
    df = _get_biying_sector_moneyflow(sector_type, top_n=30)

    if not df.empty:
        cache.write_moneyflow(df)
        if not cached_df.empty:
            combined = pd.concat([cached_df, df], ignore_index=True)
            combined = combined.drop_duplicates(subset=['ts_code', 'trade_date'], keep='last')
            return combined
        return df
    elif not cached_df.empty:
        return cached_df

    return pd.DataFrame()


def rank_sectors_by_inflow(moneyflow_df: pd.DataFrame, days: int = 5, top_n: int = 10) -> pd.DataFrame:
    """
    按连续N日资金净流入排序板块
    返回: 板块代码, 板块名称, 连续流入天数, N日累计净流入, 最新日期
    """
    if moneyflow_df is None or moneyflow_df.empty:
        return pd.DataFrame()

    df = moneyflow_df.copy()
    df['trade_date'] = df['trade_date'].astype(str)
    df = df.sort_values('trade_date', ascending=False)

    # 计算每个板块最近N个交易日的净流入
    results = []
    for code, group in df.groupby('ts_code'):
        group = group.sort_values('trade_date', ascending=False).head(days)
        sector_name = group['sector_name'].iloc[0]

        # 计算连续流入天数
        consecutive = 0
        cumulative = 0
        for _, row in group.iterrows():
            net = row['net_inflow']
            if net is not None and pd.notna(net) and net > 0:
                consecutive += 1
                cumulative += net
            else:
                break

        if consecutive >= 2:  # 至少连续2日流入
            results.append({
                'ts_code': code,
                'sector_name': sector_name,
                'consecutive_days': consecutive,
                'cumulative_inflow': cumulative,
                'latest_date': group['trade_date'].iloc[0],
            })

    if not results:
        return pd.DataFrame()

    result_df = pd.DataFrame(results)
    # 按连续天数降序，再按累计净流入降序
    result_df = result_df.sort_values(['consecutive_days', 'cumulative_inflow'], ascending=[False, False])
    return result_df.head(top_n)


def get_sector_stocks(cache: DataCacheManager, sector_code: str, sector_name: str) -> pd.DataFrame:
    """获取板块成分股（从缓存或API）"""
    # 先尝试按代码查找
    cached = cache.read_sector_stocks(sector_code)
    if not cached.empty:
        return cached

    # 代码不匹配时，尝试按名称查找（必盈数据代码与Tushare代码格式不同）
    try:
        with cache._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT DISTINCT sector_code FROM sector_stocks WHERE sector_name = ?",
                (sector_name,)
            )
            alt = cursor.fetchone()
        if alt:
            alt_code = alt[0]
            cached = cache.read_sector_stocks(alt_code)
            if not cached.empty:
                return cached
    except Exception:
        pass

    # 转换必盈股票代码到Tushare格式
    def convert_biying_code(code: str) -> str:
        code = str(code).strip()
        if len(code) == 6:
            if code.startswith('6'):
                return f'{code}.SH'  # 上海主板/科创板
            elif code.startswith('0') or code.startswith('3'):
                return f'{code}.SZ'  # 深圳主板/创业板
            elif code.startswith('8') or code.startswith('4') or code.startswith('9'):
                return f'{code}.BJ'  # 北交所
        return code
    
    # 尝试用必盈API获取概念板块成分股
    try:
        stocks = _get_biying_sector_stocks(sector_code)
        if stocks:
            converted = [convert_biying_code(s.get('dm', '')) for s in stocks]
            names = [s.get('mc', '') for s in stocks]
            df = pd.DataFrame({
                'sector_code': sector_code,
                'sector_name': sector_name,
                'ts_code': converted,
                'stock_name': names
            })
            cache.write_sector_stocks(df)
            return df
    except Exception as e:
        logger.warning(f"必盈获取{sector_name}成分股失败: {e}")

    # 最后尝试Tushare API
    try:
        pro = _get_pro()
        df = pro.ths_member(ts_code=sector_code)

        if df is not None and len(df) > 0:
            df['sector_code'] = sector_code
            df['sector_name'] = sector_name
            cache.write_sector_stocks(df)
            return df
    except Exception as e:
        logger.warning(f"获取{sector_name}({sector_code})成分股失败: {e}")

    return pd.DataFrame()


def filter_strong_stocks(cache: DataCacheManager, stock_codes: list, sector_name: str,
                         lookback: int = 60) -> pd.DataFrame:
    """
    在强势板块内筛选强势个股
    基于源代码策略：均线多头、量比健康、换手率适中、涨幅领先
    """
    pro = _get_pro()

    strong_stocks = []

    for ts_code in stock_codes[:30]:  # 限制每个板块最多分析30只
        try:
            # 获取个股近期日线数据
            cached_stock = cache.read_stock_daily(ts_code, limit=lookback)

            if cached_stock is None or cached_stock.empty:
                # 从API获取
                end_date = pd.Timestamp.now().strftime('%Y%m%d')
                start_date = (pd.Timestamp.now() - pd.Timedelta(days=lookback * 2)).strftime('%Y%m%d')
                df = pro.daily(ts_code=ts_code, start_date=start_date, end_date=end_date)

                if df is None or df.empty:
                    continue

                df = df.sort_values('trade_date').tail(lookback)
                cache.write_stock_daily(df, ts_code)
            else:
                df = cached_stock

            if len(df) < 20:
                continue

            df = df.sort_values('trade_date').reset_index(drop=True)

            # 计算技术指标
            close = df['close'].values
            vol = df['vol'].values if 'vol' in df.columns else np.zeros(len(df))

            # 均线
            ma5 = np.mean(close[-5:]) if len(close) >= 5 else close[-1]
            ma10 = np.mean(close[-10:]) if len(close) >= 10 else close[-1]
            ma20 = np.mean(close[-20:]) if len(close) >= 20 else close[-1]

            # 均线多头排列（放宽为至少站上MA20，不要求严格多头排列）
            price_above_ma20 = close[-1] > ma20

            # 量比（今日成交量/5日均量）
            recent_vol = vol[-1] if len(vol) > 0 else 0
            avg_vol = np.mean(vol[-5:]) if len(vol) >= 5 else 0
            vol_ratio = recent_vol / avg_vol if avg_vol > 0 else 1.0

            # 换手率（pro.daily()不返回换手率，允许为None/0时跳过此条件）
            turnover = df['turnover'].iloc[-1] if 'turnover' in df.columns and len(df) > 0 else 0
            turnover_ok = turnover is None or pd.isna(turnover) or turnover == 0 or (0 < turnover < 25)

            # 近期涨幅
            pct_5d = (close[-1] / close[-5] - 1) * 100 if len(close) >= 5 else 0
            pct_20d = (close[-1] / close[-20] - 1) * 100 if len(close) >= 20 else 0

            # 筛选条件（放宽版：不过度要求均线多头排列，只需站上20日均线，量价合理即可）
            is_strong = (
                price_above_ma20 and
                vol_ratio > 0.5 and  # 量比不过低即可
                turnover_ok and
                pct_5d > -5 and  # 放宽到-5%
                pct_20d < 80  # 不过热
            )

            if is_strong:
                stock_name = df['stock_name'].iloc[-1] if 'stock_name' in df.columns else ts_code
                # 均线状态描述
                if ma5 > ma10 > ma20:
                    ma_status = '多头'
                elif close[-1] > ma20:
                    ma_status = '偏多'
                else:
                    ma_status = '观望'
                strong_stocks.append({
                    'ts_code': ts_code,
                    'stock_name': stock_name,
                    'sector_name': sector_name,
                    'close': close[-1],
                    'pct_chg': df['pct_chg'].iloc[-1] if 'pct_chg' in df.columns else 0,
                    'turnover': turnover,
                    'vol_ratio': vol_ratio,
                    'ma_status': ma_status,
                    'pct_5d': pct_5d,
                    'pct_20d': pct_20d,
                    'score': pct_5d * 0.4 + pct_20d * 0.3 + (vol_ratio - 1) * 10 * 0.3,
                })

            time.sleep(0.1)  # 限流

        except Exception as e:
            continue

    if not strong_stocks:
        return pd.DataFrame()

    result = pd.DataFrame(strong_stocks)
    # 按综合得分排序，取前5只
    result = result.sort_values('score', ascending=False).head(5)
    return result


def select_representative_stocks(cache: DataCacheManager, strong_sectors: pd.DataFrame,
                                  inflow_days: int = 5) -> pd.DataFrame:
    """
    对每个强势板块选出代表性个股
    返回: 板块名称, 连续流入天数, 累计净流入, 个股代码, 个股名称, 收盘价, 涨跌幅, 换手率, 量比, 均线状态
    """
    all_results = []

    for _, sector in strong_sectors.iterrows():
        sector_code = sector['ts_code']
        sector_name = sector['sector_name']
        consecutive = sector['consecutive_days']
        cumulative = sector['cumulative_inflow']

        # 获取成分股
        members = get_sector_stocks(cache, sector_code, sector_name)
        if members.empty:
            continue

        stock_codes = members['ts_code'].tolist()
        # 构建代码→名称映射
        name_map = dict(zip(members['ts_code'].astype(str), members['stock_name']))

        # 筛选强势个股
        strong = filter_strong_stocks(cache, stock_codes, sector_name)

        if not strong.empty:
            for _, stock in strong.iterrows():
                all_results.append({
                    'sector_name': sector_name,
                    'consecutive_days': consecutive,
                    'cumulative_inflow': cumulative,
                    'ts_code': stock['ts_code'],
                    'stock_name': name_map.get(str(stock['ts_code']), stock['stock_name']),
                    'close': stock['close'],
                    'pct_chg': stock['pct_chg'],
                    'turnover': stock['turnover'],
                    'vol_ratio': stock['vol_ratio'],
                    'ma_status': stock['ma_status'],
                    'pct_5d': stock['pct_5d'],
                    'pct_20d': stock['pct_20d'],
                })

    if not all_results:
        return pd.DataFrame()

    return pd.DataFrame(all_results)

"""
资金跨板块流动观察引擎
主数据源：东财 push2 API（零鉴权、实时板块资金流向）
备用数据源：AKShare → 必盈数据

缓存策略：
- 使用上一个交易日收盘数据，盘中不重复计算
- 每天收盘后(15:00+)才更新当天数据
- 东财 push2 可用时秒级返回全量板块数据，不可用时 fallback 到 AKShare → 必盈逐板块聚合
"""

import requests
import pandas as pd
import numpy as np
from loguru import logger
from typing import Dict, List, Tuple
from datetime import datetime, timedelta
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from eastmoney_api import fetch_eastmoney_sector_flow, fetch_sector_flow_for_display
from utils import _get_last_trade_date, get_env_key
import time as _time
import json as _json
from pathlib import Path as _Path

# ============================================================
# 数据源健康度探测缓存（跨进程持久化，避免重复探测不可用数据源）
# ============================================================
_SOURCE_HEALTH_FILE = _Path(r"c:\Users\Admin\stock_cache\data\cache\source_health.json")
_source_health = {}  # 进程内存缓存
_SOURCE_TTL = 3600  # 健康度缓存1小时（东财长期不可用不应频繁重试）

def _load_source_health():
    """从文件加载健康度缓存"""
    global _source_health
    try:
        if _SOURCE_HEALTH_FILE.exists():
            with open(_SOURCE_HEALTH_FILE, 'r', encoding='utf-8') as f:
                _source_health = _json.load(f)
    except Exception:
        _source_health = {}

def _save_source_health():
    """持久化健康度缓存到文件"""
    try:
        _SOURCE_HEALTH_FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(_SOURCE_HEALTH_FILE, 'w', encoding='utf-8') as f:
            _json.dump(_source_health, f, ensure_ascii=False)
    except Exception:
        pass

# 模块加载时读取
_load_source_health()

def _probe_source_health(source_key: str, probe_fn) -> dict:
    """探测数据源健康度，结果缓存10分钟并持久化"""
    now = _time.time()
    cached = _source_health.get(source_key)
    if cached and (now - cached.get('timestamp', 0)) < _SOURCE_TTL:
        return cached
    
    result = {'ok': False, 'timestamp': now, 'latency_ms': 0, 'error': None}
    t0 = _time.time()
    try:
        df = probe_fn()
        elapsed = _time.time() - t0
        result['ok'] = not df.empty
        result['latency_ms'] = round(elapsed * 1000)
    except Exception as e:
        elapsed = _time.time() - t0
        result['latency_ms'] = round(elapsed * 1000)
        result['error'] = str(e)[:100]
    
    _source_health[source_key] = result
    _save_source_health()
    if result['ok']:
        logger.info(f"数据源探测 {source_key}: OK ({result['latency_ms']}ms)")
    else:
        logger.warning(f"数据源探测 {source_key}: FAIL ({result['latency_ms']}ms) {result['error']}")
    return result

def is_source_healthy(source_key: str) -> bool:
    """快速检查数据源是否健康（不发起探测）"""
    cached = _source_health.get(source_key)
    if cached is None:
        return True  # 未知状态，假设健康
    now = _time.time()
    if (now - cached.get('timestamp', 0)) > _SOURCE_TTL:
        return True  # 缓存过期，重新尝试
    return cached.get('ok', True)

# 必盈数据授权码（优先从环境变量 BIYING_LICENCE 读取）
BIYING_LICENCE = get_env_key('BIYING_LICENCE', 'B2723901-A91B-4041-A1FE-38F9D579AC2C')

# 创建无代理的session
_session = requests.Session()
_session.trust_env = False

# 线程池最大并发数（必盈API限流控制）
_BIYING_MAX_WORKERS = 8

# ============================================================
# 交易日判断工具
# ============================================================

def _should_use_cache(cache_manager=None) -> Tuple[bool, str]:
    """
    判断是否应该使用缓存
    返回: (是否使用缓存, 目标日期)
    """
    target_date = _get_last_trade_date()

    if cache_manager is not None:
        latest = cache_manager.get_latest_sector_flow_date()
        if latest and latest >= target_date:
            return True, target_date

    return False, target_date


# ============================================================
# 必盈数据 - 获取申万行业列表
# ============================================================

def get_biying_industry_list() -> pd.DataFrame:
    """获取必盈申万行业板块列表"""
    url = f'https://api.biyingapi.com/hszg/list/{BIYING_LICENCE}'
    
    try:
        r = _session.get(url, timeout=15)
        r.raise_for_status()
        data = r.json()

        # 过滤申万行业（type1=0, type2=0）
        industries = [item for item in data if item.get('type1') == 0 and item.get('type2') == 0 and item.get('isleaf') == 1]
        
        records = []
        for item in industries:
            name = item.get('name', '')
            # 提取行业名称（去掉"A股-申万行业-"前缀）
            sector_name = name.replace('A股-申万行业-', '') if name.startswith('A股-申万行业-') else name
            records.append({
                'ts_code': item.get('code', ''),
                'sector_name': sector_name,
            })

        return pd.DataFrame(records)
    except Exception as e:
        logger.error(f"获取必盈行业列表失败: {e}")
        return pd.DataFrame()


def get_biying_concept_list() -> pd.DataFrame:
    """获取必盈热门概念板块列表（使用hszg/list接口，代码格式为chgn_xxx）"""
    url = f'https://api.biyingapi.com/hszg/list/{BIYING_LICENCE}'
    
    try:
        r = _session.get(url, timeout=15)
        r.raise_for_status()
        data = r.json()

        # 过滤热门概念（type1=0, type2=2）和概念板块（type1=0, type2=3）
        concepts = [item for item in data 
                    if item.get('type1') == 0 and item.get('type2') in (2, 3) and item.get('isleaf') == 1]
        
        records = []
        for item in concepts:
            name = item.get('name', '')
            # 提取概念名称（去掉前缀）
            for prefix in ['A股-热门概念-', 'A股-概念板块-']:
                if name.startswith(prefix):
                    name = name.replace(prefix, '')
                    break
            records.append({
                'ts_code': item.get('code', ''),
                'sector_name': name,
            })

        return pd.DataFrame(records)
    except Exception as e:
        logger.error(f"获取必盈概念列表失败: {e}")
        return pd.DataFrame()


# ============================================================
# 必盈数据 - 获取板块成分股
# ============================================================

def get_biying_sector_stocks(sector_code: str) -> List[str]:
    """获取板块成分股代码列表"""
    url = f'https://api.biyingapi.com/hszg/gg/{sector_code}/{BIYING_LICENCE}'
    
    try:
        r = _session.get(url, timeout=15)
        r.raise_for_status()
        data = r.json()

        stocks = []
        for item in data:
            code = item.get('dm', '')
            if code:
                stocks.append(code)

        return stocks[:50]  # 限制前50只，避免API调用过多
    except Exception as e:
        logger.warning(f"获取板块{sector_code}成分股失败: {e}")
        return []


# ============================================================
# 必盈数据 - 获取个股资金流向
# ============================================================

def get_biying_stock_flow_single(stock_code: str) -> Dict:
    """获取单只个股的最新资金流向"""
    # 跳过北交所920xxx代码（必盈API返回404，浪费时间）
    if stock_code.startswith('920'):
        return {}
    
    url = f'https://api.biyingapi.com/hsstock/history/transaction/{stock_code}/{BIYING_LICENCE}'
    
    try:
        r = _session.get(url, timeout=15)
        r.raise_for_status()
        data = r.json()

        if not data or len(data) == 0:
            return {}

        # 取最新一条数据
        latest = data[0]
        
        # 计算各层级净流入（买入 - 卖出）
        net_td = latest.get('zmbtdcje', 0) - latest.get('zmstdcje', 0)  # 特大单
        net_dd = latest.get('zmbddcje', 0) - latest.get('zmsddcje', 0)  # 大单
        net_zd = latest.get('zmbzdcje', 0) - latest.get('zmszdcje', 0)  # 中单
        net_xd = latest.get('zmbxdcje', 0) - latest.get('zmsxdcje', 0)  # 小单

        return {
            'stock_code': stock_code,
            'super_net': net_td / 100000000,     # 特大单净流入（亿元）
            'large_net': net_dd / 100000000,     # 大单净流入（亿元）
            'medium_net': net_zd / 100000000,    # 中单净流入（亿元）
            'small_net': net_xd / 100000000,     # 小单净流入（亿元）
            'main_net': (net_td + net_dd) / 100000000,  # 主力净流入（亿元）
            'total_net': (net_td + net_dd + net_zd + net_xd) / 100000000,
        }
    except Exception as e:
        logger.warning(f"获取{stock_code}资金流向失败: {e}")
        return {}


def _fetch_sector_flow_worker(sector_info: dict) -> dict:
    """线程池工作函数：获取单个板块的资金流向"""
    sector_code = sector_info['ts_code']
    sector_name = sector_info['sector_name']
    
    stocks = get_biying_sector_stocks(sector_code)
    if not stocks:
        return None
    
    total_main = total_large = total_medium = total_small = total_super = 0
    count = 0
    for stock in stocks[:20]:
        flow = get_biying_stock_flow_single(stock)
        if flow:
            total_main += flow.get('main_net', 0)
            total_large += flow.get('large_net', 0)
            total_medium += flow.get('medium_net', 0)
            total_small += flow.get('small_net', 0)
            total_super += flow.get('super_net', 0)
            count += 1
    
    if count > 0:
        return {
            'ts_code': sector_code,
            'sector_name': sector_name,
            'stock_count': count,
            'main_net': round(total_main, 2),
            'super_net': round(total_super, 2),
            'large_net': round(total_large, 2),
            'medium_net': round(total_medium, 2),
            'small_net': round(total_small, 2),
            'pct_chg': 0,
        }
    return None


def _fetch_biying_flow_concurrent(sector_list: list, max_workers: int = None) -> list:
    """并发获取多个板块的资金流向"""
    if max_workers is None:
        max_workers = _BIYING_MAX_WORKERS
    
    results = []
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        future_to_sector = {
            executor.submit(_fetch_sector_flow_worker, sector): sector 
            for sector in sector_list
        }
        for future in as_completed(future_to_sector):
            try:
                result = future.result(timeout=30)
                if result is not None:
                    results.append(result)
            except Exception as e:
                sector = future_to_sector[future]
                logger.warning(f"板块{sector.get('sector_name', '')}资金流向获取失败: {e}")
    
    return results


# ============================================================
# AKShare 数据源（东方财富官方板块资金流向）
# ============================================================

def fetch_akshare_sector_flow(sector_type: str = 'industry') -> pd.DataFrame:
    """
    使用 AKShare 获取板块资金流向（封装东方财富官方数据）
    如果 AKShare 失败，自动 fallback 到东财 push2 直接API
    
    Args:
        sector_type: 'industry' → 行业资金流 / 'concept' → 概念资金流
    
    Returns:
        与缓存表 sector_flow_daily 兼容的 DataFrame
        列: ts_code, sector_name, pct_chg, main_net, super_net, large_net,
             medium_net, small_net, stock_count
    """
    # 先尝试东财 push2 直接API（更快更稳定）
    # 注意：东财push2需要绕过系统代理直连，否则ProxyError
    import os as _os
    _orig_no_proxy = _os.environ.get('NO_PROXY', '')
    _os.environ['NO_PROXY'] = '*'
    _os.environ['no_proxy'] = '*'
    try:
        em_df = fetch_eastmoney_sector_flow(sector_type, top_n=200)
        if not em_df.empty:
            if 'sector_code' in em_df.columns and 'ts_code' not in em_df.columns:
                em_df['ts_code'] = em_df['sector_code']
            logger.info(f"fetch_akshare_sector_flow: 使用东财push2替代，共{len(em_df)}条")
            _os.environ['NO_PROXY'] = _orig_no_proxy
            _os.environ['no_proxy'] = _orig_no_proxy
            return em_df
    except Exception:
        pass

    try:
        import akshare as ak
    except ImportError:
        logger.warning("AKShare 未安装，跳过")
        _os.environ['NO_PROXY'] = _orig_no_proxy
        _os.environ['no_proxy'] = _orig_no_proxy
        return pd.DataFrame()

    akshare_type = '行业资金流' if sector_type == 'industry' else '概念资金流'

    try:
        # NO_PROXY=* 已在上方设置，AKShare内部requests.get会绕过代理直连东财
        raw = ak.stock_sector_fund_flow_rank(indicator="今日", sector_type=akshare_type)
    except Exception as e:
        logger.warning(f"AKShare获取{sector_type}板块资金流向失败: {e}")
        _os.environ['NO_PROXY'] = _orig_no_proxy
        _os.environ['no_proxy'] = _orig_no_proxy
        return pd.DataFrame()
    finally:
        _os.environ['NO_PROXY'] = _orig_no_proxy
        _os.environ['no_proxy'] = _orig_no_proxy

    if raw is None or raw.empty:
        return pd.DataFrame()

    # 重命名为缓存表兼容格式
    df = pd.DataFrame()
    df['ts_code'] = raw['板块代码'].astype(str)
    df['sector_name'] = raw['板块名称'].astype(str)
    df['pct_chg'] = pd.to_numeric(raw['涨跌幅'], errors='coerce')

    # 元 → 亿元
    df['main_net'] = pd.to_numeric(raw['主力净流入-净额'], errors='coerce') / 1e8
    df['super_net'] = pd.to_numeric(raw['超大单净流入-净额'], errors='coerce') / 1e8
    df['large_net'] = pd.to_numeric(raw['大单净流入-净额'], errors='coerce') / 1e8
    df['medium_net'] = pd.to_numeric(raw['中单净流入-净额'], errors='coerce') / 1e8
    df['small_net'] = pd.to_numeric(raw['小单净流入-净额'], errors='coerce') / 1e8
    df['stock_count'] = 0  # AKShare不返回成分股数量

    # 过滤无效数据
    df = df.dropna(subset=['main_net'])
    df = df[df['sector_name'].notna() & (df['sector_name'] != '')]

    logger.info(f"AKShare获取{sector_type}板块资金流向成功，共{len(df)}条")
    return df


# ============================================================
# 聚合板块资金流向（核心函数）
# ============================================================

def get_sector_flow_aggregated(sector_type: str = 'industry', top_n: int = 20,
                                cache_manager=None, use_cache: bool = True) -> tuple:
    """
    获取板块资金流向聚合数据（东财 push2 优先 → AKShare → 必盈 fallback）
    
    Args:
        sector_type: 'industry' 行业 / 'concept' 概念
        top_n: 返回前N条（仅在东财/AKShare模式下截断；必盈模式下按此数量请求）
        cache_manager: DataCacheManager实例，用于缓存
        use_cache: 是否使用缓存（默认True）
    
    Returns:
        (DataFrame, source: str)  # source: 'eastmoney' / 'akshare' / 'biying' / 'cache'
    """
    # 判断是否应该使用缓存
    target_date = _get_last_trade_date()

    if use_cache and cache_manager is not None:
        cached = cache_manager.read_sector_flow(target_date, sector_type)
        if not cached.empty:
            logger.info(f"命中缓存: sector_flow_daily {target_date} {sector_type}, 共{len(cached)}条")
            # 按资金量绝对值排序，确保流入/流出重要板块都被包含
            if 'main_net' in cached.columns:
                cached = cached.reindex(cached['main_net'].abs().sort_values(ascending=False).index)
            return cached.head(top_n), 'cache'

    source = 'biying'  # 默认
    df = pd.DataFrame()

    # 数据源健康度检查：跳过已知不可用的数据源，避免浪费时间
    em_healthy = is_source_healthy(f'eastmoney_{sector_type}')

    # 优先: 东财 push2（零鉴权、秒级返回全量板块数据）
    if em_healthy:
        try:
            em_df = fetch_eastmoney_sector_flow(sector_type, top_n=top_n)
            if not em_df.empty:
                _probe_source_health(f'eastmoney_{sector_type}', lambda: em_df)  # 更新健康度
                # 确保列名兼容
                if 'sector_code' in em_df.columns and 'ts_code' not in em_df.columns:
                    em_df['ts_code'] = em_df['sector_code']
                df = em_df
                source = 'eastmoney'
                logger.info(f"东财 push2 获取{sector_type}板块资金流向成功，共{len(df)}条")
        except Exception as e:
            logger.warning(f"东财 push2 获取失败，fallback到AKShare: {e}")
    else:
        logger.info(f"东财 push2 已知不可用({sector_type})，跳过")

    # 备用: AKShare（东方财富官方数据）
    if df.empty and is_source_healthy(f'akshare_{sector_type}'):
        try:
            ak_df = fetch_akshare_sector_flow(sector_type)
            if not ak_df.empty:
                df = ak_df
                source = 'akshare'
                logger.info(f"AKShare 获取{sector_type}板块资金流向成功，共{len(df)}条")
        except Exception as e:
            logger.warning(f"AKShare 获取失败，fallback到必盈: {e}")

    # Fallback: 必盈逐板块聚合（使用线程池并发）
    if df.empty:
        if sector_type == 'industry':
            sectors_df = get_biying_industry_list()
        else:
            sectors_df = get_biying_concept_list()

        if sectors_df.empty:
            return pd.DataFrame(), 'biying'

        # 使用线程池并发获取各板块资金流向
        results = _fetch_biying_flow_concurrent(sectors_df.head(top_n).to_dict('records'))
        df = pd.DataFrame(results)

    # 写入缓存
    if use_cache and cache_manager is not None and not df.empty:
        cache_manager.write_sector_flow(df, target_date, sector_type)

    # 如果所有数据源都失败，回退到缓存中最新可用的历史数据
    if df.empty and cache_manager is not None:
        try:
            latest_cached_date = cache_manager.get_latest_sector_flow_date(sector_type)
            if latest_cached_date and latest_cached_date != target_date:
                logger.warning(f"{sector_type} 实时数据获取失败，回退到缓存最新日期 {latest_cached_date}")
                cached = cache_manager.read_sector_flow(latest_cached_date, sector_type)
                if not cached.empty:
                    logger.info(f"回退缓存命中: sector_flow_daily {latest_cached_date} {sector_type}, 共{len(cached)}条")
                    if 'main_net' in cached.columns:
                        cached = cached.reindex(cached['main_net'].abs().sort_values(ascending=False).index)
                    return cached.head(top_n), 'cache'
        except Exception as e:
            logger.warning(f"回退到缓存最新日期失败: {e}")

    # 按资金量绝对值排序，确保流入/流出重要板块都被包含
    if not df.empty and 'main_net' in df.columns:
        df = df.reindex(df['main_net'].abs().sort_values(ascending=False).index)

    return df.head(top_n), source


# ============================================================
# 资金结构分析（保持原有逻辑）
# ============================================================

def analyze_fund_structure(sector_flow_df: pd.DataFrame) -> pd.DataFrame:
    """
    分析板块资金结构
    识别：主力吸筹 / 主力出货 / 一致看多 / 一致看空
    """
    if sector_flow_df is None or sector_flow_df.empty:
        return pd.DataFrame()

    df = sector_flow_df.copy()

    # 散户 = 中单 + 小单
    df['retail_net'] = df.get('medium_net', 0) + df.get('small_net', 0)
    df['main_net'] = df['main_net'].fillna(0)
    df['retail_net'] = df['retail_net'].fillna(0)

    # 信号判断
    def classify_signal(row):
        main = row['main_net'] or 0
        retail = row['retail_net'] or 0
        if main > 0 and retail < 0:
            return '主力吸筹'
        elif main < 0 and retail > 0:
            return '主力出货'
        elif main > 0 and retail > 0:
            return '一致看多'
        elif main < 0 and retail < 0:
            return '一致看空'
        else:
            return '观望'

    df['signal'] = df.apply(classify_signal, axis=1)

    # 主力占比
    total_inflow = df['main_net'].abs() + df['retail_net'].abs()
    df['main_pct'] = (df['main_net'].abs() / total_inflow.replace(0, 1) * 100).round(1)

    return df.sort_values('main_net', ascending=False)


# ============================================================
# 资金轮动检测（增强：支持两日对比）
# ============================================================

def get_yesterday_flow(cache_manager, sector_type: str = 'industry') -> pd.DataFrame:
    """
    获取上一个交易日的板块资金流向（从缓存中读取）
    用于两日对比
    """
    if cache_manager is None:
        return pd.DataFrame()

    try:
        with cache_manager._get_connection() as conn:
            df = pd.read_sql_query(
                "SELECT DISTINCT trade_date FROM sector_flow_daily WHERE sector_type = ? ORDER BY trade_date DESC LIMIT 2",
                conn, params=(sector_type,)
            )
        if len(df) < 2:
            return pd.DataFrame()
        yesterday = df.iloc[1]['trade_date']
        return cache_manager.read_sector_flow(yesterday, sector_type)
    except Exception as e:
        logger.error(f"获取昨日资金流失败: {e}")
        return pd.DataFrame()


def detect_capital_rotation(today_df: pd.DataFrame, yesterday_df: pd.DataFrame = None) -> Dict:
    """
    检测资金从哪些板块流出、流入哪些板块
    增强：如果提供了yesterday_df，进行两日轮动配对
    """
    if today_df is None or today_df.empty:
        return {'inflow_sectors': [], 'outflow_sectors': [], 'rotation_pairs': []}

    today_df = today_df.fillna(0)

    # 今日资金流入板块（主力净流入前10）
    inflow = today_df[today_df['main_net'] > 0].sort_values('main_net', ascending=False).head(10)
    # 今日资金流出板块（主力净流出前10）
    outflow = today_df[today_df['main_net'] < 0].sort_values('main_net').head(10)

    result = {
        'inflow_sectors': inflow[['sector_name', 'main_net', 'pct_chg']].to_dict('records'),
        'outflow_sectors': outflow[['sector_name', 'main_net', 'pct_chg']].to_dict('records'),
        'rotation_pairs': []
    }

    # 两日对比：找出"昨日流入→今日流出"和"昨日流出→今日流入"的板块
    if yesterday_df is not None and not yesterday_df.empty:
        yesterday_flow = dict(zip(yesterday_df['sector_name'], yesterday_df['main_net']))
        today_flow = dict(zip(today_df['sector_name'], today_df['main_net']))

        # 资金撤离：昨日流入 > 0 且 今日流出 < 0
        # 资金涌入：昨日流出 < 0 且 今日流入 > 0
        rotated_in = []   # 资金涌入板块
        rotated_out = []  # 资金撤离板块

        for name in set(list(yesterday_flow.keys()) + list(today_flow.keys())):
            yf = yesterday_flow.get(name, 0) or 0
            tf = today_flow.get(name, 0) or 0
            if yf > 0 and tf < 0:
                rotated_out.append({'sector': name, 'yesterday': yf, 'today': tf, 'change': tf - yf})
            elif yf < 0 and tf > 0:
                rotated_in.append({'sector': name, 'yesterday': yf, 'today': tf, 'change': tf - yf})

        # 按变化量排序
        rotated_out.sort(key=lambda x: x['change'])
        rotated_in.sort(key=lambda x: x['change'], reverse=True)

        # 配对：流出最多的匹配流入最多的
        for i in range(min(len(rotated_out), len(rotated_in), 5)):
            result['rotation_pairs'].append({
                'source': rotated_out[i]['sector'],
                'target': rotated_in[i]['sector'],
                'out_amount': abs(rotated_out[i]['change']),
                'in_amount': rotated_in[i]['change'],
                'type': '轮动转移'
            })

    return result


# ============================================================
# 桑基图（Sankey Diagram）资金流向可视化
# ============================================================

def build_sector_sankey_option(flow_df: pd.DataFrame, title: str = "板块资金流向", sector_type: str = "industry") -> dict:
    """
    构建ECharts桑基图配置 —— 清晰展示板块间资金流向
    
    设计原则：
    - 左侧：主力净流出板块（main_net < 0），红色系
    - 右侧：主力净流入板块（main_net > 0），绿色系
    - 连线宽度与资金量成正比
    - 节点标签必须清晰可读，不被截断
    
    单侧数据处理（全部流入或全部流出）：
    - 不显示虚拟"市场总体"节点
    - 改用水平条形图风格展示，保留左右分区概念
    - 用颜色+箭头+位置明确方向
    
    Args:
        flow_df: 包含 sector_name, main_net 列的DataFrame
        title: 图表标题
    
    Returns:
        ECharts option dict，可直接传给 st_echarts()
    """
    if flow_df is None or flow_df.empty:
        return {}

    df = flow_df.copy().fillna(0)
    # 限制板块数量，避免图面拥挤
    out_df = df[df['main_net'] < 0].sort_values('main_net').head(12)
    in_df = df[df['main_net'] > 0].sort_values('main_net', ascending=False).head(12)

    if out_df.empty and in_df.empty:
        return {}

    def fmt(val):
        return f"{abs(float(val)):.2f}"

    # ============================================================
    # 单侧数据：全部流入 或 全部流出
    # ============================================================
    if out_df.empty or in_df.empty:
        is_all_inflow = out_df.empty
        single_side = in_df if is_all_inflow else out_df
        
        # 构建节点：左侧放汇总节点，右侧放各板块
        # 这样视觉上仍有"从左到右"的流向感
        nodes = []
        links = []
        
        if is_all_inflow:
            # 全部流入：左侧放"资金源头"，右侧放流入板块
            source_name = "资金流入市场"
            source_color = '#10b981'
            source_label = '资金流入'
            node_color = '#22c55e'
            arrow = '↑'
        else:
            # 全部流出：左侧放流出板块，右侧放"资金出口"
            source_name = "资金流出市场"
            source_color = '#ef4444'
            source_label = '资金流出'
            node_color = '#ef4444'
            arrow = '↓'
        
        # 汇总节点（放在对侧）
        nodes.append({
            'name': source_name,
            'itemStyle': {'color': source_color, 'borderColor': source_color, 'borderWidth': 2},
            'label': {
                'fontSize': 13, 'fontWeight': 'bold', 'color': '#fff',
                'backgroundColor': source_color, 'padding': [4, 8], 'borderRadius': 4
            }
        })
        
        for _, row in single_side.iterrows():
            raw_name = row['sector_name']
            display_name = f"{arrow} {raw_name}\n{fmt(row['main_net'])}亿"
            nodes.append({
                'name': display_name,
                'itemStyle': {'color': node_color, 'borderColor': node_color, 'borderWidth': 1},
                'label': {'fontSize': 11, 'color': '#1a1a2e', 'backgroundColor': 'rgba(255,255,255,0.9)', 'padding': [2, 4], 'borderRadius': 3}
            })
            if is_all_inflow:
                links.append({'source': source_name, 'target': display_name, 'value': round(abs(row['main_net']), 2)})
            else:
                links.append({'source': display_name, 'target': source_name, 'value': round(abs(row['main_net']), 2)})
        
        return {
            'title': {
                'text': title,
                'subtext': f"{'↑ 全部流入' if is_all_inflow else '↓ 全部流出'} | 节点大小 = 资金量",
                'left': 'center',
                'textStyle': {'fontSize': 16, 'color': '#e2e8f0'},
                'subtextStyle': {'fontSize': 13, 'color': '#fbbf24', 'fontWeight': 'bold'}
            },
            'tooltip': {
                'trigger': 'item',
                'formatter': """function(params) {
                    if (!params.data) return '';
                    if (params.dataType === 'edge') {
                        return params.data.source + ' → ' + params.data.target + '<br/>金额: ' + params.data.value.toFixed(2) + '亿';
                    }
                    return params.name.replace(/\\n/g, '<br/>');
                }"""
            },
            'series': [{
                'type': 'sankey',
                'left': 60, 'right': 60,
                'top': 70, 'bottom': 30,
                'nodeWidth': 22,
                'nodeGap': 12,
                'data': nodes,
                'links': links,
                'emphasis': {'focus': 'adjacency'},
                'lineStyle': {'color': 'gradient', 'curveness': 0.5, 'opacity': 0.4},
                'label': {'show': True, 'fontSize': 11}
            }]
        }

    # ============================================================
    # 双侧数据：有流入也有流出
    # ============================================================
    total_out = abs(out_df['main_net'].sum())
    total_in = in_df['main_net'].sum()

    nodes = []
    out_names = {}
    in_names = {}

    # 流出节点（左侧）
    for _, row in out_df.iterrows():
        raw_name = row['sector_name']
        display_name = f"↓ {raw_name}\n{fmt(row['main_net'])}亿"
        out_names[raw_name] = display_name
        nodes.append({
            'name': display_name,
            'itemStyle': {'color': '#ef4444', 'borderColor': '#dc2626', 'borderWidth': 1},
            'label': {
                'position': 'right',  # 标签在节点右侧（朝向图表内部）
                'fontSize': 11,
                'color': '#1a1a2e',
                'backgroundColor': 'rgba(255,255,255,0.9)',
                'padding': [2, 4],
                'borderRadius': 3,
            },
        })

    # 流入节点（右侧）
    for _, row in in_df.iterrows():
        raw_name = row['sector_name']
        display_name = f"↑ {raw_name}\n{fmt(row['main_net'])}亿"
        in_names[raw_name] = display_name
        nodes.append({
            'name': display_name,
            'itemStyle': {'color': '#22c55e', 'borderColor': '#16a34a', 'borderWidth': 1},
            'label': {
                'position': 'left',  # 标签在节点左侧（朝向图表内部）
                'fontSize': 11,
                'color': '#1a1a2e',
                'backgroundColor': 'rgba(255,255,255,0.9)',
                'padding': [2, 4],
                'borderRadius': 3,
            },
        })

    # 构建连线：每个流出板块按比例连接到每个流入板块
    # 动态阈值：取总流出均值的5%作为最小连线值，但不低于0.01
    avg_out = abs(out_df['main_net'].mean()) if len(out_df) > 0 else 1
    min_link_value = max(0.01, avg_out * 0.05)

    links = []
    for _, out_row in out_df.iterrows():
        out_amount = abs(out_row['main_net'])
        if out_amount <= 0:
            continue
        for _, in_row in in_df.iterrows():
            in_amount = in_row['main_net']
            if in_amount <= 0:
                continue
            value = out_amount * (in_amount / total_in) if total_in > 0 else 0
            if value > min_link_value:
                links.append({
                    'source': out_names[out_row['sector_name']],
                    'target': in_names[in_row['sector_name']],
                    'value': round(value, 2)
                })

    return {
        'title': {
            'text': title,
            'subtext': '↓ 主力流出  →  →  →  ↑ 主力流入',
            'left': 'center',
            'textStyle': {'fontSize': 16, 'color': '#e2e8f0', 'fontWeight': 'bold'},
            'subtextStyle': {'fontSize': 14, 'color': '#fbbf24', 'fontWeight': 'bold'}
        },
        'tooltip': {
            'trigger': 'item',
            'triggerOn': 'mousemove',
            'formatter': """function(params) {
                if (!params.data) return '';
                if (params.dataType === 'edge') {
                    var val = params.data.value.toFixed(2);
                    return '<b>' + params.data.source + '</b> → <b>' + params.data.target + '</b><br/>分配资金: ' + val + '亿';
                }
                return params.name.replace(/\\n/g, '<br/>');
            }"""
        },
        'series': [{
            'type': 'sankey',
            'left': 100, 'right': 100,
            'top': 70, 'bottom': 30,
            'nodeWidth': 20,
            'nodeGap': 12,
            'data': nodes,
            'links': links,
            'emphasis': {'focus': 'adjacency'},
            'lineStyle': {
                'color': 'gradient',
                'curveness': 0.5,
                'opacity': 0.3
            },
            'label': {
                'show': True,
                'fontSize': 11,
                'color': '#1a1a2e',
                'backgroundColor': 'rgba(255,255,255,0.9)',
                'padding': [2, 4],
                'borderRadius': 3,
            },
        }]
    }


def _make_direction_graphic(is_all_inflow: bool, has_both: bool) -> list:
    """构建方向指示的 graphic 元素（箭头和色块图例）"""
    graphics = []

    if has_both:
        # 双向模式：在图表底部显示图例
        graphics.append({
            'type': 'group',
            'left': 'center',
            'bottom': 5,
            'children': [
                # 红色色块 = 流出
                {
                    'type': 'rect',
                    'left': -180,
                    'top': 0,
                    'shape': {'width': 14, 'height': 14},
                    'style': {'fill': '#ef4444', 'stroke': '#dc2626', 'lineWidth': 1}
                },
                {
                    'type': 'text',
                    'left': -160,
                    'top': 0,
                    'style': {
                        'text': '↓ 主力流出',
                        'fontSize': 12,
                        'fontWeight': 'bold',
                        'fill': '#f87171'
                    }
                },
                # 箭头
                {
                    'type': 'text',
                    'left': -60,
                    'top': 0,
                    'style': {
                        'text': '───── ▶ ─────',
                        'fontSize': 12,
                        'fill': '#fbbf24',
                        'fontWeight': 'bold'
                    }
                },
                # 绿色色块 = 流入
                {
                    'type': 'rect',
                    'left': 60,
                    'top': 0,
                    'shape': {'width': 14, 'height': 14},
                    'style': {'fill': '#22c55e', 'stroke': '#16a34a', 'lineWidth': 1}
                },
                {
                    'type': 'text',
                    'left': 80,
                    'top': 0,
                    'style': {
                        'text': '↑ 主力流入',
                        'fontSize': 12,
                        'fontWeight': 'bold',
                        'fill': '#4ade80'
                    }
                },
            ]
        })
    else:
        # 单侧模式
        color = '#22c55e' if is_all_inflow else '#ef4444'
        text_color = '#4ade80' if is_all_inflow else '#f87171'
        direction = '↑ 全部流入' if is_all_inflow else '↓ 全部流出'

        graphics.append({
            'type': 'group',
            'left': 'center',
            'bottom': 5,
            'children': [
                {
                    'type': 'rect',
                    'left': -80,
                    'top': 0,
                    'shape': {'width': 14, 'height': 14},
                    'style': {'fill': color, 'stroke': color, 'lineWidth': 1}
                },
                {
                    'type': 'text',
                    'left': -60,
                    'top': 0,
                    'style': {
                        'text': direction,
                        'fontSize': 12,
                        'fontWeight': 'bold',
                        'fill': text_color
                    }
                },
            ]
        })

    return graphics
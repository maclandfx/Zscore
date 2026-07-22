"""
板块间资金流向分析模块
方案1: 基于TUSHARE个股moneyflow的板块间流向分析
方案2: 基于两日对比的板块轮动转移分析

设计原则：
- 一次API调用获取全市场数据，避免逐只请求
- 向量化计算(pandas merge/groupby)，避免Python循环
- 结果缓存复用，避免重复计算
"""

import pandas as pd
import numpy as np
from typing import Dict, Optional, Tuple
from loguru import logger
from data_fetcher import TushareDataFetcher
from cache_manager import DataCacheManager


# ============================================================
# 方案1: 基于个股moneyflow的板块间流向分析
# ============================================================

def fetch_stock_moneyflow_bulk(trade_date: str, cache_manager: DataCacheManager = None) -> pd.DataFrame:
    """
    批量获取全市场个股资金流向（Tushare API）
    
    注: moneyflow_daily 缓存表不包含 buy_elg_amount 等字段，
    无法用于桑基图计算，因此直接从 API 获取。
    
    Args:
        trade_date: 交易日期 YYYYMMDD
        cache_manager: 未使用（保留接口兼容）
    
    Returns:
        DataFrame: 个股资金流向，含ts_code, trade_date, buy_elg_amount, sell_elg_amount等
    """
    # 直接从TUSHARE API获取（缓存表字段不全）
    try:
        fetcher = TushareDataFetcher()
        df = fetcher.get_moneyflow(trade_date=trade_date)
        if df.empty or len(df) < 100:
            logger.warning(f"TUSHARE返回空数据或数据不足: {trade_date}, 共{len(df) if not df.empty else 0}条")
            return pd.DataFrame()
        
        logger.info(f"TUSHARE获取全市场个股资金流向成功: {trade_date}, 共{len(df)}条")
        
        # 过滤零值数据（buy_elg_amount=0 说明数据不完整）
        before = len(df)
        df = df[df['buy_elg_amount'] != 0].copy()
        filtered = before - len(df)
        if filtered > 0:
            logger.info(f"过滤零值数据: {before} -> {len(df)}条 (移除{filtered}条, {filtered/before*100:.1f}%)")
        
        if len(df) < 100:
            logger.warning(f"过滤后数据不足100条: {len(df)}条")
            return pd.DataFrame()
        
        return df
    except Exception as e:
        logger.error(f"获取个股资金流向失败: {e}")
        return pd.DataFrame()


def get_sector_members(cache_manager: DataCacheManager = None) -> pd.DataFrame:
    """
    获取板块成分股映射（申万行业→个股）
    
    直接使用 sqlite3 读取，绕过 DataCacheManager 的连接管理，
    避免 Streamlit 多线程环境下的数据库锁问题。
    
    Returns:
        DataFrame: sector_code, sector_name, ts_code
    """
    import sqlite3 as _sqlite3
    
    # 确定 db 路径
    db_path = None
    if cache_manager is not None:
        db_path = str(cache_manager.db_path)
    else:
        # 尝试从配置或默认路径找到数据库
        from utils import load_config
        _cfg = load_config()
        _cache_cfg = _cfg.get('cache', {})
        db_path = _cache_cfg.get('path', r'c:\Users\Admin\stock_cache\data\cache\sector_cache.db')
    
    try:
        # 使用 URI 参数：readonly=1 避免创建锁，timeout=10 等待读锁释放
        conn = _sqlite3.connect(f'file:{db_path}?mode=ro&nolock=1', uri=True, timeout=10.0)
        df = pd.read_sql_query(
            "SELECT sector_code, sector_name, ts_code FROM sector_stocks",
            conn
        )
        conn.close()
        if not df.empty:
            logger.info(f"获取板块成分股映射成功: {len(df)}条")
            return df
    except Exception as e:
        logger.warning(f"获取板块成分股映射失败 (URI模式): {e}")
        # Fallback: 普通模式
        try:
            conn = _sqlite3.connect(db_path, timeout=10.0)
            df = pd.read_sql_query(
                "SELECT sector_code, sector_name, ts_code FROM sector_stocks",
                conn
            )
            conn.close()
            if not df.empty:
                logger.info(f"获取板块成分股映射成功(fallback): {len(df)}条")
                return df
        except Exception as e2:
            logger.error(f"获取板块成分股映射失败(fallback): {e2}")
    
    return pd.DataFrame()


def calculate_sector_flow_from_stocks(trade_date: str, cache_manager: DataCacheManager = None) -> pd.DataFrame:
    """
    从个股moneyflow汇总计算板块（申万行业）资金流向
    
    计算逻辑（向量化）：
    1. 获取全市场个股moneyflow（优先缓存，fallback API）
    2. 获取板块成分股映射
    3. merge后按板块groupby汇总
    4. 主力净流入 = (超大单买入+大单买入) - (超大单卖出+大单卖出)
    
    Args:
        trade_date: 交易日期 YYYYMMDD
        cache_manager: 可选，传入可避免重复创建
    
    Returns:
        DataFrame: 板块资金流向，含sector_code, sector_name, main_net, super_net等
    """
    # 获取个股moneyflow（优先缓存）
    stock_flow = fetch_stock_moneyflow_bulk(trade_date, cache_manager=cache_manager)
    if stock_flow.empty:
        return pd.DataFrame()
    
    # 获取板块成分股映射（仅申万行业，排除概念板块）
    members = get_sector_members()
    if members.empty:
        return pd.DataFrame()
    
    # 过滤：仅保留申万一级行业（sector_code 以 881 开头）
    sw_mask = members['sector_code'].str.startswith('881')
    if sw_mask.sum() == 0:
        logger.warning("sector_stocks 中无申万行业(881)数据，使用全部数据")
    else:
        before_count = len(members)
        members = members[sw_mask].copy()
        logger.info(f"过滤为申万行业板块: {before_count} -> {len(members)} 条, {members['sector_name'].nunique()}个板块")
    
    # 向量化计算个股主力净流入（金额单位：万元 → 亿元）
    stock_flow['main_net'] = (
        stock_flow['buy_elg_amount'] + stock_flow['buy_lg_amount'] -
        stock_flow['sell_elg_amount'] - stock_flow['sell_lg_amount']
    ) / 1e4
    stock_flow['super_net'] = (
        stock_flow['buy_elg_amount'] - stock_flow['sell_elg_amount']
    ) / 1e4
    stock_flow['large_net'] = (
        stock_flow['buy_lg_amount'] - stock_flow['sell_lg_amount']
    ) / 1e4
    
    # merge个股和板块映射（向量化）
    merged = members.merge(stock_flow[['ts_code', 'main_net', 'super_net', 'large_net']],
                           on='ts_code', how='inner')
    
    if merged.empty:
        logger.warning("merge后数据为空，可能板块代码格式不匹配")
        return pd.DataFrame()
    
    # 按板块groupby汇总（向量化）
    sector_flow = merged.groupby(['sector_code', 'sector_name']).agg({
        'main_net': 'sum',
        'super_net': 'sum',
        'large_net': 'sum',
        'ts_code': 'count'  # 成分股数量
    }).reset_index()
    sector_flow.rename(columns={'ts_code': 'stock_count'}, inplace=True)
    
    # 计算涨跌幅（用成分股平均）
    # 简化：直接用sw_daily的涨跌幅
    
    logger.info(f"板块资金流向汇总完成: {trade_date}, 共{len(sector_flow)}个板块")
    return sector_flow


def build_sector_transfer_matrix(today_flow: pd.DataFrame,
                                  yesterday_flow: Optional[pd.DataFrame] = None) -> Dict:
    """
    构建板块间资金转移矩阵
    
    模型假设（比例分配法）：
    - 流出板块的资金按比例分配到流入板块
    - 从A流向B的资金 = |A流出| × (B流入 / 总流入)
    
    Args:
        today_flow: 当日板块资金流向DataFrame
        yesterday_flow: 昨日板块资金流向（可选，用于方案2轮动分析）
    
    Returns:
        dict: {
            'outflow_sectors': [...],  # 流出板块列表
            'inflow_sectors': [...],   # 流入板块列表
            'transfer_links': [...],   # 转移连线列表
            'rotation_pairs': [...]    # 轮动配对（需yesterday_flow）
        }
    """
    if today_flow is None or today_flow.empty:
        return {'outflow_sectors': [], 'inflow_sectors': [],
                'transfer_links': [], 'rotation_pairs': []}
    
    today_flow = today_flow.fillna(0)
    
    # 分类流入/流出板块
    out_df = today_flow[today_flow['main_net'] < 0].sort_values('main_net').head(15)
    in_df = today_flow[today_flow['main_net'] > 0].sort_values('main_net', ascending=False).head(15)
    
    total_out = abs(out_df['main_net'].sum()) if not out_df.empty else 0
    total_in = in_df['main_net'].sum() if not in_df.empty else 0
    
    # 构建转移连线（比例分配法）
    transfer_links = []
    if total_out > 0 and total_in > 0:
        for _, out_row in out_df.iterrows():
            out_name = out_row['sector_name']
            out_amount = abs(out_row['main_net'])
            for _, in_row in in_df.iterrows():
                in_name = in_row['sector_name']
                in_amount = in_row['main_net']
                # 比例分配
                value = out_amount * (in_amount / total_in)
                if value > 0.01:  # 最小阈值
                    transfer_links.append({
                        'source': out_name,
                        'target': in_name,
                        'value': round(value, 2),
                        'source_total': round(out_amount, 2),
                        'target_total': round(in_amount, 2)
                    })
    
    # 方案2: 两日轮动分析
    rotation_pairs = []
    if yesterday_flow is not None and not yesterday_flow.empty:
        yesterday_flow = yesterday_flow.fillna(0)
        yest_dict = dict(zip(yesterday_flow['sector_name'], yesterday_flow['main_net']))
        today_dict = dict(zip(today_flow['sector_name'], today_flow['main_net']))
        
        rotated_out = []  # 资金撤离
        rotated_in = []   # 资金涌入
        
        for name in set(list(yest_dict.keys()) + list(today_dict.keys())):
            yf = yest_dict.get(name, 0) or 0
            tf = today_dict.get(name, 0) or 0
            if yf > 0 and tf < 0:
                rotated_out.append({'sector': name, 'yesterday': yf, 'today': tf, 'change': tf - yf})
            elif yf < 0 and tf > 0:
                rotated_in.append({'sector': name, 'yesterday': yf, 'today': tf, 'change': tf - yf})
        
        rotated_out.sort(key=lambda x: x['change'])
        rotated_in.sort(key=lambda x: x['change'], reverse=True)
        
        for i in range(min(len(rotated_out), len(rotated_in), 5)):
            rotation_pairs.append({
                'source': rotated_out[i]['sector'],
                'target': rotated_in[i]['sector'],
                'out_amount': abs(rotated_out[i]['change']),
                'in_amount': rotated_in[i]['change'],
                'type': '轮动转移'
            })
    
    return {
        'outflow_sectors': out_df[['sector_name', 'main_net', 'stock_count']].to_dict('records'),
        'inflow_sectors': in_df[['sector_name', 'main_net', 'stock_count']].to_dict('records'),
        'transfer_links': transfer_links,
        'rotation_pairs': rotation_pairs
    }


def build_transfer_sankey_option(transfer_data: Dict, title: str = "板块间资金转移") -> dict:
    """
    构建板块间资金转移桑基图配置
    
    设计：
    - 左侧：流出板块（红色系）
    - 右侧：流入板块（绿色系）
    - 连线：资金转移路径，宽度=转移金额
    """
    if not transfer_data or not transfer_data.get('transfer_links'):
        return {}
    
    out_sectors = transfer_data['outflow_sectors']
    in_sectors = transfer_data['inflow_sectors']
    links = transfer_data['transfer_links']
    
    if not out_sectors or not in_sectors or not links:
        return {}
    
    # 构建节点
    nodes = []
    node_map = {}
    
    # 流出板块节点（左侧）
    for s in out_sectors:
        name = f"↓ {s['sector_name']}\n{abs(s['main_net']):.1f}亿"
        node_map[s['sector_name']] = len(nodes)
        nodes.append({'name': name, 'itemStyle': {'color': '#e74c3c'}})
    
    # 流入板块节点（右侧）
    for s in in_sectors:
        name = f"↑ {s['sector_name']}\n{s['main_net']:.1f}亿"
        node_map[s['sector_name'] + '_in'] = len(nodes)
        nodes.append({'name': name, 'itemStyle': {'color': '#2ecc71'}})
    
    # 构建连线
    sankey_links = []
    for link in links:
        source_idx = node_map.get(link['source'])
        target_idx = node_map.get(link['target'] + '_in')
        if source_idx is not None and target_idx is not None:
            sankey_links.append({
                'source': nodes[source_idx]['name'],
                'target': nodes[target_idx]['name'],
                'value': link['value']
            })
    
    if not sankey_links:
        return {}
    
    return {
        'title': {
            'text': title,
            'subtext': f'↓ 流出板块 → → → ↑ 流入板块 | 基于个股moneyflow汇总',
            'left': 'center',
            'textStyle': {'fontSize': 16}
        },
        'tooltip': {
            'trigger': 'item',
            'formatter': lambda params: f"{params.name}: {params.value:.2f}亿" if hasattr(params, 'value') else params.name
        },
        'series': [{
            'type': 'sankey',
            'layout': 'none',
            'top': 60,
            'bottom': 30,
            'left': 50,
            'right': 50,
            'nodeWidth': 25,
            'nodeGap': 12,
            'layoutIterations': 32,
            'data': nodes,
            'links': sankey_links,
            'lineStyle': {
                'color': 'gradient',
                'curveness': 0.5,
                'opacity': 0.3
            },
            'emphasis': {'focus': 'adjacency'},
            'label': {
                'fontSize': 11,
                'fontWeight': 'bold',
                'formatter': '{b}'
            }
        }]
    }


def build_rotation_sankey_option(rotation_pairs: list, title: str = "板块轮动转移") -> dict:
    """
    构建板块轮动转移桑基图（方案2）
    """
    if not rotation_pairs:
        return {}
    
    nodes = []
    node_map = {}
    links = []
    
    for pair in rotation_pairs:
        source_name = f"撤离: {pair['source']}"
        target_name = f"涌入: {pair['target']}"
        
        if source_name not in node_map:
            node_map[source_name] = len(nodes)
            nodes.append({'name': source_name, 'itemStyle': {'color': '#e74c3c'}})
        
        if target_name not in node_map:
            node_map[target_name] = len(nodes)
            nodes.append({'name': target_name, 'itemStyle': {'color': '#2ecc71'}})
        
        links.append({
            'source': source_name,
            'target': target_name,
            'value': round((pair['out_amount'] + pair['in_amount']) / 2, 2)
        })
    
    return {
        'title': {
            'text': title,
            'subtext': '昨日流入→今日流出 = 资金撤离 | 昨日流出→今日流入 = 资金涌入',
            'left': 'center',
            'textStyle': {'fontSize': 16}
        },
        'series': [{
            'type': 'sankey',
            'layout': 'none',
            'top': 60,
            'bottom': 30,
            'left': 50,
            'right': 50,
            'nodeWidth': 25,
            'nodeGap': 12,
            'data': nodes,
            'links': links,
            'lineStyle': {
                'color': 'gradient',
                'curveness': 0.5,
                'opacity': 0.4
            },
            'label': {
                'fontSize': 11,
                'fontWeight': 'bold'
            }
        }]
    }

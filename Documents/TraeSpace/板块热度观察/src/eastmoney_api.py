"""
东财 push2 API 封装
获取板块资金流向、行业排名等数据
零鉴权、不封IP、实时数据

API文档: https://push2.eastmoney.com/api/qt/clist/get
"""

import requests
import pandas as pd
from typing import Literal
from loguru import logger
import time

import sys
from pathlib import Path
_src = Path(__file__).parent
if str(_src) not in sys.path:
    sys.path.insert(0, str(_src))
from utils import get_env_key

# 东财 push2 基础配置
EASTMONEY_PUSH2_URL = "https://push2.eastmoney.com/api/qt/clist/get"
EASTMONEY_UT = get_env_key('EASTMONEY_UT', 'b2884a393a59ad64002292a3e90d46a5')

# f字段到中文含义的映射
FIELD_MAP = {
    'f12': 'sector_code',
    'f14': 'sector_name',
    'f2':  'latest_price',
    'f3':  'pct_chg',
    'f5':  'volume',
    'f6':  'amount',
    'f8':  'turnover_rate',
    'f20': 'total_mv',
    'f21': 'float_mv',
    'f62': 'main_net',
    'f184': 'main_net_pct',
    'f66': 'super_net',
    'f69': 'super_net_pct',
    'f72': 'large_net',
    'f75': 'large_net_pct',
    'f78': 'medium_net',
    'f81': 'medium_net_pct',
    'f84': 'small_net',
    'f87': 'small_net_pct',
    'f104': 'rise_count',
    'f105': 'fall_count',
    'f128': 'leading_stock',
    'f134': 'stock_count',
}

# 默认请求字段
DEFAULT_FIELDS = [
    'f12', 'f14', 'f2', 'f3', 'f5', 'f6', 'f8',
    'f62', 'f184', 'f66', 'f69', 'f72', 'f75',
    'f78', 'f81', 'f84', 'f87',
    'f104', 'f105', 'f128', 'f134'
]

# 创建无代理的session（带重试和连接池）
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

_session = requests.Session()
_session.trust_env = False

# 配置重试策略：连接断开时自动重试3次
_retry_strategy = Retry(
    total=3,
    backoff_factor=0.5,
    status_forcelist=[500, 502, 503, 504],
    allowed_methods=["GET", "POST"],
    raise_on_status=False,
)
_adapter = HTTPAdapter(max_retries=_retry_strategy, pool_connections=4, pool_maxsize=8)
_session.mount("https://", _adapter)
_session.mount("http://", _adapter)


def fetch_eastmoney_sector_flow(
    sector_type: Literal['industry', 'concept'] = 'industry',
    sort_by: str = 'f62',
    top_n: int = 100,
) -> pd.DataFrame:
    """
    从东财 push2 获取板块资金流向数据

    关键修复：同时获取净流入（po=1）和净流出（po=0）的板块，
    确保数据包含正负值，桑基图才能正常绘制。

    Args:
        sector_type: 'industry' = 行业板块, 'concept' = 概念板块
        sort_by: 排序字段，默认 f62 = 主力净流入
        top_n: 返回前N条（每个方向）

    Returns:
        DataFrame，列名与现有系统兼容
    """
    fs = 'm:90+t:2' if sector_type == 'industry' else 'm:90+t:3'
    fields_str = ','.join(DEFAULT_FIELDS)

    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
        'Referer': 'https://data.eastmoney.com/bkzj/',
    }

    all_dfs = []

    # 同时获取两个方向：po=1（净流入，降序）和 po=0（净流出，升序即负值在前）
    for po in [1, 0]:
        params = {
            'fid': sort_by,
            'po': po,
            'pz': top_n,
            'pn': 1,
            'np': 1,
            'fltt': 2,
            'invt': 2,
            'ut': EASTMONEY_UT,
            'fs': fs,
            'fields': fields_str,
            '_': int(time.time() * 1000) + po,  # 避免缓存
        }

        try:
            resp = _session.get(
                EASTMONEY_PUSH2_URL,
                params=params,
                headers=headers,
                timeout=15
            )
            resp.raise_for_status()
            data = resp.json()

            if data.get('rc') != 0:
                logger.warning(f"东财API返回错误 (po={po}): {data.get('msg', 'unknown')}")
                continue

            diff_list = data.get('data', {}).get('diff', [])
            if not diff_list:
                logger.warning(f"东财API返回空数据 (po={po})")
                continue

            df = pd.DataFrame(diff_list)

            # 重命名列为系统兼容格式
            rename_map = {k: v for k, v in FIELD_MAP.items() if k in df.columns}
            df = df.rename(columns=rename_map)

            # 数值转换：资金相关字段从元转为亿元
            money_cols = ['main_net', 'super_net', 'large_net', 'medium_net', 'small_net',
                          'amount', 'total_mv', 'float_mv']
            for col in money_cols:
                if col in df.columns:
                    df[col] = pd.to_numeric(df[col], errors='coerce') / 1e8

            # 百分比字段
            pct_cols = ['pct_chg', 'main_net_pct', 'super_net_pct', 'large_net_pct',
                        'medium_net_pct', 'small_net_pct', 'turnover_rate']
            for col in pct_cols:
                if col in df.columns:
                    df[col] = pd.to_numeric(df[col], errors='coerce')

            all_dfs.append(df)
            logger.info(f"东财 push2 获取{sector_type}板块资金流向 (po={po}) 成功，共{len(df)}条")

        except Exception as e:
            logger.warning(f"东财 push2 请求失败 (po={po}): {e}")
            continue

    if not all_dfs:
        return pd.DataFrame()

    # 合并两个方向的数据，去重
    combined = pd.concat(all_dfs, ignore_index=True)
    if 'sector_code' in combined.columns:
        combined = combined.drop_duplicates(subset=['sector_code'], keep='first')

    # 添加源标识
    combined['source'] = 'eastmoney_push2'
    combined['sector_type'] = sector_type

    logger.info(f"东财 push2 获取{sector_type}板块资金流向合并完成，共{len(combined)}条")
    return combined


def fetch_sector_ranking(
    rank_by: Literal['pct_chg', 'amount', 'turnover_rate', 'main_net'] = 'pct_chg',
    sector_type: Literal['industry', 'concept'] = 'industry',
    top_n: int = 50,
    ascending: bool = False,
) -> pd.DataFrame:
    """
    获取板块排名数据

    Args:
        rank_by: 排名依据 (pct_chg/amount/turnover_rate/main_net)
        sector_type: 板块类型
        top_n: 返回数量
        ascending: 是否升序
    """
    sort_field_map = {
        'pct_chg': 'f3',
        'amount': 'f6',
        'turnover_rate': 'f8',
        'main_net': 'f62',
    }

    fid = sort_field_map.get(rank_by, 'f3')
    po = 0 if ascending else 1
    fs = 'm:90+t:2' if sector_type == 'industry' else 'm:90+t:3'

    fields = 'f12,f14,f2,f3,f5,f6,f8,f20,f21,f62,f104,f105,f128,f134'

    params = {
        'fid': fid,
        'po': po,
        'pz': top_n,
        'pn': 1,
        'np': 1,
        'fltt': 2,
        'invt': 2,
        'ut': EASTMONEY_UT,
        'fs': fs,
        'fields': fields,
        '_': int(time.time() * 1000),
    }

    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
        'Referer': 'https://quote.eastmoney.com/center/gridlist.html',
    }

    try:
        resp = _session.get(
            EASTMONEY_PUSH2_URL,
            params=params,
            headers=headers,
            timeout=15
        )
        resp.raise_for_status()
        data = resp.json()

        diff_list = data.get('data', {}).get('diff', [])
        if not diff_list:
            return pd.DataFrame()

        df = pd.DataFrame(diff_list)

        field_map = {
            'f12': 'sector_code',
            'f14': 'sector_name',
            'f2':  'latest_price',
            'f3':  'pct_chg',
            'f5':  'volume',
            'f6':  'amount',
            'f8':  'turnover_rate',
            'f20': 'total_mv',
            'f21': 'float_mv',
            'f62': 'main_net',
            'f104': 'rise_count',
            'f105': 'fall_count',
            'f128': 'leading_stock',
            'f134': 'stock_count',
        }
        df = df.rename(columns={k: v for k, v in field_map.items() if k in df.columns})

        for col in ['amount', 'total_mv', 'float_mv', 'main_net']:
            if col in df.columns:
                df[col] = pd.to_numeric(df[col], errors='coerce') / 1e8

        for col in ['pct_chg', 'turnover_rate', 'latest_price', 'volume']:
            if col in df.columns:
                df[col] = pd.to_numeric(df[col], errors='coerce')

        df['rank_by'] = rank_by
        df['sector_type'] = sector_type

        return df

    except Exception as e:
        logger.error(f"获取板块排名失败: {e}")
        return pd.DataFrame()


def fetch_sector_flow_for_display(sector_type: str = 'industry') -> pd.DataFrame:
    """
    获取板块资金流向数据（用于直接展示，兼容现有系统格式）

    返回列: ts_code, sector_name, pct_chg, main_net, super_net, large_net,
            medium_net, small_net, stock_count, price
    """
    df = fetch_eastmoney_sector_flow(sector_type=sector_type, top_n=200)

    if df.empty:
        return pd.DataFrame()

    # 列名映射到系统兼容格式
    col_map = {
        'sector_code': 'ts_code',
        'latest_price': 'price',
    }
    df = df.rename(columns={k: v for k, v in col_map.items() if k in df.columns})

    if 'ts_code' not in df.columns and 'sector_code' in df.columns:
        df['ts_code'] = df['sector_code']

    if 'stock_count' not in df.columns:
        df['stock_count'] = 0

    return df


def get_top_sectors(sector_type: str = 'industry', top_n: int = 10) -> dict:
    """
    获取多维度的热门板块排名

    Returns:
        {pct_chg_top, pct_chg_bottom, amount_top, main_net_top, main_net_bottom}
    """
    result = {}

    result['pct_chg_top'] = fetch_sector_ranking(
        rank_by='pct_chg', sector_type=sector_type, top_n=top_n, ascending=False
    )
    result['pct_chg_bottom'] = fetch_sector_ranking(
        rank_by='pct_chg', sector_type=sector_type, top_n=top_n, ascending=True
    )
    result['amount_top'] = fetch_sector_ranking(
        rank_by='amount', sector_type=sector_type, top_n=top_n, ascending=False
    )
    result['main_net_top'] = fetch_sector_ranking(
        rank_by='main_net', sector_type=sector_type, top_n=top_n, ascending=False
    )
    result['main_net_bottom'] = fetch_sector_ranking(
        rank_by='main_net', sector_type=sector_type, top_n=top_n, ascending=True
    )

    return result

"""
腾讯财经 API 封装
获取实时行情（PE/PB/市值/换手率/涨跌停价）
零鉴权、不封IP、实时数据

API文档: http://qt.gtimg.cn/q={codes}
"""

import requests
import pandas as pd
import re
from typing import List, Union
from loguru import logger
from datetime import datetime

TENCENT_QT_URL = "http://qt.gtimg.cn/q="

# 字段下标映射
TENCENT_FIELD_MAP = {
    0:  'market_flag',
    1:  'stock_name',
    2:  'stock_code',
    3:  'price',
    4:  'pre_close',
    5:  'open',
    6:  'volume',
    7:  'outer_disc',
    8:  'inner_disc',
    30: 'update_time',
    31: 'change',
    32: 'pct_chg',
    33: 'high',
    34: 'low',
    36: 'volume_dup',
    37: 'amount',
    38: 'turnover_rate',
    39: 'pe_ttm',
    44: 'float_mv',
    45: 'total_mv',
    46: 'pb',
    47: 'limit_up',
    48: 'limit_down',
}

# 创建无代理的session（带重试和连接池）
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

_session = requests.Session()
_session.trust_env = False

_retry_strategy = Retry(
    total=3,
    backoff_factor=0.5,
    status_forcelist=[500, 502, 503, 504],
    allowed_methods=["GET"],
    raise_on_status=False,
)
_adapter = HTTPAdapter(max_retries=_retry_strategy, pool_connections=4, pool_maxsize=8)
_session.mount("https://", _adapter)
_session.mount("http://", _adapter)


def _parse_tencent_response(raw_text: str) -> List[dict]:
    """解析腾讯财经返回的原始文本"""
    results = []
    pattern = r'v_([a-zA-Z0-9]+)="([^"]+)";'
    matches = re.findall(pattern, raw_text)

    for code_key, data_str in matches:
        fields = data_str.split('~')

        record = {}
        for idx, field_name in TENCENT_FIELD_MAP.items():
            if idx < len(fields):
                val = fields[idx]
                if field_name in ['price', 'pre_close', 'open', 'change', 'pct_chg',
                                  'high', 'low', 'amount', 'turnover_rate', 'pe_ttm',
                                  'float_mv', 'total_mv', 'pb', 'limit_up', 'limit_down',
                                  'volume']:
                    try:
                        val = float(val) if val else None
                    except (ValueError, TypeError):
                        val = None
                record[field_name] = val

        # 从 code_key 提取市场前缀
        if code_key.startswith('sh'):
            record['market'] = 'SH'
            record['ts_code'] = code_key[2:] + '.SH'
        elif code_key.startswith('sz'):
            record['market'] = 'SZ'
            record['ts_code'] = code_key[2:] + '.SZ'
        elif code_key.startswith('bj'):
            record['market'] = 'BJ'
            record['ts_code'] = code_key[2:] + '.BJ'
        else:
            record['market'] = 'UNKNOWN'
            record['ts_code'] = code_key

        results.append(record)

    return results


def _format_code(code: str) -> str:
    """将6位代码转为腾讯格式（sh/sz前缀）"""
    code = str(code).strip()
    code = code.replace('.SH', '').replace('.SZ', '').replace('.BJ', '')
    if code.startswith('6') or code.startswith('9'):
        return f'sh{code}'
    elif code.startswith('8') or code.startswith('4'):
        return f'bj{code}'
    else:
        return f'sz{code}'


def fetch_tencent_realtime(
    codes: Union[str, List[str]],
    batch_size: int = 100,
) -> pd.DataFrame:
    """
    获取腾讯财经实时行情数据

    Args:
        codes: 股票代码或代码列表，支持多种格式
        batch_size: 每批请求数量

    Returns:
        DataFrame，包含 PE/PB/市值/换手率 等字段
    """
    if isinstance(codes, str):
        codes = [codes]

    formatted_codes = [_format_code(c) for c in codes]

    all_results = []

    for i in range(0, len(formatted_codes), batch_size):
        batch = formatted_codes[i:i + batch_size]
        url = TENCENT_QT_URL + ','.join(batch)

        try:
            resp = _session.get(url, timeout=10)
            resp.raise_for_status()
            resp.encoding = 'gbk'
            raw = resp.text

            batch_results = _parse_tencent_response(raw)
            all_results.extend(batch_results)

        except Exception as e:
            logger.error(f"腾讯行情请求失败 (batch {i}): {e}")
            continue

    if not all_results:
        return pd.DataFrame()

    df = pd.DataFrame(all_results)

    core_cols = ['ts_code', 'stock_name', 'price', 'pct_chg', 'turnover_rate',
                 'pe_ttm', 'pb', 'float_mv', 'total_mv', 'amount', 'volume',
                 'limit_up', 'limit_down', 'update_time']
    available_cols = [c for c in core_cols if c in df.columns]
    df = df[available_cols]

    logger.info(f"腾讯行情获取成功，共{len(df)}只股票")
    return df


def fetch_tencent_valuation(stock_codes: List[str]) -> pd.DataFrame:
    """
    获取一批股票的估值指标（兼容 Tushare daily_basic 格式）

    Args:
        stock_codes: 股票代码列表（6位数字格式）

    Returns:
        DataFrame，列: ts_code, name, close, turnover_rate, pe_ttm, pb,
                     circ_mv, total_mv, trade_date
    """
    df = fetch_tencent_realtime(stock_codes)

    if df.empty:
        return pd.DataFrame()

    rename_map = {
        'stock_name': 'name',
        'price': 'close',
        'float_mv': 'circ_mv',
    }
    df = df.rename(columns={k: v for k, v in rename_map.items() if k in df.columns})
    df['trade_date'] = datetime.now().strftime('%Y%m%d')

    return df


def fetch_index_realtime(index_codes: List[str]) -> pd.DataFrame:
    """
    获取指数实时行情

    Args:
        index_codes: 指数代码列表，如 ['000001', '000300', '399006']

    Returns:
        DataFrame
    """
    return fetch_tencent_realtime(index_codes)

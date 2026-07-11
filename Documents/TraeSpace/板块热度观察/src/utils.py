"""
工具函数模块
包含配置加载、日志设置、日期处理等通用功能
"""

import os
import yaml
import time
from pathlib import Path
from loguru import logger
from datetime import datetime, timedelta
import pandas as pd
from functools import lru_cache


# 项目根目录
PROJECT_ROOT = Path(__file__).parent.parent.absolute()


@lru_cache(maxsize=1)
def load_config(config_file: str = None) -> dict:
    """
    加载配置文件（带缓存，避免重复读取文件）
    
    Args:
        config_file: 配置文件路径，默认使用项目config目录下的config.yaml
    
    Returns:
        配置字典
    """
    if config_file is None:
        config_file = PROJECT_ROOT / "config" / "config.yaml"
    
    with open(config_file, 'r', encoding='utf-8') as f:
        config = yaml.safe_load(f)
    
    return config


@lru_cache(maxsize=1)
def load_sectors_config(sectors_file: str = None) -> dict:
    """
    加载板块配置文件（带缓存，避免重复读取文件）
    
    Args:
        sectors_file: 板块配置文件路径
    
    Returns:
        板块配置字典
    """
    if sectors_file is None:
        sectors_file = PROJECT_ROOT / "config" / "sectors.yaml"
    
    with open(sectors_file, 'r', encoding='utf-8') as f:
        sectors = yaml.safe_load(f)
    
    return sectors


def setup_logger(config: dict = None):
    """
    设置日志
    
    Args:
        config: 配置字典
    """
    if config is None:
        config = load_config()
    
    log_config = config.get('logging', {})
    log_file = PROJECT_ROOT / log_config.get('file', 'logs/scheduler.log')
    
    # 确保日志目录存在
    log_file.parent.mkdir(parents=True, exist_ok=True)
    
    # 移除默认处理器
    logger.remove()
    
    # 添加文件处理器
    logger.add(
        str(log_file),
        level=log_config.get('level', 'INFO'),
        format=log_config.get('format', '{time:YYYY-MM-DD HH:mm:ss} | {level} | {message}'),
        rotation=log_config.get('rotation', '10 MB'),
        retention=log_config.get('retention', '30 days'),
        encoding='utf-8'
    )
    
    # 添加控制台处理器
    logger.add(
        lambda msg: print(msg, end=''),
        level='INFO',
        format='{time:YYYY-MM-DD HH:mm:ss} | {level} | {message}'
    )
    
    return logger


def get_trade_dates(start_date: str, end_date: str) -> list:
    """
    获取交易日列表（简化版，仅排除周末）
    
    Args:
        start_date: 开始日期 YYYY-MM-DD 或 YYYYMMDD
        end_date: 结束日期
    
    Returns:
        交易日列表
    """
    # 统一日期格式
    if '-' not in start_date:
        start_date = pd.to_datetime(start_date, format='%Y%m%d').strftime('%Y-%m-%d')
    if '-' not in end_date:
        end_date = pd.to_datetime(end_date, format='%Y%m%d').strftime('%Y-%m-%d')
    
    # 生成日期范围，排除周末
    dates = pd.date_range(start=start_date, end=end_date, freq='B')  # B=工作日
    return [d.strftime('%Y%m%d') for d in dates]


def get_latest_trade_date() -> str:
    """
    获取最近的交易日
    
    Returns:
        最近交易日 YYYYMMDD格式
    """
    today = datetime.now()
    
    # 如果是周末，回退到周五
    if today.weekday() == 5:  # Saturday
        today = today - timedelta(days=1)
    elif today.weekday() == 6:  # Sunday
        today = today - timedelta(days=2)
    
    # 如果当前时间小于15:00，可能当天数据还未更新，使用前一天
    if today.hour < 15:
        today = today - timedelta(days=1)
        # 再次检查是否为周末
        if today.weekday() == 5:
            today = today - timedelta(days=1)
        elif today.weekday() == 6:
            today = today - timedelta(days=2)
    
    return today.strftime('%Y%m%d')


def _get_last_trade_date() -> str:
    """获取上一个交易日（简化版：周一至周五为交易日，节假日忽略）

    逻辑：
    - 周六 → 周五
    - 周日 → 周五
    - 周一且未收盘(<15:00) → 上周五
    - 工作日未收盘 → 昨天（跳过周末）
    - 已收盘 → 今天
    """
    now = datetime.now()
    today = now.date()

    if today.weekday() == 5:  # Saturday
        last = today - timedelta(days=1)
    elif today.weekday() == 6:  # Sunday
        last = today - timedelta(days=2)
    elif today.weekday() == 0 and now.hour < 15:
        last = today - timedelta(days=3)
    elif now.hour < 15:
        last = today - timedelta(days=1)
        while last.weekday() >= 5:
            last -= timedelta(days=1)
    else:
        last = today

    return last.strftime('%Y%m%d')


def format_date(date_str: str, format_type: str = 'standard') -> str:
    """
    格式化日期
    
    Args:
        date_str: 输入日期字符串
        format_type: 输出格式类型
            - 'standard': YYYY-MM-DD
            - 'compact': YYYYMMDD
            - 'tushare': YYYYMMDD
    
    Returns:
        格式化后的日期字符串
    """
    # 解析输入日期
    if '-' in date_str:
        dt = pd.to_datetime(date_str, format='%Y-%m-%d')
    else:
        dt = pd.to_datetime(date_str, format='%Y%m%d')
    
    # 输出格式
    if format_type in ['compact', 'tushare']:
        return dt.strftime('%Y%m%d')
    else:
        return dt.strftime('%Y-%m-%d')


def save_data(df: pd.DataFrame, filename: str, data_type: str = 'processed'):
    """
    保存数据到本地
    
    Args:
        df: 数据框
        filename: 文件名
        data_type: 数据类型 'raw', 'processed', 'history'
    """
    data_dir = PROJECT_ROOT / "data" / data_type
    data_dir.mkdir(parents=True, exist_ok=True)
    
    filepath = data_dir / filename
    
    if filename.endswith('.csv'):
        df.to_csv(filepath, index=False, encoding='utf-8-sig')
    elif filename.endswith('.xlsx'):
        df.to_excel(filepath, index=False)
    else:
        df.to_csv(filepath.with_suffix('.csv'), index=False, encoding='utf-8-sig')
    
    logger.info(f"数据已保存: {filepath}")


def load_local_data(filename: str, data_type: str = 'processed') -> pd.DataFrame:
    """
    加载本地数据
    
    Args:
        filename: 文件名
        data_type: 数据类型
    
    Returns:
        数据框
    """
    data_dir = PROJECT_ROOT / "data" / data_type
    filepath = data_dir / filename
    
    if not filepath.exists():
        return None
    
    if filename.endswith('.csv'):
        return pd.read_csv(filepath, encoding='utf-8-sig')
    elif filename.endswith('.xlsx'):
        return pd.read_excel(filepath)
    else:
        csv_path = filepath.with_suffix('.csv')
        if csv_path.exists():
            return pd.read_csv(csv_path, encoding='utf-8-sig')
        return None


def rate_limit_delay(interval: float = 0.1):
    """
    API调用限流延迟
    
    Args:
        interval: 延迟秒数
    """
    time.sleep(interval)


def safe_divide(a, b, fillna: float = 0.0):
    """
    安全除法，避免除零错误
    
    Args:
        a: 被除数
        b: 除数
        fillna: 除零时的填充值
    
    Returns:
        除法结果
    """
    try:
        if b == 0 or pd.isna(b):
            return fillna
        return a / b
    except:
        return fillna


def calculate_pct_change(current: float, previous: float) -> float:
    """
    计算涨跌幅
    
    Args:
        current: 当前值
        previous: 前值
    
    Returns:
        涨跌幅百分比
    """
    return safe_divide(current - previous, previous) * 100


# Tushare 各接口返回的列名不一致，统一映射
_TUSHARE_COL_ALIASES = {
    'pct_change': 'pct_chg',
    'change_act': 'net_mf_amount',
    'buy_elg_amount': 'super_net',
    'buy_lg_amount': 'large_net',
    'buy_md_amount': 'medium_net',
    'buy_sm_amount': 'small_net',
}


def normalize_columns(df: pd.DataFrame) -> pd.DataFrame:
    """统一 Tushare 列名到系统标准名（原地修改并返回 df）

    覆盖场景：Tushare sw_daily 返回 pct_change 而非 pct_chg 等。
    """
    for old, new in _TUSHARE_COL_ALIASES.items():
        if old in df.columns and new not in df.columns:
            df = df.rename(columns={old: new})
    return df


def get_env_key(key: str, default: str = '') -> str:
    """从环境变量或 config.yaml 读取密钥

    优先级: 环境变量 > config.yaml > default

    Args:
        key: 环境变量名（如 BIYING_LICENCE, EASTMONEY_UT, TUSHARE_TOKEN）
        default: 找不到时的回退值
    """
    # 1. 环境变量
    val = os.environ.get(key, '')
    if val:
        return val

    # 2. config.yaml 按显式路径映射
    _CONFIG_PATH_MAP = {
        'TUSHARE_TOKEN': ('api', 'tushare', 'token'),
        'BIYING_LICENCE': ('api', 'biying', 'licence'),
        'EASTMONEY_UT': ('api', 'eastmoney', 'ut'),
    }
    try:
        cfg = load_config()
        path = _CONFIG_PATH_MAP.get(key)
        if path:
            node = cfg
            for p in path:
                node = node.get(p, {})
            result = node if isinstance(node, str) else ''
            if result:
                return result
    except Exception:
        pass

    return default
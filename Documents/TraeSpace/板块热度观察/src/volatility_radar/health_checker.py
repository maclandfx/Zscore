"""
波动率数据新鲜度检查 (health_checker)

直接查 SQLite 数据库（不依赖 cache_metadata.json），避免元数据不一致问题。
检查波动率雷达相关数据表的最新日期是否满足新鲜度要求。

检查项:
  - opt_daily_cache:  期权日线行情 (yellow≤1天, red>2天)
  - shibor_cache:    Shibor利率    (yellow≤2天, red>4天)
  - vix_daily_cache:  VIX/VXN数据  (yellow≤2天, red>4天)
  - etf_daily_cache:  ETF现货日线  (yellow≤1天, red>2天)
"""

from datetime import datetime
from loguru import logger

# 新鲜度检查配置
FRESHNESS_CONFIG = {
    'opt_daily_cache': {'yellow_days': 1, 'red_days': 2, 'date_col': 'trade_date'},
    'shibor_cache': {'yellow_days': 2, 'red_days': 4, 'date_col': 'date'},
    'vix_daily_cache': {'yellow_days': 2, 'red_days': 4, 'date_col': 'trade_date'},
    'etf_daily_cache': {'yellow_days': 1, 'red_days': 2, 'date_col': 'trade_date'},
}


def check_volatility_freshness(cache_manager, target_date: str) -> list:
    """
    检查波动率相关数据的新鲜度。

    直接查 SQLite，不依赖 cache_metadata.json。

    Args:
        cache_manager: DataCacheManager 实例（需有 _get_connection 方法）
        target_date: 目标交易日，格式 'YYYYMMDD'

    Returns:
        list[dict]: 每个表的检查结果
        [
            {'table': 'opt_daily_cache', 'latest_date': '20260710', 'status': 'green'},
            ...
        ]
    """
    target_dt = datetime.strptime(target_date, '%Y%m%d')
    result = []

    for table, config in FRESHNESS_CONFIG.items():
        try:
            with cache_manager._get_connection() as conn:
                cursor = conn.cursor()
                date_col = config['date_col']
                cursor.execute(f"SELECT MAX({date_col}) FROM {table}")
                row = cursor.fetchone()
                latest = row[0] if row else None

            if latest is None:
                result.append({
                    'table': table,
                    'latest_date': None,
                    'status': 'red',
                    'error': '表为空或不存在',
                })
                continue

            latest_str = str(latest)
            latest_dt = datetime.strptime(latest_str, '%Y%m%d')
            diff = (target_dt - latest_dt).days

            if diff <= 0:
                status = 'green'
            elif diff <= config['yellow_days']:
                status = 'yellow'
            else:
                status = 'red'

            result.append({
                'table': table,
                'latest_date': latest_str,
                'status': status,
            })

        except Exception as e:
            logger.error(f"检查 {table} 新鲜度失败: {e}")
            result.append({
                'table': table,
                'latest_date': None,
                'status': 'red',
                'error': str(e),
            })

    return result


def get_overall_status(freshness_result: list) -> str:
    """
    根据各项检查结果返回整体状态。

    Returns:
        'green' / 'yellow' / 'red'
    """
    if not freshness_result:
        return 'red'

    statuses = [item.get('status', 'red') for item in freshness_result]

    if all(s == 'green' for s in statuses):
        return 'green'
    elif any(s == 'red' for s in statuses):
        return 'red'
    else:
        return 'yellow'

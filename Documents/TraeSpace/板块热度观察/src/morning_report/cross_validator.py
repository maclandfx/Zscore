"""多体系交叉验证模块 (B5)"""

import sys
from pathlib import Path
from datetime import datetime, timedelta
from typing import Dict, Optional
from loguru import logger
import pandas as pd

project_root = Path(__file__).parent.parent.parent.absolute()
src_path = project_root / 'src'
if str(src_path) not in sys.path:
    sys.path.insert(0, str(src_path))

from utils import load_config


class CrossValidator:
    """多体系交叉验证器"""

    def __init__(self, config: dict = None):
        self.config = config or load_config()

    def validate(self, target_date: str = None) -> dict:
        """
        执行交叉验证

        Returns:
            {
                'northbound': {...},  # 5.1 北向资金
                'margin': {...},      # 5.2 融资融券
                'limit_up': {...},    # 5.3 涨停板
                'matrix': DataFrame,  # 验证矩阵
            }
        """
        if target_date is None:
            target_date = self._get_last_trade_date()

        logger.info(f"交叉验证: target_date={target_date}")

        northbound = self._check_northbound(target_date)
        margin = self._check_margin(target_date)
        limit_up = self._check_limit_up(target_date)

        matrix = self._build_matrix(northbound, margin, limit_up)

        return {
            'northbound': northbound,
            'margin': margin,
            'limit_up': limit_up,
            'matrix': matrix,
        }

    def _get_last_trade_date(self) -> str:
        today = datetime.now()
        weekday = today.weekday()
        if weekday == 0:
            delta = 3
        elif weekday == 6:
            delta = 2
        else:
            delta = 1
        return (today - pd.Timedelta(days=delta)).strftime('%Y%m%d')

    def _check_northbound(self, target_date: str) -> dict:
        """5.1: 北向资金验证"""
        result = {'available': False, 'value': None, 'direction': 'unknown', 'message': ''}

        try:
            import tushare as ts
            token = self._get_tushare_token()
            if token:
                pro = ts.pro_api(token)
                df = pro.moneyflow_hsgt(trade_date=target_date)
                if not df.empty and 'north_money' in df.columns:
                    # Tushare 返回 north_money 单位是万元，转换为亿元
                    val_wan = float(df['north_money'].iloc[0])
                    val = val_wan / 10000
                    result['available'] = True
                    result['value'] = val
                    if val > 50:
                        result['direction'] = 'bullish'
                        result['message'] = f"净流入{val:.1f}亿，偏多"
                    elif val < -50:
                        result['direction'] = 'bearish'
                        result['message'] = f"净流出{abs(val):.1f}亿，偏空"
                    else:
                        result['direction'] = 'neutral'
                        result['message'] = f"净{'流入' if val > 0 else '流出'}{abs(val):.1f}亿，中性"
                    return result
        except Exception as e:
            logger.warning(f"Tushare API北向资金获取失败: {e}")

        result['message'] = "数据不可用"
        return result

    def _check_margin(self, target_date: str) -> dict:
        """5.2: 融资融券验证"""
        result = {'available': False, 'trend': 'unknown', 'message': ''}

        try:
            import tushare as ts
            token = self._get_tushare_token()
            if token:
                pro = ts.pro_api(token)
                df = pro.margin(trade_date=target_date)
                if not df.empty:
                    result['available'] = True
                    result['message'] = "融资融券数据已获取（详细趋势分析需多日数据）"
                    result['trend'] = 'neutral'
                    return result
        except Exception as e:
            logger.warning(f"融资融券获取失败: {e}")

        result['message'] = "数据不可用"
        return result

    def _check_limit_up(self, target_date: str) -> dict:
        """5.3: 涨停板情绪验证"""
        result = {'available': False, 'sectors': [], 'count': 0, 'message': ''}

        try:
            import tushare as ts
            token = self._get_tushare_token()
            if token:
                pro = ts.pro_api(token)
                df = pro.limit_list_d(trade_date=target_date)
                if not df.empty:
                    result['available'] = True
                    result['count'] = len(df)
                    result['message'] = f"当日{len(df)}只个股涨停"
                    return result
        except Exception as e:
            logger.warning(f"涨停数据获取失败: {e}")

        result['message'] = "数据不可用"
        return result

    def _build_matrix(self, northbound: dict, margin: dict, limit_up: dict) -> pd.DataFrame:
        """构建验证矩阵表"""
        rows = []

        nb = northbound
        rows.append({
            '维度': '北向资金',
            '结果': nb.get('message', '数据不可用'),
            '方向': nb.get('direction', 'unknown'),
            '可用': nb.get('available', False),
        })

        mg = margin
        rows.append({
            '维度': '融资融券',
            '结果': mg.get('message', '数据不可用'),
            '方向': mg.get('trend', 'unknown'),
            '可用': mg.get('available', False),
        })

        lu = limit_up
        rows.append({
            '维度': '涨停情绪',
            '结果': lu.get('message', '数据不可用'),
            '方向': 'bullish' if lu.get('count', 0) > 50 else 'neutral',
            '可用': lu.get('available', False),
        })

        return pd.DataFrame(rows)

    def _get_tushare_token(self) -> Optional[str]:
        """从配置中获取 Tushare token"""
        token = self.config.get('api', {}).get('tushare', {}).get('token')
        if not token:
            token = self.config.get('tushare_token')
        if not token:
            token = self.config.get('data', {}).get('tushare_token')
        return token

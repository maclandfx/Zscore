"""
信号跟踪器

功能：
1. 记录新信号到 signal_performance 表
2. 回溯验证未评估信号的5日/10日收益率和方向准确率
3. 生成信号准确率统计报告（用于周末复盘）

评估逻辑：
- 进场/加仓信号 → 预测方向=看多，期望价格上涨
- 出场/减仓信号 → 预测方向=看空，期望价格下跌
- 5日/10日后价格对比信号日价格，计算收益率和方向
"""

import sys
from pathlib import Path
from datetime import datetime
from typing import Dict, List, Optional, Tuple
import pandas as pd
from loguru import logger

sys.path.insert(0, str(Path(__file__).parent.parent))
from cache_manager import DataCacheManager
from utils import load_config


class SignalTracker:
    """信号跟踪器：记录信号并回溯验证准确率"""

    # 信号类型到预测方向的映射
    SIGNAL_DIRECTION_MAP = {
        '进场': '看多',
        '加仓': '看多',
        '超买': '看多',
        '持有': '中性',
        '关注': '中性',
        '观望': '中性',
        '减仓': '看空',
        '出场': '看空',
    }

    def __init__(self, project_root: str = '.'):
        self.project_root = Path(project_root)
        self.config = load_config()
        self.cm = DataCacheManager(project_root=str(self.project_root))

    def record_signals(self, signals_df: pd.DataFrame, trade_date: str) -> int:
        """记录新信号到 signal_performance 表

        Args:
            signals_df: 信号DataFrame，含 sector_name, signal, z_composite, etfs 等列
            trade_date: 信号日期 YYYYMMDD

        Returns:
            int: 成功记录的信号数量
        """
        if signals_df is None or signals_df.empty:
            return 0

        count = 0
        for _, row in signals_df.iterrows():
            signal_type = row.get('signal', '')
            # 只记录有明确方向判断的信号
            if signal_type in ('持有', '观望', '关注'):
                continue

            name = row.get('sector_name', '')
            z_score = float(row.get('z_composite', 0))
            etfs = row.get('etfs', [])
            ts_code = etfs[0] if isinstance(etfs, list) and etfs else ''

            predicted = self.SIGNAL_DIRECTION_MAP.get(signal_type, '中性')
            if predicted == '中性':
                continue

            price = self._get_latest_price(ts_code) if ts_code else None

            try:
                self.cm.write_signal_performance({
                    'signal_date': trade_date,
                    'ts_code': ts_code,
                    'name': name,
                    'signal_type': signal_type,
                    'z_score': z_score,
                    'predicted_direction': predicted,
                    'entry_price': price,
                })
                count += 1
            except Exception as e:
                logger.warning(f"记录信号失败: {e}")

        logger.info(f"SignalTracker 记录 {count} 条新信号")
        return count

    def evaluate_pending_signals(self, trade_date: str) -> Dict:
        """回溯验证未评估的信号

        对于每条未评估信号：
        - 计算5个交易日后的价格和收益率
        - 计算10个交易日后的价格和收益率
        - 判断方向预测是否正确

        Args:
            trade_date: 当前交易日 YYYYMMDD

        Returns:
            dict: {'evaluated_5d': int, 'evaluated_10d': int, 'insufficient_data': int}
        """
        df = self.cm.read_signal_performance(evaluated_only=False)
        if df.empty:
            return {'evaluated_5d': 0, 'evaluated_10d': 0, 'insufficient_data': 0}

        # 筛选未评估的记录（5日或10日至少有一项未评估）
        pending = df[
            (df['is_correct_5d'].isna()) | (df['is_correct_10d'].isna())
        ].copy()

        if pending.empty:
            return {'evaluated_5d': 0, 'evaluated_10d': 0, 'insufficient_data': 0}

        evaluated_5d = 0
        evaluated_10d = 0
        insufficient = 0

        for _, row in pending.iterrows():
            record_id = int(row['id'])
            ts_code = row['ts_code']
            signal_date = row['signal_date']
            entry_price = row['entry_price']
            predicted = row['predicted_direction']

            if not ts_code or not signal_date or pd.isna(entry_price):
                insufficient += 1
                continue

            # 获取该股票的历史价格序列
            price_df = self.cm.read_stock_daily(ts_code)
            if price_df.empty:
                insufficient += 1
                continue

            price_df = price_df.sort_values('trade_date').reset_index(drop=True)
            dates = price_df['trade_date'].tolist()

            if signal_date not in dates:
                insufficient += 1
                continue

            sig_idx = dates.index(signal_date)
            updates = {}

            # 评估5日结果
            if pd.isna(row['is_correct_5d']):
                price_5d = self._price_at_index(price_df, sig_idx + 5)
                if price_5d is not None:
                    ret_5d = (price_5d - entry_price) / entry_price
                    dir_5d = self._calculate_direction(entry_price, price_5d)
                    correct_5d = self._is_correct(predicted, dir_5d)
                    updates.update({
                        'return_5d': round(ret_5d, 4),
                        'direction_5d': dir_5d,
                        'is_correct_5d': int(correct_5d),
                    })
                    evaluated_5d += 1

            # 评估10日结果
            if pd.isna(row['is_correct_10d']):
                price_10d = self._price_at_index(price_df, sig_idx + 10)
                if price_10d is not None:
                    ret_10d = (price_10d - entry_price) / entry_price
                    dir_10d = self._calculate_direction(entry_price, price_10d)
                    correct_10d = self._is_correct(predicted, dir_10d)
                    updates.update({
                        'return_10d': round(ret_10d, 4),
                        'direction_10d': dir_10d,
                        'is_correct_10d': int(correct_10d),
                    })
                    evaluated_10d += 1

            if updates:
                updates['evaluated_at'] = trade_date
                self.cm.update_signal_performance(record_id, updates)

        logger.info(
            f"SignalTracker 评估完成: 5日={evaluated_5d}, 10日={evaluated_10d}, "
            f"数据不足={insufficient}"
        )
        return {
            'evaluated_5d': evaluated_5d,
            'evaluated_10d': evaluated_10d,
            'insufficient_data': insufficient,
        }

    def get_accuracy_report(self, lookback_days: int = 30) -> Dict:
        """生成信号准确率统计报告

        Args:
            lookback_days: 回溯天数，默认30天

        Returns:
            dict: {
                'total_signals': int,
                'evaluated_5d': int,
                'accuracy_5d_pct': float,
                'avg_return_5d_pct': float,
                'evaluated_10d': int,
                'accuracy_10d_pct': float,
                'avg_return_10d_pct': float,
                'by_signal_type': List[dict],
                'period_start': str,
                'period_end': str,
            }
        """
        df = self.cm.read_signal_performance(evaluated_only=False)
        if df.empty:
            return self._empty_report()

        # 按日期过滤
        cutoff = (datetime.now() - pd.Timedelta(days=lookback_days)).strftime('%Y%m%d')
        df = df[df['signal_date'] >= cutoff].copy()

        if df.empty:
            return self._empty_report()

        # 5日统计
        df_5d = df[df['is_correct_5d'].notna()].copy()
        total_5d = len(df_5d)
        accuracy_5d = df_5d['is_correct_5d'].mean() * 100 if total_5d > 0 else 0
        avg_ret_5d = df_5d['return_5d'].mean() * 100 if total_5d > 0 else 0

        # 10日统计
        df_10d = df[df['is_correct_10d'].notna()].copy()
        total_10d = len(df_10d)
        accuracy_10d = df_10d['is_correct_10d'].mean() * 100 if total_10d > 0 else 0
        avg_ret_10d = df_10d['return_10d'].mean() * 100 if total_10d > 0 else 0

        # 按信号类型分组统计
        by_type = []
        for sig_type, group in df.groupby('signal_type'):
            g_5d = group[group['is_correct_5d'].notna()]
            g_10d = group[group['is_correct_10d'].notna()]
            by_type.append({
                'signal_type': sig_type,
                'count': len(group),
                'accuracy_5d': round(g_5d['is_correct_5d'].mean() * 100, 1) if len(g_5d) > 0 else None,
                'avg_return_5d_pct': round(g_5d['return_5d'].mean() * 100, 2) if len(g_5d) > 0 else None,
                'accuracy_10d': round(g_10d['is_correct_10d'].mean() * 100, 1) if len(g_10d) > 0 else None,
                'avg_return_10d_pct': round(g_10d['return_10d'].mean() * 100, 2) if len(g_10d) > 0 else None,
            })

        # 按准确率排序
        by_type.sort(key=lambda x: (x['accuracy_10d'] or 0), reverse=True)

        return {
            'total_signals': len(df),
            'evaluated_5d': total_5d,
            'accuracy_5d_pct': round(accuracy_5d, 1),
            'avg_return_5d_pct': round(avg_ret_5d, 2),
            'evaluated_10d': total_10d,
            'accuracy_10d_pct': round(accuracy_10d, 1),
            'avg_return_10d_pct': round(avg_ret_10d, 2),
            'by_signal_type': by_type,
            'period_start': df['signal_date'].min(),
            'period_end': df['signal_date'].max(),
        }

    def _empty_report(self) -> Dict:
        """返回空报告模板"""
        return {
            'total_signals': 0,
            'evaluated_5d': 0,
            'accuracy_5d_pct': 0.0,
            'avg_return_5d_pct': 0.0,
            'evaluated_10d': 0,
            'accuracy_10d_pct': 0.0,
            'avg_return_10d_pct': 0.0,
            'by_signal_type': [],
            'period_start': '',
            'period_end': '',
        }

    def _get_latest_price(self, ts_code: str) -> Optional[float]:
        """获取最新收盘价"""
        df = self.cm.read_stock_daily(ts_code, limit=1)
        if df.empty or 'close' not in df.columns:
            return None
        val = df['close'].iloc[0]
        return float(val) if pd.notna(val) else None

    def _price_at_index(self, price_df: pd.DataFrame, idx: int) -> Optional[float]:
        """获取价格序列中指定索引的收盘价"""
        if idx < 0 or idx >= len(price_df):
            return None
        val = price_df.iloc[idx]['close']
        return float(val) if pd.notna(val) else None

    @staticmethod
    def _calculate_direction(entry_price: float, exit_price: float) -> str:
        """计算价格方向：涨/跌/平"""
        if entry_price <= 0:
            return '平'
        change = (exit_price - entry_price) / entry_price
        if change > 0.005:
            return '涨'
        elif change < -0.005:
            return '跌'
        return '平'

    @staticmethod
    def _is_correct(predicted: str, actual: str) -> bool:
        """判断预测方向是否正确

        predicted: 看多 / 看空
        actual: 涨 / 跌 / 平
        """
        if predicted == '看多':
            return actual in ('涨', '平')
        elif predicted == '看空':
            return actual in ('跌', '平')
        return False

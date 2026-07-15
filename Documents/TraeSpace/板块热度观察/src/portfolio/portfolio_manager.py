"""
模拟组合自动管理器

功能：
1. 根据信号自动建仓（信号强度加权）
2. 持仓跟踪与自动调仓（7级信号映射）
3. 分批清仓策略（2步清仓）
4. 个股持仓与止损
5. 组合估值（总资产、现金、持仓市值）
"""

import sys
from pathlib import Path
from datetime import datetime
from typing import List, Dict, Optional, Tuple
import pandas as pd
from loguru import logger

sys.path.insert(0, str(Path(__file__).parent.parent))
from cache_manager import DataCacheManager
from utils import load_config


class PortfolioManager:
    """模拟组合管理器"""

    # 信号等级映射（从高到低）
    SIGNAL_LEVELS = {
        '超买': 6,
        '加仓': 5,
        '进场': 4,
        '持有': 3,
        '关注': 2,
        '观望': 1,
        '出场': 0,
        '减仓': -1,
    }

    # 信号方向映射（与SignalTracker保持一致）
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

    # 调仓规则矩阵：(入场信号, 当前信号) -> (操作, 仓位变化比例, 推送级别)
    REBALANCE_RULES = {
        ('进场', '进场'): ('hold', 1.0, None),
        ('进场', '加仓'): ('add', 1.5, 'push'),
        ('进场', '持有'): ('hold', 1.0, None),
        ('进场', '关注'): ('reduce', 0.5, 'push'),
        ('进场', '减仓'): ('liquidate_step1', 0.5, 'push'),
        ('进场', '出场'): ('sell_all', 0.0, 'urgent'),
        ('加仓', '加仓'): ('hold', 1.0, None),
        ('加仓', '持有'): ('reduce', 0.67, 'push'),
        ('加仓', '减仓'): ('liquidate_step1', 0.5, 'push'),
        ('加仓', '出场'): ('sell_all', 0.0, 'urgent'),
        ('持有', '持有'): ('hold', 1.0, None),
        ('持有', '减仓'): ('liquidate_step1', 0.5, 'push'),
        ('持有', '出场'): ('sell_all', 0.0, 'urgent'),
    }

    def __init__(self, project_root: str = '.'):
        self.project_root = Path(project_root)
        self.config = load_config()
        self.cm = DataCacheManager(project_root=str(self.project_root))
        pf_cfg = self.config.get('portfolio', {})
        self.initial_capital = pf_cfg.get('initial_capital', 500000)
        self.max_position_pct = pf_cfg.get('max_position_pct', 20) / 100.0
        self.min_holdings = pf_cfg.get('min_holdings', 3)
        self.max_holdings = pf_cfg.get('max_holdings', 8)
        self.stock_ratio = pf_cfg.get('stock_position_ratio', 0.3)
        self.stock_stop_loss = pf_cfg.get('stock_stop_loss_pct', -5) / 100.0

    def run(self, signals_df: pd.DataFrame, trade_date: str) -> Dict:
        """执行组合管理主流程

        Args:
            signals_df: 信号DataFrame，含 sector_name, signal, z_composite, etfs 等列
            trade_date: 交易日期 YYYYMMDD

        Returns:
            dict: {
                'actions': List[dict],
                'event_messages': List[str],
                'portfolio_summary': dict,
            }
        """
        if signals_df is None or signals_df.empty:
            logger.info("无信号数据，跳过组合管理")
            return {'actions': [], 'event_messages': [], 'portfolio_summary': self._get_summary()}

        actions = []
        event_messages = []

        hold_actions, hold_msgs = self._check_existing_positions(signals_df, trade_date)
        actions.extend(hold_actions)
        event_messages.extend(hold_msgs)

        buy_actions, buy_msgs = self._check_new_entries(signals_df, trade_date)
        actions.extend(buy_actions)
        event_messages.extend(buy_msgs)

        stop_actions, stop_msgs = self._check_stop_loss(trade_date)
        actions.extend(stop_actions)
        event_messages.extend(stop_msgs)

        self._record_signals(signals_df, trade_date)

        summary = self._get_summary()
        logger.info(f"组合管理完成: {len(actions)} 个操作, {len(event_messages)} 条推送")
        return {'actions': actions, 'event_messages': event_messages, 'portfolio_summary': summary}

    def _get_cash(self) -> float:
        """获取当前现金余额"""
        trades = self.cm.read_portfolio_trades()
        if trades.empty:
            return float(self.initial_capital)
        last = trades.iloc[0]
        return float(last.get('cash_after', self.initial_capital))

    def _get_holdings(self) -> pd.DataFrame:
        """获取当前持仓"""
        return self.cm.read_portfolio_status()

    def _get_summary(self) -> Dict:
        """获取组合摘要"""
        holdings = self._get_holdings()
        cash = self._get_cash()
        holding_value = 0.0
        holding_list = []
        if not holdings.empty:
            for _, row in holdings.iterrows():
                value = float(row['entry_price']) * int(row['quantity'])
                holding_value += value
                holding_list.append({
                    'ts_code': row['ts_code'],
                    'name': row['name'],
                    'type': row['type'],
                    'quantity': int(row['quantity']),
                    'entry_price': float(row['entry_price']),
                    'entry_signal': row['entry_signal'],
                    'current_signal': row.get('current_signal', ''),
                    'suggested_action': row.get('suggested_action', ''),
                })
        total_asset = cash + holding_value
        return {
            'total_asset': total_asset,
            'cash': cash,
            'holding_value': holding_value,
            'holdings': holding_list,
            'num_holdings': len(holding_list),
            'initial_capital': self.initial_capital,
            'return_pct': (total_asset - self.initial_capital) / self.initial_capital * 100.0
            if self.initial_capital else 0.0,
        }

    def _check_existing_positions(self, signals_df: pd.DataFrame, trade_date: str) -> Tuple[List, List]:
        """检查现有持仓的调仓需求"""
        actions = []
        messages = []
        holdings = self._get_holdings()

        if holdings.empty:
            return actions, messages

        signal_map = {}
        for _, row in signals_df.iterrows():
            signal_map[row.get('sector_name', '')] = row

        for _, holding in holdings.iterrows():
            ts_code = holding['ts_code']
            name = holding['name']
            entry_signal = holding['entry_signal']
            quantity = int(holding['quantity'])
            entry_price = float(holding['entry_price'])
            liquidation_phase = holding.get('liquidation_phase')

            current_signal_row = signal_map.get(name)
            if current_signal_row is not None:
                current_signal = current_signal_row.get('signal', '持有')
                current_z = float(current_signal_row.get('z_composite', 0))
            else:
                current_signal = '持有'
                current_z = 0.0

            # 清仓阶段处理
            if liquidation_phase == 'phase1':
                if self.SIGNAL_LEVELS.get(current_signal, 3) <= self.SIGNAL_LEVELS.get('减仓', -1):
                    action, msg = self._execute_sell(
                        ts_code, name, quantity, entry_price,
                        trade_date, '清仓第二步', current_signal, current_z
                    )
                    actions.append(action)
                    messages.append(msg)
                    self.cm.delete_portfolio_status(ts_code)
                else:
                    self.cm.upsert_portfolio_status({
                        'ts_code': ts_code, 'name': name, 'type': holding['type'],
                        'entry_date': holding['entry_date'], 'entry_price': entry_price,
                        'entry_signal': entry_signal, 'entry_z_score': float(holding['entry_z_score']),
                        'quantity': quantity, 'current_signal': current_signal,
                        'current_z_score': current_z, 'suggested_action': '持有',
                        'last_update': trade_date, 'liquidation_phase': None,
                    })
                continue

            rule_key = (entry_signal, current_signal)
            rule = self.REBALANCE_RULES.get(rule_key)

            if rule is None:
                self.cm.upsert_portfolio_status({
                    'ts_code': ts_code, 'name': name, 'type': holding['type'],
                    'entry_date': holding['entry_date'], 'entry_price': entry_price,
                    'entry_signal': entry_signal, 'entry_z_score': float(holding['entry_z_score']),
                    'quantity': quantity, 'current_signal': current_signal,
                    'current_z_score': current_z, 'suggested_action': '持有',
                    'last_update': trade_date,
                })
                continue

            operation, ratio, push_level = rule

            if operation == 'hold':
                self.cm.upsert_portfolio_status({
                    'ts_code': ts_code, 'name': name, 'type': holding['type'],
                    'entry_date': holding['entry_date'], 'entry_price': entry_price,
                    'entry_signal': entry_signal, 'entry_z_score': float(holding['entry_z_score']),
                    'quantity': quantity, 'current_signal': current_signal,
                    'current_z_score': current_z, 'suggested_action': '持有',
                    'last_update': trade_date,
                })

            elif operation == 'add':
                add_qty = int(quantity * 0.5)
                if add_qty > 0:
                    cash = self._get_cash()
                    cost = add_qty * entry_price
                    if cost <= cash:
                        action = self._execute_buy(
                            ts_code, name, holding['type'], entry_price, add_qty,
                            trade_date, '加仓', current_z
                        )
                        actions.append(action)
                        if push_level:
                            messages.append(
                                f"{push_level} {name}（{ts_code}）信号加强\n"
                                f"  {entry_signal} → {current_signal}\n  建议: 加仓{add_qty}股"
                            )

            elif operation == 'reduce':
                sell_qty = int(quantity * (1.0 - ratio))
                if sell_qty > 0:
                    action, msg = self._execute_sell(
                        ts_code, name, sell_qty, entry_price,
                        trade_date, '减仓', current_signal, current_z
                    )
                    actions.append(action)
                    if push_level:
                        messages.append(
                            f"{push_level} {name}（{ts_code}）信号减弱\n"
                            f"  {entry_signal} → {current_signal}\n  建议: 减仓{sell_qty}股"
                        )

            elif operation == 'liquidate_step1':
                sell_qty = int(quantity * 0.5)
                if sell_qty > 0:
                    action, msg = self._execute_sell(
                        ts_code, name, sell_qty, entry_price,
                        trade_date, '清仓第一步', current_signal, current_z
                    )
                    actions.append(action)
                    remaining = quantity - sell_qty
                    self.cm.upsert_portfolio_status({
                        'ts_code': ts_code, 'name': name, 'type': holding['type'],
                        'entry_date': holding['entry_date'], 'entry_price': entry_price,
                        'entry_signal': entry_signal, 'entry_z_score': float(holding['entry_z_score']),
                        'quantity': remaining, 'current_signal': current_signal,
                        'current_z_score': current_z, 'suggested_action': '清仓中',
                        'last_update': trade_date, 'liquidation_phase': 'phase1',
                    })
                    if push_level:
                        messages.append(
                            f"{push_level} {name}（{ts_code}）信号恶化\n"
                            f"  {entry_signal} → {current_signal}\n"
                            f"  建议: 分批清仓第一步，卖出{sell_qty}股"
                        )

            elif operation == 'sell_all':
                action, msg = self._execute_sell(
                    ts_code, name, quantity, entry_price,
                    trade_date, '紧急清仓', current_signal, current_z
                )
                actions.append(action)
                self.cm.delete_portfolio_status(ts_code)
                if push_level:
                    messages.append(
                        f"{push_level} {name}（{ts_code}）信号反转\n"
                        f"  {entry_signal} → {current_signal}\n  建议: 紧急清仓{quantity}股"
                    )

        return actions, messages

    def _check_new_entries(self, signals_df: pd.DataFrame, trade_date: str) -> Tuple[List, List]:
        """检查新信号建仓机会"""
        actions = []
        messages = []
        holdings = self._get_holdings()
        existing_codes = set(holdings['ts_code'].tolist()) if not holdings.empty else set()
        existing_names = set(holdings['name'].tolist()) if not holdings.empty else set()
        num_holdings = len(existing_codes)

        if num_holdings >= self.max_holdings:
            return actions, messages

        entry_signals = signals_df[signals_df['signal'] == '进场'].copy()
        entry_signals = entry_signals[~entry_signals['sector_name'].isin(existing_names)]
        entry_signals = entry_signals.sort_values('z_composite', ascending=False)

        for _, signal in entry_signals.iterrows():
            if num_holdings >= self.max_holdings:
                break

            name = signal.get('sector_name', '')
            z_score = float(signal.get('z_composite', 0))
            etfs = signal.get('etfs', [])
            if isinstance(etfs, list) and len(etfs) > 0:
                ts_code = etfs[0]
            else:
                continue

            if ts_code in existing_codes:
                continue

            # 信号强度加权：amount = min(|Z|/2.0 * 20% * 500000, 20% * 500000, cash)
            target_amount = min(
                abs(z_score) / 2.0 * self.max_position_pct * self.initial_capital,
                self.max_position_pct * self.initial_capital,
            )
            cash = self._get_cash()
            target_amount = min(target_amount, cash)
            if target_amount < 1000:
                continue

            price = self._get_latest_price(ts_code)
            if price is None or price <= 0:
                logger.warning(f"无法获取 {ts_code} 价格，跳过建仓")
                continue

            quantity = int(target_amount / price)
            if quantity <= 0:
                continue

            action = self._execute_buy(
                ts_code, name, 'ETF', price, quantity,
                trade_date, '进场', z_score
            )
            actions.append(action)
            existing_codes.add(ts_code)
            existing_names.add(name)
            num_holdings += 1

            messages.append(
                f"push {name}（{ts_code}）新建仓\n"
                f"  信号: 进场 (Z={z_score:.2f})\n"
                f"  买入: {quantity}股 @ {price:.3f} = {quantity * price:.0f}元"
            )

        return actions, messages

    def _check_stop_loss(self, trade_date: str) -> Tuple[List, List]:
        """检查个股止损"""
        actions = []
        messages = []
        holdings = self._get_holdings()

        if holdings.empty:
            return actions, messages

        for _, holding in holdings.iterrows():
            if holding['type'] != 'stock':
                continue
            ts_code = holding['ts_code']
            entry_price = float(holding['entry_price'])
            stop_price = float(holding.get('stop_loss_price', entry_price * (1.0 + self.stock_stop_loss)))
            current_price = self._get_latest_price(ts_code)
            if current_price and current_price <= stop_price:
                quantity = int(holding['quantity'])
                action, msg = self._execute_sell(
                    ts_code, holding['name'], quantity, current_price,
                    trade_date, '止损清仓', '止损', 0
                )
                actions.append(action)
                self.cm.delete_portfolio_status(ts_code)
                messages.append(
                    f"urgent {holding['name']}（{ts_code}）触发止损\n"
                    f"  入场价: {entry_price:.3f} → 当前: {current_price:.3f}\n"
                    f"  止损清仓: {quantity}股"
                )

        return actions, messages

    def _execute_buy(self, ts_code: str, name: str, sec_type: str, price: float,
                     quantity: int, trade_date: str, signal_type: str, z_score: float) -> Dict:
        """执行买入并记录交易、更新持仓"""
        amount = quantity * price
        cash = self._get_cash()
        cash_after = cash - amount

        holdings = self._get_holdings()
        holding_value = sum(
            float(r['entry_price']) * int(r['quantity'])
            for _, r in holdings.iterrows()
        ) if not holdings.empty else 0.0
        total_asset = cash_after + holding_value + amount

        self.cm.write_portfolio_trade({
            'trade_date': trade_date, 'ts_code': ts_code, 'name': name, 'type': sec_type,
            'action': 'buy', 'quantity': quantity, 'price': price, 'amount': amount,
            'signal_type': signal_type, 'z_score': z_score,
            'position_after': quantity, 'cash_after': cash_after,
            'total_asset_after': total_asset,
            'reason': f'信号:{signal_type} Z={z_score:.2f}',
        })

        stop_loss = price * (1.0 + self.stock_stop_loss) if sec_type == 'stock' else None
        self.cm.upsert_portfolio_status({
            'ts_code': ts_code, 'name': name, 'type': sec_type,
            'entry_date': trade_date, 'entry_price': price,
            'entry_signal': signal_type, 'entry_z_score': z_score,
            'quantity': quantity, 'current_signal': signal_type,
            'current_z_score': z_score, 'suggested_action': '持有',
            'last_update': trade_date, 'stop_loss_price': stop_loss,
        })

        logger.info(f"买入 {name}({ts_code}): {quantity}股 @ {price} = {amount}")
        return {'action': 'buy', 'ts_code': ts_code, 'name': name, 'quantity': quantity, 'price': price}

    def _execute_sell(self, ts_code: str, name: str, quantity: int, price: float,
                      trade_date: str, reason: str, current_signal: str,
                      current_z: float) -> Tuple[Dict, str]:
        """执行卖出并记录交易、更新持仓"""
        amount = quantity * price
        cash = self._get_cash()
        cash_after = cash + amount

        holdings = self._get_holdings()
        holding_value = sum(
            float(r['entry_price']) * int(r['quantity'])
            for _, r in holdings.iterrows()
        ) if not holdings.empty else 0.0
        total_asset = cash_after + holding_value - amount

        self.cm.write_portfolio_trade({
            'trade_date': trade_date, 'ts_code': ts_code, 'name': name, 'type': 'ETF',
            'action': 'sell', 'quantity': quantity, 'price': price, 'amount': amount,
            'signal_type': current_signal, 'z_score': current_z,
            'position_after': 0, 'cash_after': cash_after,
            'total_asset_after': total_asset, 'reason': reason,
        })

        existing = holdings[holdings['ts_code'] == ts_code]
        if not existing.empty:
            old_qty = int(existing.iloc[0]['quantity'])
            new_qty = old_qty - quantity
            if new_qty > 0:
                row = existing.iloc[0]
                self.cm.upsert_portfolio_status({
                    'ts_code': ts_code, 'name': name, 'type': row['type'],
                    'entry_date': row['entry_date'], 'entry_price': float(row['entry_price']),
                    'entry_signal': row['entry_signal'], 'entry_z_score': float(row['entry_z_score']),
                    'quantity': new_qty, 'current_signal': current_signal,
                    'current_z_score': current_z, 'suggested_action': '持有',
                    'last_update': trade_date,
                })

        msg = f"卖出 {name}({ts_code}): {quantity}股 @ {price} = {amount}"
        logger.info(msg)
        return {'action': 'sell', 'ts_code': ts_code, 'name': name, 'quantity': quantity, 'price': price}, msg

    def _get_latest_price(self, ts_code: str) -> Optional[float]:
        """从缓存获取标的最新收盘价。ETF优先查fund_daily，指数查index_daily，个股查stock_daily。"""
        try:
            # ETF代码通常以5开头(SH)或1/15开头(SZ)
            is_etf = ts_code.startswith(('5', '15', '16', '51', '56', '58', '59'))
            if is_etf:
                tables = ['fund_daily', 'index_daily', 'stock_daily', 'sw_daily']
            else:
                tables = ['stock_daily', 'sw_daily', 'index_daily']
            for table in tables:
                try:
                    df = self.cm.read_data(table, ts_code=ts_code)
                    if not df.empty:
                        return float(df.iloc[-1]['close'])
                except Exception:
                    continue
            return None
        except Exception:
            return None

    def _record_signals(self, signals_df: pd.DataFrame, trade_date: str):
        """记录信号到 signal_performance 表。只记录看多/看空方向信号，中性信号跳过。"""
        if signals_df is None or signals_df.empty:
            return
        for _, row in signals_df.iterrows():
            signal_type = row.get('signal', '')
            predicted = self.SIGNAL_DIRECTION_MAP.get(signal_type, '中性')
            if predicted == '中性':
                continue  # 跳过持有/关注/观望等中性信号
            name = row.get('sector_name', '')
            z_score = float(row.get('z_composite', 0))
            etfs = row.get('etfs', [])
            ts_code = etfs[0] if isinstance(etfs, list) and etfs else ''
            price = self._get_latest_price(ts_code) if ts_code else None
            try:
                self.cm.write_signal_performance({
                    'signal_date': trade_date, 'ts_code': ts_code, 'name': name,
                    'signal_type': signal_type, 'z_score': z_score,
                    'predicted_direction': predicted, 'entry_price': price,
                })
            except Exception as e:
                logger.warning(f"记录信号失败: {e}")

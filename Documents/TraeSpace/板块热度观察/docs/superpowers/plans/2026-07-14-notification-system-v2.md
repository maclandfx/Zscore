# 通知体系 v2.0 实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 建立以"模拟组合自动管理"为核心的智能通知体系，实现50万虚拟本金的自动建仓/调仓/清仓，配合三轨制推送（晨报/事件快报/周末复盘），并通过信号准确率跟踪实现自我进化。

**Architecture:** 新增 `src/portfolio/` 模块（3个文件），改造 `cache_manager.py`（新增3张表）、`digest_builder.py`（晨报新增持仓段）、`run_full_pipeline.py`（阶段4新增组合管理）、`config.yaml`（新增portfolio配置段）。组合管理器在每日盘后信号生成后自动执行，对比持仓状态与最新信号，执行模拟交易并生成推送内容。

**Tech Stack:** Python 3.x, SQLite, Streamlit, Telegram Bot API, pandas, loguru

---

## File Structure

| 文件 | 操作 | 职责 |
|------|------|------|
| `src/cache_manager.py` | 改造 | 新增3张表建表语句 + 读写方法 |
| `config/config.yaml` | 改造 | 新增 `portfolio` 配置段 |
| `src/portfolio/__init__.py` | 新增 | 包初始化 |
| `src/portfolio/portfolio_manager.py` | 新增 | 模拟组合管理器（建仓/调仓/清仓/估值） |
| `src/portfolio/signal_tracker.py` | 新增 | 信号准确率跟踪与回溯验证 |
| `src/portfolio/report_formatter.py` | 新增 | 推送内容格式化（晨报持仓段/事件快报/周末复盘） |
| `src/daily_digest/digest_builder.py` | 改造 | 新增 `build_portfolio_summary()` 和 `build_action_plan()` |
| `scripts/run_full_pipeline.py` | 改造 | 阶段4新增组合管理 + 信号跟踪 + 事件快报推送 |
| `tests/test_portfolio_manager.py` | 新增 | 组合管理器单元测试 |
| `tests/test_signal_tracker.py` | 新增 | 信号跟踪器单元测试 |

---

## Task 1: 缓存表 + 配置

**Files:**
- Modify: `src/cache_manager.py` (在 `_init_database()` 的 `conn.commit()` 前新增3张表)
- Modify: `config/config.yaml` (在 `daily_digest` 段后新增 `portfolio` 段)

- [ ] **Step 1: 在 `cache_manager.py` 的 `_init_database()` 中新增3张表**

在 `conn.commit()` 之前（约第308行）插入：

```python
# ===== Portfolio 表 =====
cursor.execute('''
    CREATE TABLE IF NOT EXISTS portfolio (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        trade_date TEXT NOT NULL,
        ts_code TEXT NOT NULL,
        name TEXT NOT NULL,
        type TEXT NOT NULL,
        action TEXT NOT NULL,
        quantity INTEGER NOT NULL,
        price REAL NOT NULL,
        amount REAL NOT NULL,
        signal_type TEXT,
        z_score REAL,
        position_after INTEGER,
        cash_after REAL,
        total_asset_after REAL,
        reason TEXT,
        created_at TEXT DEFAULT (datetime('now', 'localtime'))
    )
''')
cursor.execute('CREATE INDEX IF NOT EXISTS idx_portfolio_date ON portfolio(trade_date)')

cursor.execute('''
    CREATE TABLE IF NOT EXISTS portfolio_status (
        ts_code TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        type TEXT NOT NULL,
        entry_date TEXT NOT NULL,
        entry_price REAL NOT NULL,
        entry_signal TEXT NOT NULL,
        entry_z_score REAL NOT NULL,
        quantity INTEGER NOT NULL,
        current_signal TEXT,
        current_z_score REAL,
        suggested_action TEXT,
        last_update TEXT,
        stop_loss_price REAL,
        liquidation_phase TEXT
    )
''')

cursor.execute('''
    CREATE TABLE IF NOT EXISTS signal_performance (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        signal_date TEXT NOT NULL,
        ts_code TEXT NOT NULL,
        name TEXT NOT NULL,
        signal_type TEXT NOT NULL,
        z_score REAL NOT NULL,
        predicted_direction TEXT,
        entry_price REAL,
        return_5d REAL,
        return_10d REAL,
        direction_5d TEXT,
        direction_10d TEXT,
        is_correct_5d INTEGER,
        is_correct_10d INTEGER,
        evaluated_at TEXT
    )
''')
cursor.execute('CREATE INDEX IF NOT EXISTS idx_signal_perf_date ON signal_performance(signal_date)')
```

- [ ] **Step 2: 在 `cache_manager.py` 中新增读写方法**

在类末尾（`read_short_signal_cache` 方法之后）新增：

```python
def write_portfolio_trade(self, trade_date, ts_code, name, sec_type, action,
                          quantity, price, amount, signal_type=None, z_score=None,
                          position_after=None, cash_after=None, total_asset_after=None,
                          reason=None):
    """写入组合交易记录"""
    def _exec(conn):
        conn.execute('''
            INSERT INTO portfolio (trade_date, ts_code, name, type, action, quantity,
                                   price, amount, signal_type, z_score, position_after,
                                   cash_after, total_asset_after, reason)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (trade_date, ts_code, name, sec_type, action, quantity, price, amount,
              signal_type, z_score, position_after, cash_after, total_asset_after, reason))
        conn.commit()
    self._execute_with_retry(_exec)

def read_portfolio_status(self):
    """读取当前持仓快照"""
    def _exec(conn):
        df = pd.read_sql_query('SELECT * FROM portfolio_status', conn)
        return df
    return self._execute_with_retry(_exec) or pd.DataFrame()

def upsert_portfolio_status(self, ts_code, name, sec_type, entry_date, entry_price,
                            entry_signal, entry_z_score, quantity, current_signal=None,
                            current_z_score=None, suggested_action=None, last_update=None,
                            stop_loss_price=None, liquidation_phase=None):
    """更新或插入持仓状态"""
    def _exec(conn):
        conn.execute('''
            INSERT OR REPLACE INTO portfolio_status
            (ts_code, name, type, entry_date, entry_price, entry_signal, entry_z_score,
             quantity, current_signal, current_z_score, suggested_action, last_update,
             stop_loss_price, liquidation_phase)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (ts_code, name, sec_type, entry_date, entry_price, entry_signal,
              entry_z_score, quantity, current_signal, current_z_score, suggested_action,
              last_update, stop_loss_price, liquidation_phase))
        conn.commit()
    self._execute_with_retry(_exec)

def delete_portfolio_status(self, ts_code):
    """删除持仓状态（清仓后）"""
    def _exec(conn):
        conn.execute('DELETE FROM portfolio_status WHERE ts_code = ?', (ts_code,))
        conn.commit()
    self._execute_with_retry(_exec)

def read_portfolio_trades(self, start_date=None, end_date=None):
    """读取交易记录"""
    def _exec(conn):
        query = 'SELECT * FROM portfolio'
        params = []
        conditions = []
        if start_date:
            conditions.append('trade_date >= ?')
            params.append(start_date)
        if end_date:
            conditions.append('trade_date <= ?')
            params.append(end_date)
        if conditions:
            query += ' WHERE ' + ' AND '.join(conditions)
        query += ' ORDER BY trade_date, id'
        df = pd.read_sql_query(query, conn, params=params)
        return df
    return self._execute_with_retry(_exec) or pd.DataFrame()

def write_signal_performance(self, signal_date, ts_code, name, signal_type, z_score,
                             predicted_direction=None, entry_price=None):
    """写入信号记录（待后续回溯验证）"""
    def _exec(conn):
        conn.execute('''
            INSERT INTO signal_performance
            (signal_date, ts_code, name, signal_type, z_score, predicted_direction, entry_price)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        ''', (signal_date, ts_code, name, signal_type, z_score, predicted_direction, entry_price))
        conn.commit()
    self._execute_with_retry(_exec)

def read_signal_performance(self, signal_date=None, evaluated_only=False):
    """读取信号记录"""
    def _exec(conn):
        query = 'SELECT * FROM signal_performance'
        params = []
        conditions = []
        if signal_date:
            conditions.append('signal_date = ?')
            params.append(signal_date)
        if evaluated_only:
            conditions.append('is_correct_10d IS NOT NULL')
        if conditions:
            query += ' WHERE ' + ' AND '.join(conditions)
        query += ' ORDER BY signal_date DESC'
        df = pd.read_sql_query(query, conn, params=params)
        return df
    return self._execute_with_retry(_exec) or pd.DataFrame()

def update_signal_performance(self, record_id, return_5d=None, return_10d=None,
                              direction_5d=None, direction_10d=None,
                              is_correct_5d=None, is_correct_10d=None):
    """更新信号回溯验证结果"""
    def _exec(conn):
        conn.execute('''
            UPDATE signal_performance SET
                return_5d = ?, return_10d = ?, direction_5d = ?, direction_10d = ?,
                is_correct_5d = ?, is_correct_10d = ?, evaluated_at = datetime('now', 'localtime')
            WHERE id = ?
        ''', (return_5d, return_10d, direction_5d, direction_10d,
              is_correct_5d, is_correct_10d, record_id))
        conn.commit()
    self._execute_with_retry(_exec)
```

- [ ] **Step 3: 在 `config/config.yaml` 中新增 `portfolio` 配置段**

在 `daily_digest` 段之后新增：

```yaml
# ===== 模拟组合管理 =====
portfolio:
  enabled: true
  initial_capital: 500000        # 初始本金（元）
  max_position_pct: 20           # 单标的最大仓位（%）
  min_holdings: 3                # 最少持仓数
  max_holdings: 8                # 最多持仓数
  stock_position_ratio: 0.3      # 个股仓位 = ETF仓位 × 0.3
  stock_stop_loss_pct: -5        # 个股硬止损（%）
  rebalance_freq: "daily"        # 调仓频率
  signal_threshold: "关注"       # 触发事件快报的最低信号等级
  liquidation_steps: 2           # 分批清仓步数
```

- [ ] **Step 4: 验证表创建**

Run: `python -c "import sys; sys.path.insert(0,'src'); from cache_manager import DataCacheManager; cm = DataCacheManager(); print('OK: 3 tables created')"`

- [ ] **Step 5: Commit**

```bash
git add src/cache_manager.py config/config.yaml
git commit -m "feat: add portfolio/signal_performance tables and portfolio config"
```

---

## Task 2: 模拟组合管理器

**Files:**
- Create: `src/portfolio/__init__.py`
- Create: `src/portfolio/portfolio_manager.py`
- Create: `tests/test_portfolio_manager.py`

- [ ] **Step 1: 创建 `src/portfolio/__init__.py`**

```python
"""模拟组合管理模块"""
```

- [ ] **Step 2: 创建 `src/portfolio/portfolio_manager.py`**

核心实现（约300行）：

```python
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

# 路径注入
sys.path.insert(0, str(Path(__file__).parent.parent))
from cache_manager import DataCacheManager
from utils import load_config


class PortfolioManager:
    """模拟组合管理器"""

    # 信号等级映射（从高到低）
    SIGNAL_LEVELS = {
        '超买': 6, '加仓': 5, '进场': 4,
        '持有': 3, '关注': 2, '观望': 1, '出场': 0,
        '减仓': -1,
    }

    # 调仓规则矩阵：(入场信号, 当前信号) → (操作, 仓位变化比例, 推送级别)
    REBALANCE_RULES = {
        ('进场', '进场'): ('持有', 1.0, None),
        ('进场', '加仓'): ('追加', 1.5, '🟡'),
        ('进场', '持有'): ('持有', 1.0, None),
        ('进场', '关注'): ('减仓', 0.5, '⚠️'),
        ('进场', '减仓'): ('清仓第一步', 0.5, '🔴'),
        ('进场', '出场'): ('紧急清仓', 0.0, '🔴🔴'),
        ('加仓', '加仓'): ('持有', 1.0, None),
        ('加仓', '持有'): ('减仓', 0.67, '🟡'),
        ('加仓', '减仓'): ('清仓第一步', 0.5, '🔴'),
        ('加仓', '出场'): ('紧急清仓', 0.0, '🔴🔴'),
        ('持有', '持有'): ('持有', 1.0, None),
        ('持有', '减仓'): ('清仓第一步', 0.5, '🔴'),
        ('持有', '出场'): ('紧急清仓', 0.0, '🔴🔴'),
    }

    def __init__(self, project_root: str = '.'):
        self.project_root = Path(project_root)
        self.config = load_config()
        self.cm = DataCacheManager(project_root=str(self.project_root))
        pf_cfg = self.config.get('portfolio', {})
        self.initial_capital = pf_cfg.get('initial_capital', 500000)
        self.max_position_pct = pf_cfg.get('max_position_pct', 20) / 100
        self.min_holdings = pf_cfg.get('min_holdings', 3)
        self.max_holdings = pf_cfg.get('max_holdings', 8)
        self.stock_ratio = pf_cfg.get('stock_position_ratio', 0.3)
        self.stock_stop_loss = pf_cfg.get('stock_stop_loss_pct', -5) / 100

    def run(self, signals_df: pd.DataFrame, trade_date: str) -> Dict:
        """执行组合管理主流程

        Args:
            signals_df: 信号DataFrame，含 sector_name, signal, z_composite, etfs, position 等列
            trade_date: 交易日期 YYYYMMDD

        Returns:
            dict: {
                'actions': List[dict],  # 本次执行的操作列表
                'event_messages': List[str],  # 事件快报消息列表
                'portfolio_summary': dict,  # 组合摘要
            }
        """
        if signals_df is None or signals_df.empty:
            logger.info("无信号数据，跳过组合管理")
            return {'actions': [], 'event_messages': [], 'portfolio_summary': self._get_summary()}

        actions = []
        event_messages = []

        # 1. 检查现有持仓的调仓需求
        hold_actions, hold_msgs = self._check_existing_positions(signals_df, trade_date)
        actions.extend(hold_actions)
        event_messages.extend(hold_msgs)

        # 2. 检查新信号建仓机会
        buy_actions, buy_msgs = self._check_new_entries(signals_df, trade_date)
        actions.extend(buy_actions)
        event_messages.extend(buy_msgs)

        # 3. 检查个股止损
        stop_actions, stop_msgs = self._check_stop_loss(trade_date)
        actions.extend(stop_actions)
        event_messages.extend(stop_msgs)

        # 4. 记录信号到 signal_performance 表
        self._record_signals(signals_df, trade_date)

        summary = self._get_summary()
        logger.info(f"组合管理完成: {len(actions)} 个操作, {len(event_messages)} 条推送")
        return {'actions': actions, 'event_messages': event_messages, 'portfolio_summary': summary}

    def _get_cash(self) -> float:
        """获取当前现金余额"""
        trades = self.cm.read_portfolio_trades()
        if trades.empty:
            return self.initial_capital
        last = trades.iloc[-1]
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
                # 简化估值：用入场价 × 数量（实际应读取最新价）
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
            'return_pct': (total_asset - self.initial_capital) / self.initial_capital * 100,
        }

    def _check_existing_positions(self, signals_df: pd.DataFrame, trade_date: str) -> Tuple[List, List]:
        """检查现有持仓的调仓需求"""
        actions = []
        messages = []
        holdings = self._get_holdings()

        if holdings.empty:
            return actions, messages

        # 构建信号查找字典：板块名 → 信号行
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

            # 从板块名查找当前信号
            current_signal_row = signal_map.get(name)
            if current_signal_row is not None:
                current_signal = current_signal_row.get('signal', '持有')
                current_z = float(current_signal_row.get('z_composite', 0))
            else:
                current_signal = '持有'
                current_z = 0.0

            # 如果在清仓阶段，检查次日信号
            if liquidation_phase == 'phase1':
                if self.SIGNAL_LEVELS.get(current_signal, 3) <= self.SIGNAL_LEVELS.get('减仓', -1):
                    # 信号继续恶化，执行第二步清仓
                    action, msg = self._execute_sell(ts_code, name, quantity, entry_price,
                                                     trade_date, '清仓第二步', current_signal, current_z)
                    actions.append(action)
                    messages.append(msg)
                    self.cm.delete_portfolio_status(ts_code)
                else:
                    # 信号好转，取消清仓
                    self.cm.upsert_portfolio_status(
                        ts_code=ts_code, name=name, sec_type=holding['type'],
                        entry_date=holding['entry_date'], entry_price=entry_price,
                        entry_signal=entry_signal, entry_z_score=float(holding['entry_z_score']),
                        quantity=quantity, current_signal=current_signal,
                        current_z_score=current_z, suggested_action='持有',
                        last_update=trade_date, liquidation_phase=None)
                continue

            # 正常调仓检查
            rule_key = (entry_signal, current_signal)
            rule = self.REBALANCE_RULES.get(rule_key)

            if rule is None:
                # 默认持有
                self.cm.upsert_portfolio_status(
                    ts_code=ts_code, name=name, sec_type=holding['type'],
                    entry_date=holding['entry_date'], entry_price=entry_price,
                    entry_signal=entry_signal, entry_z_score=float(holding['entry_z_score']),
                    quantity=quantity, current_signal=current_signal,
                    current_z_score=current_z, suggested_action='持有',
                    last_update=trade_date)
                continue

            operation, ratio, push_level = rule

            if operation == '持有':
                self.cm.upsert_portfolio_status(
                    ts_code=ts_code, name=name, sec_type=holding['type'],
                    entry_date=holding['entry_date'], entry_price=entry_price,
                    entry_signal=entry_signal, entry_z_score=float(holding['entry_z_score']),
                    quantity=quantity, current_signal=current_signal,
                    current_z_score=current_z, suggested_action='持有',
                    last_update=trade_date)

            elif operation == '追加':
                # 加仓：增加50%仓位
                add_qty = int(quantity * 0.5)
                if add_qty > 0:
                    cash = self._get_cash()
                    cost = add_qty * entry_price  # 简化：用入场价
                    if cost <= cash:
                        action = self._execute_buy(ts_code, name, holding['type'], add_qty,
                                                   entry_price, trade_date, '加仓', current_z)
                        actions.append(action)
                        if push_level:
                            messages.append(f"{push_level} {name}（{ts_code}）信号加强\n  {entry_signal} → {current_signal}\n  建议: 加仓{add_qty}股")

            elif operation == '减仓':
                sell_qty = int(quantity * (1 - ratio))
                if sell_qty > 0:
                    action, msg = self._execute_sell(ts_code, name, sell_qty, entry_price,
                                                     trade_date, '减仓', current_signal, current_z)
                    actions.append(action)
                    if push_level:
                        messages.append(f"{push_level} {name}（{ts_code}）信号减弱\n  {entry_signal} → {current_signal}\n  建议: 减仓{sell_qty}股")

            elif operation == '清仓第一步':
                sell_qty = int(quantity * 0.5)
                if sell_qty > 0:
                    action, msg = self._execute_sell(ts_code, name, sell_qty, entry_price,
                                                     trade_date, '清仓第一步', current_signal, current_z)
                    actions.append(action)
                    # 标记清仓阶段
                    remaining = quantity - sell_qty
                    self.cm.upsert_portfolio_status(
                        ts_code=ts_code, name=name, sec_type=holding['type'],
                        entry_date=holding['entry_date'], entry_price=entry_price,
                        entry_signal=entry_signal, entry_z_score=float(holding['entry_z_score']),
                        quantity=remaining, current_signal=current_signal,
                        current_z_score=current_z, suggested_action='清仓中',
                        last_update=trade_date, liquidation_phase='phase1')
                    if push_level:
                        messages.append(f"{push_level} {name}（{ts_code}）信号恶化\n  {entry_signal} → {current_signal}\n  建议: 分批清仓第一步，卖出{sell_qty}股")

            elif operation == '紧急清仓':
                action, msg = self._execute_sell(ts_code, name, quantity, entry_price,
                                                 trade_date, '紧急清仓', current_signal, current_z)
                actions.append(action)
                self.cm.delete_portfolio_status(ts_code)
                if push_level:
                    messages.append(f"{push_level} {name}（{ts_code}）信号反转\n  {entry_signal} → {current_signal}\n  建议: 紧急清仓{quantity}股")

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

        # 筛选进场信号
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

            # 信号强度加权：仓位 = min(现金, |Z|/2.0 × 单标的最大仓位 × 本金)
            target_amount = min(
                abs(z_score) / 2.0 * self.max_position_pct * self.initial_capital,
                self.max_position_pct * self.initial_capital
            )
            cash = self._get_cash()
            target_amount = min(target_amount, cash)
            if target_amount < 1000:
                continue

            # 获取价格（从缓存读取最新收盘价）
            price = self._get_latest_price(ts_code)
            if price is None or price <= 0:
                logger.warning(f"无法获取 {ts_code} 价格，跳过建仓")
                continue

            quantity = int(target_amount / price)
            if quantity <= 0:
                continue

            action = self._execute_buy(ts_code, name, 'ETF', quantity, price,
                                       trade_date, '进场', z_score)
            actions.append(action)
            existing_codes.add(ts_code)
            existing_names.add(name)
            num_holdings += 1

            messages.append(f"🟢 {name}（{ts_code}）新建仓\n  信号: 进场 (Z={z_score:.2f})\n  买入: {quantity}股 @ {price:.3f} = {quantity*price:.0f}元")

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
            stop_price = float(holding.get('stop_loss_price', entry_price * (1 + self.stock_stop_loss)))
            current_price = self._get_latest_price(ts_code)
            if current_price and current_price <= stop_price:
                quantity = int(holding['quantity'])
                action, msg = self._execute_sell(ts_code, holding['name'], quantity, current_price,
                                                 trade_date, '止损清仓', '止损', 0)
                actions.append(action)
                self.cm.delete_portfolio_status(ts_code)
                messages.append(f"🔴🔴 {holding['name']}（{ts_code}）触发止损\n  入场价: {entry_price:.3f} → 当前: {current_price:.3f}\n  止损清仓: {quantity}股")

        return actions, messages

    def _execute_buy(self, ts_code, name, sec_type, quantity, price, trade_date,
                     signal_type, z_score) -> Dict:
        """执行买入"""
        amount = quantity * price
        cash = self._get_cash()
        cash_after = cash - amount

        # 计算总资产（简化：现金 + 持仓入场成本）
        holdings = self._get_holdings()
        holding_value = sum(float(r['entry_price']) * int(r['quantity']) for _, r in holdings.iterrows()) if not holdings.empty else 0
        total_asset = cash_after + holding_value + amount

        self.cm.write_portfolio_trade(
            trade_date=trade_date, ts_code=ts_code, name=name, sec_type=sec_type,
            action='buy', quantity=quantity, price=price, amount=amount,
            signal_type=signal_type, z_score=z_score,
            position_after=quantity, cash_after=cash_after,
            total_asset_after=total_asset, reason=f'信号:{signal_type} Z={z_score:.2f}'
        )

        # 更新持仓状态
        stop_loss = price * (1 + self.stock_stop_loss) if sec_type == 'stock' else None
        self.cm.upsert_portfolio_status(
            ts_code=ts_code, name=name, sec_type=sec_type,
            entry_date=trade_date, entry_price=price,
            entry_signal=signal_type, entry_z_score=z_score,
            quantity=quantity, current_signal=signal_type,
            current_z_score=z_score, suggested_action='持有',
            last_update=trade_date, stop_loss_price=stop_loss
        )

        logger.info(f"买入 {name}({ts_code}): {quantity}股 @ {price} = {amount}")
        return {'action': 'buy', 'ts_code': ts_code, 'name': name, 'quantity': quantity, 'price': price}

    def _execute_sell(self, ts_code, name, quantity, price, trade_date,
                      reason, current_signal, current_z) -> Tuple[Dict, str]:
        """执行卖出"""
        amount = quantity * price
        cash = self._get_cash()
        cash_after = cash + amount

        holdings = self._get_holdings()
        holding_value = sum(float(r['entry_price']) * int(r['quantity']) for _, r in holdings.iterrows()) if not holdings.empty else 0
        total_asset = cash_after + holding_value - amount  # 减去卖出的部分

        self.cm.write_portfolio_trade(
            trade_date=trade_date, ts_code=ts_code, name=name, sec_type='ETF',
            action='sell', quantity=quantity, price=price, amount=amount,
            signal_type=current_signal, z_score=current_z,
            position_after=0, cash_after=cash_after,
            total_asset_after=total_asset, reason=reason
        )

        # 更新持仓数量
        existing = holdings[holdings['ts_code'] == ts_code]
        if not existing.empty:
            old_qty = int(existing.iloc[0]['quantity'])
            new_qty = old_qty - quantity
            if new_qty > 0:
                row = existing.iloc[0]
                self.cm.upsert_portfolio_status(
                    ts_code=ts_code, name=name, sec_type=row['type'],
                    entry_date=row['entry_date'], entry_price=float(row['entry_price']),
                    entry_signal=row['entry_signal'], entry_z_score=float(row['entry_z_score']),
                    quantity=new_qty, current_signal=current_signal,
                    current_z_score=current_z, suggested_action='持有',
                    last_update=trade_date
                )

        msg = f"卖出 {name}({ts_code}): {quantity}股 @ {price} = {amount}"
        logger.info(msg)
        return {'action': 'sell', 'ts_code': ts_code, 'name': name, 'quantity': quantity, 'price': price}, msg

    def _get_latest_price(self, ts_code: str) -> Optional[float]:
        """从缓存获取标的最新收盘价"""
        try:
            # ETF用index_daily或daily表
            if '.SH' in ts_code or '.SZ' in ts_code:
                # 尝试从 stock_daily 读取
                df = self.cm.read_data('stock_daily', ts_code=ts_code)
                if not df.empty:
                    return float(df.iloc[-1]['close'])
            return None
        except Exception:
            return None

    def _record_signals(self, signals_df: pd.DataFrame, trade_date: str):
        """记录信号到 signal_performance 表"""
        if signals_df is None or signals_df.empty:
            return
        for _, row in signals_df.iterrows():
            signal_type = row.get('signal', '')
            if signal_type in ('持有', '观望'):
                continue
            name = row.get('sector_name', '')
            z_score = float(row.get('z_composite', 0))
            etfs = row.get('etfs', [])
            ts_code = etfs[0] if isinstance(etfs, list) and etfs else ''
            predicted = '看多' if z_score > 0 else '看空'
            price = self._get_latest_price(ts_code) if ts_code else None
            try:
                self.cm.write_signal_performance(
                    signal_date=trade_date, ts_code=ts_code, name=name,
                    signal_type=signal_type, z_score=z_score,
                    predicted_direction=predicted, entry_price=price
                )
            except Exception as e:
                logger.warning(f"记录信号失败: {e}")
```

- [ ] **Step 3: 创建测试文件 `tests/test_portfolio_manager.py`**

```python
"""组合管理器单元测试"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent / 'src'))

import pytest
import pandas as pd
from portfolio.portfolio_manager import PortfolioManager


@pytest.fixture
def pm(tmp_path):
    """创建临时组合管理器"""
    return PortfolioManager(project_root=str(tmp_path))


@pytest.fixture
def sample_signals():
    """样例信号数据"""
    return pd.DataFrame([
        {'sector_name': '有色金属', 'signal': '进场', 'z_composite': 1.5,
         'etfs': ['512400.SH'], 'position': '60%', 'reason': '趋势启动'},
        {'sector_name': '半导体', 'signal': '加仓', 'z_composite': 1.8,
         'etfs': ['512480.SH'], 'position': '80%', 'reason': '趋势强劲'},
        {'sector_name': '医药', 'signal': '减仓', 'z_composite': 2.1,
         'etfs': ['512010.SH'], 'position': '30%', 'reason': '过热风险'},
    ])


def test_signal_levels(pm):
    """测试信号等级映射"""
    assert pm.SIGNAL_LEVELS['加仓'] > pm.SIGNAL_LEVELS['进场']
    assert pm.SIGNAL_LEVELS['进场'] > pm.SIGNAL_LEVELS['持有']
    assert pm.SIGNAL_LEVELS['减仓'] < pm.SIGNAL_LEVELS['持有']


def test_initial_cash(pm):
    """测试初始现金"""
    assert pm._get_cash() == 500000


def test_empty_holdings(pm):
    """测试空持仓"""
    holdings = pm._get_holdings()
    assert holdings.empty


def test_summary_empty(pm):
    """测试空组合摘要"""
    summary = pm._get_summary()
    assert summary['total_asset'] == 500000
    assert summary['cash'] == 500000
    assert summary['num_holdings'] == 0
    assert summary['return_pct'] == 0


def test_rebalance_rules_exist(pm):
    """测试调仓规则覆盖所有关键路径"""
    # 进场→各信号
    for target in ['进场', '加仓', '持有', '关注', '减仓', '出场']:
        assert ('进场', target) in pm.REBALANCE_RULES
    # 加仓→各信号
    for target in ['加仓', '持有', '减仓', '出场']:
        assert ('加仓', target) in pm.REBALANCE_RULES
    # 持有→各信号
    for target in ['持有', '减仓', '出场']:
        assert ('持有', target) in pm.REBALANCE_RULES


def test_run_with_empty_signals(pm):
    """测试空信号不崩溃"""
    result = pm.run(pd.DataFrame(), '20260714')
    assert result['actions'] == []
    assert result['event_messages'] == []
    assert 'portfolio_summary' in result
```

- [ ] **Step 4: 运行测试**

Run: `cd c:\Users\Admin\Documents\TraeSpace\板块热度观察 && python -m pytest tests/test_portfolio_manager.py -v`
Expected: 6 tests PASS

- [ ] **Step 5: Commit**

```bash
git add src/portfolio/ tests/test_portfolio_manager.py
git commit -m "feat: add PortfolioManager with auto-rebalance and signal-weighted position sizing"
```

---

## Task 3: 信号跟踪器

**Files:**
- Create: `src/portfolio/signal_tracker.py`
- Create: `tests/test_signal_tracker.py`

- [ ] **Step 1: 创建 `src/portfolio/signal_tracker.py`**

```python
"""
信号准确率跟踪器

功能：
1. 回溯N天前信号，验证预测准确性
2. 计算5日/10日方向准确率
3. 生成准确率统计报告（用于周末复盘）
"""

import sys
from pathlib import Path
from datetime import datetime, timedelta
from typing import Dict, List, Optional
import pandas as pd
from loguru import logger

sys.path.insert(0, str(Path(__file__).parent.parent))
from cache_manager import DataCacheManager


class SignalTracker:
    """信号准确率跟踪器"""

    def __init__(self, project_root: str = '.'):
        self.cm = DataCacheManager(project_root=str(Path(project_root)))

    def evaluate_pending_signals(self, trade_date: str):
        """回溯验证未评估的信号

        Args:
            trade_date: 当前交易日期 YYYYMMDD
        """
        all_signals = self.cm.read_signal_performance()
        if all_signals.empty:
            return

        unevaluated = all_signals[all_signals['is_correct_10d'].isna()]
        if unevaluated.empty:
            return

        current_date = datetime.strptime(trade_date, '%Y%m%d')

        for _, record in unevaluated.iterrows():
            signal_date = datetime.strptime(record['signal_date'], '%Y%m%d')
            days_diff = (current_date - signal_date).days

            ts_code = record['ts_code']
            entry_price = record.get('entry_price')

            if entry_price is None or pd.isna(entry_price):
                continue

            # 获取5日和10日后的价格
            return_5d = None
            return_10d = None
            direction_5d = None
            direction_10d = None
            is_correct_5d = None
            is_correct_10d = None

            predicted = record.get('predicted_direction', '')

            if days_diff >= 5:
                price_5d = self._get_price_on_date(ts_code, signal_date, 5)
                if price_5d:
                    return_5d = (price_5d - entry_price) / entry_price
                    direction_5d = '看多' if return_5d > 0 else '看空'
                    is_correct_5d = 1 if direction_5d == predicted else 0

            if days_diff >= 10:
                price_10d = self._get_price_on_date(ts_code, signal_date, 10)
                if price_10d:
                    return_10d = (price_10d - entry_price) / entry_price
                    direction_10d = '看多' if return_10d > 0 else '看空'
                    is_correct_10d = 1 if direction_10d == predicted else 0

            if is_correct_5d is not None or is_correct_10d is not None:
                self.cm.update_signal_performance(
                    record_id=int(record['id']),
                    return_5d=return_5d, return_10d=return_10d,
                    direction_5d=direction_5d, direction_10d=direction_10d,
                    is_correct_5d=is_correct_5d, is_correct_10d=is_correct_10d
                )
                logger.info(f"信号验证: {record['name']} {record['signal_type']} → 5d:{is_correct_5d} 10d:{is_correct_10d}")

    def _get_price_on_date(self, ts_code: str, signal_date: datetime, days_after: int) -> Optional[float]:
        """获取信号日N天后的收盘价"""
        target_date = signal_date + timedelta(days=days_after)
        target_str = target_date.strftime('%Y%m%d')
        try:
            df = self.cm.read_data('stock_daily', ts_code=ts_code,
                                   start_date=target_str, end_date=target_str)
            if not df.empty:
                return float(df.iloc[0]['close'])
            # 尝试向后找最近交易日
            end_search = (target_date + timedelta(days=5)).strftime('%Y%m%d')
            df = self.cm.read_data('stock_daily', ts_code=ts_code,
                                   start_date=target_str, end_date=end_search)
            if not df.empty:
                return float(df.iloc[0]['close'])
            return None
        except Exception:
            return None

    def get_accuracy_report(self, lookback_days: int = 30) -> Dict:
        """生成准确率统计报告

        Args:
            lookback_days: 回溯天数

        Returns:
            dict: 准确率统计
        """
        all_signals = self.cm.read_signal_performance(evaluated_only=True)
        if all_signals.empty:
            return {
                'total_signals': 0,
                'accuracy_5d': None,
                'accuracy_10d': None,
                'by_signal_type': {},
                'message': '暂无已验证信号',
            }

        cutoff = (datetime.now() - timedelta(days=lookback_days)).strftime('%Y%m%d')
        recent = all_signals[all_signals['signal_date'] >= cutoff]

        total = len(recent)
        correct_5d = recent['is_correct_5d'].dropna()
        correct_10d = recent['is_correct_10d'].dropna()

        acc_5d = int(correct_5d.sum()) / len(correct_5d) * 100 if len(correct_5d) > 0 else None
        acc_10d = int(correct_10d.sum()) / len(correct_10d) * 100 if len(correct_10d) > 0 else None

        # 按信号类型分组
        by_type = {}
        for sig_type in recent['signal_type'].unique():
            subset = recent[recent['signal_type'] == sig_type]
            sub_correct = subset['is_correct_10d'].dropna()
            if len(sub_correct) > 0:
                by_type[sig_type] = {
                    'count': len(subset),
                    'accuracy': int(sub_correct.sum()) / len(sub_correct) * 100,
                }

        return {
            'total_signals': total,
            'accuracy_5d': round(acc_5d, 1) if acc_5d else None,
            'accuracy_10d': round(acc_10d, 1) if acc_10d else None,
            'by_signal_type': by_type,
            'message': f'近{lookback_days}天共{total}个信号，5日准确率{acc_5d:.1f}%，10日准确率{acc_10d:.1f}%' if acc_5d and acc_10d else '数据不足',
        }
```

- [ ] **Step 2: 创建测试文件 `tests/test_signal_tracker.py`**

```python
"""信号跟踪器单元测试"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent / 'src'))

import pytest
from portfolio.signal_tracker import SignalTracker


@pytest.fixture
def tracker(tmp_path):
    return SignalTracker(project_root=str(tmp_path))


def test_empty_report(tracker):
    """测试空数据报告"""
    report = tracker.get_accuracy_report()
    assert report['total_signals'] == 0
    assert report['accuracy_5d'] is None
    assert '暂无' in report['message']
```

- [ ] **Step 3: 运行测试**

Run: `cd c:\Users\Admin\Documents\TraeSpace\板块热度观察 && python -m pytest tests/test_signal_tracker.py -v`
Expected: 1 test PASS

- [ ] **Step 4: Commit**

```bash
git add src/portfolio/signal_tracker.py tests/test_signal_tracker.py
git commit -m "feat: add SignalTracker for signal accuracy backtesting"
```

---

## Task 4: 推送格式化器

**Files:**
- Create: `src/portfolio/report_formatter.py`

- [ ] **Step 1: 创建 `src/portfolio/report_formatter.py`**

```python
"""
推送内容格式化器

生成三种推送格式：
1. 晨报持仓段（嵌入现有晨报）
2. 事件快报（信号变化时即时推送）
3. 周末复盘（每周日推送）
"""

from typing import Dict, List
from loguru import logger


class ReportFormatter:
    """推送内容格式化器"""

    @staticmethod
    def format_morning_portfolio(summary: Dict) -> str:
        """格式化晨报持仓段

        Args:
            summary: PortfolioManager._get_summary() 返回的摘要字典

        Returns:
            str: Markdown格式的持仓段
        """
        if not summary or summary.get('num_holdings', 0) == 0:
            return "━━━ 📋 持仓 ━━━\n暂无持仓，等待信号触发建仓"

        lines = []
        holdings = summary.get('holdings', [])

        # 分区：需要操作 vs 正常
        need_action = [h for h in holdings if h.get('suggested_action', '') not in ('', '持有')]
        normal = [h for h in holdings if h.get('suggested_action', '') in ('', '持有')]

        # 需要操作
        if need_action:
            lines.append("━━━ 🔴 需要操作 ━━━")
            for h in need_action:
                action = h.get('suggested_action', '')
                entry = h.get('entry_price', 0)
                lines.append(
                    f"• {h['name']}（{h['ts_code']}）：{action}\n"
                    f"  入场 {entry:.3f} → 持仓{h['quantity']}股"
                )

        # 持仓正常
        if normal:
            lines.append("━━━ 🟢 持仓正常 ━━━")
            for h in normal:
                entry = h.get('entry_price', 0)
                sig = h.get('current_signal', '持有')
                lines.append(
                    f"• {h['name']}（{h['ts_code']}）：{sig}\n"
                    f"  入场 {entry:.3f} → 持仓{h['quantity']}股"
                )

        # 组合总览
        lines.append("━━━ 💰 组合总览 ━━━")
        total = summary.get('total_asset', 0)
        cash = summary.get('cash', 0)
        ret = summary.get('return_pct', 0)
        ret_emoji = "📈" if ret > 0 else "📉" if ret < 0 else "➡️"
        lines.append(
            f"总资产: ¥{total:,.0f} ({ret_emoji}{ret:+.2f}%) | "
            f"现金: ¥{cash:,.0f} | 持仓: {summary['num_holdings']}只"
        )

        return "\n".join(lines)

    @staticmethod
    def format_event_alert(event_messages: List[str]) -> str:
        """格式化事件快报

        Args:
            event_messages: PortfolioManager.run() 返回的事件消息列表

        Returns:
            str: Markdown格式的事件快报
        """
        if not event_messages:
            return ""

        lines = ["⚡ 信号快报", ""]
        lines.extend(event_messages)
        lines.append("")
        lines.append("⚠️ 以上为模拟组合自动操作，仅供参考")
        return "\n".join(lines)

    @staticmethod
    def format_weekly_review(summary: Dict, accuracy_report: Dict,
                             week_trades: List[Dict] = None) -> str:
        """格式化周末复盘

        Args:
            summary: 组合摘要
            accuracy_report: 信号准确率报告
            week_trades: 本周交易记录列表

        Returns:
            str: Markdown格式的周末复盘
        """
        lines = ["📋 周度复盘", ""]

        # 组合表现
        lines.append("━━━ 📈 组合表现 ━━━")
        total = summary.get('total_asset', 0)
        ret = summary.get('return_pct', 0)
        initial = summary.get('initial_capital', 500000)
        lines.append(f"累计收益: ¥{total - initial:,.0f} ({ret:+.2f}%)")
        lines.append(f"总资产: ¥{total:,.0f} | 现金: ¥{summary.get('cash', 0):,.0f}")
        lines.append("")

        # 本周操作
        lines.append("━━━ 🔄 本周操作 ━━━")
        if week_trades:
            for t in week_trades:
                action_emoji = "买入" if t.get('action') == 'buy' else "卖出"
                lines.append(
                    f"{action_emoji} {t.get('name', '')} {t.get('quantity', 0)}股 "
                    f"@ {t.get('price', 0):.3f}"
                )
        else:
            lines.append("本周无操作")
        lines.append("")

        # 信号准确率
        lines.append("━━━ 📊 信号准确率 ━━━")
        acc_5d = accuracy_report.get('accuracy_5d')
        acc_10d = accuracy_report.get('accuracy_10d')
        total_signals = accuracy_report.get('total_signals', 0)
        if acc_5d is not None and acc_10d is not None:
            lines.append(f"信号数: {total_signals}")
            lines.append(f"5日准确率: {acc_5d}% | 10日准确率: {acc_10d}%")
        else:
            lines.append(accuracy_report.get('message', '暂无数据'))
        lines.append("")

        # 按信号类型分组
        by_type = accuracy_report.get('by_signal_type', {})
        if by_type:
            lines.append("按信号类型:")
            for sig_type, stats in by_type.items():
                lines.append(f"  {sig_type}: {stats['count']}个, 准确率{stats['accuracy']:.0f}%")

        return "\n".join(lines)
```

- [ ] **Step 2: 验证格式化器能正常工作**

Run: `python -c "import sys; sys.path.insert(0,'src'); from portfolio.report_formatter import ReportFormatter; print(ReportFormatter.format_morning_portfolio({'num_holdings':0}))"`

- [ ] **Step 3: Commit**

```bash
git add src/portfolio/report_formatter.py
git commit -m "feat: add ReportFormatter for morning/event/weekly push formats"
```

---

## Task 5: 改造晨报 + Pipeline集成

**Files:**
- Modify: `src/daily_digest/digest_builder.py` (新增 `build_portfolio_summary()` 方法)
- Modify: `scripts/run_full_pipeline.py` (阶段4新增组合管理 + 事件快报推送)

- [ ] **Step 1: 在 `digest_builder.py` 中新增持仓摘要方法**

在 `build_full_digest()` 方法所在类中新增：

```python
def build_portfolio_summary(self) -> str:
    """构建持仓摘要段（晨报用）"""
    try:
        from portfolio.portfolio_manager import PortfolioManager
        from portfolio.report_formatter import ReportFormatter
        pm = PortfolioManager(str(self.project_root) if hasattr(self, 'project_root') else '.')
        summary = pm._get_summary()
        return ReportFormatter.format_morning_portfolio(summary)
    except Exception as e:
        return f"━━━ 📋 持仓 ━━━\n持仓数据暂不可用"
```

在 `build_full_digest()` 的 `parts` 列表中，在风险等级之后、今日要点之前插入：

```python
self.build_portfolio_summary(),
"",
```

- [ ] **Step 2: 在 `run_full_pipeline.py` 阶段4中新增组合管理**

在现有短线信号推送代码之后新增（约第115行后）：

```python
# ===== 阶段4b: 模拟组合管理 =====
logger.info("\n【阶段4b】模拟组合管理...")
try:
    from portfolio.portfolio_manager import PortfolioManager
    from portfolio.signal_tracker import SignalTracker
    from portfolio.report_formatter import ReportFormatter

    pf_cfg = config.get('portfolio', {})
    if pf_cfg.get('enabled', True):
        # 获取最新交易日期
        from utils import _get_last_trade_date
        trade_date = _get_last_trade_date()

        # 获取信号DataFrame（从builder复用）
        builder2 = ShortSignalBuilder(str(project_root))
        signals_df = builder2._load_zscore_data()
        if signals_df is not None and not signals_df.empty:
            from etf_signal_generator import ETFSignalGenerator
            gen = ETFSignalGenerator(config)
            signals_df = gen.generate_all_signals(signals_df)

        # 执行组合管理
        pm = PortfolioManager(str(project_root))
        result = pm.run(signals_df, trade_date)

        # 信号准确率回溯
        tracker = SignalTracker(str(project_root))
        tracker.evaluate_pending_signals(trade_date)

        # 推送事件快报（仅当有信号变化时）
        event_msgs = result.get('event_messages', [])
        if event_msgs:
            alert_msg = ReportFormatter.format_event_alert(event_msgs)
            if alert_msg:
                pusher.send(alert_msg)
                logger.info(f"✓ 事件快报推送成功 ({len(event_msgs)}条)")
        else:
            logger.info("✓ 无信号变化，跳过事件快报")

        logger.info(f"✓ 组合管理完成: {len(result.get('actions', []))}个操作")
    else:
        logger.info("✓ 模拟组合管理已禁用")
except Exception as e:
    logger.error(f"模拟组合管理失败（不影响数据更新）: {e}")
    import traceback
    traceback.print_exc()
```

- [ ] **Step 3: 验证Pipeline集成**

Run: `cd c:\Users\Admin\Documents\TraeSpace\板块热度观察 && python -c "
import sys; sys.path.insert(0,'src'); sys.path.insert(0,'scripts')
from portfolio.portfolio_manager import PortfolioManager
from portfolio.signal_tracker import SignalTracker
from portfolio.report_formatter import ReportFormatter
pm = PortfolioManager('.')
summary = pm._get_summary()
print('Summary:', summary)
print(ReportFormatter.format_morning_portfolio(summary))
print('OK')
"`

- [ ] **Step 4: Commit**

```bash
git add src/daily_digest/digest_builder.py scripts/run_full_pipeline.py
git commit -m "feat: integrate portfolio management into pipeline and morning digest"
```

---

## Task 6: 端到端验证

- [ ] **Step 1: 运行全部测试**

Run: `cd c:\Users\Admin\Documents\TraeSpace\板块热度观察 && python -m pytest tests/test_portfolio_manager.py tests/test_signal_tracker.py -v`
Expected: All PASS

- [ ] **Step 2: HARNESS基线验证**

Run: `cd c:\Users\Admin\Documents\TraeSpace\板块热度观察 && python scripts/harness.py`
Expected: 12项基线全部通过

- [ ] **Step 3: 手动触发Pipeline验证**

Run: `cd c:\Users\Admin\Documents\TraeSpace\板块热度观察 && python scripts/run_full_pipeline.py 2>&1 | Select-Object -Last 20`
Expected: 阶段4b输出"组合管理完成"

- [ ] **Step 4: 验证Telegram推送**

检查Telegram是否收到事件快报（如果当天有信号变化）

- [ ] **Step 5: 验证晨报持仓段**

Run: `cd c:\Users\Admin\Documents\TraeSpace\板块热度观察 && python -c "
import sys; sys.path.insert(0,'src')
from daily_digest.digest_builder import DigestBuilder
b = DigestBuilder('.')
b.load_data()
msg = b.build_full_digest()
print(msg[:500])
"`

- [ ] **Step 6: 最终Commit**

```bash
git add -A
git commit -m "feat: notification system v2.0 - portfolio management + smart push"
```

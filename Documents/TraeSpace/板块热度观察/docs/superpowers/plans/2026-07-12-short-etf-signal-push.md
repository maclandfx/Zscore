# 盘后短线ETF信号Telegram推送 实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 每日15:30数据更新完成后，自动推送基于Z-Score+资金流交叉验证的ETF短线操作建议到Telegram。

**Architecture:** 新增 `src/short_signal/signal_builder.py` 模块，复用 `ETFSignalGenerator` 生成信号，叠加 `sector_flow_daily` 资金流验证，组装Markdown消息后通过 `TelegramPusher` 推送。在 `run_full_pipeline.py` 末尾追加阶段4触发推送。

**Tech Stack:** Python, Streamlit(无), pandas, sqlite3, loguru, requests(Telegram Bot API)

---

### Task 1: 新增 short_signal_cache 缓存表

**Files:**
- Modify: `src/cache_manager.py` — `_init_database()` 方法末尾追加建表SQL

- [ ] **Step 1: 在 _init_database() 末尾追加 short_signal_cache 建表**

在 `src/cache_manager.py` 的 `_init_database()` 方法中，找到最后一个 `CREATE TABLE IF NOT EXISTS` 语句（`ffc_daily` 表），在其后追加：

```python
            # 短线信号推送缓存
            conn.execute('''
                CREATE TABLE IF NOT EXISTS short_signal_cache (
                    trade_date TEXT PRIMARY KEY,
                    summary_json TEXT NOT NULL,
                    pushed_at TEXT
                )
            ''')
            conn.commit()
```

注意：在现有的 `conn.execute(...)` 和 `conn.commit()` 模式之后追加，保持缩进一致。用 Grep 确认 `_init_database` 中 `ffc_daily` 建表位置，在其后插入。

- [ ] **Step 2: 验证语法**

Run: `cd "c:\Users\Admin\Documents\TraeSpace\板块热度观察" && python -c "import py_compile; py_compile.compile('src/cache_manager.py', doraise=True); print('OK')"`

- [ ] **Step 3: Commit**

```bash
git add src/cache_manager.py
git commit -m "feat: add short_signal_cache table for ETF signal push"
```

---

### Task 2: 新增 ShortSignalBuilder 模块

**Files:**
- Create: `src/short_signal/__init__.py`
- Create: `src/short_signal/signal_builder.py`

- [ ] **Step 1: 创建 `src/short_signal/__init__.py`**

```python
```

空文件，使目录成为Python包。

- [ ] **Step 2: 创建 `src/short_signal/signal_builder.py`**

```python
"""短线ETF信号构建器 — Z-Score信号 + 资金流交叉验证 → Telegram Markdown"""

import json
import sqlite3
from datetime import datetime
from typing import Dict, List, Optional

import pandas as pd
from loguru import logger

from cache_manager import DataCacheManager
from etf_signal_generator import ETFSignalGenerator, ETF_MAPPING
from utils import load_config


# 信号→emoji映射
_SIGNAL_EMOJI = {
    '进场': '🟢',
    '加仓': '🟢',
    '减仓': '🔴',
    '出场': '🔴',
    '关注': '🟡',
}

# 推送分组顺序
_SIGNAL_GROUPS = [
    ('进场/加仓', ['进场', '加仓']),
    ('减仓/出场', ['减仓', '出场']),
    ('关注', ['关注']),
]


class ShortSignalBuilder:
    """构建盘后短线ETF信号Telegram消息"""

    def __init__(self, project_root: str = '.'):
        self.cm = DataCacheManager(project_root=project_root)
        self.config = load_config()
        self.gen = ETFSignalGenerator()
        self.skip_signals = {'持有', '观望'}  # 默认跳过

        # 读取配置覆盖
        ss_cfg = self.config.get('daily_digest', {}).get('short_signal', {})
        if ss_cfg:
            extra_skips = ss_cfg.get('skip_signals', [])
            if extra_skips:
                self.skip_signals = set(extra_skips)

    def build(self) -> str:
        """构建短线ETF信号Markdown消息。无信号时返回空字符串。"""
        # 1. 读取最新Z-Score数据（行业板块）
        zscore_df = self._load_zscore_data()
        if zscore_df.empty:
            logger.warning("Z-Score数据为空，跳过短线信号构建")
            return ''

        # 2. 生成信号
        signals_df = self.gen.generate_all_signals(zscore_df)

        # 3. 过滤跳过的信号类型
        signals_df = signals_df[~signals_df['signal'].isin(self.skip_signals)]
        if signals_df.empty:
            return self._build_empty_message(zscore_df)

        # 4. 读取当日资金流
        flow_map = self._load_flow_data()
        has_flow = bool(flow_map)

        # 5. 叠加资金流验证，构建消息
        return self._build_signal_message(signals_df, flow_map, has_flow, zscore_df)

    def _load_zscore_data(self) -> pd.DataFrame:
        """从缓存读取最新行业板块Z-Score数据"""
        try:
            # 读取sw_daily获取最新日期
            conn = self.cm._get_connection(readonly=True)
            latest = pd.read_sql(
                "SELECT MAX(trade_date) as max_date FROM sw_daily", conn
            )
            conn.close()

            if latest.empty or pd.isna(latest.iloc[0]['max_date']):
                return pd.DataFrame()

            latest_date = str(latest.iloc[0]['max_date'])

            # 从processed目录读取最新zscore CSV（step5生成）
            import os
            processed_dir = os.path.join(
                self.cm.project_root if hasattr(self.cm, 'project_root') else '.',
                'data', 'processed'
            )
            # 查找最新zscore文件
            zscore_files = [
                f for f in os.listdir(processed_dir)
                if f.startswith('zscore_data_') and f.endswith('.csv')
            ]
            if not zscore_files:
                return pd.DataFrame()

            zscore_files.sort(reverse=True)
            df = pd.read_csv(os.path.join(processed_dir, zscore_files[0]))
            # 仅保留最新日期
            df = df[df['trade_date'] == int(latest_date)]
            return df
        except Exception as e:
            logger.warning(f"读取Z-Score数据失败: {e}")
            return pd.DataFrame()

    def _load_flow_data(self) -> Dict[str, float]:
        """从sector_flow_daily读取当日行业板块主力净流入（亿元）"""
        try:
            conn = self.cm._get_connection(readonly=True)
            latest = pd.read_sql(
                "SELECT MAX(trade_date) as max_date FROM sector_flow_daily WHERE sector_type='industry'",
                conn
            )
            conn.close()

            if latest.empty or pd.isna(latest.iloc[0]['max_date']):
                return {}

            latest_date = str(latest.iloc[0]['max_date'])
            conn = self.cm._get_connection(readonly=True)
            df = pd.read_sql(
                "SELECT sector_name, main_net FROM sector_flow_daily "
                "WHERE trade_date=? AND sector_type='industry'",
                conn, params=(latest_date,)
            )
            conn.close()

            return dict(zip(df['sector_name'], df['main_net']))
        except Exception as e:
            logger.warning(f"读取资金流数据失败: {e}")
            return {}

    def _build_signal_message(
        self, signals_df: pd.DataFrame, flow_map: Dict[str, float],
        has_flow: bool, zscore_df: pd.DataFrame
    ) -> str:
        """构建完整信号消息"""
        # 获取交易日期
        trade_date = zscore_df['trade_date'].max()
        if len(str(trade_date)) == 8:
            dt = datetime.strptime(str(trade_date), '%Y%m%d')
            date_str = dt.strftime('%Y-%m-%d')
            weekday = ['一', '二', '三', '四', '五', '六', '日'][dt.weekday()]
        else:
            date_str = str(trade_date)
            weekday = ''

        lines = [f"🎯 短线ETF操作建议 | {date_str} 周{weekday}", ""]

        # 缓存摘要（用于08:00早报回顾）
        summary = []

        for group_label, signal_types in _SIGNAL_GROUPS:
            group_df = signals_df[signals_df['signal'].isin(signal_types)]
            if group_df.empty:
                continue

            lines.append(f"【{group_label}】({len(group_df)}个)")

            for _, row in group_df.iterrows():
                name = row['sector_name']
                signal = row['signal']
                z_val = row.get('z_composite', 0)
                position = row.get('position', '')
                etfs = row.get('etfs', [])
                reason = row.get('reason', '')

                emoji = _SIGNAL_EMOJI.get(signal, '⚪')
                z_display = f"{z_val:.2f}" if pd.notna(z_val) else 'N/A'

                # ETF显示：代码→名称简化
                etf_str = self._format_etfs(etfs)

                # 资金流验证
                flow_str = self._format_flow_verification(name, signal, flow_map, has_flow)

                lines.append(f"{emoji} {name} Z={z_display} {signal} | 仓位{position}")
                if etf_str:
                    lines.append(f"   ETF: {etf_str}")
                if flow_str:
                    lines.append(f"   资金: {flow_str}")
                if reason:
                    lines.append(f"   理由: {reason}")
                lines.append("")

                # 摘要
                summary.append({
                    'signal': signal,
                    'sector': name,
                    'z': round(z_val, 2) if pd.notna(z_val) else None,
                    'etfs': etfs,
                })

        lines.append(f"数据时间: {trade_date} | 信号基于Z-Score四维模型+资金流确认")

        # 缓存摘要
        self._cache_summary(str(trade_date), summary)

        return "\n".join(lines)

    def _build_empty_message(self, zscore_df: pd.DataFrame) -> str:
        """无明确信号时的精简消息"""
        trade_date = zscore_df['trade_date'].max()
        avg_z = zscore_df['z_composite'].mean() if 'z_composite' in zscore_df.columns else 0

        if len(str(trade_date)) == 8:
            dt = datetime.strptime(str(trade_date), '%Y%m%d')
            date_str = dt.strftime('%Y-%m-%d')
            weekday = ['一', '二', '三', '四', '五', '六', '日'][dt.weekday()]
        else:
            date_str = str(trade_date)
            weekday = ''

        return (
            f"📊 短线ETF操作建议 | {date_str} 周{weekday}\n"
            f"今日无明确信号，市场处于观望状态。"
            f"平均Z-Score: {avg_z:.2f}"
        )

    def _format_etfs(self, etfs) -> str:
        """格式化ETF列表为可读字符串"""
        if not etfs:
            return ''
        # etfs 来自 ETF_MAPPING，格式如 "512400.SH"
        # 简化显示：去掉交易所后缀
        names = []
        for code in etfs:
            clean = code.replace('.SH', '').replace('.SZ', '')
            names.append(clean)
        return ' '.join(names)

    def _format_flow_verification(
        self, sector_name: str, signal: str,
        flow_map: Dict[str, float], has_flow: bool
    ) -> str:
        """生成资金流验证文本"""
        if not has_flow:
            return '数据暂缺'

        main_net = flow_map.get(sector_name)
        if main_net is None:
            return '数据暂缺'

        # main_net 单位：亿元
        abs_val = abs(main_net)
        if abs_val >= 1:
            amount_str = f"{abs_val:.1f}亿"
        else:
            amount_str = f"{abs_val * 10000:.0f}万"

        if signal in ('进场', '加仓'):
            if main_net > 0:
                return f"主力净流入{amount_str} ✅"
            else:
                return f"主力净流出{amount_str} ⚠️背离"
        elif signal in ('减仓', '出场'):
            if main_net < 0:
                return f"主力净流出{amount_str} ✅"
            else:
                return f"主力净流入{amount_str} ⚠️背离"
        elif signal == '关注':
            if main_net > 0:
                return f"主力净流入{amount_str} ✅"
            else:
                return ''
        return ''

    def _cache_summary(self, trade_date: str, summary: List[Dict]):
        """将信号摘要写入缓存表，供08:00早报读取"""
        try:
            conn = self.cm._get_connection(readonly=False)
            conn.execute(
                "INSERT OR REPLACE INTO short_signal_cache (trade_date, summary_json, pushed_at) "
                "VALUES (?, ?, ?)",
                (trade_date, json.dumps(summary, ensure_ascii=False),
                 datetime.now().isoformat())
            )
            conn.commit()
            conn.close()
        except Exception as e:
            logger.warning(f"缓存信号摘要失败: {e}")
```

- [ ] **Step 3: 验证语法**

Run: `cd "c:\Users\Admin\Documents\TraeSpace\板块热度观察" && python -c "import py_compile; py_compile.compile('src/short_signal/signal_builder.py', doraise=True); print('OK')"`

- [ ] **Step 4: Commit**

```bash
git add src/short_signal/__init__.py src/short_signal/signal_builder.py
git commit -m "feat: add ShortSignalBuilder for ETF signal push"
```

---

### Task 3: 追加 pipeline 阶段4 + 配置

**Files:**
- Modify: `scripts/run_full_pipeline.py` — 追加阶段4
- Modify: `config/config.yaml` — 追加 short_signal 配置

- [ ] **Step 1: 在 config.yaml 的 daily_digest 节下追加 short_signal 配置**

在 `config/config.yaml` 第221行（`retry_interval: 10`）之后追加：

```yaml
  short_signal:
    enabled: true
    skip_signals:
      - 持有
      - 观望
```

- [ ] **Step 2: 修改 run_full_pipeline.py — 更新文档字符串和阶段计数**

将第3行的文档字符串：

```python
"""
完整数据流水线：daily_update → auto_repair → morning_report

Usage:
    python scripts/run_full_pipeline.py [target_date]
"""
```

改为：

```python
"""
完整数据流水线：daily_update → auto_repair → morning_report → short_signal_push

Usage:
    python scripts/run_full_pipeline.py [target_date]
"""
```

- [ ] **Step 3: 修改 run_full_pipeline.py — 更新阶段3标题**

将第80行：

```python
    # ===== 阶段3: 生成报告 =====
```

保持不变（阶段3标题正确）。

- [ ] **Step 4: 在 run_full_pipeline.py 阶段3之后、最终日志之前，追加阶段4**

将第88-92行：

```python
    logger.info("\n" + "=" * 70)
    logger.info(f"【完整数据流水线】完成")
    logger.info("=" * 70)
```

替换为：

```python
    # ===== 阶段4: 短线信号推送 =====
    logger.info("\n【阶段4/4】推送短线ETF信号...")
    try:
        from short_signal.signal_builder import ShortSignalBuilder
        from daily_digest.pusher import TelegramPusher

        ss_cfg = config.get('daily_digest', {}).get('short_signal', {})
        if ss_cfg.get('enabled', True):
            builder = ShortSignalBuilder(str(project_root))
            msg = builder.build()
            if msg:
                tg_cfg = config.get('daily_digest', {}).get('telegram', {})
                pusher = TelegramPusher(
                    bot_token=tg_cfg.get('bot_token', ''),
                    chat_id=tg_cfg.get('chat_id', ''),
                    max_length=config.get('daily_digest', {}).get('max_message_length', 4000),
                    retry_count=config.get('daily_digest', {}).get('retry_count', 3),
                    retry_interval=config.get('daily_digest', {}).get('retry_interval', 10),
                )
                pusher.send(msg)
                logger.info("✓ 短线信号推送成功")
            else:
                logger.info("✓ 无信号，跳过推送")
        else:
            logger.info("✓ 短线信号推送已禁用 (short_signal.enabled=false)")
    except Exception as e:
        logger.error(f"短线信号推送失败（不影响数据更新）: {e}")

    logger.info("\n" + "=" * 70)
    logger.info(f"【完整数据流水线】完成")
    logger.info("=" * 70)
```

- [ ] **Step 5: 验证语法**

Run: `cd "c:\Users\Admin\Documents\TraeSpace\板块热度观察" && python -c "import py_compile; py_compile.compile('scripts/run_full_pipeline.py', doraise=True); print('OK')"`

- [ ] **Step 6: Commit**

```bash
git add scripts/run_full_pipeline.py config/config.yaml
git commit -m "feat: add pipeline stage 4 for short ETF signal push"
```

---

### Task 4: 08:00 早报增加隔夜信号回顾

**Files:**
- Modify: `src/daily_digest/digest_builder.py` — `build_full_digest()` 末尾追加段落

- [ ] **Step 1: 在 DigestBuilder.build_full_digest() 的 parts 列表末尾追加隔夜回顾**

将 `src/daily_digest/digest_builder.py` 第289行：

```python
            f"数据时间: {trade_date} | 下次更新: 下一交易日",
        ]
        return "\n".join(parts)
```

替换为：

```python
            f"数据时间: {trade_date} | 下次更新: 下一交易日",
            "",
            self._build_overnight_signals(),
        ]
        return "\n".join(parts)
```

- [ ] **Step 2: 在 DigestBuilder 类末尾（`_trend_direction` 方法之后）新增 `_build_overnight_signals` 方法**

在 `src/daily_digest/digest_builder.py` 的 `_trend_direction` 方法之后（约第312行后）追加：

```python
    def _build_overnight_signals(self) -> str:
        """从short_signal_cache读取昨日盘后信号摘要"""
        try:
            conn = self.cm._get_connection(readonly=True)
            # 读取最近一个交易日的信号
            row = pd.read_sql(
                "SELECT trade_date, summary_json FROM short_signal_cache "
                "ORDER BY trade_date DESC LIMIT 1",
                conn
            )
            conn.close()

            if row.empty:
                return ''

            trade_date = str(row.iloc[0]['trade_date'])
            summary = json.loads(row.iloc[0]['summary_json'])

            if not summary:
                return ''

            # 格式化为一行
            items = []
            for s in summary:
                emoji = _SIGNAL_EMOJI.get(s['signal'], '⚪')
                items.append(f"{emoji}{s['sector']}({s['signal']})")

            if len(trade_date) == 8:
                dt = datetime.strptime(trade_date, '%Y%m%d')
                date_label = dt.strftime('%m-%d')
            else:
                date_label = trade_date

            lines = [
                f"【{date_label}隔夜信号回顾】",
                ' '.join(items),
                "关注今日开盘后这些板块的延续性。",
            ]
            return "\n".join(lines)
        except Exception:
            return ''
```

同时在文件顶部的 import 区域（第4行之后）确认 `import json` 已存在。如果不存在则添加。

注意：`_SIGNAL_EMOJI` 在 `signal_builder.py` 中定义，`digest_builder.py` 不能直接导入（避免循环依赖）。在 `_build_overnight_signals` 方法内部直接定义局部映射：

```python
            _emoji = {'进场': '🟢', '加仓': '🟢', '减仓': '🔴', '出场': '🔴', '关注': '🟡'}
```

替换方法中的 `_SIGNAL_EMOJI` 为 `_emoji`。

- [ ] **Step 3: 验证语法**

Run: `cd "c:\Users\Admin\Documents\TraeSpace\板块热度观察" && python -c "import py_compile; py_compile.compile('src/daily_digest/digest_builder.py', doraise=True); print('OK')"`

- [ ] **Step 4: Commit**

```bash
git add src/daily_digest/digest_builder.py
git commit -m "feat: add overnight signal recap to morning digest"
```

---

### Task 5: 端到端验证

**Files:**
- No new files — 验证现有代码

- [ ] **Step 1: 单元验证 ShortSignalBuilder.build() 输出**

Run: `cd "c:\Users\Admin\Documents\TraeSpace\板块热度观察" && python -c "from short_signal.signal_builder import ShortSignalBuilder; b = ShortSignalBuilder('.'); msg = b.build(); print(msg[:500] if msg else 'EMPTY'); print('---'); print(f'Length: {len(msg)}')"` 

Expected: 输出包含 "🎯 短线ETF操作建议" 的Markdown文本，或 "EMPTY"（若无信号数据）。长度应在 4000 字符以内。

- [ ] **Step 2: HARNESS 验证无退化**

Run: `cd "c:\Users\Admin\Documents\TraeSpace\板块热度观察" && python scripts/harness.py verify`

Expected: 所有基线指标匹配，"HARNESS 通过"

- [ ] **Step 3: 验证 short_signal_cache 表创建**

Run: `cd "c:\Users\Admin\Documents\TraeSpace\板块热度观察" && python -c "from cache_manager import DataCacheManager; cm = DataCacheManager(); conn = cm._get_connection(readonly=True); print(pd.read_sql('SELECT name FROM sqlite_master WHERE type=\"table\" AND name=\"short_signal_cache\"', conn)); conn.close()"`

Expected: DataFrame 显示 `short_signal_cache` 表存在。

- [ ] **Step 4: 验证 DigestBuilder 早报包含隔夜回顾（需先有缓存数据）**

Run: `cd "c:\Users\Admin\Documents\TraeSpace\板块热度观察" && python -c "from daily_digest.digest_builder import DigestBuilder; b = DigestBuilder('.'); b.load_data(); msg = b.build_full_digest(); print('隔夜' in msg)"`

Expected: `True`（若 short_signal_cache 有数据）或 `False`（若无数据，属于正常情况）。

- [ ] **Step 5: Final commit**

```bash
git add -A
git commit -m "feat: complete short ETF signal push system (e2e verified)"
```
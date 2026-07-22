# 每日波动率早报 Telegram 推送 实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- ]`) syntax for tracking.

**Goal:** 每日08:00自动生成散户友好的波动率研判报告并通过Telegram Bot推送到用户手机。

**Architecture:** 新增 `src/daily_digest/` 模块（pusher + digest_builder），复用现有 `load_report_data`/`build_insight` 读取vol_cache数据，复用 `DataCacheManager` 读取sector_cache数据，用 `requests` 调用Telegram Bot HTTP API推送Markdown消息。入口脚本 `scripts/daily_digest.py` 由Windows任务计划08:00触发。

**Tech Stack:** Python 3, requests (已有), sqlite3, pandas, loguru (已有)

---

## File Structure

| 文件 | 职责 | 状态 |
|------|------|------|
| `src/daily_digest/__init__.py` | 模块导出 | 新建 |
| `src/daily_digest/pusher.py` | Telegram Bot推送（HTTP API + 分段 + 重试） | 新建 |
| `src/daily_digest/digest_builder.py` | 读取缓存→组装散户友好Markdown文案 | 新建 |
| `scripts/daily_digest.py` | 入口脚本（load_config→build→push） | 新建 |
| `scripts/register_digest_scheduler.ps1` | Windows任务计划注册（08:00触发） | 新建 |
| `tests/test_digest_builder.py` | digest_builder单元测试 | 新建 |
| `config/config.yaml` | 新增 `daily_digest` 配置节 | 修改 |

---

### Task 1: 配置项

**Files:**
- Modify: `config/config.yaml`

- [ ] **Step 1: 在 config.yaml 末尾新增 daily_digest 配置节**

在 `scheduler:` 同级（文件末尾）添加:

```yaml
daily_digest:
  enabled: true
  telegram:
    bot_token: "8563373506:AAF1zXSGyfP_ES_IrqluvMHlMpA3eZSHH9Q"
    chat_id: ""
  max_message_length: 4000
  retry_count: 3
  retry_interval: 10
```

- [ ] **Step 2: Commit**

```bash
git add config/config.yaml
git commit -m "feat: add daily_digest telegram config section"
```

---

### Task 2: Telegram Pusher

**Files:**
- Create: `src/daily_digest/__init__.py`
- Create: `src/daily_digest/pusher.py`
- Test: `tests/test_pusher.py`

- [ ] **Step 1: 创建模块入口**

`src/daily_digest/__init__.py`:
```python
from src.daily_digest.pusher import TelegramPusher
from src.daily_digest.digest_builder import DigestBuilder
```

- [ ] **Step 2: 写pusher的失败测试**

`tests/test_pusher.py`:
```python
import pytest
from unittest.mock import patch, MagicMock
from src.daily_digest.pusher import TelegramPusher


def test_send_disabled_returns_false():
    p = TelegramPusher(enabled=False)
    assert p.send("test") is False


def test_send_success(monkeypatch):
    calls = []
    def fake_post(url, json=None, timeout=None):
        calls.append((url, json))
        r = MagicMock()
        r.status_code = 200
        r.json.return_value = {"ok": True}
        return r
    monkeypatch.setattr("src.daily_digest.pusher.requests.post", fake_post)
    p = TelegramPusher(bot_token="fake_token", chat_id="12345", enabled=True, max_length=4000)
    assert p.send("hello") is True
    assert len(calls) == 1


def test_send_long_message_splits(monkeypatch):
    calls = []
    def fake_post(url, json=None, timeout=None):
        calls.append(url)
        r = MagicMock()
        r.status_code = 200
        r.json.return_value = {"ok": True}
        return r
    monkeypatch.setattr("src.daily_digest.pusher.requests.post", fake_post)
    p = TelegramPusher(bot_token="fake_token", chat_id="12345", enabled=True, max_length=10)
    long_msg = "A" * 50
    assert p.send(long_msg) is True
    assert len(calls) == 5  # 50 chars / 10 max = 5 messages


def test_send_retry_on_failure(monkeypatch):
    attempt = [0]
    def fake_post(url, json=None, timeout=None):
        attempt[0] += 1
        r = MagicMock()
        if attempt[0] < 3:
            r.status_code = 500
            raise Exception("timeout")
        r.status_code = 200
        r.json.return_value = {"ok": True}
        return r
    monkeypatch.setattr("src.daily_digest.pusher.requests.post", fake_post)
    p = TelegramPusher(bot_token="fake_token", chat_id="12345", enabled=True, max_length=4000, retry_count=3, retry_interval=0)
    assert p.send("test") is True
    assert attempt[0] == 3
```

- [ ] **Step 3: 运行测试确认失败**

Run: `python -m pytest tests/test_pusher.py -v`
Expected: FAIL (module not found)

- [ ] **Step 4: 实现pusher**

`src/daily_digest/pusher.py`:
```python
"""Telegram Bot 推送模块 — 纯 requests HTTP API，无第三方依赖"""
import time
from loguru import logger
import requests


class TelegramPusher:
    def __init__(
        self,
        bot_token: str = "",
        chat_id: str = "",
        enabled: bool = True,
        max_length: int = 4000,
        retry_count: int = 3,
        retry_interval: int = 10,
    ):
        self.bot_token = bot_token
        self.chat_id = chat_id
        self.enabled = enabled
        self.max_length = max_length
        self.retry_count = retry_count
        self.retry_interval = retry_interval
        self._api_base = f"https://api.telegram.org/bot{bot_token}/sendMessage"

    def send(self, markdown_text: str) -> bool:
        if not self.enabled or not self.bot_token or not self.chat_id:
            logger.warning("Telegram推送未启用或缺少配置")
            return False

        chunks = self._split_message(markdown_text)
        for i, chunk in enumerate(chunks):
            success = self._send_with_retry(chunk)
            if not success:
                logger.error(f"Telegram推送失败 (chunk {i+1}/{len(chunks)})")
                return False
            if len(chunks) > 1:
                time.sleep(1)  # 避免频率限制
        return True

    def _split_message(self, text: str) -> list:
        if len(text) <= self.max_length:
            return [text]
        chunks = []
        while text:
            cut = min(self.max_length, len(text))
            chunks.append(text[:cut])
            text = text[cut:]
        return chunks

    def _send_with_retry(self, text: str) -> bool:
        for attempt in range(self.retry_count):
            try:
                resp = requests.post(
                    self._api_base,
                    json={"chat_id": self.chat_id, "text": text, "parse_mode": "Markdown"},
                    timeout=15,
                )
                if resp.status_code == 200 and resp.json().get("ok"):
                    return True
                logger.warning(f"Telegram API返回异常: status={resp.status_code}, body={resp.text[:200]}")
            except Exception as e:
                logger.warning(f"Telegram推送第{attempt+1}次失败: {e}")
            if attempt < self.retry_count - 1:
                time.sleep(self.retry_interval)
        return False
```

- [ ] **Step 5: 运行测试确认通过**

Run: `python -m pytest tests/test_pusher.py -v`
Expected: PASS (4 tests)

- [ ] **Step 6: Commit**

```bash
git add src/daily_digest/__init__.py src/daily_digest/pusher.py tests/test_pusher.py
git commit -m "feat: add TelegramPusher with retry and message splitting"
```

---

### Task 3: Digest Builder — 数据读取

**Files:**
- Create: `src/daily_digest/digest_builder.py`
- Test: `tests/test_digest_builder.py`

- [ ] **Step 1: 写数据加载的测试**

`tests/test_digest_builder.py`:
```python
import pytest
import pandas as pd
from src.daily_digest.digest_builder import DigestBuilder


def _make_builder(mock_data=None):
    """创建builder并注入mock数据（不依赖真实数据库）"""
    b = DigestBuilder.__new__(DigestBuilder)
    b.data = mock_data or {}
    b.sector_data = {}
    return b


def test_risk_level_extreme():
    b = _make_builder({'iv_ratio': 2.83, 'iv_kechuang': 59.98, 'vix': 15.0})
    level = b.get_risk_level()
    assert level['emoji'] == '🔴'
    assert level['label'] == '高'


def test_risk_level_moderate():
    b = _make_builder({'iv_ratio': 1.4, 'iv_kechuang': 30.0, 'vix': 18.0})
    level = b.get_risk_level()
    assert level['emoji'] == '🟡'
    assert level['label'] == '中'


def test_risk_level_safe():
    b = _make_builder({'iv_ratio': 1.0, 'iv_kechuang': 20.0, 'vix': 15.0})
    level = b.get_risk_level()
    assert level['emoji'] == '🟢'
    assert level['label'] == '低'


def test_build_key_point():
    b = _make_builder({'iv_ratio': 2.83, 'iv_kechuang': 59.98, 'vix': 15.0, 'term_slope': -0.006})
    text = b.build_key_point()
    assert '科创50IV' in text
    assert '恐慌' in text or '极端' in text
    assert len(text) < 200  # 保持在2-3句


def test_iv_trend_section():
    b = _make_builder({
        'iv_kechuang': 59.98, 'iv_hs300': 21.19, 'iv_50etf': 20.99,
        'iv_ratio': 2.83, 'vix': 15.0, 'vxn': 24.89,
        'iv_history': pd.DataFrame([
            {'trade_date': '20260701', 'iv_kechuang': 0.50, 'iv_hs300': 0.24, 'iv_ratio': 2.08},
            {'trade_date': '20260710', 'iv_kechuang': 0.60, 'iv_hs300': 0.21, 'iv_ratio': 2.86},
        ])
    })
    text = b.build_iv_trend()
    assert '科创50IV' in text
    assert '沪深300IV' in text
    assert 'VIX' in text
    assert '走势判断' in text or '判断' in text


def test_sector_section():
    b = _make_builder()
    b.sector_data = {
        'zscore_top3': [('半导体', 2.3), ('AI', 1.8), ('新能源', 1.2)],
        'flow_top3': [('半导体', -192), ('电力设备', -46), ('有色金属', -30)],
    }
    text = b.build_sector_brief()
    assert '半导体' in text
    assert 'TOP' in text or '前' in text
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest tests/test_digest_builder.py -v`
Expected: FAIL (module not found)

- [ ] **Step 3: 实现digest_builder数据加载和风险等级**

`src/daily_digest/digest_builder.py`:
```python
"""每日波动率早报 — 散户友好Markdown文案组装"""
import sqlite3
from datetime import datetime
from typing import Dict, List, Any, Optional

import pandas as pd
from loguru import logger

from src.cache_manager import DataCacheManager
from src.volatility_radar.html_generator import load_report_data, build_term_structure
from src.volatility_radar.vol_cache import init_vol_tables, read_vol_table


class DigestBuilder:
    def __init__(self, project_root: str = "."):
        self.project_root = project_root
        self.cm = DataCacheManager(project_root=project_root)
        self.data: Dict[str, Any] = {}
        self.sector_data: Dict[str, Any] = {}

    def load_data(self) -> bool:
        """从两个数据库加载全部报告数据"""
        try:
            # vol_cache 数据库（波动率雷达）
            vol_db = self.cm._vol_db_path if hasattr(self.cm, '_vol_db_path') else self._find_vol_db()
            conn = sqlite3.connect(vol_db)
            init_vol_tables(conn)
            self.data = load_report_data(conn)
            self.data['term_slope'] = build_term_structure(self.data)
            conn.close()

            # sector_cache 数据库（板块Z-Score/资金流）
            with self.cm._get_connection(readonly=True) as conn2:
                self._load_sector_data(conn2)

            return True
        except Exception as e:
            logger.error(f"加载报告数据失败: {e}")
            return False

    def _find_vol_db(self) -> str:
        import os
        db_path = os.path.join(self.project_root, '..', '..', 'stock_cache', 'data', 'cache', 'sector_cache.db')
        # vol_cache 实际与 sector_cache 共用同一数据库（vol_cache 表在 sector_cache.db 中）
        return db_path

    def _load_sector_data(self, conn):
        """读取板块Z-Score TOP3和资金流TOP3"""
        try:
            # Z-Score TOP3 (最近交易日的申万一级行业Z-Score)
            zscore_df = pd.read_sql_query("""
                SELECT sector_name, zscore
                FROM sw_zscore
                ORDER BY trade_date DESC, zscore DESC
            """, conn)
            if not zscore_df.empty:
                latest_date = zscore_df['trade_date'].iloc[0]
                latest_zs = zscore_df[zscore_df['trade_date'] == latest_date].head(3)
                self.sector_data['zscore_top3'] = list(latest_zs.itertuples(index=False, name=None))
            else:
                self.sector_data['zscore_top3'] = []

            # 资金流TOP3
            flow_df = pd.read_sql_query("""
                SELECT sector_name, net_amount
                FROM sector_flow_daily
                ORDER BY trade_date DESC, net_amount ASC
            """, conn)
            if not flow_df.empty:
                latest_date = flow_df['trade_date'].iloc[0]
                latest_flow = flow_df[flow_df['trade_date'] == latest_date].head(3)
                self.sector_data['flow_top3'] = list(latest_flow.itertuples(index=False, name=None))
            else:
                self.sector_data['flow_top3'] = []
        except Exception as e:
            logger.warning(f"加载板块数据失败: {e}")
            self.sector_data = {'zscore_top3': [], 'flow_top3': []}

    def get_risk_level(self) -> Dict[str, str]:
        iv_ratio = self.data.get('iv_ratio')
        iv_kc = self.data.get('iv_kechuang')
        vix = self.data.get('vix')

        risk_count = 0
        if iv_ratio and iv_ratio > 1.5:
            risk_count += 1
        if iv_ratio and iv_ratio > 1.3:
            risk_count += 1
        if vix and vix > 25:
            risk_count += 1

        if risk_count >= 2:
            return {'emoji': '🔴', 'label': '高'}
        elif risk_count >= 1:
            return {'emoji': '🟡', 'label': '中'}
        return {'emoji': '🟢', 'label': '低'}

    def build_key_point(self) -> str:
        iv_ratio = self.data.get('iv_ratio')
        iv_kc = self.data.get('iv_kechuang')
        risk = self.get_risk_level()

        parts = []
        if iv_kc is not None:
            pct = self._percentile(iv_kc / 100)
            parts.append(f"科创板恐慌指数{iv_kc:.0f}%，处于历史{pct}%分位")
            if pct > 90:
                parts.append("极度罕见，短期恐慌尚未释放完毕")
            elif pct > 70:
                parts.append("偏高，需警惕持续性")
            else:
                parts.append("处于正常区间")
        return "".join(parts)

    def build_iv_trend(self) -> str:
        iv_kc = self.data.get('iv_kechuang')
        iv_hs = self.data.get('iv_hs300')
        iv_etf = self.data.get('iv_50etf')
        vix = self.data.get('vix')
        vxn = self.data.get('vxn')
        iv_hist = self.data.get('iv_history', pd.DataFrame())

        lines = ["【IV趋势研判】"]

        # 各品种数值+方向
        if iv_kc is not None:
            direction = self._trend_direction(iv_hist, 'iv_kechuang')
            lines.append(f"• 科创50IV: {iv_kc:.1f}% ({direction})")
        if iv_hs is not None:
            direction = self._trend_direction(iv_hist, 'iv_hs300')
            lines.append(f"• 沪深300IV: {iv_hs:.1f}% ({direction})")
        if vix is not None:
            lines.append(f"• VIX: {vix:.1f}% (美股{'恐慌偏高' if vix > 20 else '平稳'})")
        if vxn is not None:
            lines.append(f"• VXN: {vxn:.1f}% (纳指{'波动放大' if vxn > 25 else '正常'})")

        # 走势判断
        ts_slope = self.data.get('term_slope')
        if ts_slope is not None:
            per100 = ts_slope * 100
            if per100 > 2:
                lines.append(f"• 走势判断: IV加速上升，恐慌蔓延中，建议等待IV回落再入场")
            elif per100 > -2:
                lines.append(f"• 走势判断: IV横盘整理，市场情绪暂稳，可小仓位操作")
            elif per100 > -5:
                lines.append(f"• 走势判断: IV缓慢回落，恐慌消退中，逐步关注入场机会")
            else:
                lines.append(f"• 走势判断: IV快速回落，市场情绪改善，可积极布局")

        return "\n".join(lines)

    def build_sector_brief(self) -> str:
        lines = ["【板块热度快报】"]
        top3 = self.sector_data.get('zscore_top3', [])
        if top3:
            names = "、".join(f"{name}({zs:+.1f})" for name, zs in top3)
            lines.append(f"• Z-Score前3: {names}")
        else:
            lines.append("• Z-Score数据暂缺")

        flows = self.sector_data.get('flow_top3', [])
        if flows:
            names = "、".join(f"{name}({amt:.0f}亿)" for name, amt in flows)
            lines.append(f"• 资金流出TOP3: {names}")
        else:
            lines.append("• 资金流数据暂缺")

        return "\n".join(lines)

    def build_action_advice(self) -> str:
        risk = self.get_risk_level()
        iv_kc = self.data.get('iv_kechuang')
        ts_slope = self.data.get('term_slope')
        lines = ["【操作建议】"]

        if risk['label'] == '高':
            lines.append("• 持仓者: 卖Covered Call锁定收益，买Put当保险")
            lines.append("• 空仓者: 别急，等IV回落到40%以下再考虑入场")
            lines.append("• 激进者: 卖科创50虚值Put收权利金（稳赚时间价值）")
        elif risk['label'] == '中':
            lines.append("• 持仓者: 可卖远月虚值Call增收权利金")
            lines.append("• 空仓者: 关注回调机会，分批建仓")
            lines.append("• 激进者: 买入轻度虚值Call博反弹")
        else:
            lines.append("• 适合卖出期权收取权利金（IV低=权利金便宜=卖方有利）")
            lines.append("• 可构建日历价差（卖近月+买远月）")
            lines.append("• 方向性策略可积极布局（成本低、盈亏比高）")

        return "\n".join(lines)

    def build_full_digest(self) -> str:
        trade_date = str(self.data.get('trade_date', ''))
        if len(trade_date) == 8:
            dt = datetime.strptime(trade_date, '%Y%m%d')
            date_str = dt.strftime('%Y-%m-%d')
            weekday = ['一', '二', '三', '四', '五', '六', '日'][dt.weekday()]
        else:
            date_str = trade_date
            weekday = ''

        risk = self.get_risk_level()
        iv_ratio = self.data.get('iv_ratio')

        parts = [
            f"📊 波动率早报 | {date_str} 周{weekday}",
            "",
            f"{risk['emoji']} 风险等级: {risk['label']} | IV_Ratio {iv_ratio:.2f} {'极端' if iv_ratio and iv_ratio > 1.5 else '警戒' if iv_ratio and iv_ratio > 1.3 else '正常'}",
            "",
            "【今日要点】",
            self.build_key_point(),
            "",
            self.build_iv_trend(),
            "",
            self.build_sector_brief(),
            "",
            self.build_action_advice(),
            "",
            f"数据时间: {trade_date} | 下次更新: 下一交易日",
        ]
        return "\n".join(parts)

    # --- 内部工具方法 ---

    def _percentile(self, current_val: float) -> float:
        hist = self.data.get('iv_history', pd.DataFrame())
        if hist.empty or 'iv_kechuang' not in hist.columns:
            return 50.0
        return (hist['iv_kechuang'] < current_val).mean() * 100

    def _trend_direction(self, hist: pd.DataFrame, col: str) -> str:
        if hist.empty or len(hist) < 5 or col not in hist.columns:
            return "数据不足"
        recent = hist.tail(5)[col]
        chg = (recent.iloc[-1] / recent.iloc[0] - 1) * 100
        if chg > 5:
            return f"↑{abs(chg):.1f}%周内加速"
        elif chg > 1:
            return f"↑{abs(chg):.1f}%周内温和"
        elif chg > -1:
            return "横盘"
        elif chg > -5:
            return f"↓{abs(chg):.1f}%周内回落"
        else:
            return f"↓{abs(chg):.1f}%周内急跌"
```

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m pytest tests/test_digest_builder.py -v`
Expected: PASS (6 tests)

- [ ] **Step 5: Commit**

```bash
git add src/daily_digest/digest_builder.py tests/test_digest_builder.py
git commit -m "feat: add DigestBuilder for散户友好波动率早报文案"
```

---

### Task 4: 入口脚本

**Files:**
- Create: `scripts/daily_digest.py`

- [ ] **Step 1: 创建入口脚本**

`scripts/daily_digest.py`:
```python
"""每日波动率早报 Telegram 推送入口 — 由Windows任务计划08:00触发"""
import sys
import time
from pathlib import Path

project_root = Path(__file__).parent.parent.absolute()
sys.path.insert(0, str(project_root / 'src'))

from loguru import logger
from src.daily_digest.digest_builder import DigestBuilder
from src.daily_digest.pusher import TelegramPusher

# 配置日志
logger.remove()
logger.add(sys.stderr, level="INFO")


def load_config():
    import yaml
    config_path = project_root / 'config' / 'config.yaml'
    with open(config_path, 'r', encoding='utf-8') as f:
        return yaml.safe_load(f)


def main():
    config = load_config()
    dc = config.get('daily_digest', {})

    if not dc.get('enabled', False):
        logger.info("每日早报推送已禁用 (daily_digest.enabled=false)")
        return 0

    # 1. 组装报告
    logger.info("开始组装每日波动率早报...")
    builder = DigestBuilder(project_root=str(project_root))
    if not builder.load_data():
        logger.error("数据加载失败，跳过推送")
        return 1

    digest_text = builder.build_full_digest()
    logger.info(f"报告组装完成，长度: {len(digest_text)} 字符")

    # 2. 推送
    tg_config = dc.get('telegram', {})
    pusher = TelegramPusher(
        bot_token=tg_config.get('bot_token', ''),
        chat_id=tg_config.get('chat_id', ''),
        enabled=True,
        max_length=dc.get('max_message_length', 4000),
        retry_count=dc.get('retry_count', 3),
        retry_interval=dc.get('retry_interval', 10),
    )

    if pusher.send(digest_text):
        logger.info("推送成功")
        return 0
    else:
        logger.error("推送失败")
        return 1


if __name__ == '__main__':
    sys.exit(main())
```

- [ ] **Step 2: 手动测试（需配置chat_id后）**

Run: `python scripts/daily_digest.py`
Expected: 读取缓存→组装报告→推送到Telegram（需先配置chat_id）

- [ ] **Step 3: Commit**

```bash
git add scripts/daily_digest.py
git commit -m "feat: add daily_digest entry script for Telegram push"
```

---

### Task 5: Windows任务计划

**Files:**
- Create: `scripts/register_digest_scheduler.ps1`

- [ ] **Step 1: 创建任务计划注册脚本**

`scripts/register_digest_scheduler.ps1`:
```powershell
param(
    [ValidateSet("Register", "Remove", "Status")]
    $Action = "Register"
)

$TaskName = "板块热度观察_每日早报推送"
$DailyTime = "08:00"
$PythonPath = "python"
$WorkingDir = $PSScriptRoot
$scriptPath = Join-Path $WorkingDir "daily_digest.py"

switch ($Action) {
    "Register" {
        $trigger = New-ScheduledTaskTrigger -Daily -At $DailyTime -DaysInterval 1
        $action = New-ScheduledTaskAction -Execute $PythonPath -Argument "`"$scriptPath`"" -WorkingDirectory $WorkingDir
        $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 1) -RestartCount 2 -RestartInterval (New-TimeSpan -Minutes 5)

        Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings -Description "每日08:00推送波动率早报到Telegram" -Force
        Write-Host "已注册任务: $TaskName (每日 $DailyTime)"
    }
    "Remove" {
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
        Write-Host "已删除任务: $TaskName"
    }
    "Status" {
        $task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
        if ($task) {
            $nextRun = ($task.Triggers | Select-Object -First 1).StartBoundary
            Write-Host "任务: $TaskName | 下次运行: $nextRun | 状态: $($task.State)"
        } else {
            Write-Host "任务不存在: $TaskName"
        }
    }
}
```

- [ ] **Step 2: 注册任务计划**

Run: `powershell -ExecutionPolicy Bypass -File scripts/register_digest_scheduler.ps1 -Action Register`
Expected: "已注册任务: 板块热度观察_每日早报推送 (每日 08:00)"

- [ ] **Step 3: 验证任务状态**

Run: `powershell -ExecutionPolicy Bypass -File scripts/register_digest_scheduler.ps1 -Action Status`
Expected: 任务存在且下次运行时间正确

- [ ] **Step 4: Commit**

```bash
git add scripts/register_digest_scheduler.ps1
git commit -m "feat: add Windows task scheduler for daily digest push"
```

---

### Task 6: 获取Telegram chat_id

**Files:** 无（手动操作）

- [ ] **Step 1: 启动Bot并获取chat_id**

在浏览器打开: `https://api.telegram.org/bot8563373506:AAF1zXSGyfP_ES_IrqluvMHlMpA3eZSHH9Q/getUpdates`

如果返回 `{"ok":true,"result":[]}`（空数组），需要先用Telegram搜索Bot并发送一条消息（如 `/start`），然后再次访问该URL。

`result[0].message.chat.id` 就是chat_id。

- [ ] **Step 2: 填入config.yaml**

将获取到的chat_id填入 `config/config.yaml` 的 `daily_digest.telegram.chat_id` 字段。

- [ ] **Step 3: 端到端测试**

Run: `python scripts/daily_digest.py`
Expected: 手机Telegram收到完整波动率早报消息

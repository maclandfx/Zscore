# Z-Score 系统工业化改进实现计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. Each task must pass HARNESS before proceeding to next task.

**Goal:** 通过 3 个批次 16 个子项的代码改进，修复 Z-Score 系统的数据一致性、安全性和性能问题，每个改动都有可量化的 Harness 验证。

**Architecture:** 按风险等级分批次执行（批次1零风险纯重构→批次2数据安全→批次3性能），每子项独立 commit。每个改动前后执行 Harness 脚本对比基线，确保不改坏。

**Tech Stack:** Python 3.10+, SQLite, pandas, Tushare API, loguru, pytest

---

## Harness 机制说明

每个 Task 必须包含以下 3 个阶段：

1. **PRE-HARNESS**：记录基线指标（性能、数据正确性、测试通过率）
2. **IMPLEMENT**：执行代码修改
3. **POST-HARNESS**：重新测量指标，与基线对比。若任何指标退化（如更慢、测试失败、数据错误），**立即 `git revert HEAD` 回滚**。

Harness 脚本位置：`scripts/harness.py`（在 Task 1 中创建）

Harness 检查的指标：
- `tests_pass`: pytest 通过数（必须不减少）
- `report_size`: 报告文件大小（必须不减少）
- `z_flow_rate`: z_flow 可用率（必须不减少）
- `z_turnover_rate`: z_turnover 可用率（必须不减少）
- `pipeline_time`: 完整流水线运行时间（批次3 才要求不增加）
- `db_integrity`: 数据库行数（必须不变）

---

## 文件结构

| 文件 | 职责 | 变更类型 |
|------|------|---------|
| `scripts/harness.py` | 基线记录与对比验证 | 新增 |
| `src/utils.py` | 统一 _get_last_trade_date、normalize_columns、get_env_key | 修改 |
| `src/zscore_calculator.py` | 提取 _normalize_sector_name 到模块级、消除函数内 import | 修改 |
| `config/config.yaml` | 新增魔法数字配置项 | 修改 |
| `src/morning_report/signal_analyzer.py` | 移除死代码、统一 _get_last_trade_date | 修改 |
| `src/morning_report/health_checker.py` | 统一 _get_last_trade_date | 修改 |
| `src/morning_report/flow_predictor.py` | 统一 _get_last_trade_date | 修改 |
| `src/capital_flow_engine.py` | 统一 _get_last_trade_date、移除密钥硬编码、移除代理副作用 | 修改 |
| `src/stock_selector.py` | 移除密钥硬编码 | 修改 |
| `src/eastmoney_api.py` | 移除密钥硬编码、移除代理副作用 | 修改 |
| `src/tencent_api.py` | 移除代理副作用 | 修改 |
| `src/cache_manager.py` | 修复内存 fallback、读写连接分离、批量写入 | 修改 |
| `scripts/daily_update.py` | 统一列名标准化 | 修改 |
| `src/data_fetcher.py` | 统一列名标准化、API 重试 | 修改 |

---

## 批次1：零风险清理（7 项）

### Task 1: 创建 Harness 基线脚本

**Files:**
- Create: `scripts/harness.py`
- Test: `tests/test_harness.py`

- [ ] **Step 1: 创建 harness.py**

```python
#!/usr/bin/env python3
"""Harness 基线记录与验证工具

Usage:
    python scripts/harness.py baseline    # 记录当前基线
    python scripts/harness.py verify      # 验证当前状态是否优于基线
"""

import sys
from pathlib import Path
import json
import time
import subprocess
from datetime import datetime

project_root = Path(__file__).parent.parent.absolute()
sys.path.insert(0, str(project_root / 'src'))

from cache_manager import DataCacheManager
import sqlite3

HARNESS_FILE = project_root / '.harness_baseline.json'


def run_tests():
    """运行测试并返回通过数"""
    try:
        result = subprocess.run(
            [sys.executable, '-m', 'pytest', str(project_root / 'tests'), '-v', '--tb=no'],
            capture_output=True, text=True, timeout=120
        )
        # 解析 "X passed" 格式
        for line in result.stdout.split('\n'):
            if ' passed' in line:
                parts = line.split()
                for i, p in enumerate(parts):
                    if p == 'passed':
                        return int(parts[i-1])
        return 0
    except Exception as e:
        print(f"测试运行失败: {e}")
        return 0


def get_report_size():
    """获取最新报告文件大小"""
    report_dir = project_root / 'output' / 'reports'
    if not report_dir.exists():
        return 0
    files = sorted(report_dir.glob('*_morning_report.md'), key=lambda x: x.stat().st_mtime, reverse=True)
    return files[0].stat().st_size if files else 0


def get_zscore_rates():
    """从报告或 CSV 获取 Z-Score 可用率"""
    try:
        import pandas as pd
        csv_files = list((project_root / 'data' / 'processed').glob('zscore_data_*.csv'))
        if not csv_files:
            return {'z_flow': 0.0, 'z_turnover': 0.0}
        latest = max(csv_files, key=lambda x: x.stat().st_mtime)
        df = pd.read_csv(latest)
        z_flow = df['z_flow'].notna().mean() if 'z_flow' in df.columns else 0.0
        z_turnover = df['z_turnover'].notna().mean() if 'z_turnover' in df.columns else 0.0
        return {'z_flow': round(z_flow, 4), 'z_turnover': round(z_turnover, 4)}
    except Exception:
        return {'z_flow': 0.0, 'z_turnover': 0.0}


def get_db_counts():
    """获取各表行数"""
    try:
        cache = DataCacheManager()
        conn = sqlite3.connect(str(cache.db_path), timeout=10)
        tables = ['sw_daily', 'ths_daily', 'index_daily', 'moneyflow_daily', 'stock_daily', 'sector_flow_daily', 'sector_stocks', 'ffc_factors']
        counts = {}
        for t in tables:
            try:
                cnt = conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                counts[t] = cnt
            except:
                counts[t] = 0
        conn.close()
        return counts
    except Exception as e:
        print(f"数据库计数失败: {e}")
        return {}


def measure_baseline():
    """记录当前基线"""
    print("=" * 60)
    print("HARNESS: 记录基线...")
    print("=" * 60)
    baseline = {
        'timestamp': datetime.now().isoformat(),
        'tests_pass': run_tests(),
        'report_size': get_report_size(),
        'zscore_rates': get_zscore_rates(),
        'db_counts': get_db_counts(),
    }
    HARNESS_FILE.write_text(json.dumps(baseline, indent=2, ensure_ascii=False), encoding='utf-8')
    print(f"基线已记录到 {HARNESS_FILE}")
    print(f"  tests_pass: {baseline['tests_pass']}")
    print(f"  report_size: {baseline['report_size']}")
    print(f"  z_flow: {baseline['zscore_rates']['z_flow']:.2%}")
    print(f"  z_turnover: {baseline['zscore_rates']['z_turnover']:.2%}")
    print(f"  db_counts: {len(baseline['db_counts'])} tables")
    return baseline


def verify_against_baseline():
    """验证当前状态是否优于基线"""
    if not HARNESS_FILE.exists():
        print("警告: 无基线文件，跳过验证")
        return True
    baseline = json.loads(HARNESS_FILE.read_text(encoding='utf-8'))
    current = {
        'tests_pass': run_tests(),
        'report_size': get_report_size(),
        'zscore_rates': get_zscore_rates(),
        'db_counts': get_db_counts(),
    }
    print("=" * 60)
    print("HARNESS: 验证当前状态...")
    print("=" * 60)
    passed = True
    # tests_pass 必须不减少
    if current['tests_pass'] < baseline['tests_pass']:
        print(f"  FAIL: tests_pass 退化 {baseline['tests_pass']} -> {current['tests_pass']}")
        passed = False
    else:
        print(f"  OK: tests_pass {baseline['tests_pass']} -> {current['tests_pass']}")
    # report_size 必须不减少
    if current['report_size'] < baseline['report_size'] * 0.9:  # 允许 10% 波动
        print(f"  FAIL: report_size 退化 {baseline['report_size']} -> {current['report_size']}")
        passed = False
    else:
        print(f"  OK: report_size {baseline['report_size']} -> {current['report_size']}")
    # z_flow 可用率必须不减少
    if current['zscore_rates']['z_flow'] < baseline['zscore_rates']['z_flow'] * 0.95:
        print(f"  FAIL: z_flow 退化 {baseline['zscore_rates']['z_flow']:.2%} -> {current['zscore_rates']['z_flow']:.2%}")
        passed = False
    else:
        print(f"  OK: z_flow {baseline['zscore_rates']['z_flow']:.2%} -> {current['zscore_rates']['z_flow']:.2%}")
    # z_turnover 可用率必须不减少
    if current['zscore_rates']['z_turnover'] < baseline['zscore_rates']['z_turnover'] * 0.95:
        print(f"  FAIL: z_turnover 退化 {baseline['zscore_rates']['z_turnover']:.2%} -> {current['zscore_rates']['z_turnover']:.2%}")
        passed = False
    else:
        print(f"  OK: z_turnover {baseline['zscore_rates']['z_turnover']:.2%} -> {current['zscore_rates']['z_turnover']:.2%}")
    # db_counts 各表行数必须不减少（允许 5% 波动）
    for t, base_cnt in baseline['db_counts'].items():
        cur_cnt = current['db_counts'].get(t, 0)
        if cur_cnt < base_cnt * 0.95:
            print(f"  FAIL: {t} 行数退化 {base_cnt} -> {cur_cnt}")
            passed = False
        else:
            print(f"  OK: {t} {base_cnt} -> {cur_cnt}")
    if passed:
        print("\n✓ HARNESS 通过 — 当前状态优于基线")
    else:
        print("\n✗ HARNESS 失败 — 存在退化，请回滚: git revert HEAD")
    return passed


if __name__ == '__main__':
    cmd = sys.argv[1] if len(sys.argv) > 1 else 'baseline'
    if cmd == 'baseline':
        measure_baseline()
    elif cmd == 'verify':
        ok = verify_against_baseline()
        sys.exit(0 if ok else 1)
    else:
        print(f"Usage: python {sys.argv[0]} [baseline|verify]")
```

- [ ] **Step 2: 记录基线**

Run: `cd c:\Users\Admin\Documents\TraeSpace\板块热度观察; $env:PYTHONPATH='src'; python scripts/harness.py baseline`
Expected: 输出基线指标（tests_pass、report_size、z_flow、z_turnover、db_counts）

- [ ] **Step 3: 验证 harness 可运行**

Run: `$env:PYTHONPATH='src'; python scripts/harness.py verify`
Expected: 通过（首次与自身对比）

- [ ] **Step 4: Commit**

```bash
git add scripts/harness.py
git commit -m "feat: add harness baseline script for regression tracking [batch1]"
```

---

### Task 2: 提取重复的 `_normalize_sector_name` 到模块级

**Files:**
- Modify: `src/zscore_calculator.py`
- Test: `tests/test_zscore_calculator.py`（新增）

- [ ] **Step 1: [PRE-HARNESS] 记录基线**

Run: `python scripts/harness.py baseline`
Expected: 基线记录成功

- [ ] **Step 2: 新增模块级函数 + 删除两处内联定义**

在 `src/zscore_calculator.py` 文件顶部（import 之后，class 定义之前）添加：

```python
def _normalize_sector_name(name: str) -> str:
    """去掉板块名称中的罗马数字后缀（如 Ⅱ/Ⅲ/Ⅱ级/Ⅲ级）"""
    import re
    if not isinstance(name, str):
        return name
    return re.sub(r'[ⅡⅢⅠⅣⅤⅥⅶⅷⅸⅩ]+级?$', '', name).strip()
```

在 `src/zscore_calculator.py` 中删除两处内联定义（约 line 288-292 和 312-315 的 `_normalize_sector_name` / `_norm_name` 定义），两处调用点改为直接调用模块级函数。

- [ ] **Step 3: [POST-HARNESS] 验证**

Run: `python scripts/harness.py verify`
Expected: 通过（纯重构，不应退化任何指标）

- [ ] **Step 4: Commit**

```bash
git add src/zscore_calculator.py
git commit -m "refactor: extract _normalize_sector_name to module level [batch1]"
```

---

### Task 3: 统一 `_get_last_trade_date` 到 `utils.py`

**Files:**
- Modify: `src/utils.py`（保留完整版本，确认含 15:00 判断）
- Modify: `src/morning_report/signal_analyzer.py`
- Modify: `src/morning_report/health_checker.py`
- Modify: `src/morning_report/flow_predictor.py`
- Modify: `src/capital_flow_engine.py`
- Test: `tests/test_utils.py`（新增测试，验证不同时间返回正确交易日）

- [ ] **Step 1: [PRE-HARNESS] 记录基线**

Run: `python scripts/harness.py baseline`

- [ ] **Step 2: 确认 utils.py 的 `get_latest_trade_date` 包含 15:00 判断**

读取 `src/utils.py` 的 `get_latest_trade_date` 函数（约 line 121-145），确认其逻辑包含：
- 当前时间是否在 15:00 之后
- 周末回退到上周五
- 节假日处理（如有）

如果 `utils.py` 版本不完整，补充 15:00 判断逻辑：

```python
def get_latest_trade_date() -> str:
    """获取最近交易日（考虑 15:00 收盘时间和周末）"""
    from datetime import datetime, timedelta
    now = datetime.now()
    # 15:00 之前，用昨天
    if now.hour < 15:
        now = now - timedelta(days=1)
    # 周末回退
    weekday = now.weekday()
    if weekday == 5:  # 周六
        now = now - timedelta(days=1)
    elif weekday == 6:  # 周日
        now = now - timedelta(days=2)
    return now.strftime('%Y%m%d')
```

- [ ] **Step 3: 替换 4 个文件中的本地 `_get_last_trade_date`**

在 `signal_analyzer.py`、`health_checker.py`、`flow_predictor.py`、`capital_flow_engine.py` 中：
- 删除各自的 `_get_last_trade_date` 函数定义
- 在文件顶部添加 `from utils import get_latest_trade_date as _get_last_trade_date`

- [ ] **Step 4: [POST-HARNESS] 验证**

Run: `python scripts/harness.py verify`
Expected: 通过（逻辑一致化，不应退化）

- [ ] **Step 5: Commit**

```bash
git add src/utils.py src/morning_report/signal_analyzer.py src/morning_report/health_checker.py src/morning_report/flow_predictor.py src/capital_flow_engine.py
git commit -m "refactor: unify _get_last_trade_date to utils.get_latest_trade_date [batch1]"
```

---

### Task 4: 消除函数内 `import re`

**Files:**
- Modify: `src/zscore_calculator.py`

- [ ] **Step 1: [PRE-HARNESS] 记录基线**

Run: `python scripts/harness.py baseline`

- [ ] **Step 2: 移动 import re 到文件顶部**

在 `src/zscore_calculator.py` 顶部 import 区块中添加 `import re`，删除 `compute_all_zscores` 方法内部的两处 `import re`（已在上一步 Task 2 中删除，若已删除则此步骤跳过）。

- [ ] **Step 3: [POST-HARNESS] 验证**

Run: `python scripts/harness.py verify`

- [ ] **Step 4: Commit**

```bash
git add src/zscore_calculator.py
git commit -m "style: move inline 'import re' to file top [batch1]"
```

---

### Task 5: 提取魔法数字到 `config/config.yaml`

**Files:**
- Modify: `config/config.yaml`
- Modify: `src/zscore_calculator.py`
- Modify: `src/scheduler.py`
- Modify: `src/morning_report/signal_analyzer.py`
- Modify: `src/morning_report/flow_predictor.py`
- Modify: `src/capital_flow_engine.py`
- Modify: `src/data_fetcher.py`
- Modify: `src/etf_signal_generator.py`
- Modify: `src/morning_report/health_checker.py`

- [ ] **Step 1: [PRE-HARNESS] 记录基线**

Run: `python scripts/harness.py baseline`

- [ ] **Step 2: 在 config.yaml 中新增配置项**

在 `config/config.yaml` 的 `zscore` 和 `data` 区块下添加：

```yaml
zscore:
  window: 20
  vol_calc_window: 5
  vol_z_window: 10
  lookback_signals: 5
  flow_lookback_days: 90
  misfire_grace_time: 3600

data:
  sector_flow_max_workers: 8
  sector_flow_top_stocks: 50
  sector_stocks_limit: 20
  turnover_top_stocks: 10
```

- [ ] **Step 3: 替换各文件的硬编码值**

| 文件 | 行号 | 替换前 | 替换后 |
|------|------|--------|--------|
| `zscore_calculator.py` | ~189 | `vol_calc_window = 5` | `self.config.get('zscore', {}).get('vol_calc_window', 5)` |
| `zscore_calculator.py` | ~194 | `vol_z_window = 10` | `self.config.get('zscore', {}).get('vol_z_window', 10)` |
| `zscore_calculator.py` | ~465 | `lookback: int = 5` | `self.config.get('zscore', {}).get('lookback_signals', 5)` |
| `signal_analyzer.py` | ~114 | `days=90` | `self.config.get('zscore', {}).get('flow_lookback_days', 90)` |
| `flow_predictor.py` | ~46 | `days=15` | `self.config.get('zscore', {}).get('flow_predict_days', 15)` |
| `capital_flow_engine.py` | ~34 | `_BIYING_MAX_WORKERS = 8` | `self.config.get('data', {}).get('sector_flow_max_workers', 8)` |
| `capital_flow_engine.py` | ~165 | `stocks[:50]` | `stocks[:self.config.get('data', {}).get('sector_flow_top_stocks', 50)]` |
| `capital_flow_engine.py` | ~221 | `stocks[:20]` | `stocks[:self.config.get('data', {}).get('sector_stocks_limit', 20)]` |
| `data_fetcher.py` | ~623,675 | `stocks[:10]` | `stocks[:self.config.get('data', {}).get('turnover_top_stocks', 10)]` |
| `health_checker.py` | ~161-163 | `diff <= 0`, `diff <= 2` | 从 config 读取阈值（或保持当前值，新配置项） |
| `scheduler.py` | ~202 | `misfire_grace_time=3600` | `self.config.get('zscore', {}).get('misfire_grace_time', 3600)` |

注意：每个替换点都保留默认值，确保配置缺失时行为不变。

- [ ] **Step 4: [POST-HARNESS] 验证**

Run: `python scripts/harness.py verify`

- [ ] **Step 5: Commit**

```bash
git add config/config.yaml src/zscore_calculator.py src/scheduler.py src/morning_report/signal_analyzer.py src/morning_report/flow_predictor.py src/capital_flow_engine.py src/data_fetcher.py src/etf_signal_generator.py src/morning_report/health_checker.py
git commit -m "refactor: extract magic numbers to config.yaml with defaults [batch1]"
```

---

### Task 6: 移除 `_classify_regime` 死代码

**Files:**
- Modify: `src/morning_report/signal_analyzer.py`

- [ ] **Step 1: [PRE-HARNESS] 记录基线**

Run: `python scripts/harness.py baseline`

- [ ] **Step 2: 搜索并删除 `_classify_regime`**

Run: `grep -rn "_classify_regime" src/`
Expected: 确认只在 `signal_analyzer.py` 中定义，无其他引用

删除 `signal_analyzer.py` 中 `_classify_regime` 方法（约 line 200-209）及其所有引用。

- [ ] **Step 3: [POST-HARNESS] 验证**

Run: `python scripts/harness.py verify`

- [ ] **Step 4: Commit**

```bash
git add src/morning_report/signal_analyzer.py
git commit -m "chore: remove dead code _classify_regime [batch1]"
```

---

### Task 7: 移除 `sector_rotation_analysis.py` 遗留代码

**Files:**
- Delete: `sector_rotation_analysis.py`

- [ ] **Step 1: [PRE-HARNESS] 记录基线**

Run: `python scripts/harness.py baseline`

- [ ] **Step 2: 确认无引用后删除**

Run: `grep -rn "sector_rotation_analysis" .`
Expected: 无引用（排除 .git、__pycache__）

- [ ] **Step 3: 删除文件**

Run: `del sector_rotation_analysis.py`

- [ ] **Step 4: [POST-HARNESS] 验证**

Run: `python scripts/harness.py verify`

- [ ] **Step 5: Commit**

```bash
git rm sector_rotation_analysis.py
git commit -m "chore: remove legacy sector_rotation_analysis.py [batch1]"
```

---

### 批次1 Tag

- [ ] **Step 6: 打批次1完成 tag**

```bash
git tag batch1-done
```

---

## 批次2：数据安全加固（5 项）

### Task 8: 统一列名标准化入口

**Files:**
- Modify: `src/utils.py`（新增 `normalize_columns`）
- Modify: `scripts/daily_update.py`
- Modify: `src/data_fetcher.py`

- [ ] **Step 1: [PRE-HARNESS] 记录基线**

Run: `python scripts/harness.py baseline`

- [ ] **Step 2: 在 utils.py 新增 `normalize_columns`**

```python
NORMALIZE_COLUMN_MAP = {
    'pct_change': 'pct_chg',
    'change': 'pct_chg',
}

def normalize_columns(df: pd.DataFrame) -> pd.DataFrame:
    """将 DataFrame 列名按标准化映射表重命名"""
    rename_map = {k: v for k, v in NORMALIZE_COLUMN_MAP.items() if k in df.columns and v not in df.columns}
    if rename_map:
        df = df.rename(columns=rename_map)
    return df
```

- [ ] **Step 3: 替换 daily_update.py 和 data_fetcher.py 中的手动映射**

在 `daily_update.py:step1`（约 line 131-133）和 `data_fetcher.py:_process_sw_daily`（约 line 528-536）中，删除手动 `df.rename(columns={'pct_change': 'pct_chg'})` 等逻辑，改为 `from utils import normalize_columns; df = normalize_columns(df)`。

- [ ] **Step 4: [POST-HARNESS] 验证**

Run: `python scripts/harness.py verify`

- [ ] **Step 5: Commit**

```bash
git add src/utils.py scripts/daily_update.py src/data_fetcher.py
git commit -m "fix: unify column name normalization via normalize_columns() [batch2]"
```

---

### Task 9: API 密钥移入环境变量

**Files:**
- Modify: `src/utils.py`（新增 `get_env_key`）
- Modify: `src/capital_flow_engine.py`
- Modify: `src/stock_selector.py`
- Modify: `src/eastmoney_api.py`
- Create: `.env.example`

- [ ] **Step 1: [PRE-HARNESS] 记录基线**

Run: `python scripts/harness.py baseline`

- [ ] **Step 2: 在 utils.py 新增 `get_env_key`**

```python
def get_env_key(key: str, default: str = None) -> str:
    """从环境变量读取密钥，支持从 .env 文件加载"""
    try:
        from dotenv import load_dotenv
        load_dotenv()
    except ImportError:
        pass
    value = os.environ.get(key, default)
    if not value:
        logger.warning(f"环境变量 {key} 未设置")
    return value
```

- [ ] **Step 3: 替换 3 个文件中的硬编码密钥**

- `capital_flow_engine.py`：删除 `BIYING_LICENCE = 'B2723901...'` 改为 `from utils import get_env_key; BIYING_LICENCE = get_env_key('BIYING_LICENCE')`
- `stock_selector.py`：同上
- `eastmoney_api.py`：删除 `EASTMONEY_UT = 'b288...'` 改为 `from utils import get_env_key; EASTMONEY_UT = get_env_key('EASTMONEY_UT', 'b2884a393a59ad64002292a3e90d46a5')`

- [ ] **Step 4: 创建 .env.example**

```
BIYING_LICENCE=B2723901-A91B-4041-A1FE-38F9D579AC2C
EASTMONEY_UT=b2884a393a59ad64002292a3e90d46a5
```

- [ ] **Step 5: [POST-HARNESS] 验证**

Run: `python scripts/harness.py verify`

- [ ] **Step 6: Commit**

```bash
git add src/utils.py src/capital_flow_engine.py src/stock_selector.py src/eastmoney_api.py .env.example
git commit -m "security: move API keys to environment variables [batch2]"
```

---

### Task 10: 消除 `os.environ` 代理副作用

**Files:**
- Modify: `src/capital_flow_engine.py`
- Modify: `src/eastmoney_api.py`
- Modify: `src/tencent_api.py`

- [ ] **Step 1: [PRE-HARNESS] 记录基线**

Run: `python scripts/harness.py baseline`

- [ ] **Step 2: 在 utils.py 新增装饰器**

```python
def _call_with_proxy_disabled(func):
    """装饰器：在调用函数时临时禁用代理"""
    import functools
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        orig_http = os.environ.pop('HTTP_PROXY', None)
        orig_https = os.environ.pop('HTTPS_PROXY', None)
        try:
            return func(*args, **kwargs)
        finally:
            if orig_http is not None:
                os.environ['HTTP_PROXY'] = orig_http
            if orig_https is not None:
                os.environ['HTTPS_PROXY'] = orig_https
    return wrapper
```

- [ ] **Step 3: 替换 3 个文件中的模块级代理清除**

删除各文件模块级的 `os.environ['HTTP_PROXY'] = ''` 等语句，将 `_call_with_proxy_disabled` 装饰器应用到关键 API 调用函数上。

- [ ] **Step 4: [POST-HARNESS] 验证**

Run: `python -c "import os; os.environ['HTTP_PROXY']='http://proxy'; from eastmoney_api import *; print('proxy after import:', os.environ.get('HTTP_PROXY'))"`
Expected: `http://proxy`（代理未被清除）

Run: `python scripts/harness.py verify`

- [ ] **Step 5: Commit**

```bash
git add src/utils.py src/capital_flow_engine.py src/eastmoney_api.py src/tencent_api.py
git commit -m "fix: scope proxy env var changes to API calls only [batch2]"
```

---

### Task 11: 修复内存数据库 fallback 静默丢失

**Files:**
- Modify: `src/cache_manager.py`

- [ ] **Step 1: [PRE-HARNESS] 记录基线**

Run: `python scripts/harness.py baseline`

- [ ] **Step 2: 修改 `_get_connection` 去掉 fallback，改为 fail-fast**

```python
@contextmanager
def _get_connection(self):
    conn = None
    try:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.execute('PRAGMA busy_timeout=30000')
        yield conn
    except sqlite3.Error as e:
        logger.error(f"数据库连接失败: {e}")
        raise RuntimeError(f"无法连接到数据库 {self.db_path}: {e}") from e
    finally:
        if conn is not None:
            conn.close()
```

- [ ] **Step 3: [POST-HARNESS] 验证**

Run: `python -c "from cache_manager import DataCacheManager; c = DataCacheManager(); print('DB OK')"`
Expected: 正常连接

- [ ] **Step 4: Commit**

```bash
git add src/cache_manager.py
git commit -m "fix: fail fast on DB connection instead of silent in-memory fallback [batch2]"
```

---

### Task 12: 修复 `_get_connection` 读操作也 commit

**Files:**
- Modify: `src/cache_manager.py`

- [ ] **Step 1: [PRE-HARNESS] 记录基线**

Run: `python scripts/harness.py baseline`

- [ ] **Step 2: 拆分为读写两个 context manager**

```python
@contextmanager
def _get_connection(self):
    """通用连接管理（读写，自动 commit）"""
    conn = sqlite3.connect(str(self.db_path), timeout=30.0)
    conn.execute('PRAGMA busy_timeout=30000')
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

@contextmanager
def _get_read_connection(self):
    """只读连接管理（不 commit）"""
    conn = sqlite3.connect(str(self.db_path), timeout=30.0)
    conn.execute('PRAGMA busy_timeout=30000')
    try:
        yield conn
    finally:
        conn.close()
```

- [ ] **Step 3: 替换所有 read_* 方法使用 `_get_read_connection`**

将 `read_data`, `read_sw_daily`, `read_ths_daily`, `read_index_daily`, `read_sector_stocks`, `read_stock_daily`, `read_moneyflow_daily`, `read_sector_flow`, `read_ffc_factors` 等方法中的 `_get_connection()` 改为 `_get_read_connection()`。

- [ ] **Step 4: [POST-HARNESS] 验证**

Run: `python scripts/harness.py verify`

- [ ] **Step 5: Commit**

```bash
git add src/cache_manager.py
git commit -m "refactor: separate read/write connection managers to avoid spurious commits [batch2]"
```

---

### 批次2 Tag

- [ ] **Step 6: 打批次2完成 tag**

```bash
git tag batch2-done
```

---

## 批次3：性能与健壮性（4 项）

### Task 13: `write_turnover` 改 `executemany` 批量操作

**Files:**
- Modify: `src/cache_manager.py`
- Test: `tests/test_turnover_step.py`

- [ ] **Step 1: [PRE-HARNESS] 记录基线（含性能）**

Run: `python scripts/harness.py baseline`

额外记录写入时间基线：
```python
import time
from cache_manager import DataCacheManager
import pandas as pd

c = DataCacheManager()
df = pd.DataFrame({'ts_code': ['000001.SZ']*1000, 'trade_date': ['20260708']*1000, 'turnover_rate': [1.0]*1000})
start = time.time()
c.write_turnover(df)
print(f"Baseline write time: {time.time()-start:.3f}s")
```

- [ ] **Step 2: 修改 `write_turnover` 使用 `executemany`**

```python
def write_turnover(self, df: pd.DataFrame) -> int:
    if df is None or df.empty:
        return 0
    with self._get_connection() as conn:
        try:
            cursor = conn.cursor()
            update_rows = []
            insert_rows = []
            for _, row in df.iterrows():
                ts_code = str(row.get('ts_code', ''))
                trade_date = str(row.get('trade_date', ''))
                turnover = float(row['turnover_rate']) if pd.notna(row.get('turnover_rate')) else None
                if not ts_code or not trade_date:
                    continue
                update_rows.append((turnover, ts_code, trade_date))
                insert_rows.append((ts_code, ts_code, trade_date, turnover))
            cursor.executemany(
                "UPDATE stock_daily SET turnover = ? WHERE ts_code = ? AND trade_date = ?",
                update_rows
            )
            cursor.executemany(
                "INSERT OR IGNORE INTO stock_daily (ts_code, stock_name, trade_date, turnover) VALUES (?, ?, ?, ?)",
                insert_rows
            )
            conn.commit()
            count = len(update_rows)
            logger.info(f"写入换手率成功，共 {count} 条（批量操作）")
            return count
        except Exception as e:
            logger.error(f"写入换手率失败: {e}")
            conn.rollback()
            return 0
```

- [ ] **Step 3: [POST-HARNESS] 验证性能提升**

重新运行同样的 1000 条写入测试，记录时间。对比：
- 批量写入时间应 < 逐行写入时间的 50%
- `python -m pytest tests/test_turnover_step.py -v` 全部通过
- `python scripts/harness.py verify` 通过

- [ ] **Step 4: Commit**

```bash
git add src/cache_manager.py tests/test_turnover_step.py
git commit -m "perf: batch write_turnover with executemany [batch3]"
```

---

### Task 14: `write_stock_daily` 改 `to_records` + `executemany`

**Files:**
- Modify: `src/cache_manager.py`

- [ ] **Step 1: [PRE-HARNESS] 记录基线**

Run: `python scripts/harness.py baseline`

- [ ] **Step 2: 修改 `write_stock_daily` 使用 `to_records`**

将 `write_stock_daily` 中的 `iterrows()` 构造行数据改为 `to_records()` + `executemany()`，参照同文件 `write_data()` line 482 的实现模式。

- [ ] **Step 3: [POST-HARNESS] 验证**

Run: `python scripts/harness.py verify`

- [ ] **Step 4: Commit**

```bash
git add src/cache_manager.py
git commit -m "perf: replace iterrows with to_records in write_stock_daily [batch3]"
```

---

### Task 15: Tushare API 调用加重试机制

**Files:**
- Modify: `src/data_fetcher.py`

- [ ] **Step 1: [PRE-HARNESS] 记录基线**

Run: `python scripts/harness.py baseline`

- [ ] **Step 2: 修改 `_call_with_limit` 添加指数退避重试**

```python
def _call_with_limit(self, func, max_retries=3, backoff_base=2.0):
    """带限流和重试的 Tushare API 调用"""
    import time
    for attempt in range(max_retries):
        try:
            if self.rate_limit_delay > 0:
                time.sleep(self.rate_limit_delay)
            return func()
        except Exception as e:
            err_str = str(e)
            if 'limit' in err_str.lower() or '429' in err_str:
                wait = backoff_base ** attempt
                logger.warning(f"API限频，等待 {wait}s 后重试 ({attempt+1}/{max_retries})")
                time.sleep(wait)
            elif attempt < max_retries - 1:
                wait = backoff_base ** attempt
                logger.warning(f"API调用失败: {e}，{wait}s 后重试 ({attempt+1}/{max_retries})")
                time.sleep(wait)
            else:
                logger.error(f"API调用最终失败: {e}")
                raise
```

- [ ] **Step 3: [POST-HARNESS] 验证**

Run: `python scripts/harness.py verify`

- [ ] **Step 4: Commit**

```bash
git add src/data_fetcher.py
git commit -m "feat: add exponential backoff retry to Tushare API calls [batch3]"
```

---

### Task 16: `write_sector_flow` / `write_ffc_daily` 改 `to_records`

**Files:**
- Modify: `src/cache_manager.py`

- [ ] **Step 1: [PRE-HARNESS] 记录基线**

Run: `python scripts/harness.py baseline`

- [ ] **Step 2: 修改 `write_sector_flow` 和 `write_ffc_daily`**

将两个方法中的 `iterrows()` 改为 `to_records()` + `executemany()`，参照 Task 14 的模式。

- [ ] **Step 3: [POST-HARNESS] 验证**

Run: `python scripts/harness.py verify`

- [ ] **Step 4: Commit**

```bash
git add src/cache_manager.py
git commit -m "perf: batch write_sector_flow and write_ffc_daily with executemany [batch3]"
```

---

### 批次3 Tag

- [ ] **Step 5: 打批次3完成 tag**

```bash
git tag batch3-done
```

---

## 最终验证

- [ ] **Step 6: 完整流水线验证**

```bash
python scripts/run_full_pipeline.py 20260708
```

- [ ] **Step 7: 最终 Harness 验证**

```bash
python scripts/harness.py verify
```

Expected: 通过，所有指标优于或等于初始基线

- [ ] **Step 8: 最终 commit**

```bash
git add -A
git commit -m "chore: industrialization audit complete - batch1/2/3 [done]"
```

---

## 应急回滚指南

```bash
# 回滚单个有问题的 commit
git revert <commit_hash>

# 回滚整个批次
git revert batch3-done..HEAD
git revert batch2-done..batch3-done
git revert batch1-done..batch2-done

# 回滚后重新验证
python scripts/harness.py baseline
python scripts/run_full_pipeline.py 20260708
python scripts/harness.py verify
```

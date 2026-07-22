# Z-Score 系统工业化改进设计文档

> 日期: 2026-07-11
> 范围: Critical + High + 部分 Medium
> 策略: 批次化执行，每子项独立 commit，确保可回滚

## 1. 总体策略

### 1.1 回滚机制

- 每个子项独立 `git commit`，commit message 包含 `[batchX]` 前缀
- 每完成一个批次，打 `batchX-done` tag
- 若某子项引入 regression，`git revert <commit_hash>` 即可精确回退
- 每个批次执行前，先用 `scripts/run_full_pipeline.py` 跑通基线，确认无问题

### 1.2 批次顺序

```
批次1: 零风险清理    (纯重构，行为不变，7项)
批次2: 数据安全加固  (改行为，需验证，5项)
批次3: 性能与健壮性  (改行为，需测试，4项)
```

### 1.3 基线验证

每个批次开始前执行：
```bash
python scripts/run_full_pipeline.py 20260708
# 确认报告生成成功，无异常
```

---

## 2. 批次1：零风险清理

**原则**：只改代码结构，不改运行时行为。纯重构，风险最低。

### 2.1 提取重复的 `_normalize_sector_name`

**问题**：`zscore_calculator.py` 中 `_normalize_sector_name`（line 288）和 `_norm_name`（line 312）逻辑完全相同。

**修改**：
- 在 `zscore_calculator.py` 文件顶部（class 定义之前）添加模块级函数：

```python
def _normalize_sector_name(name: str) -> str:
    """去掉板块名称中的罗马数字后缀（如 Ⅱ/Ⅲ/Ⅱ级/Ⅲ级）"""
    import re
    if not isinstance(name, str):
        return name
    return re.sub(r'[ⅡⅢⅠⅣⅤⅥⅶⅷⅸⅩ]+级?$', '', name).strip()
```

- 移除 `compute_all_zscores` 方法内部的两处内联定义（line 288-292 和 line 312-315）
- 两处调用点改为直接调用模块级函数

**验证**：运行 `python -m pytest tests/` 确认全部通过

**commit**: `refactor: extract _normalize_sector_name to module level [batch1]`

---

### 2.2 统一 `_get_last_trade_date` 到 `utils.py`

**问题**：4 个不同版本分布在 `capital_flow_engine.py:40-64`、`utils.py:121-145`、`signal_analyzer.py:67-77`、`health_checker.py:85-97`、`flow_predictor.py:74-83`。`morning_report` 下的 3 个版本简化版不判断 15:00，与 `capital_flow_engine` 版行为不一致。

**修改**：
- 保留 `utils.py` 的完整版本（含 15:00 判断），作为唯一标准实现
- `signal_analyzer.py`、`health_checker.py`、`flow_predictor.py` 中删除各自的 `_get_last_trade_date`，改为从 `utils` 导入
- `capital_flow_engine.py` 中删除其版本，改为从 `utils` 导入

```python
# signal_analyzer.py / health_checker.py / flow_predictor.py / capital_flow_engine.py
from utils import get_latest_trade_date as _get_last_trade_date
```

**验证**：运行 `python -c "from morning_report.signal_analyzer import SignalAnalyzer; sa = SignalAnalyzer(); print('OK')"` 等模块导入测试

**commit**: `refactor: unify _get_last_trade_date to utils.get_latest_trade_date [batch1]`

---

### 2.3 消除函数内 `import re`

**问题**：`zscore_calculator.py` line 287 和 line 311 在方法内部 `import re`。

**修改**：在文件顶部（已有其他 import 之后）添加 `import re`，删除方法内的两处 `import re`。

**验证**：无特殊验证，代码风格改进

**commit**: `style: move inline 'import re' to file top [batch1]`

---

### 2.4 提取魔法数字到 `config/config.yaml`

**问题**：多处硬编码参数未统一配置。

**修改**：在 `config/config.yaml` 的 `zscore` 和 `data` 区块下新增：

```yaml
zscore:
  window: 20
  vol_calc_window: 5        # 波动率计算窗口
  vol_z_window: 10          # 波动率Z-Score窗口
  lookback_signals: 5       # 启动信号回看天数
  flow_lookback_days: 90    # 资金流回看天数
  misfire_grace_time: 3600  # 调度器宽限时间（秒）

data:
  sector_flow_max_workers: 8
  sector_flow_top_stocks: 50
  sector_stocks_limit: 20
  turnover_top_stocks: 10
```

然后在各使用点改为从配置读取（通过 `self.config['zscore']['vol_calc_window']` 等）。

**验证**：运行 `python scripts/run_full_pipeline.py 20260708` 确认配置读取正常

**commit**: `refactor: extract magic numbers to config.yaml [batch1]`

---

### 2.5 移除 `_classify_regime` 死代码

**问题**：`signal_analyzer.py:200-209` 的 `_classify_regime` 几乎未被调用。

**修改**：删除 `_classify_regime` 方法及其所有引用（如有测试引用一并删除）。

**验证**：搜索全项目确认无引用：`grep -r "_classify_regime" src/`

**commit**: `chore: remove dead code _classify_regime [batch1]`

---

### 2.6 移除 `sector_rotation_analysis.py` 遗留代码

**问题**：项目根目录下的 `sector_rotation_analysis.py` 与 `src/rotation_predictor.py` 功能重叠。

**修改**：
- 检查 `sector_rotation_analysis.py` 是否有任何 import 引用（`grep -r "sector_rotation_analysis" .`）
- 若无引用，删除该文件
- 若有引用，评估是否应迁移到 `src/rotation_predictor.py`

**验证**：搜索全项目确认无引用后删除

**commit**: `chore: remove legacy sector_rotation_analysis.py [batch1]`

---

### 2.7 统一 `write_turnover` 的列映射签名文档

**问题**：`write_turnover` 要求 `turnover_rate` 列名，但 `step3_6_update_turnover` 中的调用方使用了正确的列名，无需改代码。仅补充 docstring 明确说明。

**修改**：在 `write_turnover` docstring 中明确说明 `"df 必须包含 ts_code, trade_date, turnover_rate 列"`。

**commit**: `docs: clarify write_turnover column requirements [batch1]`

---

## 3. 批次2：数据安全加固

**原则**：修复数据正确性和安全性问题。每改一处需配对测试验证。

### 3.1 统一列名标准化入口

**问题**：`pct_change` vs `pct_chg` 的映射逻辑分散在 `daily_update.py:131-133` 和 `data_fetcher.py:528-536`，不一致。

**修改**：
- 在 `utils.py` 中新增标准化的列名映射函数：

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

- `daily_update.py:step1` 和 `data_fetcher.py:_process_sw_daily` 中的手动映射改为调用 `normalize_columns`
- `zscore_calculator.py:78-81` 的 `pct_chg` 兜底逻辑保留作为安全网，但改为在调试日志中发出警告

**验证**：运行 `python -c "from utils import normalize_columns; import pandas as pd; df = pd.DataFrame({'pct_change': [1,2]}); df = normalize_columns(df); assert 'pct_chg' in df.columns"`

**commit**: `fix: unify column name normalization via normalize_columns() [batch2]`

---

### 3.2 API 密钥移入环境变量

**问题**：`BIYING_LICENCE` 硬编码在 `capital_flow_engine.py:27` 和 `stock_selector.py:19`；`EASTMONEY_UT` 硬编码在 `eastmoney_api.py:17`。

**修改**：
- 删除三个文件中的硬编码密钥
- 在 `config/config.yaml` 的 `api` 区块中保留 Tushare token（已在配置中）
- 新增 `utils.py` 中的密钥读取辅助函数：

```python
def get_env_key(key: str, default: str = None) -> str:
    """从环境变量读取密钥，支持从 .env 文件加载"""
    from dotenv import load_dotenv
    load_dotenv()
    value = os.environ.get(key, default)
    if not value:
        logger.warning(f"环境变量 {key} 未设置")
    return value
```

- `capital_flow_engine.py` 和 `stock_selector.py` 改为：
  `BIYING_LICENCE = get_env_key('BIYING_LICENCE')`
- `eastmoney_api.py` 改为：
  `EASTMONEY_UT = get_env_key('EASTMONEY_UT', 'b2884a393a59ad64002292a3e90d46a5')`（保留默认值避免 breakage）

**验证**：运行 `python -c "from utils import get_env_key; print(get_env_key('BIYING_LICENCE'))"`

**commit**: `security: move API keys to environment variables [batch2]`

---

### 3.3 消除 `os.environ` 代理修改的模块级副作用

**问题**：`capital_flow_engine.py:23-24`、`eastmoney_api.py:57-58`、`tencent_api.py:18-19` 在模块导入时清空代理环境变量，影响全局 HTTP 行为。

**修改**：
- 将 `os.environ['HTTP_PROXY'] = ''` 等语句从模块级移到具体 API 调用函数内部
- 仅在调用该 API 时临时设置，调用后恢复原始值：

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

**验证**：运行 `python -c "import os; os.environ['HTTP_PROXY']='http://proxy'; from eastmoney_api import *; print(os.environ.get('HTTP_PROXY'))"` 确认代理未被清空

**commit**: `fix: scope proxy env var changes to API calls only [batch2]`

---

### 3.4 修复内存数据库 fallback 静默丢失

**问题**：`cache_manager.py:133-141` 在数据库连接失败时回退到内存数据库，后续写入看似成功但实际不持久化。

**修改**：将 fallback 行为从"静默回退"改为"显式抛出异常"：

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

**验证**：临时重命名数据库文件，运行 `python -c "from cache_manager import DataCacheManager; c = DataCacheManager(); c.read_data('sw_daily')"` 确认抛出异常

**commit**: `fix: fail fast on DB connection instead of silent in-memory fallback [batch2]`

---

### 3.5 修复 `_get_connection` 读操作也 commit 的问题

**问题**：`cache_manager.py:147` 的 `finally` 块中 `conn.commit()` 导致读操作也触发 commit。

**修改**：拆分为读写两个 context manager：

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

- 所有 `read_*` 方法改为使用 `_get_read_connection`
- 所有 `write_*` 方法继续使用 `_get_connection`

**验证**：运行 `python -m pytest tests/` 确认全部通过

**commit**: `refactor: separate read/write connection managers to avoid spurious commits [batch2]`

---

## 4. 批次3：性能与健壮性

**原则**：优化 IO 路径，增强 API 调用的健壮性。改动涉及数据库写入和网络调用。

### 4.1 `write_turnover` 改 `executemany` 批量操作

**问题**：`cache_manager.py:708-726` 逐行执行 UPDATE+INSERT，5000+ 股票时产生 5000+ 次 SQL 执行。

**修改**：

```python
def write_turnover(self, df: pd.DataFrame) -> int:
    if df is None or df.empty:
        return 0
    with self._get_connection() as conn:
        try:
            cursor = conn.cursor()
            # 批量更新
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

**验证**：运行 `python -m pytest tests/test_turnover_step.py -v` 确认 3 个测试全部通过

**commit**: `perf: batch write_turnover with executemany [batch3]`

---

### 4.2 `write_stock_daily` 改 `to_records` + `executemany`

**问题**：`cache_manager.py:677` 使用 `iterrows()` 构造行数据，慢于 `to_records()`。

**修改**：参考同文件 `write_data()` line 482 的实现，将 `write_stock_daily()` 中的 `iterrows()` 改为 `to_records()`。

```python
# 从
df_write = df[['ts_code', 'stock_name', 'trade_date', 'open', 'high', 'low', 'close', 'pre_close', 'change', 'pct_chg', 'vol', 'amount', 'turnover']].copy()
# ... iterrows 构造 rows ...

# 改为
columns = ['ts_code', 'stock_name', 'trade_date', 'open', 'high', 'low', 'close', 'pre_close', 'change', 'pct_chg', 'vol', 'amount', 'turnover']
df_write = df[columns].copy()
records = df_write.to_records(index=False)
placeholders = ', '.join(['?' for _ in columns])
cursor.executemany(
    f"INSERT OR REPLACE INTO stock_daily ({', '.join(columns)}) VALUES ({placeholders})",
    records.tolist()
)
```

**验证**：运行 `python -c "from cache_manager import DataCacheManager; c = DataCacheManager(); print('OK')"`

**commit**: `perf: replace iterrows with to_records in write_stock_daily [batch3]`

---

### 4.3 Tushare API 调用加重试机制

**问题**：`data_fetcher.py:45-61` 的 `_call_with_limit()` 只有限流延迟，没有重试。

**修改**：在 `_call_with_limit()` 中添加指数退避重试：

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

**验证**：模拟网络异常测试重试逻辑

**commit**: `feat: add exponential backoff retry to Tushare API calls [batch3]`

---

### 4.4 `write_sector_flow` / `write_ffc_daily` 改 `to_records`

**问题**：同 4.2，`write_sector_flow` line 787 和 `write_ffc_daily` line 883 也使用 `iterrows()`。

**修改**：参照 4.2 的模式，将两个方法中的 `iterrows()` 改为 `to_records()` + `executemany()`。

**验证**：运行 `python -m pytest tests/` 确认通过

**commit**: `perf: batch write_sector_flow and write_ffc_daily with executemany [batch3]`

---

## 5. 验证策略

### 5.1 每批次验证清单

```
□ 运行 python scripts/run_full_pipeline.py 20260708
□ 确认报告生成成功（output/reports/ 下有文件且大小 > 5KB）
□ 确认报告中 A3 Z-Score 质量无 regression
□ 运行 python -m pytest tests/ -v 确认全部通过
□ 若新增/修改了写入方法，确认数据库数据完整性
```

### 5.2 回滚操作

```bash
# 查看最近 commit
git log --oneline -10

# 回滚某个有问题的 commit
git revert <commit_hash>

# 回滚整个批次（如 batch3 全部有问题）
git revert <batch3-first-commit>..HEAD
```

---

## 6. 不修复项（记录但不处理）

以下问题在审计中被识别，但本次改进范围外，仅记录：

| 问题 | 级别 | 原因 |
|------|------|------|
| `capital_flow_engine.py` God Object (890行) | Medium | 需要独立重构设计，超本次范围 |
| `dashboard/app.py` 单文件 2000+ 行 | Medium | 属于前端架构改进，需单独设计 |
| `sys.path hack` 遍布全局 | Medium | 需要包管理升级（pyproject.toml），改动面大 |
| 硬编码绝对路径 `c:\Users\Admin\...` | High | 需要运行时路径检测，涉及部署逻辑 |
| 零测试覆盖（zscore_calculator.py 等） | Critical | 需要独立测试工程，工作量大 |
| N+1 API 调用（fetch_sector_moneyflow） | High | 需要 API 批量接口调研，非纯代码修复 |
| 调度器 `misfire_grace_time=3600` | Medium | 行为调整，需确认业务预期 |

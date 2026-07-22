# Z-Score 数据质量修复 实现计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 修复 z_flow 可用率低、z_turnover 完全缺失、stock_daily 滞后三个数据质量问题。

**Architecture:** 在 daily_update.py 中新增 step3.6 换手率采集步骤，用 Tushare daily_basic 按交易日批量获取全市场换手率，写入 stock_daily.turnover 列并聚合为板块级 turnover_df 传入 Z-Score 计算。同时编写一次性回填脚本补齐 sector_flow_daily 历史 60 天数据，并将回看窗口从 30 天扩大到 90 天。

**Tech Stack:** Python, Tushare API (pro.daily_basic, pro.moneyflow_ind_dc), SQLite, pandas

---

## 文件结构

| 文件 | 变更类型 | 职责 |
|------|---------|------|
| `scripts/backfill_sector_flow.py` | 新增 | 一次性回填 sector_flow_daily 历史 60 天数据 |
| `scripts/daily_update.py` | 修改 | 新增 step3_6_update_turnover 函数；steps 列表插入新步骤 |
| `src/cache_manager.py` | 修改 | 新增 write_turnover 方法（批量 UPSERT stock_daily.turnover） |
| `src/scheduler.py` | 修改 | 回看窗口 30→90 天；step3 传入 turnover_df |
| `src/morning_report/signal_analyzer.py` | 修改 | 回看窗口 30→90 天；_load_zscore_data 中实时聚合 turnover_df |
| `tests/test_turnover_step.py` | 新增 | step3.6 的单元测试 |

---

### Task 1: cache_manager 新增 write_turnover 方法

**Files:**
- Modify: `src/cache_manager.py` (在 `write_stock_daily` 方法之后，约第 688 行)
- Test: `tests/test_turnover_step.py`

- [ ] **Step 1: 编写 write_turnover 的测试**

创建 `tests/test_turnover_step.py`：

```python
"""测试 write_turnover 方法"""
import sys
from pathlib import Path

# 添加src到路径
project_root = Path(__file__).parent.parent.absolute()
src_path = project_root / 'src'
if str(src_path) not in sys.path:
    sys.path.insert(0, str(src_path))

import pandas as pd
from cache_manager import DataCacheManager


def test_write_turnover_inserts_and_updates():
    """测试 write_turnover 能正确插入和更新换手率"""
    cache = DataCacheManager()

    # 构造测试数据：ts_code + trade_date + turnover_rate
    df = pd.DataFrame({
        'ts_code': ['000001.SZ', '000002.SZ'],
        'trade_date': ['20260708', '20260708'],
        'turnover_rate': [1.23, 0.45]
    })

    n = cache.write_turnover(df)
    assert n == 2, f"期望写入2条，实际{n}条"

    # 验证数据已写入
    with cache._get_connection() as conn:
        row = conn.execute(
            "SELECT turnover FROM stock_daily WHERE ts_code='000001.SZ' AND trade_date='20260708'"
        ).fetchone()
        assert row is not None, "数据未写入"
        assert abs(row[0] - 1.23) < 0.01, f"turnover值不匹配: {row[0]}"


def test_write_turnover_empty_df():
    """测试空 DataFrame 不报错"""
    cache = DataCacheManager()
    n = cache.write_turnover(pd.DataFrame())
    assert n == 0


def test_write_turnover_upsert():
    """测试 UPSERT：同一条记录第二次写入应更新而非报错"""
    cache = DataCacheManager()

    df1 = pd.DataFrame({
        'ts_code': ['600000.SH'],
        'trade_date': ['20260708'],
        'turnover_rate': [0.5]
    })
    cache.write_turnover(df1)

    df2 = pd.DataFrame({
        'ts_code': ['600000.SH'],
        'trade_date': ['20260708'],
        'turnover_rate': [0.8]
    })
    cache.write_turnover(df2)

    with cache._get_connection() as conn:
        row = conn.execute(
            "SELECT turnover FROM stock_daily WHERE ts_code='600000.SH' AND trade_date='20260708'"
        ).fetchone()
        assert row is not None
        assert abs(row[0] - 0.8) < 0.01, f"UPSERT后值应为0.8，实际{row[0]}"
```

- [ ] **Step 2: 运行测试确认失败**

Run: `cd c:\Users\Admin\Documents\TraeSpace\板块热度观察; $env:PYTHONPATH='src'; python -m pytest tests/test_turnover_step.py -v`
Expected: FAIL with "AttributeError: 'DataCacheManager' object has no attribute 'write_turnover'"

- [ ] **Step 3: 实现 write_turnover 方法**

在 `src/cache_manager.py` 的 `write_stock_daily` 方法之后（约第 688 行 `return 0` 之后）添加：

```python
    def write_turnover(self, df: pd.DataFrame) -> int:
        """批量写入换手率到 stock_daily 表（UPSERT 方式）

        对于已存在 ts_code+trade_date 的记录，更新 turnover 列；
        对于不存在的记录，插入新行（其他列为 NULL）。

        Args:
            df: 需包含 ts_code, trade_date, turnover_rate 列

        Returns:
            写入的记录数
        """
        if df is None or df.empty:
            return 0
        with self._get_connection() as conn:
            try:
                cursor = conn.cursor()
                count = 0
                for _, row in df.iterrows():
                    ts_code = str(row.get('ts_code', ''))
                    trade_date = str(row.get('trade_date', ''))
                    turnover = float(row['turnover_rate']) if pd.notna(row.get('turnover_rate')) else None

                    if not ts_code or not trade_date:
                        continue

                    # 先尝试 UPDATE，如果行不存在则 INSERT
                    cursor.execute(
                        "UPDATE stock_daily SET turnover = ? WHERE ts_code = ? AND trade_date = ?",
                        (turnover, ts_code, trade_date)
                    )
                    if cursor.rowcount == 0:
                        cursor.execute(
                            "INSERT OR IGNORE INTO stock_daily (ts_code, stock_name, trade_date, turnover) VALUES (?, ?, ?, ?)",
                            (ts_code, ts_code, trade_date, turnover)
                        )
                    count += 1
                conn.commit()
                logger.info(f"写入换手率成功，共 {count} 条")
                return count
            except Exception as e:
                logger.error(f"写入换手率失败: {e}")
                conn.rollback()
                return 0
```

- [ ] **Step 4: 运行测试确认通过**

Run: `cd c:\Users\Admin\Documents\TraeSpace\板块热度观察; $env:PYTHONPATH='src'; python -m pytest tests/test_turnover_step.py -v`
Expected: 3 passed

- [ ] **Step 5: 提交**

```bash
cd c:\Users\Admin\Documents\TraeSpace\板块热度观察
git add src/cache_manager.py tests/test_turnover_step.py
git commit -m "feat: add write_turnover method to cache_manager for batch turnover UPSERT"
```

---

### Task 2: daily_update.py 新增 step3.6 换手率采集函数

**Files:**
- Modify: `scripts/daily_update.py` (在 `step3_5_update_moneyflow` 之后，约第 320 行)
- Modify: `scripts/daily_update.py` (steps 列表，约第 475 行)

- [ ] **Step 1: 实现 step3_6_update_turnover 函数**

在 `scripts/daily_update.py` 的 `step3_5_update_moneyflow` 函数之后（`def step4_update_sector_flow` 之前）添加：

```python
def step3_6_update_turnover(target_date: str):
    """步骤3.6: 获取全市场换手率 → 写入 stock_daily.turnover → 聚合为板块级 turnover_df

    Returns:
        turnover_df: DataFrame[sector_name, trade_date, avg_turnover_rate]，失败时返回 None
    """
    import tushare as ts
    import pandas as pd
    from cache_manager import DataCacheManager
    import sqlite3

    logger.info("[3.6/7] 更新换手率数据 (Tushare daily_basic)...")
    try:
        cache = DataCacheManager(project_root=str(PROJECT_ROOT))
        pro = ts.pro_api(TUSHARE_TOKEN)

        # 1. 按交易日批量获取全市场换手率（一次API调用）
        logger.info(f"  获取 {target_date} 全市场换手率...")
        df = pro.daily_basic(
            trade_date=target_date,
            fields='ts_code,trade_date,turnover_rate'
        )

        if df is None or df.empty:
            logger.warning(f"  {target_date} 无换手率数据")
            return None

        logger.info(f"  获取到 {len(df)} 条换手率数据")

        # 2. 写入 stock_daily.turnover 列
        n = cache.write_turnover(df)
        logger.info(f"  ✓ stock_daily.turnover 更新 {n} 条")

        # 3. 读取板块成分股映射，聚合为板块级换手率
        turnover_df = _aggregate_sector_turnover(cache, df, target_date)

        if turnover_df is not None and not turnover_df.empty:
            logger.info(f"  ✓ 板块级换手率聚合完成: {len(turnover_df)} 个板块")
        else:
            logger.warning(f"  板块级换手率聚合失败（sector_stocks 表可能为空）")

        return turnover_df

    except Exception as e:
        logger.error(f"  ✗ 换手率更新失败: {e}")
        return None


def _aggregate_sector_turnover(cache, stock_turnover_df: pd.DataFrame, target_date: str):
    """将个股换手率按板块成分股映射聚合为板块级平均换手率

    Args:
        cache: DataCacheManager 实例
        stock_turnover_df: 含 ts_code, turnover_rate 的 DataFrame
        target_date: 交易日期

    Returns:
        DataFrame[sector_name, trade_date, avg_turnover_rate]
    """
    import sqlite3
    import pandas as pd

    try:
        conn = sqlite3.connect(str(cache.db_path), timeout=30.0)
        conn.execute('PRAGMA busy_timeout=30000')

        # 读取板块成分股映射
        ss_df = pd.read_sql('SELECT sector_name, ts_code FROM sector_stocks', conn)
        conn.close()

        if ss_df.empty:
            logger.warning("  sector_stocks 表为空，无法聚合换手率")
            return None

        # 合并：成分股映射 × 换手率
        stock_turnover_df = stock_turnover_df.copy()
        stock_turnover_df['ts_code'] = stock_turnover_df['ts_code'].astype(str)
        ss_df['ts_code'] = ss_df['ts_code'].astype(str)

        merged = ss_df.merge(
            stock_turnover_df[['ts_code', 'turnover_rate']],
            on='ts_code',
            how='inner'
        )

        if merged.empty:
            logger.warning("  成分股与换手率数据无交集")
            return None

        # 按板块分组取均值
        result = merged.groupby('sector_name').agg(
            avg_turnover_rate=('turnover_rate', 'mean')
        ).reset_index()
        result['trade_date'] = target_date

        return result

    except Exception as e:
        logger.error(f"  板块换手率聚合失败: {e}")
        return None
```

- [ ] **Step 2: 将 step3.6 插入 steps 列表**

修改 `scripts/daily_update.py` 约 475 行的 steps 列表：

将：
```python
    steps = [
        ('申万行业日线', lambda: step1_update_sw_daily(target_date)),
        ('概念板块日线', lambda: step2_update_ths_daily(target_date)),
        ('市场指数日线', lambda: step3_update_index_daily(target_date)),
        ('个股资金流向', lambda: step3_5_update_moneyflow(target_date)),
        ('板块资金流向', lambda: step4_update_sector_flow(target_date)),
        ('Z-Score计算',  lambda: step5_update_zscore(target_date)),
        ('FFC四因子计算', lambda: step6_update_ffc(target_date)),
    ]
```

改为：
```python
    # step3.6 的返回值（turnover_df）需要传递给 step5
    turnover_df_cache = {}

    steps = [
        ('申万行业日线', lambda: step1_update_sw_daily(target_date)),
        ('概念板块日线', lambda: step2_update_ths_daily(target_date)),
        ('市场指数日线', lambda: step3_update_index_daily(target_date)),
        ('个股资金流向', lambda: step3_5_update_moneyflow(target_date)),
        ('换手率数据', lambda: _run_step3_6(target_date, turnover_df_cache)),
        ('板块资金流向', lambda: step4_update_sector_flow(target_date)),
        ('Z-Score计算',  lambda: step5_update_zscore_with_turnover(target_date, turnover_df_cache)),
        ('FFC四因子计算', lambda: step6_update_ffc(target_date)),
    ]
```

- [ ] **Step 3: 添加辅助函数 _run_step3_6 和 step5_with_turnover**

在 `main()` 函数之前添加：

```python
def _run_step3_6(target_date: str, cache_dict: dict) -> bool:
    """运行 step3.6 并缓存 turnover_df"""
    turnover_df = step3_6_update_turnover(target_date)
    cache_dict['turnover_df'] = turnover_df
    return True  # 换手率失败不阻塞后续步骤
```

- [ ] **Step 4: 修改 step5 使其接收 turnover_df**

找到 `scripts/daily_update.py` 中的 `step5_update_zscore` 函数，将其改为接收 turnover_df 参数。需要先读取该函数的完整代码：

Run: `cd c:\Users\Admin\Documents\TraeSpace\板块热度观察; $env:PYTHONPATH='src'; python -c "import ast, inspect; print('reading step5')"`

在 `step5_update_zscore` 函数签名中增加 `turnover_df` 参数，并传入 `compute_all_zscores`。

将 step5 函数签名从：
```python
def step5_update_zscore(target_date: str) -> bool:
```
改为：
```python
def step5_update_zscore_with_turnover(target_date: str, turnover_cache: dict = None) -> bool:
```

并在函数内部 `compute_all_zscores` 调用处，将 `turnover_df=None` 改为：
```python
            turnover_df = None
            if turnover_cache and 'turnover_df' in turnover_cache:
                turnover_df = turnover_cache['turnover_df']
                if turnover_df is not None:
                    logger.info(f"  使用 step3.6 的换手率数据: {len(turnover_df)} 个板块")

            zscore_df = self.calculator.compute_all_zscores(
                sector_daily,
                flow_df=flow_df,
                turnover_df=turnover_df,
                benchmark_df=benchmark_daily
            )
```

- [ ] **Step 5: 手动测试 step3.6**

Run: `cd c:\Users\Admin\Documents\TraeSpace\板块热度观察; $env:PYTHONPATH='src'; python -c "import sys; sys.path.insert(0,'scripts'); sys.path.insert(0,'src'); from daily_update import step3_6_update_turnover; df = step3_6_update_turnover('20260708'); print(type(df)); print(df.head() if df is not None else 'None')"`
Expected: 打印 DataFrame 含 sector_name, trade_date, avg_turnover_rate 列

- [ ] **Step 6: 提交**

```bash
cd c:\Users\Admin\Documents\TraeSpace\板块热度观察
git add scripts/daily_update.py
git commit -m "feat: add step3.6 turnover update to daily_update pipeline"
```

---

### Task 3: 回看窗口扩大 30→90 天

**Files:**
- Modify: `src/morning_report/signal_analyzer.py` (第 114 行)
- Modify: `src/scheduler.py` (第 78 行)

- [ ] **Step 1: 修改 signal_analyzer.py 回看窗口**

在 `src/morning_report/signal_analyzer.py` 第 114 行，将：

```python
            lookback_start = (pd.Timestamp(latest_date_str) - pd.DateOffset(days=30)).strftime('%Y%m%d')
```

改为：

```python
            lookback_start = (pd.Timestamp(latest_date_str) - pd.DateOffset(days=90)).strftime('%Y%m%d')
```

- [ ] **Step 2: 修改 scheduler.py 回看窗口**

在 `src/scheduler.py` 第 78 行，将：

```python
                lookback_start = (pd.Timestamp(latest_date_str) - pd.DateOffset(days=30)).strftime('%Y%m%d')
```

改为：

```python
                lookback_start = (pd.Timestamp(latest_date_str) - pd.DateOffset(days=90)).strftime('%Y%m%d')
```

- [ ] **Step 3: 修改 scheduler.py 传入 turnover_df**

在 `src/scheduler.py` 第 92-97 行，将 `compute_all_zscores` 调用中的 `turnover_df=None` 改为从 stock_daily.turnover 实时聚合。在调用 `compute_all_zscores` 之前添加：

```python
            # 从 stock_daily.turnover 实时聚合板块级换手率
            turnover_df = None
            try:
                import sqlite3
                conn_t = sqlite3.connect(str(self.cache.db_path), timeout=30.0)
                ss_df = pd.read_sql('SELECT sector_name, ts_code FROM sector_stocks', conn_t)
                if not ss_df.empty:
                    stock_df = pd.read_sql(
                        f"""SELECT ts_code, trade_date, turnover 
                            FROM stock_daily 
                            WHERE trade_date >= '{lookback_start}' AND trade_date <= '{latest_date_str}'
                            AND turnover IS NOT NULL""",
                        conn_t
                    )
                    if not stock_df.empty:
                        ss_df['ts_code'] = ss_df['ts_code'].astype(str)
                        stock_df['ts_code'] = stock_df['ts_code'].astype(str)
                        merged = ss_df.merge(stock_df[['ts_code', 'trade_date', 'turnover']], on='ts_code', how='inner')
                        if not merged.empty:
                            turnover_df = merged.groupby(['sector_name', 'trade_date']).agg(
                                avg_turnover_rate=('turnover', 'mean')
                            ).reset_index()
                            logger.info(f"换手率聚合: {len(turnover_df)} 条")
                conn_t.close()
            except Exception as e:
                logger.warning(f"换手率聚合失败: {e}")
```

然后将 `turnover_df=None` 改为 `turnover_df=turnover_df`。

- [ ] **Step 4: 验证修改**

Run: `cd c:\Users\Admin\Documents\TraeSpace\板块热度观察; $env:PYTHONPATH='src'; python -c "from morning_report.signal_analyzer import SignalAnalyzer; sa = SignalAnalyzer(); print('signal_analyzer OK'); from scheduler import Scheduler; print('scheduler OK')"`
Expected: 两个模块都能正常导入

- [ ] **Step 5: 提交**

```bash
cd c:\Users\Admin\Documents\TraeSpace\板块热度观察
git add src/morning_report/signal_analyzer.py src/scheduler.py
git commit -m "fix: expand lookback window to 90 days and pass turnover_df in scheduler"
```

---

### Task 4: signal_analyzer.py 实时聚合 turnover_df

**Files:**
- Modify: `src/morning_report/signal_analyzer.py` (第 123-125 行，`_load_zscore_data` 方法)

- [ ] **Step 1: 修改 _load_zscore_data 中的 turnover_df 获取逻辑**

在 `src/morning_report/signal_analyzer.py` 的 `_load_zscore_data` 方法中，将第 123-125 行：

```python
            zscore_df = self.zcalc.compute_all_zscores(
                sector_daily, flow_df=flow_df, turnover_df=None, benchmark_df=benchmark_daily
            )
```

改为：

```python
            # 获取换手率数据（从 stock_daily.turnover 列实时聚合）
            turnover_df = self._load_turnover_df(latest_date_str, lookback_start)

            zscore_df = self.zcalc.compute_all_zscores(
                sector_daily, flow_df=flow_df, turnover_df=turnover_df, benchmark_df=benchmark_daily
            )
```

- [ ] **Step 2: 添加 _load_turnover_df 方法**

在 `SignalAnalyzer` 类中（`_load_zscore_data` 方法之后）添加：

```python
    def _load_turnover_df(self, latest_date: str, lookback_start: str):
        """从 stock_daily.turnover 列实时聚合板块级换手率

        Args:
            latest_date: 最新交易日
            lookback_start: 回看起始日期

        Returns:
            DataFrame[sector_name, trade_date, avg_turnover_rate] 或 None
        """
        import sqlite3
        try:
            conn = sqlite3.connect(str(self.cache.db_path), timeout=30.0)
            conn.execute('PRAGMA busy_timeout=30000')

            # 读取板块成分股映射
            ss_df = pd.read_sql('SELECT sector_name, ts_code FROM sector_stocks', conn)
            if ss_df.empty:
                logger.warning("sector_stocks 表为空，z_turnover 将不可用")
                conn.close()
                return None

            # 读取 stock_daily 中的换手率数据
            stock_df = pd.read_sql(
                f"""SELECT ts_code, trade_date, turnover 
                    FROM stock_daily 
                    WHERE trade_date >= '{lookback_start}' AND trade_date <= '{latest_date}'
                    AND turnover IS NOT NULL""",
                conn
            )
            conn.close()

            if stock_df.empty:
                logger.warning("stock_daily 中无换手率数据，z_turnover 将不可用")
                return None

            logger.info(f"换手率数据: {len(stock_df)} 条, 成分股映射: {len(ss_df)} 条")

            # 合并并聚合
            ss_df['ts_code'] = ss_df['ts_code'].astype(str)
            stock_df['ts_code'] = stock_df['ts_code'].astype(str)

            merged = ss_df.merge(
                stock_df[['ts_code', 'trade_date', 'turnover']],
                on='ts_code',
                how='inner'
            )

            if merged.empty:
                logger.warning("成分股与换手率数据无交集")
                return None

            # 按板块+日期分组取均值
            result = merged.groupby(['sector_name', 'trade_date']).agg(
                avg_turnover_rate=('turnover', 'mean')
            ).reset_index()

            logger.info(f"板块级换手率聚合完成: {len(result)} 条")
            return result

        except Exception as e:
            logger.warning(f"换手率聚合失败: {e}")
            return None
```

- [ ] **Step 3: 验证 _load_turnover_df 能正常工作**

Run: `cd c:\Users\Admin\Documents\TraeSpace\板块热度观察; $env:PYTHONPATH='src'; python -c "from morning_report.signal_analyzer import SignalAnalyzer; sa = SignalAnalyzer(); df = sa._load_turnover_df('20260708', '20260520'); print(type(df)); print(df.head() if df is not None else 'None'); print(f'rows: {len(df)}' if df is not None else 'None')"`
Expected: 返回 DataFrame 或 None（取决于 stock_daily.turnover 是否有数据）

- [ ] **Step 4: 提交**

```bash
cd c:\Users\Admin\Documents\TraeSpace\板块热度观察
git add src/morning_report/signal_analyzer.py
git commit -m "feat: add real-time turnover aggregation in signal_analyzer"
```

---

### Task 5: 一次性回填脚本 backfill_sector_flow.py

**Files:**
- Create: `scripts/backfill_sector_flow.py`

- [ ] **Step 1: 编写回填脚本**

创建 `scripts/backfill_sector_flow.py`：

```python
#!/usr/bin/env python3
"""
回填 sector_flow_daily 历史数据（通过 Tushare moneyflow_ind_dc 接口）

Usage:
    python scripts/backfill_sector_flow.py [DAYS]

Example:
    python scripts/backfill_sector_flow.py 60    # 回填60个交易日
    python scripts/backfill_sector_flow.py        # 默认60天
"""

import sys
from pathlib import Path

project_root = Path(__file__).parent.parent.absolute()
sys.path.insert(0, str(project_root / 'src'))

import tushare as ts
import pandas as pd
import sqlite3
from datetime import datetime, timedelta
from utils import load_config, setup_logger
from cache_manager import DataCacheManager

logger = setup_logger(load_config())


def get_trade_calendar(pro, start_date: str, end_date: str):
    """获取交易日历"""
    df = pro.trade_cal(exchange='SSE', start_date=start_date, end_date=end_date, is_open='1')
    return sorted(df['cal_date'].tolist()) if df is not None and not df.empty else []


def backfill(days: int = 60):
    """回填 sector_flow_daily 历史数据"""
    config = load_config()
    token = config.get('api', {}).get('tushare', {}).get('token')
    if not token:
        logger.error("未配置 Tushare token")
        return

    pro = ts.pro_api(token)
    cache = DataCacheManager()

    # 1. 确定回填范围
    conn = sqlite3.connect(str(cache.db_path), timeout=60.0)
    conn.execute('PRAGMA busy_timeout=60000')

    earliest = conn.execute(
        "SELECT MIN(trade_date) FROM sector_flow_daily WHERE sector_type='industry'"
    ).fetchone()[0]
    logger.info(f"当前最早日期: {earliest}")

    # 从最早日期往前推 days*2 个自然日（约 days 个交易日）
    start_date = (pd.Timestamp(earliest) - pd.Timedelta(days=days * 2)).strftime('%Y%m%d')
    end_date = earliest

    # 获取交易日历
    trade_dates = get_trade_calendar(pro, start_date, end_date)
    logger.info(f"回填范围: {start_date} ~ {end_date}, 共 {len(trade_dates)} 个交易日")

    # 2. 逐日拉取并写入
    total_written = 0
    failed_dates = []

    for i, date_str in enumerate(trade_dates):
        try:
            df = pro.moneyflow_ind_dc(trade_date=date_str, content_type='行业')
            if df is None or df.empty:
                logger.warning(f"  {date_str}: 无数据")
                failed_dates.append(date_str)
                continue

            # 列映射 + 单位转换
            df['sector_name'] = df['name']
            df['sector_type'] = 'industry'
            df['trade_date'] = df['trade_date'].astype(str)
            df['main_net'] = df['net_amount'] / 1e8  # 元 → 亿元
            df['super_net'] = df['buy_elg_amount'] / 1e8
            df['large_net'] = df['buy_lg_amount'] / 1e8
            df['medium_net'] = df['buy_md_amount'] / 1e8
            df['small_net'] = df['buy_sm_amount'] / 1e8

            # 先删除旧数据
            conn.execute(
                "DELETE FROM sector_flow_daily WHERE trade_date=? AND sector_type='industry'",
                (date_str,)
            )

            # 插入新数据
            for _, row in df.iterrows():
                conn.execute(
                    """INSERT OR REPLACE INTO sector_flow_daily
                       (sector_name, sector_type, trade_date, ts_code,
                        main_net, super_net, large_net, medium_net, small_net, pct_chg)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (row['sector_name'], row['sector_type'], row['trade_date'],
                     str(row.get('ts_code', '')),
                     float(row['main_net']) if pd.notna(row['main_net']) else None,
                     float(row['super_net']) if pd.notna(row['super_net']) else None,
                     float(row['large_net']) if pd.notna(row['large_net']) else None,
                     float(row['medium_net']) if pd.notna(row['medium_net']) else None,
                     float(row['small_net']) if pd.notna(row['small_net']) else None,
                     float(row['pct_change']) if pd.notna(row.get('pct_change')) else None)
                )

            conn.commit()
            total_written += len(df)
            logger.info(f"  [{i+1}/{len(trade_dates)}] {date_str}: {len(df)} 条 ✓")

        except Exception as e:
            logger.error(f"  [{i+1}/{len(trade_dates)}] {date_str}: 失败 - {e}")
            failed_dates.append(date_str)

    conn.close()

    # 3. 汇总
    logger.info("=" * 60)
    logger.info(f"回填完成: 共写入 {total_written} 条, {len(trade_dates) - len(failed_dates)}/{len(trade_dates)} 天成功")
    if failed_dates:
        logger.warning(f"失败日期: {failed_dates[:10]}...")

    # 验证
    cache2 = DataCacheManager()
    conn2 = sqlite3.connect(str(cache2.db_path), timeout=10)
    cnt = conn2.execute("SELECT COUNT(DISTINCT trade_date) FROM sector_flow_daily WHERE sector_type='industry'").fetchone()[0]
    earliest_new = conn2.execute("SELECT MIN(trade_date) FROM sector_flow_daily WHERE sector_type='industry'").fetchone()[0]
    latest_new = conn2.execute("SELECT MAX(trade_date) FROM sector_flow_daily WHERE sector_type='industry'").fetchone()[0]
    logger.info(f"验证: sector_flow_daily 现有 {cnt} 个交易日, 范围 {earliest_new} ~ {latest_new}")
    conn2.close()


if __name__ == '__main__':
    days = int(sys.argv[1]) if len(sys.argv) > 1 else 60
    backfill(days)
```

- [ ] **Step 2: 运行回填脚本**

Run: `cd c:\Users\Admin\Documents\TraeSpace\板块热度观察; $env:PYTHONPATH='src'; python scripts/backfill_sector_flow.py 60`
Expected: 日志显示回填 60 个交易日，约 30,000 条数据

- [ ] **Step 3: 验证回填结果**

Run: `cd c:\Users\Admin\Documents\TraeSpace\板块热度观察; $env:PYTHONPATH='src'; python -c "from cache_manager import DataCacheManager; import sqlite3; c = DataCacheManager(); conn = sqlite3.connect(str(c.db_path), timeout=10); cnt = conn.execute(\"SELECT COUNT(DISTINCT trade_date) FROM sector_flow_daily WHERE sector_type='industry'\").fetchone()[0]; print(f'交易日数: {cnt}'); earliest = conn.execute(\"SELECT MIN(trade_date) FROM sector_flow_daily WHERE sector_type='industry'\").fetchone()[0]; print(f'最早: {earliest}'); conn.close()"`
Expected: 交易日数 > 60

- [ ] **Step 4: 提交**

```bash
cd c:\Users\Admin\Documents\TraeSpace\板块热度观察
git add scripts/backfill_sector_flow.py
git commit -m "feat: add backfill_sector_flow script for historical flow data"
```

---

### Task 6: 端到端验证 — 重新生成报告

**Files:**
- 无新文件，运行验证

- [ ] **Step 1: 运行完整 daily_update 流程**

Run: `cd c:\Users\Admin\Documents\TraeSpace\板块热度观察; $env:PYTHONPATH='src'; python scripts/daily_update.py`
Expected: 所有步骤成功（换手率失败时降级，不阻塞）

- [ ] **Step 2: 生成报告**

Run: `cd c:\Users\Admin\Documents\TraeSpace\板块热度观察; $env:PYTHONPATH='src'; python scripts/morning_report.py 20260708`
Expected: 报告生成成功

- [ ] **Step 3: 验收报告中的 Z-Score 可用率**

检查报告 A3 部分：
- z_flow 可用率应 > 60%（回填后历史数据充足）
- z_turnover 可用率应 > 0%（有换手率数据后不再全为 NaN）
- stock_daily 最新日期应 = 20260708

Run: `cd c:\Users\Admin\Documents\TraeSpace\板块热度观察; python -c "f=open('output/reports/20260708_morning_report.md','r',encoding='utf-8'); c=f.read(); f.close(); print('z_flow' in c, 'z_turnover' in c, '20260708' in c)"`
Expected: True True True

- [ ] **Step 4: 运行全部单元测试**

Run: `cd c:\Users\Admin\Documents\TraeSpace\板块热度观察; $env:PYTHONPATH='src'; python -m pytest tests/ -v`
Expected: 所有测试通过

- [ ] **Step 5: 提交**

```bash
cd c:\Users\Admin\Documents\TraeSpace\板块热度观察
git add -A
git commit -m "test: end-to-end verification of z-score data quality fixes"
```

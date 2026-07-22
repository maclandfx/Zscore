# 板块热度观察体系全面审计与修复计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 审计并修复近期频繁变更导致的选股策略、板块热度跟踪、Z-Score体系、自动化任务、数据更新流程、数据库结构之间的6个已确认冲突和不一致问题。

**Architecture:** 本项目为Streamlit单页Dashboard + SQLite缓存 + Tushare/东财/必盈多数据源的A股板块热度跟踪系统。核心数据流为：`daily_update.py`（6步流水线）→ `sector_cache.db`（8张表）→ `dashboard/app.py`（消费展示）。Z-Score体系存在scheduler独立通道与缓存通道的双路不一致。FFC四因子依赖`sector_flow_daily`表的`main_net`列合成`net_inflow`，但`daily_update.py` step6未显式传递该列。

**Tech Stack:** Python 3.14, Streamlit, Tushare Pro API, AKShare, ECharts (st_echarts), SQLite (WAL模式), APScheduler 3.11, Plotly

---

## 审计发现清单（6个已确认问题）

| # | 问题 | 严重程度 | 涉及文件 |
|---|------|---------|---------|
| C1 | cache_metadata.json 与实际数据库严重不同步 | 高 | `cache_manager.py`, `cache_metadata.json` |
| C2 | Z-Score四维中 z_flow 和 z_turnover 始终为 NaN（scheduler未传flow_df和turnover_df） | 高 | `scheduler.py:72-75` |
| C3 | Z-Score存在双数据通道（scheduler从Tushare直接拉取 vs daily_update Step1写入缓存），数据可能不一致 | 中 | `scheduler.py:54`, `daily_update.py:82-138` |
| C4 | 3个冗余/遗留数据库文件可能导致混淆 | 低 | `data/cache.db`, `data/sector_cache.db`, `data/cache/sector_cache_new.db` |
| C5 | FFC step6依赖sector_flow_daily的main_net合成net_inflow，但column映射依赖隐式行为 | 中 | `ffc_calculator.py:131-135`, `daily_update.py:293-358` |
| C6 | write_data()仅支持sw_daily/ths_daily/index_daily三张表，其他表需专用方法但元数据不统一 | 低 | `cache_manager.py:410-462` |

---

## Task 1: 修复 cache_metadata.json 与数据库不同步

**问题**: metadata记录sw_daily最新日期为20260617（144000条），实际数据库已有10634条（最新20260707）。metadata仅跟踪4张表，缺少sector_flow_daily/moneyflow_daily/sector_stocks/stock_daily。

**Files:**
- Modify: `c:\Users\Admin\Documents\TraeSpace\板块热度观察\src\cache_manager.py:309-323`（`_load_metadata`和`_save_metadata`）
- Modify: `c:\Users\Admin\Documents\TraeSpace\板块热度观察\data\cache\cache_metadata.json`

- [ ] **Step 1: 在 `_load_metadata` 中确保所有8张表都有默认值**

读取 `src/cache_manager.py` 第309-323行，确认 `_load_metadata` 方法中初始化了所有8张表的元数据条目。

```python
# 确认 _load_metadata 方法包含以下所有表:
# sw_daily, ths_daily, index_daily, moneyflow_daily,
# sector_stocks, stock_daily, sector_flow_daily, ffc_daily
```

Run: `grep -n "moneyflow_daily\|sector_stocks\|stock_daily\|sector_flow_daily\|ffc_daily" c:\Users\Admin\Documents\TraeSpace\板块热度观察\src\cache_manager.py`
Expected: 8个表名都出现在 `_load_metadata` 的初始化代码中。

- [ ] **Step 2: 添加 `sync_metadata_from_db()` 方法**

在 `cache_manager.py` 的 `DataCacheManager` 类中，在 `_save_metadata` 方法之后，添加新方法：

```python
def sync_metadata_from_db(self):
    """从实际数据库同步元数据（修复不一致）"""
    try:
        with self._get_connection() as conn:
            tables = ['sw_daily', 'ths_daily', 'index_daily', 'moneyflow_daily',
                     'sector_stocks', 'stock_daily', 'sector_flow_daily', 'ffc_daily']
            for table in tables:
                try:
                    cursor = conn.execute(f"SELECT MAX(trade_date), COUNT(*) FROM {table}")
                    row = cursor.fetchone()
                    if row and row[0] is not None:
                        self.metadata.setdefault(table, {})
                        self.metadata[table]['latest_date'] = str(row[0])
                        self.metadata[table]['record_count'] = row[1]
                        self.metadata[table]['last_update'] = datetime.now().isoformat()
                except Exception as e:
                    logger.warning(f"同步元数据失败 ({table}): {e}")
            self._save_metadata()
            logger.info("元数据同步完成")
    except Exception as e:
        logger.error(f"同步元数据异常: {e}")
```

- [ ] **Step 3: 在 `__init__` 末尾调用同步**

在 `cache_manager.py` 的 `__init__` 方法中，`self._load_metadata()` 之后添加条件同步：

```python
self._load_metadata()
# 如果元数据明显过期（超过7天未更新），自动从数据库同步
if self.metadata.get('sw_daily', {}).get('last_update'):
    try:
        last_update = datetime.fromisoformat(self.metadata['sw_daily']['last_update'])
        if (datetime.now() - last_update).days > 7:
            self.sync_metadata_from_db()
    except Exception:
        pass
else:
    # 元数据为空，首次加载需要同步
    self.sync_metadata_from_db()
```

- [ ] **Step 4: 验证修复**

Run: `cd c:\Users\Admin\Documents\TraeSpace\板块热度观察\src && C:\Python314\python.exe -c "from cache_manager import DataCacheManager; c=DataCacheManager(); print(c.metadata)"`
Expected: 所有8张表的latest_date与数据库实际一致（sw_daily应为20260707）。

---

## Task 2: 修复 Z-Score 缺失 z_flow 和 z_turnover 维度

**问题**: `scheduler.py:72-75` 调用 `compute_all_zscores(sector_daily, benchmark_df=benchmark_daily)` 时只传了价格数据和基准数据，未传 `flow_df` 和 `turnover_df`。导致 `z_composite` 综合得分仅基于 z_price + z_vol（归一化后各占 0.35/0.45 + 0.10/0.45），z_flow 和 z_turnover 始终为 NaN。

**Files:**
- Modify: `c:\Users\Admin\Documents\TraeSpace\板块热度观察\src\scheduler.py:40-90`（`update_zscore_data` 方法）

- [ ] **Step 1: 在 scheduler.update_zscore_data 中获取资金流和换手率数据**

读取 `src/scheduler.py` 第40-90行。在步骤2（获取基准指数数据）之后、步骤3（计算Z-Score）之前，添加资金流数据获取：

```python
# 步骤2.5：获取资金流数据（用于z_flow计算）
logger.info("步骤2.5: 获取资金流数据...")
flow_df = None
try:
    cache = DataCacheManager()
    latest_date_str = sector_daily['trade_date'].max()
    lookback_start = (pd.Timestamp(latest_date_str) - pd.DateOffset(days=30)).strftime('%Y%m%d')
    flow_hist = cache.read_data('sector_flow_daily', start_date=lookback_start, end_date=latest_date_str)
    if not flow_hist.empty:
        flow_hist = flow_hist[flow_hist['sector_type'] == 'industry']
        flow_df = flow_hist[['sector_name', 'trade_date', 'main_net']].copy()
        flow_df = flow_df.rename(columns={'main_net': 'net_mf_vol'})
        logger.info(f"获取资金流数据成功: {len(flow_df)}条")
    else:
        logger.warning("无资金流缓存数据，z_flow将为NaN")
except Exception as e:
    logger.warning(f"获取资金流数据失败: {e}")

# 步骤2.6：获取换手率数据（用于z_turnover计算）
# 注：当前数据源不提供板块级换手率，暂不实现
turnover_df = None
```

- [ ] **Step 2: 修改步骤3传递flow_df**

将步骤3的 `compute_all_zscores` 调用修改为：

```python
# 步骤3：计算Z-Score
logger.info("步骤3: 计算Z-Score...")
zscore_df = self.calculator.compute_all_zscores(
    sector_daily,
    flow_df=flow_df,
    turnover_df=turnover_df,
    benchmark_df=benchmark_daily
)
```

- [ ] **Step 3: 确认 zscore_calculator.compute_all_zscores 能正确处理 flow_df**

读取 `src/zscore_calculator.py` 第239-288行，确认当 flow_df 传入时 merge 逻辑正确。flow_df 的 `sector_name` 需要与 price_df 的 `sector_name` 匹配。

关键检查点：`_process_sw_daily` 将 `name` 重命名为 `sector_name`，而 `sector_flow_daily` 表的 `sector_name` 来自东财/必盈API。两者名称可能不完全一致（例如"银行"vs"银行III"），需要在 merge 时做模糊匹配或建立映射。

Run: `cd c:\Users\Admin\Documents\TraeSpace\板块热度观察\src && C:\Python314\python.exe -c "
from data_fetcher import DataFetcher; from cache_manager import DataCacheManager; import pandas as pd
f = DataFetcher()
sd = f.tushare.get_sw_daily(start_date='20260701', end_date='20260707')
sd = f._process_sw_daily(sd)
c = DataCacheManager()
sf = c.read_data('sector_flow_daily', start_date='20260701', end_date='20260707')
sf = sf[sf['sector_type']=='industry']
print('sw_daily names:', sorted(sd['sector_name'].unique())[:5])
print('sector_flow names:', sorted(sf['sector_name'].unique())[:5])
common = set(sd['sector_name'].unique()) & set(sf['sector_name'].unique())
print(f'匹配率: {len(common)}/{len(set(sf[\"sector_name\"].unique()))} ({len(common)/max(len(set(sf[\"sector_name\"].unique())),1)*100:.0f}%)')
"`
Expected: 确认匹配率，如果匹配率<80%则需要添加名称映射。

- [ ] **Step 4: 添加名称映射（如果Step 3发现名称不一致）**

如果名称匹配率低，在 `scheduler.py` 的 flow_df 准备阶段添加映射：

```python
# 建立名称映射：sector_flow_daily.sector_name → sw_daily.sector_name
sw_names = set(sector_daily['sector_name'].unique())
flow_names = set(flow_df['net_mf_vol'] if flow_df is not None else [])
# 如果需要，添加 "Ⅲ" 后缀处理等映射逻辑
```

- [ ] **Step 5: 验证修复后z_flow不再全为NaN**

Run: `cd c:\Users\Admin\Documents\TraeSpace\板块热度观察 && C:\Python314\python.exe scripts/daily_update.py`
Expected: 日志中 `综合比价得分计算完成 (可用维度: price=✓, flow=✓, turnover=✗, vol=✓)`（flow应为✓而非✗）。

---

## Task 3: 消除 Z-Score 双数据通道不一致

**问题**: `scheduler.py` 的 `fetch_all_sector_daily()` 直接从 Tushare API 拉取数据（绕过缓存），而 `daily_update.py` Step1 先将数据写入 `sw_daily` 缓存表。两条通道可能获取到不同时间点的数据（API延迟、截断等），导致缓存中的板块列表与Z-Score计算的板块列表不一致。

**方案**: 让 scheduler 的数据获取优先从缓存读取，缓存未命中时才从 API 获取。

**Files:**
- Modify: `c:\Users\Admin\Documents\TraeSpace\板块热度观察\src\data_fetcher.py:472-500`（`fetch_all_sector_daily` 方法）

- [ ] **Step 1: 修改 fetch_all_sector_daily 优先读缓存**

```python
def fetch_all_sector_daily(self, days: int = 120) -> pd.DataFrame:
    """获取所有板块的日线数据（优先从缓存读取）"""
    end_date = get_latest_trade_date()
    start_date = (pd.Timestamp(end_date) - pd.Timedelta(days=days)).strftime('%Y%m%d')

    logger.info(f"获取板块日线数据: {start_date} ~ {end_date}")

    # 优先从缓存读取
    try:
        from cache_manager import DataCacheManager
        cache = DataCacheManager()
        cached = cache.read_data('sw_daily', start_date=start_date, end_date=end_date)
        if not cached.empty:
            logger.info(f"从缓存获取sw_daily成功: {len(cached)}条")
            df = cached.copy()
            # 重命名列以匹配Z-Score计算所需格式
            rename_map = {
                'ts_code': 'sector_code',
                'name': 'sector_name',
                'vol': 'volume',
                'pct_change': 'pct_chg',  # Tushare返回pct_change
            }
            existing = {k: v for k, v in rename_map.items() if k in df.columns}
            if 'pct_chg' in existing and 'pct_change' in existing:
                del existing['pct_chg']
            df = df.rename(columns=existing)
            if 'pct_chg' not in df.columns and 'close' in df.columns:
                df['pct_chg'] = df.groupby('sector_code')['close'].pct_change() * 100
            df = df.sort_values(['sector_code', 'trade_date'])
            save_data(df, f"sector_daily_{end_date}.csv", 'raw')
            return df
    except Exception as e:
        logger.warning(f"缓存读取失败，回退到API: {e}")

    # 缓存未命中：从TUSHARE获取
    df = self.tushare.get_sw_daily(start_date=start_date, end_date=end_date)
    if df is not None and len(df) > 0:
        df = self._process_sw_daily(df)
        save_data(df, f"sector_daily_{end_date}.csv", 'raw')
        return df

    logger.warning("TUSHARE数据获取失败，尝试使用必盈数据")
    return self._fetch_from_biying(days)
```

- [ ] **Step 2: 同样修改 fetch_benchmark_daily 优先读缓存**

读取 `src/data_fetcher.py` 中 `fetch_benchmark_daily` 方法，添加类似的缓存优先逻辑：

```python
def fetch_benchmark_daily(self, days: int = 120) -> pd.DataFrame:
    """获取基准指数日线数据（优先从缓存读取）"""
    # 类似逻辑：优先读 index_daily 缓存表
    # 缓存未命中时从 Tushare API 获取
```

- [ ] **Step 3: 验证scheduler使用缓存数据**

Run: `cd c:\Users\Admin\Documents\TraeSpace\板块热度观察\src && C:\Python314\python.exe -c "
from scheduler import ZScoreScheduler
s = ZScoreScheduler()
s.update_zscore_data()
" 2>&1 | head -20`
Expected: 日志中出现"从缓存获取sw_daily成功"，而非"获取申万行业日线数据成功"。

---

## Task 4: 清理冗余数据库文件

**问题**: 项目中存在3个可能造成混淆的数据库文件副本。

**Files:**
- Delete: `c:\Users\Admin\Documents\TraeSpace\板块热度观察\data\cache.db`
- Delete: `c:\Users\Admin\Documents\TraeSpace\板块热度观察\data\sector_cache.db`
- Delete: `c:\Users\Admin\Documents\TraeSpace\板块热度观察\data\cache\sector_cache_new.db`

- [ ] **Step 1: 确认主数据库路径**

读取 `src/cache_manager.py` 第30-50行的 `__init__` 方法，确认主数据库路径。

Run: `grep -n "db_path\|sector_cache" c:\Users\Admin\Documents\TraeSpace\板块热度观察\src\cache_manager.py | head -10`
Expected: 主路径为 `c:\Users\Admin\stock_cache\data\cache\sector_cache.db`（英文路径避免中文bug），fallback到项目路径 `data/cache/sector_cache.db`。

- [ ] **Step 2: 验证冗余文件不被任何代码引用**

Run: `grep -rn "data\\\\cache.db\|data/sector_cache.db\|sector_cache_new" c:\Users\Admin\Documents\TraeSpace\板块热度观察\src\ c:\Users\Admin\Documents\TraeSpace\板块热度观察\scripts\ c:\Users\Admin\Documents\TraeSpace\板块热度观察\dashboard\`
Expected: 无匹配（确认这些文件不被引用）。

- [ ] **Step 3: 删除冗余文件**

Run: `Remove-Item "c:\Users\Admin\Documents\TraeSpace\板块热度观察\data\cache.db" -Force; Remove-Item "c:\Users\Admin\Documents\TraeSpace\板块热度观察\data\sector_cache.db" -Force; Remove-Item "c:\Users\Admin\Documents\TraeSpace\板块热度观察\data\cache\sector_cache_new.db" -Force`
Expected: 文件已删除。

---

## Task 5: 修复 FFC net_inflow 合成逻辑的显式性

**问题**: `FFCCalculator.compute_all_factors()` 在输入缺少 `net_inflow` 列时，隐式用 `main_net + medium_net + small_net` 合成。但 `daily_update.py` step6 中 `industry_hist` 来自 `sector_flow_daily` 表，该表有 `main_net` 列但无 `net_inflow` 列，依赖隐式合成。虽然当前逻辑正确，但不够健壮——如果 `sector_flow_daily` 的列名发生变化会静默失败。

**Files:**
- Modify: `c:\Users\Admin\Documents\TraeSpace\板块热度观察\scripts\daily_update.py:320-344`（step6 FFC计算）
- Modify: `c:\Users\Admin\Documents\TraeSpace\板块热度观察\src\ffc_calculator.py:130-135`（`compute_all_factors`）

- [ ] **Step 1: 在 daily_update.py step6 中显式合成 net_inflow**

在 `industry_hist = industry_hist.merge(...)` 之后、`industry_ffc = calculator.compute_all_factors(industry_hist)` 之前添加：

```python
# 显式合成 net_inflow（FFC计算所需）
if 'net_inflow' not in industry_hist.columns:
    industry_hist['net_inflow'] = (
        industry_hist['main_net'].fillna(0) +
        industry_hist['medium_net'].fillna(0) +
        industry_hist['small_net'].fillna(0)
    )
```

对 concept_hist 做同样处理。

- [ ] **Step 2: 在 ffc_calculator.py 中添加列缺失警告**

修改 `compute_all_factors` 中的 net_inflow 合成逻辑，当触发隐式合成时打印 WARNING：

```python
if 'net_inflow' not in result.columns or result['net_inflow'].isna().all():
    logger.info("net_inflow列缺失，从main_net+medium_net+small_net合成")
    main = result.get('main_net', pd.Series(0, index=result.index))
    medium = result.get('medium_net', pd.Series(0, index=result.index))
    small = result.get('small_net', pd.Series(0, index=result.index))
    result['net_inflow'] = main.fillna(0) + medium.fillna(0) + small.fillna(0)
```

- [ ] **Step 3: 验证**

Run: `cd c:\Users\Admin\Documents\TraeSpace\板块热度观察 && C:\Python314\python.exe -c "
import sys; sys.path.insert(0, 'src')
from cache_manager import DataCacheManager; from ffc_calculator import FFCCalculator; from utils import load_config
c = DataCacheManager()
df = c.read_data('sector_flow_daily', start_date='20260620', end_date='20260707')
df = df[df['sector_type']=='industry']
calc = FFCCalculator(load_config())
ffc = calc.compute_all_factors(df)
print('fi非空:', ffc['fi'].notna().sum(), '/', len(ffc))
print('net_inflow非空:', ffc['net_inflow'].notna().sum(), '/', len(ffc))
"`
Expected: fi和net_inflow全部非空。

---

## Task 6: 统一 write_data 方法的表支持与元数据跟踪

**问题**: `write_data()` 只支持 sw_daily/ths_daily/index_daily 三张表（硬编码列映射），其他表（moneyflow_daily, sector_stocks, stock_daily, sector_flow_daily, ffc_daily）各有专用写入方法。但 `_save_metadata()` 只在 `write_data()` 和 `write_ffc_daily()` 中被调用，其他表的元数据不更新。

**方案**: 在所有专用写入方法中统一调用 `_save_metadata()`。

**Files:**
- Modify: `c:\Users\Admin\Documents\TraeSpace\板块热度观察\src\cache_manager.py`

- [ ] **Step 1: 为 write_sector_flow 添加元数据更新**

读取 `cache_manager.py` 中 `write_sector_flow` 方法，在其写入成功后添加元数据更新：

```python
# 在 write_sector_flow 的成功写入分支中添加:
latest = df['trade_date'].max()
if latest:
    key = f"sector_flow_{sector_type}"
    self.metadata.setdefault(key, {})
    self.metadata[key]['latest_date'] = str(latest)
    self.metadata[key]['record_count'] = len(rows)
    self.metadata[key]['last_update'] = datetime.now().isoformat()
    self._save_metadata()
```

- [ ] **Step 2: 为 write_moneyflow 添加元数据更新（如果缺失）**

检查 `write_moneyflow` 方法中是否已有元数据更新（根据之前的代码，已有）。确认即可。

- [ ] **Step 3: 验证**

Run: `cd c:\Users\Admin\Documents\TraeSpace\板块热度观察\src && C:\Python314\python.exe -c "
from cache_manager import DataCacheManager
c = DataCacheManager()
print(c.metadata)
"`
Expected: metadata 中包含 sector_flow_industry 和 sector_flow_concept 的最新数据。

---

## Task 7: 清理过期备份文件

**问题**: 项目中存在多个 `.bak` 和旧版文件。

**Files:**
- Delete: `c:\Users\Admin\Documents\TraeSpace\板块热度观察\config\config.yaml.bak.20260615`
- Delete: `c:\Users\Admin\Documents\TraeSpace\板块热度观察\dashboard\app.py.bak.20260615`
- Delete: `c:\Users\Admin\Documents\TraeSpace\板块热度观察\dashboard\app.py.bak.indent`
- Delete: `c:\Users\Admin\Documents\TraeSpace\板块热度观察\dashboard\app_original.py`
- Delete: `c:\Users\Admin\Documents\TraeSpace\板块热度观察\zscore-ffc-integration-plan.md`（根目录旧计划文档，已有.trae/documents/下的对应文件）

- [ ] **Step 1: 删除过期备份和旧文件**

Run: `Remove-Item "c:\Users\Admin\Documents\TraeSpace\板块热度观察\config\config.yaml.bak.20260615" -Force; Remove-Item "c:\Users\Admin\Documents\TraeSpace\板块热度观察\dashboard\app.py.bak.*" -Force; Remove-Item "c:\Users\Admin\Documents\TraeSpace\板块热度观察\dashboard\app_original.py" -Force; Remove-Item "c:\Users\Admin\Documents\TraeSpace\板块热度观察\zscore-ffc-integration-plan.md" -Force`
Expected: 文件已删除，无报错。

---

## Task 8: 端到端验证

- [ ] **Step 1: 手动运行 daily_update.py 全流程**

Run: `cd c:\Users\Admin\Documents\TraeSpace\板块热度观察\scripts && C:\Python314\python.exe daily_update.py`
Expected: 6步全部成功（✓），日志中：
- Step1: 从缓存或API获取成功
- Step2: 概念数据写入成功（sector_name不再为NULL）
- Step3: 指数数据已是最新
- Step4: 资金流向获取成功
- Step5: Z-Score计算完成，日志显示 `flow=✓`
- Step6: FFC计算成功

- [ ] **Step 2: 检查 metadata 同步**

Run: `type c:\Users\Admin\Documents\TraeSpace\板块热度观察\data\cache\cache_metadata.json`
Expected: sw_daily latest_date 为最新交易日（20260707或当前最新），所有8张表都有记录。

- [ ] **Step 3: 重启 Dashboard 验证页面正常**

Run: 先停止现有Python进程，然后 `C:\Python314\python.exe -m streamlit run c:\Users\Admin\Documents\TraeSpace\板块热度观察\dashboard\app.py --server.port 8501`
Expected: 页面加载成功，ETF信号面板、资金流向桑基图、Z-Score热力图均正常显示。

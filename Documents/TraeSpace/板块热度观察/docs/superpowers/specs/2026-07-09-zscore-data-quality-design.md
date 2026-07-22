# 设计文档：Z-Score 数据质量修复

> 日期: 2026-07-09
> 状态: 已确认
> 方案: B — 统一数据管道重构

## 1. 背景与问题

每日早盘报告系统中，三个 Z-Score 维度存在数据质量问题：

| 问题 | 现状 | 根因 |
|------|------|------|
| z_flow 可用率 12% | 最新日期 0% | sector_flow_daily 仅 18 个交易日历史 < window=20；回看窗口仅 30 自然日 |
| z_turnover 可用率 0% | 完全缺失 | turnover_df 始终为 None；daily_update 无换手率采集步骤 |
| stock_daily 滞后 1 天 | 停留在 20260707 | daily_update 无 stock_daily 更新步骤，仅选股功能按需写入 |

三个问题存在关联：stock_daily 的滞后影响换手率数据可用性，换手率又影响 z_turnover。

## 2. 总体架构

重构 `daily_update.py` 步骤链，确保数据依赖清晰：

```
step1   sw_daily        申万行业日线
step2   ths_daily       同花顺概念日线
step3   index_daily     市场指数日线
step3.5 moneyflow_daily 个股资金流向
step3.6 turnover_daily  换手率（新增）
step4   sector_flow     板块资金流向
step5   zscore          Z-Score计算（flow + turnover 均已就绪）
step6   ffc             FFC四因子
```

核心原则：step5 之前所有数据源（price、flow、turnover）均已就绪。

## 3. 详细设计

### 3.1 z_flow 历史回填 + 回看窗口扩大

#### 3.1.1 一次性回填脚本

新增 `scripts/backfill_sector_flow.py`：

- 调用 Tushare `pro.moneyflow_ind_dc(trade_date=YYYYMMDD, content_type='行业')` 逐日拉取
- 回填范围：从 sector_flow_daily 现有最早日期（20260612）往前推 60 个交易日，约到 20260320
- 每日约 500 条行业数据，60 天约 30,000 条，API 调用 60 次
- 写入逻辑：对每个 trade_date，先 DELETE 旧数据再 INSERT 新数据
- 单位转换：Tushare 返回的 net_amount 单位为元，需除以 1e8 转为亿元
- 列映射：name → sector_name, ts_code → ts_code, content_type='行业' → sector_type='industry'

#### 3.1.2 回看窗口修改

两处修改，从 30 自然日扩大到 90 自然日：

- `src/morning_report/signal_analyzer.py` 第 114 行：
  `pd.DateOffset(days=30)` → `pd.DateOffset(days=90)`
- `src/scheduler.py` 第 78 行：
  `pd.DateOffset(days=30)` → `pd.DateOffset(days=90)`

90 自然日约 60 个交易日，确保覆盖 window=20 的滚动窗口有充足冗余。

#### 3.1.3 预期效果

回填后 sector_flow_daily 有约 80 个交易日数据，z_flow 可用率从 12% 提升到 80%+。

### 3.2 z_turnover 换手率采集与计算链路

#### 3.2.1 新增 step3.6 update_turnover 函数

位置：`scripts/daily_update.py`，在 step3.5 和 step4 之间。

函数签名：
```python
def step3_6_update_turnover(target_date: str) -> pd.DataFrame | None:
    """步骤3.6: 获取全市场换手率 → 写入 stock_daily.turnover → 聚合为板块级 turnover_df
    
    Returns:
        turnover_df: DataFrame[sector_name, trade_date, avg_turnover_rate]，失败时返回 None
    """
```

数据流：
```
pro.daily_basic(trade_date=target_date, fields='ts_code,trade_date,turnover_rate')
  ↓ 一次API调用，返回全市场5000+股票换手率
写入 stock_daily.turnover 列（UPSERT 按 ts_code+trade_date）
  ↓
读取 sector_stocks 板块成分股映射表
  ↓
按板块分组，计算成员股 turnover_rate 均值 → avg_turnover_rate
  ↓
返回 turnover_df: DataFrame[sector_name, trade_date, avg_turnover_rate]
```

异常处理：
- daily_basic 调用失败时，返回 None，step5 正常执行但 z_turnover 为 NaN（降级，不阻塞）
- sector_stocks 表为空时无法聚合，同样返回 None

#### 3.2.2 修改 step5 Z-Score 计算调用

**`src/scheduler.py`**：
- step5 从 step3.6 的返回值获取 turnover_df
- 传入 `compute_all_zscores(turnover_df=turnover_df)`（不再为 None）

**`src/morning_report/signal_analyzer.py`**：
- `_load_zscore_data` 方法中，不再硬编码 `turnover_df=None`
- 改为从 stock_daily.turnover 列实时聚合：
  1. 读取 sector_stocks 成分股映射
  2. 读取 stock_daily 中对应日期的 turnover 数据
  3. 按板块聚合为 avg_turnover_rate
  4. 构造 turnover_df 传入 compute_all_zscores

#### 3.2.3 已有代码复用

- `zscore_calculator.py:145` 的 `compute_turnover_zscore` 已完整实现，无需修改
- `data_fetcher.py:655` 的 `fetch_sector_turnover` 方法有按板块聚合的参考逻辑（但它是逐股调用，新方案改为按交易日批量调用更高效）

#### 3.2.4 预期效果

z_turnover 可用率从 0% 提升到约 60-70%（受 sector_stocks 成分股覆盖率影响）。

### 3.3 stock_daily 滞后修复

通过 step3.6 的副作用解决：`pro.daily_basic` 按交易日调用时，返回的数据写入 stock_daily 表的 turnover 列，同时更新 trade_date 到最新交易日。

不新增全量 OHLCV 更新步骤（用户确认仅需换手率），stock_daily 的 close/open/high/low/vol 列仍由选股功能按需写入。

## 4. 文件变更清单

| 文件 | 变更类型 | 说明 |
|------|---------|------|
| `scripts/backfill_sector_flow.py` | 新增 | 一次性历史回填脚本 |
| `scripts/daily_update.py` | 修改 | 新增 step3_6_update_turnover 函数；steps 列表中插入新步骤 |
| `src/scheduler.py` | 修改 | 回看窗口 30→90 天；step5 传入 turnover_df |
| `src/morning_report/signal_analyzer.py` | 修改 | 回看窗口 30→90 天；_load_zscore_data 中实时聚合 turnover_df |
| `src/cache_manager.py` | 修改 | 新增 write_turnover 方法（UPSERT stock_daily.turnover 列） |

## 5. 数据依赖关系

```
step3.6 turnover ──┐
                    ├──→ step5 zscore (消费 turnover_df + flow_df)
step4 sector_flow ──┘
```

step5 之前所有数据源均已就绪，不再有时序错位问题。

## 6. 降级策略

| 场景 | 降级行为 |
|------|---------|
| daily_basic 调用失败 | step3.6 返回 None，z_turnover 为 NaN，报告正常生成 |
| sector_stocks 表为空 | 无法聚合板块换手率，z_turnover 为 NaN |
| moneyflow_ind_dc 回填部分失败 | 已拉取的日期正常写入，失败日期跳过并记录日志 |
| 回填后历史仍不足 20 天 | compute_rolling_zscore 的动态窗口机制自动缩短窗口 |

## 7. 验收标准

1. 回填脚本执行后，sector_flow_daily 至少有 60 个交易日的数据
2. daily_update 运行后，stock_daily.turnover 列有当日数据
3. 报告中 z_flow 可用率 > 60%
4. 报告中 z_turnover 可用率 > 50%
5. 报告中 stock_daily 最新日期 = 目标交易日
6. daily_update 全流程无报错（降级场景除外）

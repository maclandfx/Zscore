# P1: 两融Z-Score数据层 + 基础集成

## 背景

现有Z-Score体系为四因子（价格0.35 + 资金流0.35 + 拥挤度-0.20 + 波动率-0.10），缺少融资融券维度。用户提供了完整的7模型框架，分3阶段实施。P1目标：建立板块级两融数据基础，将融资情绪作为第5因子融入Z-Score体系，并在K线图中叠加两融Z副图。

## 数据源验证结论

| 数据源 | 接口 | 可用性 | 说明 |
|--------|------|--------|------|
| Tushare `margin_detail` | 个股两融明细（全市场） | **可用** | 7月17日返回4413行，字段完整 |
| Tushare `margin` | 交易所级汇总 | 可用 | 仅SSE/SZSE/BSE汇总，无板块级 |
| AKShare `stock_margin_detail_sse` | 上交所两融明细 | **不稳定** | 7月18日报错，7月10日1980行，缺深交所 |
| AKShare `stock_margin_detail_szse` | 深交所两融明细 | **不可用** | 返回0行空DataFrame |
| AKShare 板块级两融接口 | - | **不存在** | 无任何板块级两融API |

**结论**：使用Tushare `margin_detail`（个股明细）→ 按sector_stocks聚合为板块级。AKShare两融数据不可用。

## 1. 数据层设计

### 1.1 新建 `margin_daily` 表

```sql
CREATE TABLE IF NOT EXISTS margin_daily (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts_code TEXT NOT NULL,          -- 申万行业代码 (881xxx)
    sector_name TEXT NOT NULL,      -- 行业名称
    trade_date TEXT NOT NULL,       -- 交易日期 YYYYMMDD
    rzye REAL,                       -- 融资余额（元），板块成分股求和
    rzmre REAL,                      -- 融资买入额（元）
    rzche REAL,                      -- 融资偿还额（元）
    rzjme REAL,                      -- 融资净买入 = rzmre - rzche
    rqye REAL,                       -- 融券余额（元）
    stock_count INTEGER,             -- 有两融数据的成分股数量
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(ts_code, trade_date)
);
CREATE INDEX IF NOT EXISTS idx_md_date ON margin_daily(trade_date);
CREATE INDEX IF NOT EXISTS idx_md_code ON margin_daily(ts_code);
```

### 1.2 数据获取流程 (`daily_update.py` 新增 `step3_7_update_margin`)

位置：在 step3.6（换手率）之后、step4（板块资金流）之前。

流程：
1. 从 `sector_stocks` 读取 881 前缀的 行业→成分股 映射
2. 调用 `pro.margin_detail(trade_date=target_date)` 获取全市场个股两融（~4400行/日）
3. 按 sector_code 聚合：rzye/rzmre/rzche/rqye 取成分股求和，stock_count 计数
4. 计算 rzjme = rzmre - rzche
5. 写入 margin_daily 表（UNIQUE键去重）
6. 首次运行时回填60日历史（60次API调用，每次间隔0.2s，约12秒）

API消耗：日常增量1次/日，远低于500积分/分钟限制。

## 2. 计算层设计

### 2.1 融资情绪Z-Score

在 `zscore_calculator.py` 末尾新增 `compute_margin_zscore(margin_df)` 方法：

```python
def compute_margin_zscore(self, margin_df: pd.DataFrame) -> pd.DataFrame:
    df = margin_df.copy()
    # 按板块计算融资余额日变化率
    df['rz_chg_rate'] = df.groupby('sector_name')['rzye'].pct_change()
    # 滚动Z-Score（与价格Z同窗口）
    df['z_margin'] = df.groupby('sector_name')['rz_chg_rate'].transform(
        lambda x: self.compute_rolling_zscore(x, self.window)
    )
    return df
```

### 2.2 五因子权重更新

`config.yaml` 权重调整：

```yaml
zscore:
  weights:
    price: 0.25       # 原0.35 → 0.25
    flow: 0.25        # 原0.35 → 0.25
    turnover: -0.15   # 原-0.20 → -0.15
    volatility: -0.10 # 不变
    margin: 0.20      # 新增
```

`compute_composite_score` 修改：读取 `margin` 权重，获取 `z_margin` 列，纳入 `available_weights` 归一化。当 z_margin 全NaN时自动退化为四因子（零侵入）。

### 2.3 接口变更

`compute_all_zscores` 新增 `margin_df=None` 参数，在 step5 之前合并 z_margin（与 z_flow/z_turnover 同构的 merge 逻辑）。

`scheduler.py` 的 `update_zscore_data()` 中读取 margin_daily 并传入。

## 3. 可视化层设计

### 3.1 K线图第4副图

修改 `make_kline_zscore_option(price_df, zscore_df, name)` → `make_kline_zscore_option(price_df, zscore_df, name, margin_zseries=None)`

Grid布局调整（总高度 580→720）：

```
grid[0]: K线+MA     top=30,   height=300
grid[1]: Z-Score     top=350,  height=100
grid[2]: MAD-Z       top=470,  height=100
grid[3]: 两融Z       top=590,  height=100  ← 新增
```

两融Z曲线：颜色 `#e11d48`（玫红），带 ±1/±2 虚线阈值标线。

dataZoom联动扩展为 `xAxisIndex: [0, 1, 2, 3]`。

### 3.2 Z-Score条形图双柱对比

修改 `make_zscore_bar_option(matrix)`：当 matrix 含 `z_margin` 列时，并排显示 z_composite（紫）和 z_margin（玫红）双柱。

### 3.3 app.py 数据流

`app.py` 中的 `compute_zscore()` 是简化版（仅价格），需额外：
1. 从 cache 读取 margin_daily（最近120日）
2. 对每个板块计算 z_margin（复用 rolling_zscore 逻辑）
3. merge 到 sector_zscore_df
4. 传入 `make_kline_zscore_option`

## 4. 集成与运维设计

### 4.1 daily_update.py 流程

```
step1:   sw_daily
step2:   ths_daily
step3:   index_daily
step3.5: moneyflow_daily
step3.6: turnover
step3.7: margin_daily          ← 新增
step4:   sector_flow
step5:   Z-Score计算
step6:   FFC计算
```

### 4.2 健康检查

`health_checker.py` 新增 margin_daily 新鲜度检查（滞后>1交易日标黄，>3标红）。

### 4.3 自动修复

`auto_repair.py` 的 `ZSCORE_REPAIR_MAP` 新增 margin_daily 修复逻辑。

## 5. 文件变更清单

| 文件 | 变更类型 | 变更内容 |
|------|----------|----------|
| `src/cache_manager.py` | 修改 | `_init_database` 新建 margin_daily 表+索引 |
| `config/config.yaml` | 修改 | zscore.weights 新增 margin:0.20，调整其余 |
| `src/zscore_calculator.py` | 修改 | 新增 compute_margin_zscore；compute_composite_score 纳入 margin；compute_all_zscores 新增参数 |
| `src/scheduler.py` | 修改 | update_zscore_data 中读取 margin_daily 传入 |
| `scripts/daily_update.py` | 修改 | 新增 step3_7_update_margin；steps列表中插入 |
| `dashboard/app.py` | 修改 | K线图第4副图；条形图双柱；读取margin_daily计算z_margin |
| `src/morning_report/health_checker.py` | 修改 | 新增 margin_daily 检查项 |
| `scripts/auto_repair.py` | 修改 | ZSCORE_REPAIR_MAP 新增 margin_daily |

## 6. 不在P1范围

- 四象限背离散点图（P2）
- 领先-滞后预测模型（P3）
- 动态权重自适应（P3）
- 动量衰减检测（P3）
- 分层阈值（P3）
- 综合评分卡（P3）
- 晨报/快报中融入两融背离信号（P2）
# 每日早盘报告系统 设计文档

> **目标**: 创建每日08:00自动生成的Markdown报告，包含系统健康检查（数据新鲜度、异常根因）和交易决策分析（Z-Score信号、资金流轮动预测、多体系交叉验证），辅以PNG图表，便于交易者快速扫描并做出操作决策。

**架构**: 独立Python脚本 `scripts/morning_report.py`，由TRAE定时任务每天08:00触发。复用现有模块（DataCacheManager、ZScoreCalculator、ETFSignalGenerator、FFCCalculator），新增资金流轮动预测模块和多体系交叉验证模块。输出Markdown + PNG图表到 `output/reports/`。

**技术栈**: Python 3.14, matplotlib (图表), TRAE Scheduler (cron), SQLite (数据源), Tushare MCP (外部交叉验证)

---

## 1. 数据流与依赖关系

```
TRAE定时任务 08:00
    │
    ▼
scripts/morning_report.py
    ├── 读取 SQLite (sector_cache.db)
    │   ├── sw_daily, ths_daily, index_daily (行情数据)
    │   ├── sector_flow_daily (资金流向, industry + concept)
    │   ├── ffc_daily (FFC四因子)
    │   └── moneyflow_daily (个股资金流向)
    │
    ├── 读取 CSV (data/processed/)
    │   ├── zscore_data_{date}.csv
    │   └── comparison_matrix_{date}.csv
    │
    ├── 读取 config (config/config.yaml, config/sectors.yaml)
    │
    ├── Tushare MCP (可选, 外部交叉验证)
    │   ├── moneyflow_hsgt (北向资金)
    │   ├── margin_detail (融资融券)
    │   └── limit_list_d (涨跌停)
    │
    └── 生成输出
        ├── output/reports/{date}_morning_report.md
        └── output/reports/{date}_chart_*.png (3-5张图表)
```

**数据新鲜度依赖**: 报告依赖前一日15:30执行的 `daily_update.py`。如果检查发现数据未更新到最新交易日，报告标注红色警告并分析根因。

---

## 2. 报告结构（11个模块）

### Part A: 系统健康检查

#### A1 数据新鲜度仪表板

检查8张SQLite表的最新日期与目标交易日的差距。

**输出格式**: Markdown表格，每行一张表。

| 数据表 | 最新日期 | 目标日期 | 状态 | 记录数 |
|--------|---------|---------|------|--------|
| sw_daily | 20260708 | 20260708 | ✅ | 12,634 |
| ths_daily | 20260708 | 20260708 | ✅ | 36,197 |
| sector_flow_daily(concept) | 20260707 | 20260708 | ⚠️滞后1天 | 1,459 |
| sector_flow_daily(industry) | 20260707 | 20260708 | ⚠️滞后1天 | 1,044 |

**状态判定**:
- ✅ 绿色: 最新日期 = 目标日期
- ⚠️ 黄色: 最新日期滞后1-2天
- 🔴 红色: 最新日期滞后3+天，或表为空

**根因分析**: 对于黄色/红色状态，根据日志和API可用性自动生成原因分析。

#### A2 定时任务执行状态

读取TRAE任务 `板块热度-每日盘后更新` 的最近执行结果。

**输出**: 简要文字摘要：
- "昨日15:30 daily_update执行成功，6/6步骤通过"
- "昨日15:30 daily_update未执行" → 标注为🔴异常

#### A3 Z-Score数据质量

检查Z-Score各维度的可用率。

**输出**: 统计表

| 维度 | 可用率 | 说明 |
|------|--------|------|
| z_price | 95% | ✅ 正常 |
| z_flow | 45% | ⚠️ 部分板块缺少资金流数据 |
| z_vol | 98% | ✅ 正常 |
| z_turnover | 0% | ❌ 无换手率数据源 |

#### A4 异常与根因汇总

自动检测的异常列表，每条包含：问题描述、严重程度（高/中/低）、根因分析、修复建议。

---

### Part B: 交易决策分析

#### B1 市场全景

**计算**:
- 所有板块的 z_composite 均值、中位数
- Regime分类（过热/扩张/放缓/收缩，复用 rotation_predictor 的 macro_regime）
- 超买板块数（z_composite > 2.0）
- 超卖板块数（z_composite < -2.0）

**输出**: 4个指标卡片 + 一段综合判断文字

示例:
> "市场综合Z-Score均值为-0.32，偏向弱势。Regime=收缩期。超买5个板块（计算机、通信、...），超卖8个板块（煤炭、钢铁、...）。整体偏防御格局。"

#### B2 Z-Score 排行榜

**图表**: PNG水平条形图（matplotlib），TOP10 + BOTTOM10
**表格**: 完整排名（行业/概念各31/51个板块），含 z_price, z_flow, z_vol, z_composite, signal

**表格示例**:

| 排名 | 板块 | z_composite | z_price | z_flow | z_vol | 信号 |
|------|------|------------|---------|--------|-------|------|
| 1 | 计算机 | 1.85 | 2.01 | 0.45 | -0.31 | 偏高 |
| 2 | 通信 | 1.62 | 1.78 | 0.32 | -0.48 | 偏高 |
| ... | ... | ... | ... | ... | ... | ... |

#### B3 ETF信号面板

复用 `ETFSignalGenerator.generate_all_signals()` 的输出。

**信号统计**: 7类信号各多少个板块

| 信号 | 数量 | 板块列表 |
|------|------|---------|
| 🟢 进场 | 8 | 煤炭, 钢铁, ... |
| 🟢 加仓 | 3 | 计算机, 通信, ... |
| 🔵 持有 | 5 | ... |
| 🔴 减仓 | 2 | ... |
| 🔴 出场 | 0 | 无 |
| 🟡 关注 | 10 | ... |
| ⚪ 观望 | 3 | ... |

**进场TOP5详情表**: 板块名、Z-Score、建议仓位、对应ETF、信号理由

#### B4 资金流轮动预测

**新增模块**。分析资金流向数据，预测板块轮动方向。

**4.1 资金流入加速TOP5**
- 计算方法: 近5日资金净流入的环比变化率 = (最近1日净流入 - 5日均值) / |5日均值|
- 输出: 排名、板块、近5日日均净流入、环比变化率、趋势方向

**4.2 资金流出收敛TOP5**
- 计算方法: 近5日资金净流出的绝对值在减小（资金流出在收敛），但Z-Score仍在底部
- 输出: 排名、板块、流出收敛率、Z-Score位置

**4.3 资金迁移方向**
- 计算方法: 两日对比，识别资金集中流入的新板块
- 输出: "资金从[房地产、银行]流出 → 流向[计算机、通信]" 的文字总结

**4.4 资金面+Z-Score交叉信号**
- 逻辑: 资金流入加速 + Z-Score在底部区间(-2.0~-0.5) = 强进场信号
- 逻辑: 资金流出加速 + Z-Score在高位(>2.0) = 强出场信号
- 输出: 确认信号列表

**图表**: PNG资金流趋势图（近10日资金净流入TOP5板块的折线图）

#### B5 多体系交叉验证

**新增模块**。用外部数据源交叉验证Z-Score信号。

**5.1 北向资金验证**（Tushare MCP: moneyflow_hsgt）
- 如果北向资金当日净流入 > 50亿: 偏多验证通过
- 如果北向资金当日净流出 > 50亿: 偏空验证

**5.2 融资融券验证**（Tushare MCP: margin_detail）
- 如果融资余额近5日连续增加: 杠杆资金看多
- 如果融券余额近5日增加: 看空力量增强

**5.3 涨停板情绪验证**（Tushare MCP: limit_list_d）
- 涨停集中在哪些板块 → 情绪共振确认

**输出**: 验证矩阵表

| 验证维度 | 结果 | 与Z-Score信号一致? |
|---------|------|-------------------|
| 北向资金 | 净流入82亿 | ✅ 一致（偏多） |
| 融资余额 | 连续3日增加 | ✅ 一致（看多） |
| 涨停集中 | 计算机、通信 | ✅ 一致（强势确认） |

如果某个外部数据源获取失败，该行标注"数据不可用"。

#### B6 操作建议与逻辑路径

综合A部分和B1-B5的分析，给出明确的操作建议。

**输出格式**:

### 🔵 持仓/加仓方向
| 板块 | Z-Score | 资金面 | 交叉验证 | 操作建议 | 仓位 | ETF |
|------|---------|--------|---------|---------|------|-----|
| 计算机 | 1.85 | 流入加速 | 北向+融资共振 | 加仓 | 80% | 512720 |

**逻辑路径**:
1. Z-Score处于强势区间(>1.0)且趋势向上
2. 资金面连续5日净流入，环比加速
3. 北向资金净流入+融资余额增加共振确认
4. → 结论: 多重信号共振，置信度高，建议加仓至80%

### 🟢 进场方向
| 板块 | Z-Score | 资金面 | 交叉验证 | 操作建议 | 仓位 | ETF |
|------|---------|--------|---------|---------|------|-----|

**逻辑路径**: Z-Score处于底部(-2.0~-0.5) + 资金流出收敛 + 趋势开始转暖 → 建立底仓

### 🟠 观望/减仓方向
| 板块 | Z-Score | 资金面 | 交叉验证 | 操作建议 | 仓位 | ETF |
|------|---------|--------|---------|---------|------|-----|

### ⚠️ 风险提示
- 数据新鲜度问题可能影响信号准确度
- 外部验证数据不可用时的置信度降级说明

---

## 3. 文件结构

```
scripts/
    morning_report.py          # 主脚本（新增）
src/
    morning_report/
        __init__.py
        health_checker.py       # Part A: 系统健康检查
        signal_analyzer.py      # Part B: Z-Score + ETF信号
        flow_predictor.py      # Part B6: 资金流轮动预测（新增）
        cross_validator.py     # Part B7: 多体系交叉验证（新增）
        chart_generator.py     # 图表生成（matplotlib → PNG）
        report_builder.py      # Markdown报告组装
output/
    reports/
        {date}_morning_report.md
        {date}_chart_zscore_bar.png
        {date}_chart_flow_trend.png
        {date}_chart_heatmap.png
```

---

## 4. 定时任务配置

- **触发时间**: 每天 08:00（北京时间），仅工作日
- **执行命令**: `C:\Python314\python.exe c:\Users\Admin\Documents\TraeSpace\板块热度观察\scripts\morning_report.py`
- **输出位置**: `output/reports/`
- **依赖**: 前一日 15:30 的 daily_update 已成功执行
- **容错**: 外部数据源（北向/融资/涨停）失败不阻塞报告生成，仅标注"数据不可用"

---

## 5. 图表规格（3张PNG）

| 图表 | 类型 | 尺寸 | 说明 |
|------|------|------|------|
| zscore_bar | 水平条形图 | 1200x800 | TOP10+BOTTOM10板块 z_composite |
| flow_trend | 折线图 | 1200x500 | 近10日资金净流入TOP5板块 |
| heatmap | 热力图 | 1200x800 | 全板块 z_composite 横截面 |

图表用 matplotlib 生成，配色使用 RdYlGn（红黄绿），与现有 `visualization.py` 一致。

---

## 6. 错误处理

| 场景 | 处理 |
|------|------|
| daily_update未执行（数据滞后3+天） | Part A标红，Part B仍基于最新可用数据生成，但每条建议标注"⚠️ 数据可能过时" |
| 外部数据源（北向/融资/涨停）获取失败 | B7对应行标注"数据不可用"，不阻塞报告 |
| Z-Score CSV文件不存在 | 跳过B2-B6的详细分析，仅输出A部分健康检查 |
| 图表生成失败 | 跳过图表，报告中标注"[图表生成失败]" |
| 全部失败 | 输出仅包含A1健康检查的极简报告 |

---

## 7. 实现约束

- 所有代码复用现有模块，不重复造轮子
- 脚本独立于 daily_update.py，两者互不依赖
- 报告为 Markdown + PNG，离线可读
- 图表用 matplotlib 而非 Plotly/ECharts（因为是静态PNG嵌入Markdown）
- 报告中文编写
- 08:00执行时 Tushare MCP 不可用时用 Tushare Python API 替代

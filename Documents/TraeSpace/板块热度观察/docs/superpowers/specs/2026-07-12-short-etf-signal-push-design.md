# 盘后短线ETF信号Telegram推送

## Summary

在每日15:30数据更新pipeline末尾，新增"短线ETF操作建议"推送步骤。基于板块Z-Score四维模型（价格/资金流/拥挤度/波动率）生成进出场信号，叠加当日板块资金流数据进行交叉验证，通过Telegram推送ETF级别的短线操作建议（板块方向+对应ETF+建议仓位）。

## Background

### 现有能力

| 模块 | 能力 | 缺口 |
|------|------|------|
| `zscore_calculator.py` | 板块级四维Z-Score（z_price/z_flow/z_turnover/z_vol → z_composite） | 仅板块级，无个股 |
| `etf_signal_generator.py` | 六类信号（进场/加仓/持有/减仓/出场/关注）+ ETF映射 | 仅基于Z-Score，无资金流验证 |
| `capital_flow_engine.py` | 板块级资金流（主力/超大/大/中/小单净流入） | 无个股级资金流缓存 |
| `daily_digest/pusher.py` | Telegram Bot推送（分段+重试） | 已有，可复用 |
| `run_full_pipeline.py` | 每日数据更新pipeline（9步+自修复+报告） | 末尾无推送钩子 |

### 需求决策

| 决策点 | 选择 | 理由 |
|--------|------|------|
| 标的级别 | ETF（不推个股） | 用户选择，避免新建个股资金流缓存表 |
| 个股精度 | 板块Z-Score定方向，不扩展到个股Z-Score | 用户选择，复用现有选股逻辑即可 |
| 推送时机 | 两次推送：15:30盘后+08:00早报增强 | 用户选择，分工明确 |
| 实现方案 | pipeline末尾追加推送步骤 | 用户选择，严格"更新完成后推送" |
| 推送范围 | 仅信号板块（进场/加仓/减仓/出场/关注） | 精简高效 |
| 每板块ETF数 | 全部对应ETF（通常1-2个） | 用户选择"仅ETF不推个股" |

## Architecture

### 新增模块

```
src/short_signal/
├── __init__.py
└── signal_builder.py   # ShortSignalBuilder 类
```

### 数据流

```
daily_update step4 (板块资金流) → sector_flow_daily 表
daily_update step5 (Z-Score计算) → zscore CSV + 缓存
                                ↓
                    ShortSignalBuilder.build()
                    ├── 读取 sector_flow_daily（当日主力净流入）
                    ├── 读取 zscore 数据（最新 z_composite）
                    ├── 调用 ETFSignalGenerator.generate_all_signals()
                    ├── 叠加资金流验证（净流入/净流出/背离）
                    └── 组装 Markdown 消息
                                ↓
                    TelegramPusher.send() → Telegram Bot API
```

### 触发点

`scripts/run_full_pipeline.py` 在现有阶段3（morning_report）之后新增阶段4：

```python
# ===== 阶段4: 短线信号推送 =====
logger.info("\n【阶段4/4】推送短线ETF信号...")
try:
    from short_signal.signal_builder import ShortSignalBuilder
    from daily_digest.pusher import TelegramPusher
    builder = ShortSignalBuilder(str(project_root))
    msg = builder.build()
    if msg:
        pusher = TelegramPusher(...)
        pusher.send(msg)
        logger.info("✓ 短线信号推送成功")
    else:
        logger.info("✓ 无信号，跳过推送")
except Exception as e:
    logger.error(f"短线信号推送失败: {e}")
```

推送失败不阻断 pipeline，仅记录日志。

## Signal Enhancement: Z-Score + 资金流交叉验证

### 现有信号逻辑（不修改）

`ETFSignalGenerator` 基于以下逻辑生成信号：

| z_composite 区间 | 趋势条件 | 信号 | 仓位 |
|---|---|---|---|
| > 2.5 | — | 出场 | 0% |
| 2.0 ~ 2.5 | trend < -0.1加强 | 减仓 | 30% |
| 1.0 ~ 2.0 | trend > 0.1 → 加仓，否则持有 | 加仓/持有 | 80%/60% |
| -0.5 ~ 1.0 | trend > 0.2 且 z_price > 0.5 → 关注 | 关注/观望 | 20%/0% |
| -2.0 ~ -0.5 | trend > 0.1 → 进场，否则关注 | 进场/关注 | 40%/10% |
| < -2.0 | trend > 0.1 → 进场，否则关注 | 进场/关注 | 60%/10% |

### 新增：资金流验证层

在 `ShortSignalBuilder` 中对 `ETFSignalGenerator` 的输出进行二次处理：

| 信号类型 | 资金流条件 | 验证标记 |
|----------|-----------|---------|
| 进场/加仓 | `main_net > 0`（主力净流入） | `✅` 资金验证通过 |
| 进场/加仓 | `main_net <= 0` | `⚠️背离` |
| 减仓/出场 | `main_net < 0`（主力净流出） | `✅` 资金验证通过 |
| 减仓/出场 | `main_net >= 0` | `⚠️背离` |
| 关注 | `main_net > 0` | `✅` 资金验证通过 |
| 关注 | `main_net <= 0` | 无标记（关注阶段资金流参考意义低） |
| 持有/观望 | 任何 | 不展示（推送中过滤） |

资金流数据来源：`sector_flow_daily` 表，取当日 `sector_type='industry'` 的 `main_net` 列。

## Message Format

### 15:30 盘后推送

```
🎯 短线ETF操作建议 | 2026-07-11 周五

【进场/加仓】(2个)
🟢 有色金属 Z=-1.32 进场 | 仓位40%
   ETF: 有色ETF(512400) 矿业ETF(561330)
   资金: 主力净流入3.2亿 ✅
   理由: Z-Score处于底部区间且趋势向上

🟢 基础化工 Z=-0.88 进场 | 仓位40%
   ETF: 化工ETF(159870)
   资金: 主力净流出0.5亿 ⚠️背离

【减仓/出场】(1个)
🔴 电子 Z=2.18 减仓 | 仓位30%
   ETF: 芯片ETF(159995) 半导体ETF(512480)
   资金: 主力净流出5.1亿 ✅
   理由: Z-Score过热且趋势回落

【关注】(1个)
🟡 新能源 Z=-0.62 关注 | 仓位10%
   ETF: 新能源车ETF(515030)
   资金: 主力净流入1.8亿 ✅

数据时间: 2026-07-11 | 信号基于Z-Score四维模型+资金流确认
```

### 无信号时

```
📊 短线ETF操作建议 | 2026-07-11 周五
今日无明确信号，市场处于观望状态。平均Z-Score: 0.35
```

### 08:00 早报增强

在现有 `DigestBuilder.build_full_digest()` 末尾追加"隔夜信号回顾"段落（3-5行），从缓存读取昨日盘后推送的信号摘要，提醒用户关注今日开盘。

缓存表结构（在 `cache_manager.py` 的 `_init_database()` 中创建）：

```sql
CREATE TABLE IF NOT EXISTS short_signal_cache (
    trade_date TEXT PRIMARY KEY,
    summary_json TEXT NOT NULL,  -- JSON: [{"signal":"进场","sector":"有色金属","z":-1.32,"etfs":["512400"]}, ...]
    pushed_at TEXT
);
```

早报中的格式示例：
```
【隔夜信号回顾】
🟢 有色金属(进场) 🟢 基础化工(进场) 🔴 电子(减仓) 🟡 新能源(关注)
关注今日开盘后这些板块的延续性。
```

## Components

### `src/short_signal/signal_builder.py`

```python
class ShortSignalBuilder:
    def __init__(self, project_root: str):
        self.project_root = project_root
        self.cm = DataCacheManager(project_root=project_root)
        self.config = load_config()

    def build(self) -> str:
        """构建短线ETF信号Markdown消息，无信号时返回空字符串"""
        # 1. 从缓存读取最新Z-Score数据（行业板块）
        # 2. 调用 ETFSignalGenerator.generate_all_signals()
        # 3. 过滤：仅保留 进场/加仓/减仓/出场/关注
        # 4. 从 sector_flow_daily 读取当日主力净流入
        # 5. 叠加资金流验证标记
        # 6. 按 signal 分组，组装 Markdown
        # 7. 缓存信号摘要到 short_signal_cache 表
        # 8. 返回 Markdown 字符串
```

**依赖**：
- `cache_manager.DataCacheManager` — 读取 sector_flow_daily
- `etf_signal_generator.ETFSignalGenerator` — 生成信号
- `daily_digest.pusher.TelegramPusher` — 推送（在 pipeline 中调用）
- `config/config.yaml` — 读取配置

**不依赖**：`capital_flow_engine.py`（直接读缓存表，不调用实时API）

### `config/config.yaml` 新增配置

```yaml
daily_digest:
  short_signal:
    enabled: true          # 独立开关，关闭后仅影响盘后推送
    skip_signals:          # 推送中跳过的信号类型
      - 持有
      - 观望
```

### `run_full_pipeline.py` 修改

在阶段3之后追加阶段4。pipeline标题从"3阶段"改为"4阶段"。

## Error Handling & Edge Cases

| 场景 | 处理方式 |
|------|---------|
| 推送失败 | try/catch 隔离，记录日志，不影响 pipeline 返回值 |
| 所有板块信号均为持有/观望 | 推送"无明确信号"精简消息 |
| 非交易日 | daily_update 已有交易日检查，pipeline 不执行，自然不推送 |
| sector_flow_daily 无当日数据 | 跳过资金流验证，消息中标注"资金数据暂缺" |
| Z-Score 数据为空（step5失败） | 推送失败，记录日志"Z-Score数据缺失，跳过短线信号推送" |
| Telegram Bot Token 过期 | pusher 重试3次后放弃，记录日志 |
| 消息超过 4000 字符 | 信号板块通常2-5个，总长度约1500-2500字符，不超限。如极端情况超限，由 TelegramPusher._split_message 硬切分 |

## Scope Boundaries

### 本设计包含

- 盘后15:30短线ETF信号推送（Z-Score + 资金流验证）
- 08:00早报中追加隔夜信号回顾（3-5行）
- config.yaml 新增 short_signal 开关
- run_full_pipeline.py 追加阶段4

### 本设计不包含

- 个股级别推荐（用户选择仅ETF）
- 个股资金流缓存表建设
- 个股Z-Score计算
- 概念板块信号推送（仅行业板块）
- 前端页面改动
- 信号回测/准确率统计
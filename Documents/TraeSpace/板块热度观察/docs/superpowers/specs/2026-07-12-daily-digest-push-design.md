# 每日波动率早报 Telegram 推送

日期: 2026-07-12

## 目标

每日早上8:00自动生成散户友好的波动率研判报告，通过Telegram Bot推送到用户手机，让用户无需手动盯盘即可掌握市场风险状态和操作方向。

## 背景

现有系统已具备完整的自动化数据流水线（daily_update.py 9步 + Windows任务计划15:30触发），报告生成能力完善（波动率雷达HTML + 早盘报告Markdown），但缺少**主动推送到用户**的环节。报告只保存在本地output目录。

## 数据流

```
15:30 (T日)  Windows任务计划 → daily_update 9步 → 数据入库
                                           → 波动率雷达HTML生成
                                           → 早盘报告MD生成

08:00 (T+1日) Windows任务计划 → scripts/daily_digest.py
                              → digest_builder.py 组装报告（4模块）
                              → pusher.py Telegram推送
```

## 新增模块

### 1. `src/daily_digest/pusher.py`

Telegram Bot推送模块。

- 使用 `python-telegram-bot` 或原生 `requests` 调用 `https://api.telegram.org/bot{token}/sendMessage`
- 消息格式: Markdown (Telegram原生支持)
- 消息长度限制: Telegram单条消息4096字符，超长时自动分段发送
- 错误处理: 网络超时重试3次，失败时写到本地日志
- 依赖: `requests`（已有）或 `httpx`

### 2. `src/daily_digest/digest_builder.py`

报告内容组装模块，读取SQLite缓存生成散户友好文案。

**输出结构:**

```
📊 波动率早报 | {日期} {星期}

{风险等级emoji} 风险等级: {高/中/低} | IV_Ratio {值} {状态描述}

【今日要点】
一段话总结核心发现（2-3句）。

【IV趋势研判】
• 科创50IV: {值}% ({趋势方向} {周内变化})
• 沪深300IV: {值}% ({趋势方向} {周内变化})
• VIX: {值}% (美股状态)
• 走势判断: {一句话方向预判} ({概率}) {建议}

【板块热度快报】
• Z-Score TOP3: {行业1}({值}), {行业2}({值}), {行业3}({值})
• 资金流向TOP3: {方向} ({金额})
• 市场广度: {涨跌比} ({特征描述})

【操作建议】
• {持仓者建议}
• {空仓者建议}
• {激进者建议}

数据时间: {最新数据日期} | 下次更新: {下一交易日}
```

**数据来源:**

| 模块 | 读取表 | 计算逻辑 |
|------|--------|---------|
| 风险等级+要点 | iv_ratio_history | 最新IV_Ratio + 分位数 + 变化方向 |
| IV趋势研判 | iv_ratio_history + vix_daily_cache | 5/20日变化率 + 均值回归位置 + 自相关 |
| 板块热度 | sw_daily + sector_flow_daily | Z-Score TOP3 + 资金流TOP3 + 涨跌家数比 |
| 操作建议 | 上述全部 | 根据风险等级+IV位置+趋势方向自动生成 |

### 3. `src/daily_digest/__init__.py`

模块导出。

### 4. `scripts/daily_digest.py`

入口脚本，由Windows任务计划在08:00触发。

```python
def main():
    1. 读取缓存数据
    2. 调用 digest_builder 生成Markdown文本
    3. 调用 pusher 推送到Telegram
    4. 失败时写入日志，不抛异常
```

### 5. `scripts/register_digest_scheduler.ps1`

Windows任务计划注册脚本。08:00触发 `daily_digest.py`，配置与现有调度器一致（失败重启、电池模式等）。

## 配置

`config.yaml` 新增:

```yaml
digest:
  enabled: true
  telegram:
    bot_token: "8563373506:AAF1zXSGyfP_ES_IrqluvMHlMpA3eZSHH9Q"
    chat_id: ""  # 需用户发送一条消息给bot后获取
  max_message_length: 4000  # Telegram单条消息限制
  retry_count: 3
  retry_interval: 10  # 秒
```

## 安装

新增Python依赖: 无（使用 `requests` 直接调用Telegram HTTP API，不引入 `python-telegram-bot`）

## 不做的事

- 不新建推送通道，仅Telegram
- 不改变现有15:30数据流水线
- 不做交互式功能
- 不引入新的Python第三方库
- 不做消息模板的Web管理界面
- 推送纯文本Markdown，不发送图片（避免复杂度和token限制）

## 测试

1. 单元测试: `tests/test_digest_builder.py` — 测试各风险等级下文案生成
2. 集成测试: 手动运行 `scripts/daily_digest.py` — 验证Telegram消息送达
3. 回归测试: 确保现有daily_update和morning_report不受影响

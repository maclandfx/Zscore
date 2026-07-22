# 全球波动率雷达 (Global Volatility Radar) V1.0 设计文档

## 概述

构建一个工业级波动率监测系统，实时计算 A 股 ETF 期权的隐含波动率 (IV)，与美股 VIX/VXN 形成跨市场对比矩阵，为实战交易提供波动率风险信号。

**核心原则**：数据新鲜度和准确性始终第一优先，保鲜保真机制固化于系统底层。

## 需求

### 功能需求

1. **数据抓取**：获取科创50ETF(588000.SH)、沪深300ETF(510300.SH)、50ETF(510050.SH) 的期权合约列表、日线行情、Shibor 利率、ETF 现货价格
2. **IV 求解**：基于 Merton 模型（含股息率）的 Black-Scholes 隐含波动率计算，Newton-Raphson 迭代求解
3. **ATM 筛选**：自动筛选平值认沽期权，近月合约到期前自动切换下月
4. **IV_Ratio**：计算科创50/沪深300的 IV 比值
5. **美股对比**：获取 VIX/VXN 实时数据，建立对比矩阵
6. **报告输出**：MD 格式报告 + 图表，包含总评与操作提示

### 非功能需求

- 数据保鲜保真机制固化（复用现有 DataCacheManager + auto_repair 体系）
- 每日盘后 15:30 自动更新，集成到现有 daily_update 流水线
- TDD 开发：每个函数先写失败测试再实现
- 算法效率高，数据不失真

## 架构

### 三层管道 + 横切关注点

```
src/volatility_radar/
├── __init__.py              # 模块入口
├── data_fetcher.py           # 数据获取层（五层可测试管道）
├── vola_engine.py            # 波动率引擎（Merton BS + Newton-Raphson）
├── market_insight.py         # 市场洞察层（引导/跟随 + 背离检测 + 信号分级）
├── radar_report.py           # 报告输出层（信号灯 + MD + 图表）
└── health_checker.py         # 波动率数据新鲜度检查
```

### 模块职责

| 文件 | 职责 | 依赖 |
|---|---|---|
| `data_fetcher.py` | 期权合约、日线行情、Shibor、VIX/VXN、ETF现货获取 | Tushare API, yfinance, AKShare |
| `vola_engine.py` | BS定价、IV求解、ATM筛选、IV_Ratio计算、parity校验、期限结构 | numpy, math |
| `market_insight.py` | 滞后相关分析、背离检测、信号分级、信号历史记录 | pandas, numpy |
| `radar_report.py` | 信号灯仪表盘、对比矩阵、MD报告、图表生成 | pandas, matplotlib/plotly |
| `health_checker.py` | 期权数据新鲜度检查，集成到现有 health_check | cache_manager |

### 数据流

```
data_fetcher.fetch_raw()     →  纯API调用，返回原始DataFrame
  ↓
data_fetcher.filter_contracts()  →  按 opt_code 过滤目标ETF
  ↓
data_fetcher.join_basic_daily()  →  left join获取行权价/call_put
  ↓
data_fetcher.select_atm()    →  ATM筛选 + T<7天切换下月
  ↓
vola_engine.solve_iv()       →  Newton-Raphson求解IV
  ↓
vola_engine.compute_iv_ratio()  →  IV_Ratio计算
  ↓
radar_report.generate()      →  MD报告 + 图表
```

## 数据获取层 (data_fetcher.py)

### 数据源与接口

| 数据项 | 主数据源 | Fallback | Tushare 接口 |
|---|---|---|---|
| ETF期权合约列表 | Tushare `opt_basic` | — | `opt_basic(exchange='SSE')` |
| 期权日线行情 | Tushare `opt_daily` | — | `opt_daily(trade_date=...)` |
| 3M Shibor 利率 | Tushare `shibor` | 最近交易日回退 | `shibor(start_date, end_date)` |
| ETF现货价格 | Tushare `fund_daily` | 腾讯API | `fund_daily(ts_code='588000.SH')` |
| VIX / VXN | yfinance | AKShare → 缓存值+标记 | `^VIX` / `^VXN` |
| 交易日历 | Tushare `trade_cal` | — | `trade_cal(exchange='SSE')` |

### 五层可测试管道

#### Layer 1: fetch_raw()

纯 API 调用，不做任何业务逻辑。每个函数返回原始 DataFrame。

```python
def fetch_opt_basic_raw(exchange='SSE') -> pd.DataFrame:
    """获取期权合约信息原始数据"""

def fetch_opt_daily_raw(trade_date: str, exchange='SSE') -> pd.DataFrame:
    """获取期权日线行情原始数据"""

def fetch_shibor_raw(start_date: str, end_date: str) -> pd.DataFrame:
    """获取Shibor利率原始数据"""

def fetch_etf_daily_raw(ts_code: str, trade_date: str) -> pd.DataFrame:
    """获取ETF现货日线数据"""

def fetch_vix_raw() -> pd.DataFrame:
    """获取VIX/VXN数据，三级降级"""
```

#### Layer 2: filter_contracts(df)

按 `opt_code` 过滤目标 ETF（**不用 name 字段**，因为 name 格式混乱）。

```python
TARGET_ETF = {
    'OP588000.SH': '科创50ETF(华夏)',
    'OP510300.SH': '沪深300ETF',
    'OP510050.SH': '50ETF',
}

def filter_contracts(df: pd.DataFrame) -> pd.DataFrame:
    """按 opt_code IN (OP588000.SH, OP510300.SH, OP510050.SH) 过滤"""
```

#### Layer 3: join_basic_daily(basic_df, daily_df)

left join 获取行权价和 call_put。opt_daily 不含 exercise_price，必须 JOIN opt_basic。

```python
def join_basic_daily(basic_df: pd.DataFrame, daily_df: pd.DataFrame) -> pd.DataFrame:
    """
    daily ← basic ON ts_code
    - fillna(opt_multiplier=10000) 并记录 warning
    - 记录 join 丢失的 ts_code 到日志
    """
```

#### Layer 4: select_atm(df, spot)

ATM 筛选规则：

- 按 call_put 分组，选 |exercise_price - spot| 最小的合约
- 平手时（距离相等）：Put 选较低 strike，Call 选较高 strike
- 当 T < 7 天时自动切换到下月合约（避免 Gamma 风险失真）
- 硬过滤：vol > 0 AND oi > 0（剔除零成交量合约的虚假价格）

```python
def select_atm_option(df: pd.DataFrame, spot: float, trade_date: str) -> pd.DataFrame:
    """筛选ATM期权，返回每个ETF的认沽和认购ATM合约"""
```

#### Layer 5: fetch_vix() — 三级降级链

```
① yfinance.download('^VIX ^VXN')
  → 成功：重置失败计数器，返回数据
  → 失败：失败计数器 +1
② 连续失败 >= 3 次 → 切换到 AKShare
  → 成功：返回数据
  → 失败：
③ 返回最近缓存值 + staleness=True 警告标记
```

### 关键设计决策

**1. 真实交易日判断**

使用 `trade_cal(exchange='SSE')` 获取真实交易日历，**不复用现有 health_checker 中的"周一回退周五"逻辑**（该逻辑在国庆/春节长假期间会误报）。

```python
def get_latest_trade_date() -> str:
    """通过 trade_cal 获取最新交易日"""
    today = datetime.today().strftime('%Y%m%d')
    start = (datetime.today() - timedelta(days=15)).strftime('%Y%m%d')
    cal = pro.trade_cal(exchange='SSE', start_date=start, end_date=today)
    open_dates = cal[cal['is_open'] == 1]['cal_date'].tolist()
    return open_dates[-1] if open_dates else None
```

**2. Shibor 非交易日回退**

Shibor 接口返回字段为小写：`date, on, 1w, 2w, 1m, 3m, 6m, 9m, 1y`（**不是 `3M`**）。周末/节假日无报价，向前回退最多 7 天。

```python
def get_risk_free_rate(trade_date: str, shibor_df: pd.DataFrame = None) -> float:
    """
    获取3M Shibor作为无风险利率
    - 字段名为 '3m'（小写）
    - 非交易日向前回退最多7天
    - 返回年化利率：r = 3m_shibor / 100
    - 若 shibor_df 为 None，内部调用 fetch_shibor_raw 获取
    """
```

**3. VIX 时区错配处理**

美东时间 16:00 收盘 = 北京时间次日 04:00。A 股盘后 15:30 获取 VIX 时，最新 VIX 是美国前一个交易日的数据。周五 A 股收盘后，最新 VIX 是周四美东数据。

- 获取 VIX 最近 5 个交易日数据，取最新可用值
- 报告中标注 VIX 日期与 A 股日期的对应关系

**4. ETF 股息率**

使用 Merton 模型（含连续股息率 q）：

| ETF | 预期年化股息率 q | 说明 |
|---|---|---|
| 588000.SH | ~1.5% | 科创50ETF |
| 510300.SH | ~2.5% | 沪深300ETF |
| 510050.SH | ~2.0% | 50ETF |

注意 A 股 ETF 分红后上交所会调整未到期合约的行权价（A 类合约），需区分 A 类（已调整）和 M 类（标准）合约。V1.0 优先使用 M 类标准合约。

### 缓存集成

新增 SQLite 表：

| 表名 | 主键 | 用途 |
|---|---|---|
| `opt_basic_cache` | `ts_code` | 期权合约元数据 |
| `opt_daily_cache` | `ts_code + trade_date` | 期权日线行情 |
| `shibor_cache` | `date` | Shibor 利率历史 |
| `vix_daily_cache` | `trade_date + symbol` | VIX/VXN 日线 |
| `iv_ratio_history` | `trade_date` | IV_Ratio + 期限结构历史值 |
| `signal_history` | `trade_date + signal_type` | 信号触发历史 |

通过现有 `DataCacheManager` 单例管理，支持增量更新。

**安全隔离原则**：
- 所有新表使用 `CREATE TABLE IF NOT EXISTS`，不影响现有表结构
- 新表的写入方法独立实现，不修改 `write_data()` 的现有分支逻辑
- 新表查询加 `LIMIT` 和 `ORDER BY trade_date DESC` 防止全表扫描

## 波动率引擎 (vola_engine.py)

### 定价模型：Merton 模型（含连续股息率）

ETF 期权为欧式，使用 Merton 模型（BS with dividend yield）：

```
Call: C = S·e^(-qT)·N(d1) - K·e^(-rT)·N(d2)
Put:  P = K·e^(-rT)·N(-d2) - S·e^(-qT)·N(-d1)

d1 = [ln(S/K) + (r - q + σ²/2)·T] / (σ·√T)
d2 = d1 - σ·√T
```

参数：
- `S` = ETF 现货价格（fund_daily close）
- `K` = 行权价（opt_basic exercise_price）
- `r` = 3M Shibor / 100（年化无风险利率）
- `q` = ETF 年化股息率（配置文件）
- `T` = (maturity_date - trade_date) / 365（年化到期时间）
- `σ` = 隐含波动率（待求）

### 关键数值稳定性措施

1. **价格选择**：使用 `close`（实际成交价），**不用 `settle`**（结算价是 BS 模型反推的，循环论证）
2. **零成交量过滤**：硬过滤 vol > 0 AND oi > 0，零成交量合约的 close=pre_close 是虚假价格
3. **T 边界保护**：T < 0.003（< 1天）时直接返回内在价值，不求解 IV；T < 7 天时自动切换下月合约
4. **IV 裁剪**：结果限制在 [0.01, 5.0] 范围
5. **Vega 零值保护**：vega < 1e-8 时 Newton-Raphson 失效，fallback 到二分法

### Newton-Raphson 求解

```python
def solve_iv(option_price, S, K, r, T, q, option_type='put',
             max_iter=100, tolerance=1e-6):
    """
    Newton-Raphson 求解隐含波动率
    
    初始值：Brenner-Subrahmanyam 近似
        σ₀ ≈ sqrt(2π/T) · (P / S)
    
    迭代：
        σ_{n+1} = σ_n - (BS_price(σ_n) - target_price) / vega(σ_n)
    
    vega < 1e-8 时切换到二分法
    未收敛时返回最后值并标记 converged=False
    """
```

### 性能优化

- 用 `math.erf` 替代 `scipy.stats.norm.cdf`（标量调用快 10 倍）
- N(d) 的计算：`N(x) = 0.5 * (1 + math.erf(x / math.sqrt(2)))`

### 函数接口

| 函数 | 输入 | 输出 | TDD 测试点 |
|---|---|---|---|
| `bs_price(S,K,r,q,T,σ,type)` | 标量参数 | 期权理论价格 | 已知解验证 |
| `bs_vega(S,K,r,q,T,σ)` | 标量参数 | vega 值 | 已知解验证 |
| `solve_iv(price,S,K,r,q,T,type)` | 标量参数 | (iv, converged) | 反向一致性 |
| `solve_iv_bisection(...)` | 同上 | iv 值 | Newton 失效时 fallback |
| `compute_iv_ratio(iv_dict)` | dict | float | 简单除法 |
| `check_put_call_parity(call,P,K,S,r,q,T)` | 标量参数 | float (偏差%) | parity 偏差 |

### Put-Call Parity 数据质量校验

对同行权价的 Call+Put 对计算 parity 偏差：

```
理论: C - P = S·e^(-qT) - K·e^(-rT)
偏差% = |实际(C-P) - 理论| / S × 100
```

| 偏差范围 | 质量标记 | 处理 |
|---|---|---|
| < 2% | ✓ 高质量 | 正常使用 |
| 2-5% | ⚠ 中等 | 使用但标记 |
| > 5% | ✗ 低质量 | 标记不可信 |

### IV Skew 简表

V1.0 虽以 ATM IV 为主指标，但报告同时输出 IV skew 简表作为补充：

| 指标 | 计算方法 |
|---|---|
| 25Δ Put IV | 选 Delta ≈ -0.25 的 OTM Put |
| ATM IV | 选 |strike - spot| 最小的 Put |
| 25Δ Call IV | 选 Delta ≈ 0.25 的 OTM Call |
| Skew | 25Δ Put IV - 25Δ Call IV |

> 注：V1.0 的 25Δ 通过近似公式选择：对 Put，选 K ≈ S·e^(-0.2·σ·√T) 附近的合约。

### IV_Ratio 计算

```
IV_科创50 = ATM Put 的隐含波动率
IV_沪深300 = ATM Put 的隐含波动率
IV_Ratio = IV_科创50 / IV_沪深300
```

使用 Put 而非 Call：Put IV 更能反映市场下行风险溢价，与 VIX 的恐慌度量逻辑一致。

分母保护：IV_沪深300 < 0.05（5%）时标记 `low_confidence=True`，不输出比值。

### 波动率期限结构

同时计算近月和下月 ATM Put IV，检测期限结构：

```
term_structure = IV_near / IV_next
```

| 值 | 含义 | 信号 |
|---|---|---|
| < 1.0 | 正常（远月IV > 近月IV） | 市场正常 |
| 1.0 - 1.1 | 轻度倒挂 | 关注短期风险 |
| > 1.1 | 倒挂（近月IV >> 远月IV） | 恐慌信号，短期风险急剧上升 |

## 市场洞察层 (market_insight.py)

### 引导/跟随分析

通过滞后相关性判断 A 股 IV 是否跟随美股 VIX：

```python
def lag_correlation(iv_ratio_series: pd.Series, vix_series: pd.Series, 
                    max_lag: int = 3) -> dict:
    """
    计算 IV_Ratio(t) 与 VIX(t-k) 的相关系数，k=0..max_lag
    
    返回：
    {
        'peak_lag': int,        # 相关性最大的滞后天数
        'peak_corr': float,     # 峰值相关系数
        'direction': str,       # 'leading' / 'following' / 'independent'
    }
    
    判断逻辑：
    - peak_lag=0, corr>0.5 → 同步联动
    - peak_lag>0 → A股跟随美股（美股领先k天）
    - peak_lag=0, corr<0.3 → A股独立行情
    """
```

需要至少 20 天历史数据才有效。冷启动期跳过此分析。

### 背离检测

检测两个指标走势方向不一致：

```python
def detect_divergence(iv_dict: dict, lookback_days: int = 5) -> list:
    """
    检测近 lookback_days 天的背离
    
    返回背离信号列表：
    [
        {
            'type': 'style_switch',      # 风格切换
            'desc': '科创50IV上升但沪深300IV下降',
            'days': 3,                   # 持续天数
        },
        {
            'type': 'cross_market',      # 跨市场背离
            'desc': 'A股IV上升但VIX下降',
            'days': 2,
        }
    ]
    """
```

背离类型：
- **风格切换**：科创50 ΔIV 和沪深300 ΔIV 方向相反持续 ≥3 天
- **跨市场背离**：A股 ΔIV 和 VIX ΔIV 方向相反持续 ≥2 天
- **期限结构背离**：近月 IV 突变但下月 IV 平稳

### 信号分级

每类信号分三档，对应不同操作建议：

| 信号类型 | 偏高 | 显著偏高 | 极端偏高 |
|---|---|---|---|
| IV_Ratio | >1.3 或 >历史70分位 | >1.5 或 >历史85分位 | >1.8 或 >历史95分位 |
| VXN/VIX | >1.2 | >1.3 | >1.5 |
| 科创50IV/VIX | >1.5 | >2.0 | >2.5 |
| term_structure倒挂 | 1.0-1.1 | 1.1-1.2 | >1.2 |

冷启动期（历史数据 <20 天）：用固定阈值替代分位数。

### 信号历史记录

新增 `signal_history` SQLite 表：

| 字段 | 类型 | 说明 |
|---|---|---|
| trade_date | TEXT | 交易日 |
| signal_type | TEXT | 信号类型 |
| signal_level | TEXT | 偏高/显著偏高/极端偏高 |
| value | REAL | 信号触发时的值 |
| etf_code | TEXT | 关联的ETF |

30天后可回溯验证信号准确性。

## 报告输出层 (radar_report.py)

### 报告结构

MD 格式，顶部包含信号灯仪表盘 + 总评与操作提示：

```markdown
# 全球波动率雷达日报 — YYYY-MM-DD

## 信号灯
🟢 IV_Ratio: 1.12 (正常)  |  🟡 VXN/VIX: 1.28 (偏高)  |  🟢 期限结构: 0.95 (正常)  |  🟢 跨市场: 同步

## 总评与操作提示
[自动生成的综合研判，含引导/跟随判断、背离检测结果]

## A股波动率矩阵
[表格：ETF | ATM Put IV | 合约月份 | T(天) | 现货价 | 行权价 | 数据质量]

## IV_Ratio 与美股对比
[表格：指标 | A股 | 美股 | 比值 | 信号强度]

## 引导/跟随与背离
[表格或文字：滞后相关分析结果 + 检测到的背离信号]

## IV Skew 简表
[表格：ETF | 25Δ Put IV | ATM IV | 25Δ Call IV | Skew]

## 期限结构
[表格：ETF | 近月IV | 下月IV | 比值 | 信号]

## Put-Call Parity 校验
[各ETF的parity偏差]

## 数据新鲜度
[各数据表的最新日期、health_check状态]
```

### 信号灯仪表盘

报告顶部 4 个关键指标用 emoji 信号灯（🔴🟡🟢）+ 数值，一眼判断全局状态：

| 信号灯 | 指标 | 🟢 正常 | 🟡 偏高 | 🔴 极端 |
|---|---|---|---|---|
| 1 | IV_Ratio | <1.3 | 1.3-1.5 | >1.5 |
| 2 | VXN/VIX | <1.2 | 1.2-1.3 | >1.3 |
| 3 | 期限结构 | <1.0 | 1.0-1.1 | >1.1 |
| 4 | 跨市场联动 | 同步/独立 | 轻微背离 | 严重背离 |

### 图表输出

- **IV 对比柱状图**：三个 ETF 的 ATM IV + VIX + VXN 并排对比
- **IV_Ratio 时序图**：历史 30 天的 IV_Ratio 走势（从 `iv_ratio_history` 表读取，查询加 `LIMIT 30 ORDER BY trade_date DESC`）
- **移动端适配**：时序图在移动端只显示最近 7 天 + 趋势箭头（↑↓→），桌面版显示完整 30 天

### 总评生成规则

基于信号分级 + 引导/跟随分析 + 背离检测综合生成：

| 条件 | 信号强度 | 操作建议 |
|---|---|---|
| IV_Ratio 显著偏高 + A股跟随美股 | 🟡 | 美股波动率传导中，A股科技板块承压，关注减仓时机 |
| IV_Ratio 极端偏高 + 期限结构倒挂 | 🔴 | 恐慌信号，科技板块短期风险急剧上升，建议防御 |
| IV_Ratio 偏低 + 跨市场背离(A股IV降/VIX升) | 🟡 | A股独立行情，美股风险未传导，可逢低布局科技 |
| VXN/VIX 极端偏高 | 🔴 | 美股科技股风险溢价飙升，全球风险资产承压 |
| 风格切换背离持续≥3天 | 🟡 | 科创50与沪深300波动率分化，风格切换信号 |
| 冷启动期(历史<20天) | 用固定阈值 | 不做分位数判断，仅用绝对阈值 |

冷启动期操作建议标注"⚠ 冷启动期，信号未经历史验证"。

## 保鲜保真机制

### 数据新鲜度检查 (health_checker.py)

直接查 SQLite 数据库（不依赖 cache_metadata.json，避免不一致问题）：

| 检查项 | Green | Yellow | Red |
|---|---|---|---|
| opt_daily 最新日期 | = 目标交易日 | diff ≤ 1 | diff > 1 |
| shibor 最新日期 | = 目标交易日 | diff ≤ 2 | diff > 2 |
| vix_daily 最新日期 | ≤ 2天内 | ≤ 4天内 | > 4天 |
| etf_daily 最新日期 | = 目标交易日 | diff ≤ 1 | diff > 1 |

目标交易日通过 `trade_cal` 获取（不用周一回退逻辑）。

### 自动修复集成

集成到现有 `auto_repair.py`：

- 期权数据 red/yellow → 触发 `volatility_update` step
- VIX 数据 red → 触发 VIX 刷新（yfinance → AKShare）
- 修复后重新计算 IV，确保一致性
- 最终验证 health_check 全部 green

**递归保护**：auto_repair 对 step7 的调用加 `max_depth=1` 限制。即 auto_repair → step7 → fetch_raw 失败时，不再触发 auto_repair 第二轮，而是记录失败并退出。防止 daily_update ↔ auto_repair 循环依赖加剧。

### 每日流水线集成

在 `daily_update.py` 中新增 step：

```
step7_volatility_update:
  1. fetch_opt_basic_raw + fetch_opt_daily_raw → 写入缓存
  2. fetch_shibor_raw → 写入缓存
  3. fetch_vix_raw → 写入缓存
  4. fetch_etf_daily_raw → 写入缓存
  5. vola_engine 计算 IV + IV_Ratio
  6. radar_report 生成报告
```

前置依赖：step3 (index_daily) 必须成功（用于 trade_cal）。step7 失败不阻塞其他步骤。

## 配置扩展

在 `config/config.yaml` 中新增：

```yaml
volatility_radar:
  # 目标ETF期权
  target_etf:
    'OP588000.SH': { name: '科创50ETF', ts_code: '588000.SH', dividend_yield: 0.015 }
    'OP510300.SH': { name: '沪深300ETF', ts_code: '510300.SH', dividend_yield: 0.025 }
    'OP510050.SH': { name: '50ETF', ts_code: '510050.SH', dividend_yield: 0.020 }
  
  # IV求解参数
  iv_solver:
    max_iter: 100
    tolerance: 1e-6
    iv_min: 0.01
    iv_max: 5.0
    vega_threshold: 1e-8
    near_expiry_days: 7        # T<7天切换下月
  
  # VIX数据源
  vix_source:
    primary: yfinance
    fallback: akshare
    max_failures: 3            # 连续失败N次后切换
    staleness_warning_days: 2  # 超过N天标记为过期
  
  # 数据质量
  quality:
    parity_threshold_good: 0.02    # <2%
    parity_threshold_warning: 0.05 # 2-5%
    min_volume: 1                   # vol>0
    min_open_interest: 1            # oi>0
  
  # 报告输出
  report:
    output_dir: 'output/reports'
    iv_ratio_history_days: 30       # 时序图历史天数
```

## 风险与缓解

### CRITICAL 级别

| 风险 | 缓解措施 |
|---|---|
| Tushare 不含 VIX/VXN（index_global 无此数据，us_daily 需6000积分） | 三级降级：yfinance → AKShare → 缓存值+staleness标记 |
| 期权 name 字段格式混乱（三种不同格式） | 按 opt_code 过滤，禁止依赖 name 解析 |
| 忽略 ETF 股息率 q 导致 IV 系统性失真 | 使用 Merton 模型，q 取配置文件中的年化股息率 |
| 用 settle 算 IV 是循环论证 | 必须用 close（实际成交价） |
| 零成交量合约虚假价格 | 硬过滤 vol>0 AND oi>0 |
| 单一 ATM IV 信息量不足 | V1.0 用 ATM IV，架构预留 VIX-style 方差互换接口，报告输出 IV skew 简表 |

### HIGH 级别

| 风险 | 缓解措施 |
|---|---|
| Shibor 字段名是小写 '3m' 不是 '3M' | TDD 先写 test 暴露此问题 |
| opt_daily 不含行权价 | left join opt_basic ON ts_code |
| VIX 与 A 股时区错配 | 获取最近5天数据，报告中标注日期对应关系 |
| opt_multiplier 部分为 null | fillna(10000) 并记录 warning |
| Newton-Raphson 初始值不优 | Brenner-Subrahmanyam 近似初始化 |
| 缺少 put-call parity 校验 | 对 Call+Put 对计算 parity 偏差，超阈值标记低质量 |
| scipy.stats.norm.cdf 标量性能差 | 用 math.erf 替代 |
| 科创50ETF 有两个标的(588000/588080) | V1.0 仅用588000，架构支持多标的 |
| 交易日计算不考虑法定假日 | 使用 trade_cal 做真实交易日判断 |
| 元数据 JSON 与 SQLite 不一致 | health_check 直接查 DB |

### MID 级别

| 风险 | 缓解措施 |
|---|---|
| 近月合约 T<7 天时 IV 失真 | 自动切换下月合约 |
| ATM 选择规则未定义 | 平手时 Put 选低 strike，Call 选高 strike |
| T=0 边界除零 | T<0.003 时返回内在价值 |
| IV_Ratio 分母无下限保护 | 分母 <0.05 时标记 low_confidence |
| fetch/filter/join 耦合 | 五层分离，每层可独立单元测试 |
| 信号冷启动期无分位数 | 用固定阈值替代，标注"冷启动期" |
| VIX 获取同步阻塞 | ThreadPoolExecutor 并行 yfinance+AKShare |
| opt_daily 返回全SSE期权 | 内存中按 opt_code 过滤减少后续处理量 |
| daily_update ↔ auto_repair 循环加剧 | auto_repair 调 step7 加 max_depth=1 限制 |
| cache_manager.write_data 不支持新表 | 新表独立写入方法，不修改现有 write_data 分支 |

## TDD 测试策略

### 测试文件结构

```
tests/
├── test_data_fetcher.py      # 数据获取层测试
├── test_vola_engine.py       # 波动率引擎测试
├── test_market_insight.py    # 市场洞察层测试
├── test_radar_report.py      # 报告输出测试
└── test_vol_health.py        # 健康检查测试
```

### 核心测试用例

#### vola_engine 测试

```python
# 已知解验证
def test_bs_call_atm():
    # ATM call: S=K=100, r=0.05, q=0, T=0.25, σ=0.2 → 价格 ≈ 4.42
    assert abs(bs_price(100,100,0.05,0,0.25,0.2,'call') - 4.42) < 0.01

def test_bs_put_with_dividend():
    # Merton模型: S=100, K=100, r=0.05, q=0.02, T=0.25, σ=0.2
    # 含股息的Put价格应低于无股息的Put价格
    p_with_q = bs_price(100,100,0.05,0.02,0.25,0.2,'put')
    p_no_q = bs_price(100,100,0.05,0,0.25,0.2,'put')
    assert p_with_q < p_no_q

# 反向一致性
def test_iv_roundtrip():
    σ_true = 0.25
    price = bs_price(100,100,0.05,0.02,0.25,σ_true,'put')
    σ_solved, converged = solve_iv(price,100,100,0.05,0.02,0.25,'put')
    assert abs(σ_solved - σ_true) < 1e-4
    assert converged == True

# vega→0 时切换二分法
def test_iv_vega_zero_fallback():
    σ, converged = solve_iv(price, S=200, K=100, r=0.05, q=0, T=0.01, 'put')
    assert 0.01 <= σ <= 5.0

# T=0 边界
def test_iv_near_expiry():
    σ, converged = solve_iv(price, S=100, K=100, r=0.05, q=0, T=0.001, 'put')
    # T极小时返回内在价值对应的IV，不除零
    assert σ is not None
```

#### data_fetcher 测试

```python
# opt_code 过滤
def test_filter_by_opt_code():
    df = pd.DataFrame({'opt_code': ['OP588000.SH','OP510300.SH','OP999999.SH']})
    filtered = filter_contracts(df)
    assert len(filtered) == 2

# ATM 平手规则
def test_atm_tie_breaker_put():
    df = pd.DataFrame({
        'exercise_price': [1.40, 1.50],
        'call_put': ['P','P'],
        'vol': [100, 100], 'oi': [50, 50],
        'maturity_date': ['20260820','20260820']
    })
    atm = select_atm_option(df, spot=1.45, trade_date='20260710')
    assert atm['exercise_price'].iloc[0] == 1.40  # Put选低strike

# 零成交量过滤
def test_filter_zero_volume():
    df = pd.DataFrame({'vol': [0, 100], 'oi': [0, 50]})
    filtered = filter_zero_volume(df)
    assert len(filtered) == 1

# Shibor 字段名
def test_shibor_3m_lowercase():
    df = pd.DataFrame({'date': ['20260710'], '3m': [1.4279]})
    rate = get_risk_free_rate('20260710', shibor_df=df)
    assert abs(rate - 0.014279) < 1e-6
```

#### parity 校验测试

```python
def test_parity_holds_for_valid_data():
    # 当 C-P = S*e^(-qT) - K*e^(-rT) 时，偏差应≈0
    S, K, r, q, T = 100, 100, 0.05, 0.02, 0.25
    C = bs_price(S,K,r,q,T,0.2,'call')
    P = bs_price(S,K,r,q,T,0.2,'put')
    deviation = check_put_call_parity(C, P, K, S, r, q, T)
    assert deviation < 0.01  # <1%
```

#### market_insight 测试

```python
# 滞后相关：A股跟随美股1天
def test_lag_correlation_following():
    # 构造 VIX 先涨1天，IV_Ratio 后涨的数据
    vix = pd.Series([15, 20, 20, 20, 20])
    iv_ratio = pd.Series([1.0, 1.0, 1.5, 1.5, 1.5])
    result = lag_correlation(iv_ratio, vix, max_lag=3)
    assert result['peak_lag'] == 1
    assert result['direction'] == 'following'

# 背离检测：风格切换
def test_detect_style_switch_divergence():
    history = pd.DataFrame({
        'trade_date': ['20260706','20260707','20260708','20260709','20260710'],
        'iv_kechuang': [0.20, 0.22, 0.25, 0.28, 0.30],   # 上升
        'iv_hs300': [0.16, 0.15, 0.14, 0.13, 0.12],       # 下降
    })
    signals = detect_divergence(history, lookback_days=5)
    assert any(s['type'] == 'style_switch' for s in signals)

# 信号分级
def test_signal_level_grading():
    assert grade_signal('iv_ratio', 1.15) == 'normal'
    assert grade_signal('iv_ratio', 1.35) == 'elevated'
    assert grade_signal('iv_ratio', 1.60) == 'extreme'

# 冷启动期用固定阈值
def test_cold_start_threshold():
    # 历史数据<20天时，IV_Ratio=1.4 应判为 elevated
    assert grade_signal('iv_ratio', 1.4, history_days=10) == 'elevated'
```

## 依赖

新增依赖（添加到 requirements.txt）：

```
yfinance>=0.2.18
```

AKShare 已在项目中使用。其他依赖（numpy, pandas, scipy, matplotlib/plotly）均已存在。

## 未来扩展 (V2.0+)

- VIX-style model-free 方差互换 IV 计算（用全部 OTM 期权）
- 完整 IV 曲面可视化（3D volatility surface）
- Streamlit 仪表板 Tab 页面
- 更多 ETF 品种（588080 易方达科创50、510500 中证500ETF期权）
- 实时 IV 更新（盘中期权数据获取）
- 跨市场波动率套利信号（A股IV vs 美股IV的统计套利）

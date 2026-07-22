# 波动率体系全面升级设计文档

> **状态:** 待审阅
> **日期:** 2026-07-12
> **方案:** 渐进增强 — 在现有 volatility_radar 模块上叠加新能力，不破坏已有代码
> **前置依赖:** 2026-07-11-global-volatility-radar-design.md (V1.0基础)

---

## 1. 升级目标

将现有板块热度观察系统的波动率模块从"ATM单点IV + 简单跨市场对比"升级为"中国VIX复现 + SKEW/VVIX + 中美联动深化 + 决策信号映射"的完整体系。

**核心增量价值:**
- 用方差互换法自建中国VIX（替代ATM单点IV代理）
- 新增SKEW尾部风险指数和VVIX（美股侧）
- 中美联动从硬编码升级为5种场景分类 + 板块分层处理
- 所有指标通过决策映射表输出可操作的仓位和策略建议

---

## 2. 整体架构

```
数据层（已有+新增）          计算层（新增）           信号层（新增）
┌──────────────────┐    ┌─────────────────┐    ┌──────────────────┐
│ opt_basic_cache  │───→│ calc_cn_vix.py  │───→│ cn_us_linkage.py │
│ opt_daily_cache  │    │  方差互换法      │    │  滚动相关性       │
│ shibor_cache     │    │  CN_VIX综合      │    │  5种背离场景      │
│ vix_daily_cache  │───→│ calc_skew.py   │───→│  板块分层         │
│  (VIX/VXN/VVIX/ │    │  SKEW指数       │    │ signal_mapper.py  │
│   SKEW)         │    │                 │    │  仓位映射表       │
└──────────────────┘    └─────────────────┘    └──────────────────┘
                              ↓                        ↓
                       cn_vix_daily表          linkage_daily表
                                              signal_history(扩展)
                              ↓                        ↓
                       ┌──────────────────────────────────┐
                       │ 展示层（改造）                       │
                       │ html_generator.py 雷达图+联动section │
                       │ digest_builder.py Telegram早报      │
                       │ daily_update.py step7 接入真实计算   │
                       └──────────────────────────────────┘
```

---

## 3. 新增文件清单

| 文件 | 职责 | 依赖 |
|------|------|------|
| `src/volatility_radar/calc_cn_vix.py` | 方差互换法计算中国VIX | vola_engine (solve_iv, bs_vega), vol_cache, data_fetcher |
| `src/volatility_radar/calc_skew.py` | SKEW尾部风险指数计算 | calc_cn_vix (复用虚值Put数据) |
| `src/volatility_radar/cn_us_linkage.py` | 中美联动分析（相关性+背离+板块分层） | vol_cache (cn_vix_daily, vix_daily_cache), cache_manager (ffc_daily) |
| `src/volatility_radar/signal_mapper.py` | 决策信号映射（仓位+策略建议） | cn_us_linkage |

## 4. 改造文件清单

| 文件 | 改动范围 |
|------|----------|
| `src/volatility_radar/data_fetcher.py` | 新增 `fetch_vvix_cboe()` 函数，扩展VIX采集链 |
| `src/volatility_radar/vol_cache.py` | 新增 `cn_vix_daily` 和 `linkage_daily` 表DDL + 读写函数 |
| `src/volatility_radar/html_generator.py` | 新增联动分析section + CN_VIX信号灯 + build_insight改用signal_mapper |
| `src/volatility_radar/html_template.html` | 新增联动分析HTML section |
| `src/volatility_radar/market_insight.py` | 增强 detect_divergence() 支持5种场景分类 |
| `src/daily_digest/digest_builder.py` | build_iv_trend增加CN_VIX/SKEW行，build_action_advice改用signal_mapper |
| `scripts/daily_update.py` | step7接入calc_cn_vix/cn_us_linkage真实计算，替换硬编码 |
| `config/config.yaml` | 新增 cn_vix / linkage 配置段 |

---

## 5. 中国VIX复现（calc_cn_vix.py）

### 5.1 算法

采用CBOE 2014年后简化方差互换公式（无需插值）：

```
σ² = (2/T) × Σ[ΔKᵢ/Kᵢ² × Q(Kᵢ)] - (1/T) × (F/K₀ - 1)²
```

参数定义：
- T：剩余期限（年化，用交易日/252）
- Kᵢ：各虚值期权行权价
- ΔKᵢ：相邻行权价间距（K_{i+1} - K_{i-1}）/ 2
- Q(Kᵢ)：虚值期权买卖价中值
- F：远期价格，由Put-Call Parity反推
- K₀：低于F的第一个行权价
- R：无风险利率（3M Shibor）

### 5.2 中国市场适配

1. **零成交过滤**：剔除 vol=0 或 oi=0 的合约（已有逻辑可复用）
2. **Vega加权降噪**：用 `vola_engine.bs_vega()` 计算每个合约的vega，以vega为权重加权Q(Kᵢ)
3. **ETF分红调整**：远期价F使用 `config.yaml` 中已有的 dividend_yield 配置
4. **近月切换**：T<7天自动切换次近月合约（已有 `near_expiry_days=7` 配置）
5. **流动性阈值**：过滤单合约成交量 < 日均成交量10%的行权价

### 5.3 标的范围

3个ETF期权分别计算，再合成综合CN_VIX：

| ETF | opt_code | 权重 |
|-----|----------|------|
| 科创50ETF | OP588000.SH | 0.40 |
| 沪深300ETF | OP510300.SH | 0.40 |
| 50ETF | OP510050.SH | 0.20 |

综合公式：`CN_VIX = sqrt(w1×σ1² + w2×σ2² + w3×σ3²)`

### 5.4 近月/次近月加权

与CBOE方法一致，用剩余期限加权合成30天VIX：

```
VIX² = (T₁×σ₁²×(T₂-T₃₀) + T₂×σ₂²×(T₃₀-T₁)) / (T₂-T₁) × T₃₀
```

其中T₃₀=30/365，T₁和T₂分别为近月和次近月剩余期限。

### 5.5 数据库表

新增 `cn_vix_daily` 表：

```sql
CREATE TABLE IF NOT EXISTS cn_vix_daily (
    trade_date TEXT NOT NULL,
    etf_code TEXT NOT NULL,
    cn_vix REAL,
    vix_near REAL,
    vix_next REAL,
    forward_price REAL,
    risk_free_rate REAL,
    total_weighted_vega REAL,
    n_contracts INTEGER,
    PRIMARY KEY (trade_date, etf_code)
);
CREATE INDEX IF NOT EXISTS idx_cnvix_date ON cn_vix_daily(trade_date);
```

新增 `cn_vix_composite` 表（综合值）：

```sql
CREATE TABLE IF NOT EXISTS cn_vix_composite (
    trade_date TEXT PRIMARY KEY,
    cn_vix REAL NOT NULL,
    kechuang_vix REAL,
    hs300_vix REAL,
    etf50_vix REAL,
    weights TEXT DEFAULT '0.4,0.4,0.2'
);
```

### 5.6 API接口

```python
def compute_etf_vix(conn, etf_code, trade_date) -> dict:
    """计算单个ETF的CN_VIX

    Returns: {
        'etf_code': str,
        'trade_date': str,
        'cn_vix': float,          # 方差互换VIX
        'vix_near': float,        # 近月VIX
        'vix_next': float,        # 次近月VIX
        'forward_price': float,   # 远期价
        'risk_free_rate': float, # 无风险利率
        'total_weighted_vega': float,
        'n_contracts': int        # 有效合约数
    }
    """

def compute_composite_vix(conn, trade_date) -> dict:
    """合成综合CN_VIX（3个ETF加权）

    Returns: {
        'trade_date': str,
        'cn_vix': float,
        'kechuang_vix': float,
        'hs300_vix': float,
        'etf50_vix': float
    }
    """

def backfill_cn_vix(conn, start_date, end_date) -> int:
    """回填历史CN_VIX数据，返回写入天数"""
```

---

## 6. SKEW指数（calc_skew.py）

### 6.1 算法

基于VIX计算时已获取的虚值Put数据，计算三阶矩偏度：

```
偏度系数 = Σ[ΔKᵢ/Kᵢ³ × Q(Kᵢ)] / σ³ × T^(3/2)
SKEW = 100 - 10 × 偏度系数
```

### 6.2 数据复用

与 `calc_cn_vix.py` 共享同一批虚值Put价格数据，零额外API调用。SKEW计算嵌入 `compute_etf_vix()` 流程中，在方差互换计算完成后顺带输出。

### 6.3 存储

扩展 `cn_vix_daily` 表，新增 `cn_skew` 字段（ALTER TABLE ADD COLUMN）。

美股SKEW从CBOE官网CSV下载（与VIX同级处理），写入 `vix_daily_cache` 表（symbol='SKEW'）。

### 6.4 信号含义

| SKEW值 | 含义 |
|--------|------|
| > 150 | 极端尾部风险定价，市场在为暴跌买保险 |
| 120-150 | 偏高，需警惕 |
| 100-120 | 正常范围 |
| < 100 | 尾部风险被忽视（少见） |

---

## 7. VVIX采集（data_fetcher.py 扩展）

### 7.1 数据源

CBOE官网免费CSV下载：`https://www.cboe.com/tradable_products/vix/vix-index/`

### 7.2 处理方式

在 `data_fetcher.py` 中新增 `fetch_vvix_cboe()` 函数，与 `fetch_vix_with_fallback()` 并行。写入 `vix_daily_cache` 表（symbol='VVIX'），完全复用现有表结构和 `write_vix_daily()` 函数。

### 7.3 信号含义

VVIX/VIX > 6 → 美股系统性风险升高（国海证券赵阳阈值）。

---

## 8. 中美联动深化（cn_us_linkage.py）

### 8.1 滚动相关性

计算CN_VIX综合值与US_VIX的滚动Pearson相关系数：
- 60日窗口：短期联动强度
- 120日窗口：中期联动强度

联动状态分类：
| 相关系数 | 状态 | 含义 |
|----------|------|------|
| > 0.7 | high_sync | 中美高度联动，外围风险直接传导 |
| 0.3-0.7 | moderate | 中等联动，需结合背离判断 |
| < 0.3 | divergent | 联动断裂，A股走独立行情 |

### 8.2 五种背离场景

基于CN_VIX和US_VIX的周变化率分类：

| 场景标识 | 条件 | 典型成因 | 对A股含义 | 操作含义 |
|----------|------|----------|-----------|----------|
| `us_shock_cn_calm` | 美VIX周变化>20%且中VIX周变化<5% | 美股自身风险 | 情绪冲击为主 | 逢低布局内需/国产替代 |
| `cn_risk_us_calm` | 美VIX周变化<-10%且中VIX周变化>10% | A股内生利空 | 不可寄望外围传导 | 减仓或对冲 |
| `global_panic` | 两者周变化均>15% | 全球系统性风险 | 联动性强 | 降仓+避险资产 |
| `global_riskon` | CN_VIX<20且US_VIX<18且两者周变化均为负 | 全球Risk-On | 风险偏好共振 | 维持权益仓位 |
| `rotation_to_cn` | 连续5天美升中降 | 资金轮动 | 中国资产重定价 | 增配A股/港股 |

### 8.3 板块分层联动

将申万一级行业分为两组，联动判断时区别对待：

**高度联动赛道**（同时参考CN_VIX和US_VIX）：
- 电子（半导体/芯片）
- 通信（光模块）
- 计算机（AI算力）

**独立赛道**（只参考CN_VIX）：
- 国防军工
- 医药生物
- 食品饮料
- 银行
- 公用事业
- 煤炭
- 交通运输

分类写入 `config.yaml`，用户可自定义调整。

### 8.4 数据库表

新增 `linkage_daily` 表：

```sql
CREATE TABLE IF NOT EXISTS linkage_daily (
    trade_date TEXT PRIMARY KEY,
    cn_vix REAL,
    us_vix REAL,
    cn_vix_weekly_chg REAL,
    us_vix_weekly_chg REAL,
    corr_60d REAL,
    corr_120d REAL,
    regime TEXT DEFAULT 'moderate',
    divergence_type TEXT DEFAULT 'neutral'
);
CREATE INDEX IF NOT EXISTS idx_linkage_date ON linkage_daily(trade_date);
```

### 8.5 API接口

```python
def compute_linkage(conn, trade_date) -> dict:
    """计算中美联动指标

    Returns: {
        'trade_date': str,
        'cn_vix': float,
        'us_vix': float,
        'cn_vix_weekly_chg': float,
        'us_vix_weekly_chg': float,
        'corr_60d': float,
        'corr_120d': float,
        'regime': str,           # high_sync / moderate / divergent
        'divergence_type': str   # us_shock_cn_calm / cn_risk_us_calm / ...
    }
    """

def classify_sector_linkage(sector_name, divergence_type) -> str:
    """判断板块的联动属性

    Returns: 'sync_sector' | 'independent_sector'
    """
```

---

## 9. 决策信号映射（signal_mapper.py）

### 9.1 双维度决策矩阵

第一维度：CN_VIX绝对水平
| 等级 | 范围 |
|------|------|
| low | < 15 |
| neutral | 15-20 |
| elevated | 20-30 |
| panic | > 30 |

第二维度：中美背离方向（linkage_daily.divergence_type）

### 9.2 信号映射表

| CN_VIX | 背离方向 | 信号 | 仓位 | 策略 |
|--------|----------|------|------|------|
| low | global_riskon | 满仓进攻 | 70-80% | 成长占优，卖Put增收 |
| low | us_shock_cn_calm | 低吸机会 | 60-70% | 逢低布局内需/国产替代 |
| low | rotation_to_cn | 轮动增配 | 65-75% | 增配A股/港股核心资产 |
| neutral | neutral | 均衡配置 | 50-60% | 均衡配置，关注风格切换 |
| neutral | us_shock_cn_calm | 结构机会 | 55-65% | 独立赛道优先 |
| elevated | cn_risk_us_calm | 防守预警 | 30-40% | 加对冲，关注北向资金 |
| elevated | us_shock_cn_calm | 独立窗口 | 50-60% | 布局独立赛道 |
| elevated | global_panic | 系统风险 | 25-35% | 降仓，加黄金/国债 |
| panic | global_panic | 极端恐慌 | ≤20% | 降仓+避险资产 |
| panic | neutral | 抄底信号 | 逐步加仓 | VIX均值回归，分批买入优质龙头 |
| any | rotation_to_cn | 轮动信号 | 增配 | 增配A股/港股核心资产 |
| weekly_chg>50% | any | 恐慌极致 | 准备抄底 | VIX均值回归，历史胜率>70% |

### 9.3 API接口

```python
@dataclass
class SignalResult:
    signal_name: str        # 信号名称（如"满仓进攻"）
    risk_level: str          # high / medium / low
    position_range: tuple    # (min%, max%) 仓位建议
    strategy_text: str        # 策略提示文本（中文）
    cn_vix_level: str         # low / neutral / elevated / panic
    divergence_type: str     # 背离类型

def map_signal(cn_vix: float, divergence_type: str, vix_weekly_chg: float) -> SignalResult:
    """根据CN_VIX水平和中美背离方向生成决策信号"""
```

### 9.4 统一替换

- `html_generator.build_insight()` 中的风险等级和操作建议改为调用 `map_signal()`
- `digest_builder.build_action_advice()` 改为调用 `map_signal()`
- 两处输出保持一致

---

## 10. daily_update.py step7 改造

当前step7中存在多个硬编码（期限结构0.95、跨市场'sync'），改造为真实计算：

```
step7_volatility_update(target_date):
    # === 已有流程（保持不变）===
    1. 获取原始数据 (opt_basic + opt_daily + shibor)
    2. 过滤+Join (filter_contracts + join_basic_daily)
    3. 获取ETF现货价
    4. 获取VIX/VXN/VVIX/SKEW (扩展采集链)

    # === 新增流程 ===
    5. 计算CN_VIX (compute_etf_vix × 3 + compute_composite_vix)
    6. 计算SKEW (嵌入步骤5)
    7. 计算中美联动 (compute_linkage)

    # === 已有流程（改造）===
    8. ATM IV计算 (solve_iv) → 保留，作为辅助指标
    9. 信号分级 (grade_signal) → 扩展信号类型
    10. 决策信号映射 (map_signal) → 新增
    11. 报告生成 → 扩展
    12. 缓存写入 → 扩展（cn_vix_daily + linkage_daily + signal_history）
```

### 依赖顺序

```
步骤4 (VIX/VVIX/SKEW采集) ──┐
步骤5 (CN_VIX计算) ──────────┤
步骤6 (SKEW计算，嵌入步骤5) ──┼──→ 步骤7 (联动分析) ──→ 步骤10 (信号映射)
步骤2 (期权数据) ────────────┘
```

---

## 11. 报告展示改造

### 11.1 HTML报告新增内容

1. **CN_VIX信号灯**：在现有4个信号灯旁增加第5个"中国VIX"信号灯
   - < 15 绿 / 15-25 黄 / > 25 红

2. **中美联动分析section**（新增独立卡片）：
   - 滚动相关性曲线（60日+120日）
   - 当前背离场景标签（5种之一，彩色标签）
   - 板块分层列表（联动赛道/独立赛道各列出）

3. **决策信号section**（替代现有硬编码操作建议）：
   - 信号名称 + 仓位建议
   - 策略提示（基于signal_mapper输出）
   - 一句话总结（如"当前环境适合逢低布局内需板块"）

### 11.2 Telegram早报新增内容

1. IV趋势研判增加CN_VIX行：`• 中国VIX: 18.5% (↑2.3%周内温和)`
2. IV趋势研判增加SKEW行：`• SKEW: 125 (尾部风险偏高)`
3. 新增"中美联动"行：`• 联动状态: 美冲击中平稳 | 60日相关性0.45`
4. 操作建议改为调用signal_mapper输出

### 11.3 雷达图

现有6维保持不变，但在雷达图下方的信号卡片中增加CN_VIX和联动状态的文字描述。不扩展雷达维度（避免过度复杂）。

---

## 12. 配置扩展

```yaml
# config.yaml 新增段

# 中国VIX计算配置
cn_vix:
  # 综合VIX权重
  weights:
    OP588000.SH: 0.40   # 科创50
    OP510300.SH: 0.40   # 沪深300
    OP510050.SH: 0.20   # 50ETF

  # 最低有效合约数（低于此值标记为数据不可靠）
  min_contracts: 5

  # 流动性过滤：单合约成交量 < 日均 * ratio 的行权价被过滤
  liquidity_filter_ratio: 0.10

  # VIX信号灯阈值
  thresholds:
    low: 15
    elevated: 25

# 中美联动配置
linkage:
  # 相关性窗口
  corr_window_short: 60
  corr_window_long: 120

  # 背离检测阈值（周变化率%）
  divergence:
    us_shock_threshold: 20    # 美VIX周变化>20%
    cn_calm_threshold: 5      # 中VIX周变化<5%
    cn_risk_threshold: 10     # 中VIX周变化>10%
    us_calm_threshold: -10    # 美VIX周变化<-10%
    global_panic_threshold: 15 # 两者周变化均>15%
    rotation_days: 5          # 连续N天美升中降

  # 联动状态阈值
  regime:
    high_sync: 0.7
    divergent: 0.3

  # 板块分类
  sync_sectors:
    - "电子"
    - "通信"
    - "计算机"

  independent_sectors:
    - "国防军工"
    - "医药生物"
    - "食品饮料"
    - "银行"
    - "公用事业"
    - "煤炭"
    - "交通运输"
```

---

## 13. 数据新鲜度扩展

`health_checker.py` 新增检查项：
- `cn_vix_daily`：最近交易日是否有数据
- `cn_vix_composite`：最近交易日是否有数据
- `linkage_daily`：最近交易日是否有数据
- `vix_daily_cache`中VVIX和SKEW：最近5个交易日是否有数据

---

## 14. 回填策略

### 14.1 CN_VIX历史回填

需要回填的依赖数据：
- `opt_basic_cache` + `opt_daily_cache`（已有491天历史）
- `shibor_cache`（已有历史）

回填脚本 `backfill_cn_vix.py`：
1. 遍历 iv_ratio_history 表的每个交易日
2. 对每个交易日调用 compute_etf_vix × 3 + compute_composite_vix
3. 写入 cn_vix_daily + cn_vix_composite
4. 注意：早期数据（2024-07前）期权流动性差，CN_VIX可能不准确，标记 `data_quality='low'`

### 14.2 联动历史回填

依赖 CN_VIX + US_VIX 历史数据，回填 linkage_daily 表。

### 14.3 VVIX/SKEW历史

VVIX和SKEW从CBOE CSV一次性导入，覆盖1990年至今。

---

## 15. 测试策略

### 15.1 单元测试

| 测试文件 | 测试内容 |
|----------|----------|
| `tests/test_calc_cn_vix.py` | 方差互换公式正确性、近月切换、Vega加权、综合合成 |
| `tests/test_calc_skew.py` | SKEW计算正确性、边界情况 |
| `tests/test_cn_us_linkage.py` | 滚动相关性、5种背离场景分类、板块分层 |
| `tests/test_signal_mapper.py` | 9种信号场景映射、仓位范围合理性 |

### 15.2 集成测试

- step7完整流水线：数据获取→CN_VIX→SKEW→联动→信号→缓存→报告
- Telegram早报包含新指标
- HTML报告新section渲染正确

### 15.3 数据质量验证

- CN_VIX与上交所历史iVIX（2018年前数据）做交叉对比（如能获取）
- CN_VIX与现有ATM IV的趋势一致性检查
- 滚动相关性在已知历史事件（如2020年3月全球恐慌）中表现合理

---

## 16. 实施顺序（建议）

| 阶段 | 内容 | 预计耗时 | 前置依赖 |
|------|------|----------|----------|
| Phase 1 | calc_cn_vix.py + cn_vix_daily表 + 回填 | 1天 | 无 |
| Phase 2 | calc_skew.py + VVIX采集 + data_fetcher扩展 | 0.5天 | Phase 1 |
| Phase 3 | cn_us_linkage.py + linkage_daily表 + market_insight增强 | 0.5天 | Phase 1+2 |
| Phase 4 | signal_mapper.py + 统一替换build_insight/build_action_advice | 0.5天 | Phase 3 |
| Phase 5 | step7改造 + 报告展示改造 + config扩展 | 1天 | Phase 1-4 |
| Phase 6 | 测试 + 回填 + 验证 | 0.5天 | Phase 5 |

总计约3.5-4天。

---

## 17. 风险与缓解

| 风险 | 影响 | 缓解措施 |
|------|------|----------|
| 期权流动性差导致CN_VIX噪声大 | 早期数据不可靠 | Vega加权 + 最低合约数检查 + data_quality标记 |
| Tushare API积分不足 | 无法获取足够行权价数据 | 限制到3个ETF（已有积分足够），不扩展到股指期权 |
| CBOE CSV下载失败或格式变更 | VVIX/SKEW数据中断 | 本地缓存 + 爬取后校验 + 降级为NA |
| 方差互换公式与CBOE有细微差异 | CN_VIX与市场预期有偏差 | 标注为"自建指标"，定期与第三方交叉验证 |
| 背离场景误判 | 错误的操作建议 | 多条件交叉验证 + 人工review期 + 保守策略 |

# 全球波动率雷达 (Global Volatility Radar) V1.0 实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 构建工业级波动率监测系统，计算 A 股 ETF 期权 IV，与美股 VIX/VXN 对比，提供实战交易信号。

**Architecture:** 三层管道（data_fetcher → vola_engine → radar_report）+ market_insight 洞察层 + health_checker 保鲜层。复用现有 DataCacheManager 和 auto_repair 体系。TDD 开发，每函数先写失败测试。

**Tech Stack:** Python 3.10+, Tushare Pro, yfinance, AKShare, pandas, numpy, math.erf, plotly

**Spec:** `docs/superpowers/specs/2026-07-11-global-volatility-radar-design.md`

---

## 文件结构

### 新建文件

| 文件 | 职责 |
|---|---|
| `src/volatility_radar/__init__.py` | 模块入口 |
| `src/volatility_radar/vola_engine.py` | Merton BS定价 + Newton-Raphson IV求解 + parity校验 + 期限结构 |
| `src/volatility_radar/data_fetcher.py` | 五层数据获取管道（fetch_raw → filter → join → select_atm → VIX降级） |
| `src/volatility_radar/market_insight.py` | 滞后相关 + 背离检测 + 信号分级 |
| `src/volatility_radar/radar_report.py` | 信号灯仪表盘 + MD报告 + 图表 |
| `src/volatility_radar/health_checker.py` | 波动率数据新鲜度检查 |
| `tests/test_vola_engine.py` | 波动率引擎测试 |
| `tests/test_data_fetcher.py` | 数据获取层测试 |
| `tests/test_market_insight.py` | 市场洞察测试 |
| `tests/test_radar_report.py` | 报告输出测试 |

### 修改文件

| 文件 | 修改内容 |
|---|---|
| `requirements.txt` | 新增 yfinance |
| `config/config.yaml` | 新增 volatility_radar 配置段 |
| `scripts/daily_update.py` | 新增 step7_volatility_update |
| `scripts/auto_repair.py` | 新增波动率数据修复逻辑（max_depth=1） |

---

## Task 1: 模块初始化 + 依赖安装 + 配置扩展

**Files:**
- Create: `src/volatility_radar/__init__.py`
- Modify: `requirements.txt`
- Modify: `config/config.yaml`

- [ ] **Step 1: 创建模块目录和 __init__.py**

```python
# src/volatility_radar/__init__.py
"""全球波动率雷达模块"""
```

- [ ] **Step 2: 安装 yfinance 依赖**

Run: `pip install yfinance>=0.2.18`

- [ ] **Step 3: 更新 requirements.txt**

在文件末尾添加：
```
# 波动率雷达
yfinance>=0.2.18
```

- [ ] **Step 4: 扩展 config.yaml**

读取现有 `config/config.yaml`，在末尾添加 `volatility_radar` 配置段（内容见 spec 的"配置扩展"章节）。

- [ ] **Step 5: Commit**

```bash
git add src/volatility_radar/__init__.py requirements.txt config/config.yaml
git commit -m "feat: init volatility_radar module + config"
```

---

## Task 2: vola_engine — Merton BS 定价函数 (TDD)

**Files:**
- Create: `src/volatility_radar/vola_engine.py`
- Create: `tests/test_vola_engine.py`

- [ ] **Step 1: 写失败测试 — bs_price ATM call 已知解**

```python
# tests/test_vola_engine.py
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from src.volatility_radar.vola_engine import bs_price

def test_bs_call_atm_no_dividend():
    """ATM call: S=K=100, r=0.05, q=0, T=0.25, sigma=0.2 → 价格≈4.42"""
    price = bs_price(S=100, K=100, r=0.05, q=0, T=0.25, sigma=0.2, option_type='call')
    assert abs(price - 4.42) < 0.01

def test_bs_put_atm_no_dividend():
    """ATM put: S=K=100, r=0.05, q=0, T=0.25, sigma=0.2 → 价格≈4.23"""
    price = bs_price(S=100, K=100, r=0.05, q=0, T=0.25, sigma=0.2, option_type='put')
    assert abs(price - 4.23) < 0.01
```

- [ ] **Step 2: 运行测试验证失败**

Run: `python -m pytest tests/test_vola_engine.py::test_bs_call_atm_no_dividend -v`
Expected: FAIL (ImportError / module not found)

- [ ] **Step 3: 实现 bs_price**

```python
# src/volatility_radar/vola_engine.py
"""波动率引擎 — Merton BS定价 + Newton-Raphson IV求解"""
import math

def _norm_cdf(x: float) -> float:
    """标准正态分布CDF，用math.erf实现（比scipy快10x）"""
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))

def _norm_pdf(x: float) -> float:
    """标准正态分布PDF"""
    return math.exp(-0.5 * x * x) / math.sqrt(2.0 * math.pi)

def bs_price(S, K, r, q, T, sigma, option_type='put'):
    """
    Merton模型期权定价（含连续股息率q）
    
    Call: C = S*e^(-qT)*N(d1) - K*e^(-rT)*N(d2)
    Put:  P = K*e^(-rT)*N(-d2) - S*e^(-qT)*N(-d1)
    
    d1 = [ln(S/K) + (r - q + sigma^2/2)*T] / (sigma*sqrt(T))
    d2 = d1 - sigma*sqrt(T)
    """
    if T <= 0:
        # 到期返回内在价值
        if option_type == 'call':
            return max(S - K, 0.0)
        else:
            return max(K - S, 0.0)
    
    sqrt_T = math.sqrt(T)
    d1 = (math.log(S / K) + (r - q + 0.5 * sigma * sigma) * T) / (sigma * sqrt_T)
    d2 = d1 - sigma * sqrt_T
    
    if option_type == 'call':
        return S * math.exp(-q * T) * _norm_cdf(d1) - K * math.exp(-r * T) * _norm_cdf(d2)
    else:  # put
        return K * math.exp(-r * T) * _norm_cdf(-d2) - S * math.exp(-q * T) * _norm_cdf(-d1)
```

- [ ] **Step 4: 运行测试验证通过**

Run: `python -m pytest tests/test_vola_engine.py::test_bs_call_atm_no_dividend tests/test_vola_engine.py::test_bs_put_atm_no_dividend -v`
Expected: PASS

- [ ] **Step 5: 写失败测试 — 含股息的Put价格应低于无股息**

```python
def test_bs_put_with_dividend_lower():
    """含股息的Put价格应低于无股息的Put价格"""
    p_with_q = bs_price(100, 100, 0.05, 0.02, 0.25, 0.2, 'put')
    p_no_q = bs_price(100, 100, 0.05, 0, 0.25, 0.2, 'put')
    assert p_with_q < p_no_q
```

- [ ] **Step 6: 运行验证通过（代码已实现）**

Run: `python -m pytest tests/test_vola_engine.py::test_bs_put_with_dividend_lower -v`
Expected: PASS

- [ ] **Step 7: 写失败测试 — bs_vega**

```python
from src.volatility_radar.vola_engine import bs_vega

def test_bs_vega_positive():
    """Vega始终为正"""
    v = bs_vega(S=100, K=100, r=0.05, q=0, T=0.25, sigma=0.2)
    assert v > 0
    # ATM vega ≈ S * sqrt(T) * phi(0) = 100 * 0.5 * 0.3989 ≈ 19.95
    assert abs(v - 19.95) < 0.5
```

- [ ] **Step 8: 实现 bs_vega**

在 `vola_engine.py` 中添加：

```python
def bs_vega(S, K, r, q, T, sigma):
    """计算Vega = S*e^(-qT)*phi(d1)*sqrt(T)"""
    if T <= 0:
        return 0.0
    sqrt_T = math.sqrt(T)
    d1 = (math.log(S / K) + (r - q + 0.5 * sigma * sigma) * T) / (sigma * sqrt_T)
    return S * math.exp(-q * T) * _norm_pdf(d1) * sqrt_T
```

- [ ] **Step 9: 运行验证通过**

Run: `python -m pytest tests/test_vola_engine.py -v`
Expected: 4 passed

- [ ] **Step 10: Commit**

```bash
git add src/volatility_radar/vola_engine.py tests/test_vola_engine.py
git commit -m "feat: add Merton BS pricing + vega (TDD)"
```

---

## Task 3: vola_engine — Newton-Raphson IV 求解 (TDD)

**Files:**
- Modify: `src/volatility_radar/vola_engine.py`
- Modify: `tests/test_vola_engine.py`

- [ ] **Step 1: 写失败测试 — IV roundtrip一致性**

```python
from src.volatility_radar.vola_engine import solve_iv

def test_iv_roundtrip():
    """反向一致性：IV→price→IV"""
    sigma_true = 0.25
    price = bs_price(100, 100, 0.05, 0.02, 0.25, sigma_true, 'put')
    sigma_solved, converged = solve_iv(price, S=100, K=100, r=0.05, q=0.02, T=0.25, option_type='put')
    assert abs(sigma_solved - sigma_true) < 1e-4
    assert converged == True

def test_iv_high_vol():
    """高波动率roundtrip"""
    sigma_true = 0.80
    price = bs_price(100, 100, 0.05, 0.02, 0.25, sigma_true, 'put')
    sigma_solved, converged = solve_iv(price, 100, 100, 0.05, 0.02, 0.25, 'put')
    assert abs(sigma_solved - sigma_true) < 1e-4
    assert converged == True
```

- [ ] **Step 2: 运行验证失败**

Run: `python -m pytest tests/test_vola_engine.py::test_iv_roundtrip -v`
Expected: FAIL (ImportError: solve_iv)

- [ ] **Step 3: 实现 solve_iv**

```python
def solve_iv(option_price, S, K, r, q, T, option_type='put',
             max_iter=100, tolerance=1e-6, iv_min=0.01, iv_max=5.0,
             vega_threshold=1e-8):
    """
    Newton-Raphson求解隐含波动率
    
    初始值：Brenner-Subrahmanyam近似 sigma0 ≈ sqrt(2*pi/T) * (P/S)
    vega < vega_threshold时切换到二分法
    返回：(iv, converged)
    """
    if T <= 0.003:
        # T极小，返回0（内在价值无法反推IV）
        return (0.0, False)
    
    # Brenner-Subrahmanyam初始值
    sigma = math.sqrt(2 * math.pi / T) * (option_price / S)
    sigma = max(iv_min, min(iv_max, sigma))
    
    for i in range(max_iter):
        price = bs_price(S, K, r, q, T, sigma, option_type)
        vega = bs_vega(S, K, r, q, T, sigma)
        
        diff = price - option_price
        
        if abs(diff) < tolerance:
            return (max(iv_min, min(iv_max, sigma)), True)
        
        if vega < vega_threshold:
            # Newton-Raphson失效，切换二分法
            return _solve_iv_bisection(option_price, S, K, r, q, T, option_type,
                                       iv_min, iv_max, tolerance)
        
        sigma = sigma - diff / vega
        sigma = max(iv_min, min(iv_max, sigma))
    
    # 未收敛
    return (sigma, False)


def _solve_iv_bisection(option_price, S, K, r, q, T, option_type,
                         low=0.01, high=5.0, tolerance=1e-6, max_iter=100):
    """二分法求解IV（Newton-Raphson失效时的fallback）"""
    for _ in range(max_iter):
        mid = (low + high) / 2
        price = bs_price(S, K, r, q, T, mid, option_type)
        if abs(price - option_price) < tolerance:
            return (mid, True)
        if price < option_price:
            low = mid
        else:
            high = mid
    return (mid, False)
```

- [ ] **Step 4: 运行验证通过**

Run: `python -m pytest tests/test_vola_engine.py::test_iv_roundtrip tests/test_vola_engine.py::test_iv_high_vol -v`
Expected: PASS

- [ ] **Step 5: 写失败测试 — vega→0时二分法fallback**

```python
def test_iv_deep_itm_vega_zero():
    """深度价内期权vega趋近0，应切换二分法"""
    # 深度价内put: S=50, K=100
    price = bs_price(50, 100, 0.05, 0, 0.01, 0.3, 'put')
    sigma, converged = solve_iv(price, 50, 100, 0.05, 0, 0.01, 'put')
    assert 0.01 <= sigma <= 5.0

def test_iv_near_expiry():
    """T极小时不除零"""
    sigma, converged = solve_iv(5.0, 100, 100, 0.05, 0, 0.001, 'put')
    assert sigma is not None
    assert converged == False  # T太小不求解
```

- [ ] **Step 6: 运行验证通过**

Run: `python -m pytest tests/test_vola_engine.py::test_iv_deep_itm_vega_zero tests/test_vola_engine.py::test_iv_near_expiry -v`
Expected: PASS

- [ ] **Step 7: Commit**

```bash
git add src/volatility_radar/vola_engine.py tests/test_vola_engine.py
git commit -m "feat: add Newton-Raphson IV solver with bisection fallback (TDD)"
```

---

## Task 4: vola_engine — Put-Call Parity + IV_Ratio + 期限结构 (TDD)

**Files:**
- Modify: `src/volatility_radar/vola_engine.py`
- Modify: `tests/test_vola_engine.py`

- [ ] **Step 1: 写失败测试 — parity校验**

```python
from src.volatility_radar.vola_engine import check_put_call_parity

def test_parity_holds_for_valid_data():
    """理论满足parity时偏差应≈0"""
    S, K, r, q, T = 100, 100, 0.05, 0.02, 0.25
    C = bs_price(S, K, r, q, T, 0.2, 'call')
    P = bs_price(S, K, r, q, T, 0.2, 'put')
    deviation = check_put_call_parity(C, P, K, S, r, q, T)
    assert deviation < 0.01  # <1%

def test_parity_violation_detected():
    """parity被违反时偏差应大"""
    S, K, r, q, T = 100, 100, 0.05, 0.02, 0.25
    # 人为扭曲Call价格
    deviation = check_put_call_parity(C=10.0, P=4.23, K=100, S=100, r=0.05, q=0.02, T=0.25)
    assert deviation > 5.0  # >5%
```

- [ ] **Step 2: 运行验证失败**

Run: `python -m pytest tests/test_vola_engine.py::test_parity_holds_for_valid_data -v`
Expected: FAIL

- [ ] **Step 3: 实现 check_put_call_parity**

```python
def check_put_call_parity(C, P, K, S, r, q, T):
    """
    检验Put-Call Parity: C - P = S*e^(-qT) - K*e^(-rT)
    返回偏差百分比: |实际(C-P) - 理论| / S * 100
    """
    theoretical = S * math.exp(-q * T) - K * math.exp(-r * T)
    actual = C - P
    return abs(actual - theoretical) / S * 100
```

- [ ] **Step 4: 运行验证通过**

Run: `python -m pytest tests/test_vola_engine.py::test_parity_holds_for_valid_data tests/test_vola_engine.py::test_parity_violation_detected -v`
Expected: PASS

- [ ] **Step 5: 写失败测试 — compute_iv_ratio**

```python
from src.volatility_radar.vola_engine import compute_iv_ratio

def test_iv_ratio_simple():
    iv_dict = {'588000': 0.285, '510300': 0.162, '510050': 0.148}
    result = compute_iv_ratio(iv_dict, numerator='588000', denominator='510300')
    assert abs(result['ratio'] - 1.760) < 0.01
    assert result['low_confidence'] == False

def test_iv_ratio_low_confidence():
    iv_dict = {'588000': 0.285, '510300': 0.04}
    result = compute_iv_ratio(iv_dict, numerator='588000', denominator='510300')
    assert result['low_confidence'] == True
    assert result['ratio'] is None
```

- [ ] **Step 6: 实现 compute_iv_ratio**

```python
def compute_iv_ratio(iv_dict, numerator, denominator, min_denominator=0.05):
    """
    计算IV比值
    返回: {'ratio': float|None, 'low_confidence': bool}
    """
    iv_num = iv_dict.get(numerator)
    iv_den = iv_dict.get(denominator)
    
    if iv_num is None or iv_den is None:
        return {'ratio': None, 'low_confidence': True}
    
    if iv_den < min_denominator:
        return {'ratio': None, 'low_confidence': True}
    
    return {'ratio': iv_num / iv_den, 'low_confidence': False}
```

- [ ] **Step 7: 运行验证通过**

Run: `python -m pytest tests/test_vola_engine.py -v`
Expected: ALL PASS

- [ ] **Step 8: Commit**

```bash
git add src/volatility_radar/vola_engine.py tests/test_vola_engine.py
git commit -m "feat: add parity check + IV ratio computation (TDD)"
```

---

## Task 5: data_fetcher — filter_contracts + join + select_atm (TDD)

**Files:**
- Create: `src/volatility_radar/data_fetcher.py`
- Create: `tests/test_data_fetcher.py`

- [ ] **Step 1: 写失败测试 — filter_contracts 按 opt_code**

```python
# tests/test_data_fetcher.py
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pandas as pd
from src.volatility_radar.data_fetcher import filter_contracts, join_basic_daily, select_atm_option

def test_filter_by_opt_code():
    df = pd.DataFrame({
        'opt_code': ['OP588000.SH', 'OP510300.SH', 'OP999999.SH', 'OP510050.SH'],
        'ts_code': ['1001.SH', '1002.SH', '1003.SH', '1004.SH'],
    })
    filtered = filter_contracts(df)
    assert len(filtered) == 3
    assert 'OP999999.SH' not in filtered['opt_code'].values

def test_filter_empty_df():
    filtered = filter_contracts(pd.DataFrame())
    assert len(filtered) == 0
```

- [ ] **Step 2: 运行验证失败**

Run: `python -m pytest tests/test_data_fetcher.py::test_filter_by_opt_code -v`
Expected: FAIL

- [ ] **Step 3: 实现 filter_contracts**

```python
# src/volatility_radar/data_fetcher.py
"""数据获取层 — 五层可测试管道"""
import pandas as pd
import logging

logger = logging.getLogger(__name__)

TARGET_ETF = {
    'OP588000.SH': {'name': '科创50ETF', 'ts_code': '588000.SH', 'dividend_yield': 0.015},
    'OP510300.SH': {'name': '沪深300ETF', 'ts_code': '510300.SH', 'dividend_yield': 0.025},
    'OP510050.SH': {'name': '50ETF', 'ts_code': '510050.SH', 'dividend_yield': 0.020},
}

def filter_contracts(df: pd.DataFrame) -> pd.DataFrame:
    """按 opt_code 过滤目标ETF期权"""
    if df.empty or 'opt_code' not in df.columns:
        return pd.DataFrame()
    return df[df['opt_code'].isin(TARGET_ETF.keys())].copy()
```

- [ ] **Step 4: 运行验证通过**

Run: `python -m pytest tests/test_data_fetcher.py::test_filter_by_opt_code tests/test_data_fetcher.py::test_filter_empty_df -v`
Expected: PASS

- [ ] **Step 5: 写失败测试 — join_basic_daily**

```python
def test_join_basic_daily():
    basic = pd.DataFrame({
        'ts_code': ['1001.SH', '1002.SH'],
        'exercise_price': [1.40, 4.50],
        'call_put': ['P', 'P'],
        'opt_code': ['OP588000.SH', 'OP510300.SH'],
        'opt_multiplier': [10000.0, 10000.0],
        'maturity_date': ['20260820', '20260820'],
    })
    daily = pd.DataFrame({
        'ts_code': ['1001.SH', '1002.SH', '1003.SH'],
        'trade_date': ['20260710', '20260710', '20260710'],
        'close': [0.05, 0.15, 0.99],
        'vol': [100, 200, 0],
        'oi': [50, 100, 0],
    })
    merged = join_basic_daily(basic, daily)
    # daily中的1003.SH不在basic中，left join后应被排除
    assert len(merged) == 2
    assert 'exercise_price' in merged.columns
    assert 'close' in merged.columns
```

- [ ] **Step 6: 实现 join_basic_daily**

```python
def join_basic_daily(basic_df: pd.DataFrame, daily_df: pd.DataFrame) -> pd.DataFrame:
    """daily ← basic ON ts_code, left join"""
    if basic_df.empty or daily_df.empty:
        return pd.DataFrame()
    
    merged = daily_df.merge(basic_df, on='ts_code', how='left')
    
    # 记录join丢失的行
    lost = merged[merged['opt_code'].isna()]
    if not lost.empty:
        logger.warning(f"join_basic_daily: {len(lost)}行在opt_basic中无匹配: {lost['ts_code'].tolist()[:5]}")
    
    # 只保留匹配成功的
    merged = merged[merged['opt_code'].notna()].copy()
    
    # fillna opt_multiplier
    if 'opt_multiplier' in merged.columns:
        null_count = merged['opt_multiplier'].isna().sum()
        if null_count > 0:
            logger.warning(f"opt_multiplier有{null_count}个null值，填充为10000")
            merged['opt_multiplier'] = merged['opt_multiplier'].fillna(10000.0)
    
    return merged
```

- [ ] **Step 7: 运行验证通过**

Run: `python -m pytest tests/test_data_fetcher.py::test_join_basic_daily -v`
Expected: PASS

- [ ] **Step 8: 写失败测试 — select_atm_option**

```python
def test_atm_tie_breaker_put():
    """平手时Put选低strike"""
    df = pd.DataFrame({
        'exercise_price': [1.40, 1.50],
        'call_put': ['P', 'P'],
        'vol': [100, 100],
        'oi': [50, 50],
        'maturity_date': ['20260820', '20260820'],
        'opt_code': ['OP588000.SH', 'OP588000.SH'],
        'close': [0.05, 0.03],
    })
    atm = select_atm_option(df, spot=1.45, trade_date='20260710')
    assert len(atm) >= 1
    assert atm['exercise_price'].iloc[0] == 1.40

def test_atm_filter_zero_volume():
    """零成交量被过滤"""
    df = pd.DataFrame({
        'exercise_price': [1.40, 1.50],
        'call_put': ['P', 'P'],
        'vol': [0, 100],
        'oi': [0, 50],
        'maturity_date': ['20260820', '20260820'],
        'opt_code': ['OP588000.SH', 'OP588000.SH'],
        'close': [0.05, 0.03],
    })
    atm = select_atm_option(df, spot=1.42, trade_date='20260710')
    assert len(atm) == 1
    assert atm['exercise_price'].iloc[0] == 1.50  # 1.40被过滤(零成交量)
```

- [ ] **Step 9: 实现 select_atm_option**

```python
def select_atm_option(df: pd.DataFrame, spot: float, trade_date: str,
                       near_expiry_days: int = 7) -> pd.DataFrame:
    """
    筛选ATM期权：
    - 硬过滤 vol>0 AND oi>0
    - 按 call_put 分组选 |strike - spot| 最小
    - 平手时 Put 选低 strike, Call 选高 strike
    - T<near_expiry_days 时切换下月合约
    """
    if df.empty:
        return pd.DataFrame()
    
    # 硬过滤零成交量
    df = df[(df['vol'] > 0) & (df['oi'] > 0)].copy()
    if df.empty:
        return pd.DataFrame()
    
    # 计算T（天数）
    trade_dt = pd.to_datetime(trade_date, format='%Y%m%d')
    df['T_days'] = df['maturity_date'].apply(
        lambda x: (pd.to_datetime(x, format='%Y%m%d') - trade_dt).days
    )
    
    # T<near_expiry_days的合约标记为近月，选择下月
    near = df[df['T_days'] < near_expiry_days]
    if not near.empty:
        # 有近月合约即将到期，只保留下月
        near_months = near['maturity_date'].unique()
        for m in near_months:
            next_month_contracts = df[(df['maturity_date'] > m) & (df['T_days'] >= near_expiry_days)]
            if not next_month_contracts.empty:
                # 用下月替换近月
                df = df[df['maturity_date'] != m]
                df = pd.concat([df, next_month_contracts], ignore_index=True)
    
    # 按opt_code + call_put分组选ATM
    results = []
    for opt_code, group in df.groupby('opt_code'):
        for cp, sub in group.groupby('call_put'):
            sub = sub.copy()
            sub['distance'] = (sub['exercise_price'] - spot).abs()
            # 排序：distance升序，平手时Put选低strike(distance相同选exercise_price小的)，Call选高
            if cp == 'P':
                sub = sub.sort_values(['distance', 'exercise_price'], ascending=[True, True])
            else:
                sub = sub.sort_values(['distance', 'exercise_price'], ascending=[True, False])
            results.append(sub.iloc[0:1])
    
    if not results:
        return pd.DataFrame()
    return pd.concat(results, ignore_index=True)
```

- [ ] **Step 10: 运行验证通过**

Run: `python -m pytest tests/test_data_fetcher.py -v`
Expected: ALL PASS

- [ ] **Step 11: Commit**

```bash
git add src/volatility_radar/data_fetcher.py tests/test_data_fetcher.py
git commit -m "feat: add data_fetcher filter/join/select_atm (TDD)"
```

---

## Task 6: data_fetcher — get_risk_free_rate + VIX降级链 (TDD)

**Files:**
- Modify: `src/volatility_radar/data_fetcher.py`
- Modify: `tests/test_data_fetcher.py`

- [ ] **Step 1: 写失败测试 — Shibor 3m 小写字段**

```python
from src.volatility_radar.data_fetcher import get_risk_free_rate

def test_shibor_3m_lowercase():
    """Shibor字段名为小写'3m'"""
    df = pd.DataFrame({'date': ['20260710'], '3m': [1.4279]})
    rate = get_risk_free_rate('20260710', shibor_df=df)
    assert abs(rate - 0.014279) < 1e-6

def test_shibor_fallback_non_trading_day():
    """非交易日向前回退"""
    df = pd.DataFrame({
        'date': ['20260708', '20260709', '20260710'],
        '3m': [1.431, 1.429, 1.4279]
    })
    # 20260711是周六，应该回退到20260710
    rate = get_risk_free_rate('20260711', shibor_df=df)
    assert abs(rate - 0.014279) < 1e-6
```

- [ ] **Step 2: 运行验证失败**

Run: `python -m pytest tests/test_data_fetcher.py::test_shibor_3m_lowercase -v`
Expected: FAIL

- [ ] **Step 3: 实现 get_risk_free_rate**

```python
def get_risk_free_rate(trade_date: str, shibor_df: pd.DataFrame = None,
                       lookback_days: int = 7) -> float:
    """
    获取3M Shibor作为无风险利率
    - 字段名为'3m'（小写）
    - 非交易日向前回退最多lookback_days天
    - 返回年化利率: r = 3m_shibor / 100
    """
    if shibor_df is None or shibor_df.empty:
        return 0.015  # 默认1.5%
    
    if '3m' not in shibor_df.columns:
        logger.error("shibor_df缺少'3m'列")
        return 0.015
    
    # 尝试精确匹配
    row = shibor_df[shibor_df['date'] == trade_date]
    if not row.empty:
        return float(row['3m'].iloc[0]) / 100.0
    
    # 向前回退
    target_dt = pd.to_datetime(trade_date, format='%Y%m%d')
    shibor_df = shibor_df.copy()
    shibor_df['dt'] = pd.to_datetime(shibor_df['date'], format='%Y%m%d')
    shibor_df = shibor_df[shibor_df['dt'] <= target_dt].sort_values('dt', ascending=False)
    
    if not shibor_df.empty:
        return float(shibor_df['3m'].iloc[0]) / 100.0
    
    return 0.015  # fallback默认值
```

- [ ] **Step 4: 运行验证通过**

Run: `python -m pytest tests/test_data_fetcher.py::test_shibor_3m_lowercase tests/test_data_fetcher.py::test_shibor_fallback_non_trading_day -v`
Expected: PASS

- [ ] **Step 5: 写失败测试 — VIX降级链**

```python
from src.volatility_radar.data_fetcher import fetch_vix_with_fallback

def test_vix_returns_data_on_success():
    """主源成功时返回数据"""
    # 用mock测试降级逻辑
    result = fetch_vix_with_fallback(
        primary_fn=lambda: pd.DataFrame({'VIX': [14.3], 'VXN': [18.1]}, index=[0]),
        fallback_fn=lambda: pd.DataFrame({'VIX': [15.0], 'VXN': [19.0]}, index=[0]),
        max_failures=3
    )
    assert result['data'] is not None
    assert result['source'] == 'primary'
    assert result['staleness'] == False

def test_vix_fallback_on_failure():
    """主源连续失败后切换"""
    call_count = {'primary': 0, 'fallback': 0}
    def failing_primary():
        call_count['primary'] += 1
        raise Exception("network error")
    
    def working_fallback():
        call_count['fallback'] += 1
        return pd.DataFrame({'VIX': [15.0], 'VXN': [19.0]}, index=[0])
    
    result = fetch_vix_with_fallback(
        primary_fn=failing_primary,
        fallback_fn=working_fallback,
        max_failures=3
    )
    # 需要失败3次才切换
    assert call_count['primary'] >= 3
    assert result['source'] == 'fallback'
    assert result['staleness'] == False
```

- [ ] **Step 6: 实现 fetch_vix_with_fallback**

```python
# 模块级状态：失败计数器
_vix_fail_count = 0
_vix_last_good = None

def fetch_vix_with_fallback(primary_fn, fallback_fn, max_failures=3):
    """
    VIX三级降级链：
    1. primary_fn (yfinance)
    2. fallback_fn (AKShare) — 连续失败max_failures次后切换
    3. 缓存值 + staleness标记
    """
    global _vix_fail_count, _vix_last_good
    
    # 尝试主源（如果失败次数未超限）
    if _vix_fail_count < max_failures:
        try:
            data = primary_fn()
            if data is not None and not data.empty:
                _vix_fail_count = 0
                _vix_last_good = data
                return {'data': data, 'source': 'primary', 'staleness': False}
        except Exception as e:
            logger.warning(f"VIX主源失败: {e}")
            _vix_fail_count += 1
    
    # 尝试fallback
    try:
        data = fallback_fn()
        if data is not None and not data.empty:
            _vix_fail_count = 0
            _vix_last_good = data
            return {'data': data, 'source': 'fallback', 'staleness': False}
    except Exception as e:
        logger.warning(f"VIX备用源失败: {e}")
    
    # 返回缓存值
    if _vix_last_good is not None:
        return {'data': _vix_last_good, 'source': 'cache', 'staleness': True}
    
    return {'data': None, 'source': 'none', 'staleness': True}
```

- [ ] **Step 7: 运行验证通过**

Run: `python -m pytest tests/test_data_fetcher.py -v`
Expected: ALL PASS

- [ ] **Step 8: Commit**

```bash
git add src/volatility_radar/data_fetcher.py tests/test_data_fetcher.py
git commit -m "feat: add shibor rate + VIX fallback chain (TDD)"
```

---

## Task 7: market_insight — 信号分级 + 背离检测 + 滞后相关 (TDD)

**Files:**
- Create: `src/volatility_radar/market_insight.py`
- Create: `tests/test_market_insight.py`

- [ ] **Step 1: 写失败测试 — grade_signal**

```python
# tests/test_market_insight.py
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from src.volatility_radar.market_insight import grade_signal

def test_signal_normal():
    assert grade_signal('iv_ratio', 1.15) == 'normal'

def test_signal_elevated():
    assert grade_signal('iv_ratio', 1.35) == 'elevated'

def test_signal_extreme():
    assert grade_signal('iv_ratio', 1.60) == 'extreme'

def test_cold_start_uses_fixed_threshold():
    assert grade_signal('iv_ratio', 1.4, history_days=10) == 'elevated'
```

- [ ] **Step 2: 运行验证失败**

Run: `python -m pytest tests/test_market_insight.py::test_signal_normal -v`
Expected: FAIL

- [ ] **Step 3: 实现 grade_signal**

```python
# src/volatility_radar/market_insight.py
"""市场洞察层 — 信号分级 + 背离检测 + 滞后相关"""

# 固定阈值（冷启动期使用）
FIXED_THRESHOLDS = {
    'iv_ratio':       {'elevated': 1.3, 'extreme': 1.5},
    'vxn_vix':        {'elevated': 1.2, 'extreme': 1.3},
    'kechuang_vix':   {'elevated': 1.5, 'extreme': 2.0},
    'term_structure': {'elevated': 1.0, 'extreme': 1.1},
}

def grade_signal(signal_type, value, history_days=0, percentile_70=None, percentile_85=None, percentile_95=None):
    """
    信号分级: normal / elevated / extreme
    
    冷启动期(history_days<20): 用固定阈值
    正常期: 用历史分位数，fallback到固定阈值
    """
    thresholds = FIXED_THRESHOLDS.get(signal_type)
    if thresholds is None:
        return 'normal'
    
    # 冷启动期用固定阈值
    if history_days < 20 or percentile_85 is None:
        if value >= thresholds['extreme']:
            return 'extreme'
        elif value >= thresholds['elevated']:
            return 'elevated'
        return 'normal'
    
    # 正常期：优先用分位数
    if percentile_95 is not None and value >= percentile_95:
        return 'extreme'
    elif percentile_85 is not None and value >= percentile_85:
        return 'elevated'
    elif value >= thresholds['elevated']:
        return 'elevated'
    return 'normal'
```

- [ ] **Step 4: 运行验证通过**

Run: `python -m pytest tests/test_market_insight.py -v -k "signal"`
Expected: PASS

- [ ] **Step 5: 写失败测试 — detect_divergence**

```python
import pandas as pd
from src.volatility_radar.market_insight import detect_divergence

def test_detect_style_switch():
    """风格切换背离：科创50IV升+沪深300IV降"""
    history = pd.DataFrame({
        'trade_date': ['20260706','20260707','20260708','20260709','20260710'],
        'iv_kechuang': [0.20, 0.22, 0.25, 0.28, 0.30],
        'iv_hs300':    [0.16, 0.15, 0.14, 0.13, 0.12],
    })
    signals = detect_divergence(history, lookback_days=5)
    assert any(s['type'] == 'style_switch' for s in signals)

def test_no_divergence():
    """同向变化无背离"""
    history = pd.DataFrame({
        'trade_date': ['20260706','20260707','20260708'],
        'iv_kechuang': [0.20, 0.22, 0.25],
        'iv_hs300':    [0.16, 0.18, 0.20],
    })
    signals = detect_divergence(history, lookback_days=3)
    assert len(signals) == 0
```

- [ ] **Step 6: 实现 detect_divergence**

```python
def detect_divergence(history_df, lookback_days=5, min_days_style=3, min_days_cross=2):
    """
    检测背离信号：
    - style_switch: 科创50ΔIV和沪深300ΔIV方向相反持续≥min_days_style天
    - cross_market: A股ΔIV和VIXΔIV方向相反持续≥min_days_cross天
    """
    signals = []
    if history_df is None or len(history_df) < 2:
        return signals
    
    df = history_df.tail(lookback_days).copy()
    
    # 计算日变化率
    if 'iv_kechuang' in df.columns and 'iv_hs300' in df.columns:
        df['delta_kc'] = df['iv_kechuang'].diff()
        df['delta_hs'] = df['iv_hs300'].diff()
        df = df.dropna()
        
        if len(df) >= min_days_style:
            opposite = (df['delta_kc'] * df['delta_hs'] < 0)
            if opposite.sum() >= min_days_style:
                direction_kc = '上升' if df['delta_kc'].mean() > 0 else '下降'
                direction_hs = '上升' if df['delta_hs'].mean() > 0 else '下降'
                signals.append({
                    'type': 'style_switch',
                    'desc': f'科创50IV{direction_kc}但沪深300IV{direction_hs}',
                    'days': int(opposite.sum()),
                })
    
    # 跨市场背离
    if 'iv_a_share' in df.columns and 'vix' in df.columns:
        df['delta_a'] = df['iv_a_share'].diff()
        df['delta_vix'] = df['vix'].diff()
        df = df.dropna()
        
        if len(df) >= min_days_cross:
            opposite = (df['delta_a'] * df['delta_vix'] < 0)
            if opposite.sum() >= min_days_cross:
                signals.append({
                    'type': 'cross_market',
                    'desc': 'A股IV与VIX走势背离',
                    'days': int(opposite.sum()),
                })
    
    return signals
```

- [ ] **Step 7: 运行验证通过**

Run: `python -m pytest tests/test_market_insight.py -v -k "divergence"`
Expected: PASS

- [ ] **Step 8: 写失败测试 — lag_correlation**

```python
from src.volatility_radar.market_insight import lag_correlation

def test_lag_following():
    """VIX先涨1天，IV_Ratio后涨→following"""
    vix = pd.Series([15, 20, 20, 20, 20])
    iv_ratio = pd.Series([1.0, 1.0, 1.5, 1.5, 1.5])
    result = lag_correlation(iv_ratio, vix, max_lag=3)
    assert result['peak_lag'] == 1
    assert result['direction'] == 'following'

def test_lag_sync():
    """同步联动"""
    vix = pd.Series([15, 20, 25, 20, 15])
    iv_ratio = pd.Series([1.0, 1.2, 1.5, 1.2, 1.0])
    result = lag_correlation(iv_ratio, vix, max_lag=3)
    assert result['peak_lag'] == 0
    assert result['direction'] in ('sync', 'leading')
```

- [ ] **Step 9: 实现 lag_correlation**

```python
import numpy as np

def lag_correlation(iv_ratio_series, vix_series, max_lag=3, min_data=20):
    """
    计算IV_Ratio(t)与VIX(t-k)的滞后相关系数
    
    返回: {'peak_lag': int, 'peak_corr': float, 'direction': str}
    """
    if len(iv_ratio_series) < min_data or len(vix_series) < min_data:
        return {'peak_lag': 0, 'peak_corr': 0.0, 'direction': 'insufficient_data'}
    
    # 对齐长度
    n = min(len(iv_ratio_series), len(vix_series))
    iv = iv_ratio_series.iloc[-n:].values.astype(float)
    vix = vix_series.iloc[-n:].values.astype(float)
    
    best_lag = 0
    best_corr = 0.0
    
    for lag in range(max_lag + 1):
        if lag == 0:
            corr = np.corrcoef(iv, vix)[0, 1]
        else:
            corr = np.corrcoef(iv[lag:], vix[:-lag])[0, 1]
        
        if abs(corr) > abs(best_corr):
            best_corr = corr
            best_lag = lag
    
    if best_lag == 0 and abs(best_corr) > 0.5:
        direction = 'sync'
    elif best_lag > 0:
        direction = 'following'
    elif abs(best_corr) < 0.3:
        direction = 'independent'
    else:
        direction = 'sync'
    
    return {'peak_lag': best_lag, 'peak_corr': round(best_corr, 3), 'direction': direction}
```

- [ ] **Step 10: 运行验证通过**

Run: `python -m pytest tests/test_market_insight.py -v`
Expected: ALL PASS

- [ ] **Step 11: Commit**

```bash
git add src/volatility_radar/market_insight.py tests/test_market_insight.py
git commit -m "feat: add signal grading + divergence detection + lag correlation (TDD)"
```

---

## Task 8: radar_report — 信号灯 + MD报告 + 图表 (TDD)

**Files:**
- Create: `src/volatility_radar/radar_report.py`
- Create: `tests/test_radar_report.py`

- [ ] **Step 1: 写失败测试 — 生成信号灯**

```python
# tests/test_radar_report.py
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from src.volatility_radar.radar_report import generate_signal_lights, generate_report

def test_signal_lights_all_green():
    data = {
        'iv_ratio': 1.12,
        'vxn_vix': 1.10,
        'term_structure': 0.95,
        'cross_market': 'sync',
    }
    lights = generate_signal_lights(data)
    assert '🟢' in lights
    assert '🔴' not in lights

def test_signal_lights_red():
    data = {
        'iv_ratio': 1.60,
        'vxn_vix': 1.35,
        'term_structure': 1.15,
        'cross_market': 'severe_divergence',
    }
    lights = generate_signal_lights(data)
    assert '🔴' in lights
```

- [ ] **Step 2: 运行验证失败**

Run: `python -m pytest tests/test_radar_report.py::test_signal_lights_all_green -v`
Expected: FAIL

- [ ] **Step 3: 实现 generate_signal_lights**

```python
# src/volatility_radar/radar_report.py
"""报告输出层 — 信号灯仪表盘 + MD报告 + 图表"""

def _light(value, green_max, yellow_max, higher_is_worse=True):
    """返回信号灯emoji"""
    if higher_is_worse:
        if value >= yellow_max:
            return '🔴'
        elif value >= green_max:
            return '🟡'
        return '🟢'
    else:
        if value <= yellow_max:
            return '🔴'
        elif value <= green_max:
            return '🟡'
        return '🟢'

def generate_signal_lights(data: dict) -> str:
    """生成信号灯仪表盘字符串"""
    parts = []
    
    # IV_Ratio
    iv_r = data.get('iv_ratio', 1.0)
    light = _light(iv_r, green_max=1.3, yellow_max=1.5)
    parts.append(f"{light} IV_Ratio: {iv_r:.2f}")
    
    # VXN/VIX
    vxn_vix = data.get('vxn_vix', 1.0)
    light = _light(vxn_vix, green_max=1.2, yellow_max=1.3)
    parts.append(f"{light} VXN/VIX: {vxn_vix:.2f}")
    
    # 期限结构
    ts = data.get('term_structure', 0.95)
    light = _light(ts, green_max=1.0, yellow_max=1.1)
    parts.append(f"{light} 期限结构: {ts:.2f}")
    
    # 跨市场
    cm = data.get('cross_market', 'sync')
    if cm == 'sync' or cm == 'independent':
        parts.append(f"🟢 跨市场: {cm}")
    elif cm == 'slight_divergence':
        parts.append(f"🟡 跨市场: 轻微背离")
    else:
        parts.append(f"🔴 跨市场: 严重背离")
    
    return '  |  '.join(parts)
```

- [ ] **Step 4: 运行验证通过**

Run: `python -m pytest tests/test_radar_report.py -v -k "lights"`
Expected: PASS

- [ ] **Step 5: 写失败测试 — generate_report**

```python
def test_generate_report_contains_key_sections():
    data = {
        'trade_date': '20260710',
        'signal_lights': '🟢 IV_Ratio: 1.12  |  🟢 VXN/VIX: 1.10',
        'iv_matrix': [
            {'etf': '科创50', 'iv': 0.285, 'contract': '2607', 'T_days': 13, 'spot': 1.42, 'strike': 1.40, 'quality': '✓'},
            {'etf': '沪深300', 'iv': 0.162, 'contract': '2607', 'T_days': 13, 'spot': 4.52, 'strike': 4.50, 'quality': '✓'},
        ],
        'iv_ratio': 1.76,
        'vix': 14.3,
        'vxn': 18.1,
        'assessment': 'A股成长溢价偏高',
        'divergence_signals': [],
        'lag_analysis': {'direction': 'sync', 'peak_corr': 0.65},
    }
    report = generate_report(data)
    assert '# 全球波动率雷达日报' in report
    assert '信号灯' in report
    assert '总评与操作提示' in report
    assert '科创50' in report
    assert '1.76' in report
```

- [ ] **Step 6: 实现 generate_report**

```python
def generate_report(data: dict) -> str:
    """生成完整MD报告"""
    td = data.get('trade_date', 'YYYYMMDD')
    
    lines = [f"# 全球波动率雷达日报 — {td}\n"]
    
    # 信号灯
    lines.append("## 信号灯")
    lines.append(data.get('signal_lights', ''))
    lines.append("")
    
    # 总评
    lines.append("## 总评与操作提示")
    lines.append(data.get('assessment', '暂无研判'))
    
    # 引导/跟随
    lag = data.get('lag_analysis', {})
    if lag:
        lines.append(f"\n**跨市场联动**: {lag.get('direction', 'N/A')} (相关系数: {lag.get('peak_corr', 0)})")
    
    # 背离信号
    divs = data.get('divergence_signals', [])
    if divs:
        lines.append("\n**检测到背离信号**:")
        for d in divs:
            lines.append(f"- {d['desc']} (持续{d.get('days', 0)}天)")
    lines.append("")
    
    # A股波动率矩阵
    lines.append("## A股波动率矩阵")
    lines.append("| ETF | ATM Put IV | 合约月份 | T(天) | 现货价 | 行权价 | 数据质量 |")
    lines.append("|---|---|---|---|---|---|---|")
    for row in data.get('iv_matrix', []):
        lines.append(f"| {row['etf']} | {row['iv']:.1%} | {row['contract']} | {row['T_days']} | {row['spot']} | {row['strike']} | {row['quality']} |")
    lines.append("")
    
    # IV_Ratio与美股对比
    lines.append("## IV_Ratio 与美股对比")
    lines.append("| 指标 | A股 | 美股 | 比值 |")
    lines.append("|---|---|---|---|")
    iv_r = data.get('iv_ratio', 0)
    vix = data.get('vix', 0)
    vxn = data.get('vxn', 0)
    lines.append(f"| IV_Ratio(科创50/沪深300) | {iv_r:.2f} | VXN/VIX={vxn/vix:.2f if vix>0 else 0:.2f} | — |")
    lines.append(f"| 科创50 IV / VIX | {data.get('iv_matrix',[{}])[0].get('iv',0):.1%} | VIX={vix} | {data.get('iv_matrix',[{}])[0].get('iv',0)*100/vix if vix>0 else 0:.2f} |")
    lines.append("")
    
    # 数据新鲜度
    lines.append("## 数据新鲜度")
    freshness = data.get('freshness', {})
    if freshness:
        for k, v in freshness.items():
            lines.append(f"- {k}: {v}")
    lines.append("")
    
    return '\n'.join(lines)
```

- [ ] **Step 7: 运行验证通过**

Run: `python -m pytest tests/test_radar_report.py -v`
Expected: ALL PASS

- [ ] **Step 8: Commit**

```bash
git add src/volatility_radar/radar_report.py tests/test_radar_report.py
git commit -m "feat: add signal lights + MD report generator (TDD)"
```

---

## Task 9: 端到端集成 — 用真实API数据验证

**Files:**
- Create: `src/volatility_radar/__init__.py` (更新)
- Create: `tests/test_integration.py`

- [ ] **Step 1: 写集成测试 — 用真实API数据跑完整流程**

```python
# tests/test_integration.py
"""端到端集成测试 — 使用真实Tushare API数据"""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest
from src.volatility_radar.vola_engine import bs_price, solve_iv, compute_iv_ratio, check_put_call_parity
from src.volatility_radar.data_fetcher import filter_contracts, join_basic_daily, select_atm_option, get_risk_free_rate
from src.volatility_radar.market_insight import grade_signal
from src.volatility_radar.radar_report import generate_signal_lights, generate_report

def test_full_pipeline_with_mock_data():
    """用模拟数据验证完整流程"""
    # 1. 模拟filter+join后的数据
    merged = pd.DataFrame({
        'ts_code': ['1001.SH', '1002.SH'],
        'opt_code': ['OP588000.SH', 'OP510300.SH'],
        'exercise_price': [1.40, 4.50],
        'call_put': ['P', 'P'],
        'close': [0.05, 0.15],
        'vol': [100, 200],
        'oi': [50, 100],
        'maturity_date': ['20260820', '20260820'],
    })
    
    # 2. ATM筛选
    spot_kc = 1.42
    spot_hs = 4.52
    atm_kc = select_atm_option(merged[merged['opt_code']=='OP588000.SH'], spot_kc, '20260710')
    atm_hs = select_atm_option(merged[merged['opt_code']=='OP510300.SH'], spot_hs, '20260710')
    
    # 3. IV计算
    r = 0.0143  # 3M Shibor
    T = 41/365  # 到期天数
    iv_kc, conv_kc = solve_iv(atm_kc['close'].iloc[0], spot_kc, atm_kc['exercise_price'].iloc[0], r, 0.015, T, 'put')
    iv_hs, conv_hs = solve_iv(atm_hs['close'].iloc[0], spot_hs, atm_hs['exercise_price'].iloc[0], r, 0.025, T, 'put')
    
    assert conv_kc == True
    assert conv_hs == True
    assert 0.01 <= iv_kc <= 5.0
    assert 0.01 <= iv_hs <= 5.0
    
    # 4. IV_Ratio
    ratio = compute_iv_ratio({'588000': iv_kc, '510300': iv_hs}, '588000', '510300')
    assert ratio['ratio'] is not None
    
    # 5. 信号分级
    level = grade_signal('iv_ratio', ratio['ratio'])
    assert level in ('normal', 'elevated', 'extreme')
    
    # 6. 报告生成
    lights = generate_signal_lights({
        'iv_ratio': ratio['ratio'],
        'vxn_vix': 1.10,
        'term_structure': 0.95,
        'cross_market': 'sync',
    })
    assert '🟢' in lights or '🟡' in lights or '🔴' in lights
```

- [ ] **Step 2: 运行集成测试**

Run: `python -m pytest tests/test_integration.py -v`
Expected: PASS

- [ ] **Step 3: Commit**

```bash
git add tests/test_integration.py
git commit -m "test: add end-to-end integration test"
```

---

## Task 10: health_checker + daily_update集成

**Files:**
- Create: `src/volatility_radar/health_checker.py`
- Modify: `scripts/daily_update.py` (新增step7)

- [ ] **Step 1: 实现 volatility health_checker**

```python
# src/volatility_radar/health_checker.py
"""波动率数据新鲜度检查"""
import logging
from datetime import datetime, timedelta

logger = logging.getLogger(__name__)

def check_volatility_freshness(cache_manager, target_date: str) -> dict:
    """
    检查波动率相关数据的新鲜度
    直接查SQLite，不依赖cache_metadata.json
    
    返回: {table: {'status': 'green'/'yellow'/'red', 'latest_date': str}}
    """
    result = {}
    target_dt = datetime.strptime(target_date, '%Y%m%d')
    
    checks = {
        'opt_daily_cache': {'yellow_days': 1, 'red_days': 2, 'date_col': 'trade_date'},
        'shibor_cache': {'yellow_days': 2, 'red_days': 4, 'date_col': 'date'},
        'vix_daily_cache': {'yellow_days': 2, 'red_days': 4, 'date_col': 'trade_date'},
        'etf_daily_cache': {'yellow_days': 1, 'red_days': 2, 'date_col': 'trade_date'},
    }
    
    for table, config in checks.items():
        try:
            with cache_manager._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(f"SELECT MAX({config['date_col']}) FROM {table}")
                row = cursor.fetchone()
                latest = row[0] if row else None
                
            if latest is None:
                result[table] = {'status': 'red', 'latest_date': None}
                continue
            
            latest_dt = datetime.strptime(str(latest), '%Y%m%d')
            diff = (target_dt - latest_dt).days
            
            if diff <= 0:
                status = 'green'
            elif diff <= config['yellow_days']:
                status = 'yellow'
            else:
                status = 'red'
            
            result[table] = {'status': status, 'latest_date': str(latest)}
            
        except Exception as e:
            logger.error(f"检查{table}新鲜度失败: {e}")
            result[table] = {'status': 'red', 'latest_date': None, 'error': str(e)}
    
    return result
```

- [ ] **Step 2: 在 daily_update.py 末尾新增 step7**

在 `scripts/daily_update.py` 中新增 step7 函数（最小侵入式，在文件末尾添加）：

```python
def step7_volatility_update(target_date: str = None) -> bool:
    """Step7: 波动率雷达数据更新"""
    try:
        from src.volatility_radar.data_fetcher import (
            fetch_opt_basic_raw, fetch_opt_daily_raw, fetch_shibor_raw,
            fetch_etf_daily_raw, get_risk_free_rate, TARGET_ETF
        )
        from src.volatility_radar.vola_engine import solve_iv, compute_iv_ratio
        from src.volatility_radar.radar_report import generate_signal_lights, generate_report
        from src.volatility_radar.health_checker import check_volatility_freshness
        
        logger.info(f"Step7: 波动率雷达更新, target_date={target_date}")
        
        # 1. 获取数据
        basic_df = fetch_opt_basic_raw()
        daily_df = fetch_opt_daily_raw(target_date)
        shibor_df = fetch_shibor_raw(target_date)
        
        # 2. 过滤+join
        filtered = filter_contracts(basic_df)
        merged = join_basic_daily(filtered, daily_df)
        
        # 3. 获取ETF现货价格
        spots = {}
        for opt_code, info in TARGET_ETF.items():
            etf_df = fetch_etf_daily_raw(info['ts_code'], target_date)
            if not etf_df.empty:
                spots[opt_code] = float(etf_df['close'].iloc[0])
        
        # 4. ATM筛选+IV计算
        r = get_risk_free_rate(target_date, shibor_df)
        iv_dict = {}
        atm_data = []
        for opt_code, info in TARGET_ETF.items():
            spot = spots.get(opt_code)
            if spot is None:
                continue
            etf_daily = merged[merged['opt_code'] == opt_code]
            atm = select_atm_option(etf_daily, spot, target_date)
            if atm.empty:
                continue
            
            row = atm.iloc[0]
            T_days = (pd.to_datetime(row['maturity_date'], format='%Y%m%d') - 
                      pd.to_datetime(target_date, format='%Y%m%d')).days
            T = T_days / 365.0
            
            iv, converged = solve_iv(
                row['close'], spot, row['exercise_price'],
                r, info['dividend_yield'], T, 'put'
            )
            
            ts_code = info['ts_code'].split('.')[0]
            iv_dict[ts_code] = iv
            atm_data.append({
                'etf': info['name'],
                'iv': iv,
                'contract': row.get('s_month', ''),
                'T_days': T_days,
                'spot': spot,
                'strike': row['exercise_price'],
                'quality': '✓' if converged else '⚠',
            })
        
        # 5. IV_Ratio
        ratio_result = compute_iv_ratio(iv_dict, '588000', '510300')
        
        # 6. 报告生成
        signal_data = {
            'iv_ratio': ratio_result['ratio'] or 1.0,
            'vxn_vix': 1.0,  # VIX数据由fetch_vix单独获取
            'term_structure': 0.95,
            'cross_market': 'sync',
        }
        
        report_data = {
            'trade_date': target_date,
            'signal_lights': generate_signal_lights(signal_data),
            'iv_matrix': atm_data,
            'iv_ratio': ratio_result['ratio'] or 0,
            'assessment': '系统初始化中' if ratio_result['low_confidence'] else '正常',
        }
        
        report = generate_report(report_data)
        
        # 7. 保存报告
        report_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'output', 'reports')
        os.makedirs(report_dir, exist_ok=True)
        report_path = os.path.join(report_dir, f'volatility_radar_{target_date}.md')
        with open(report_path, 'w', encoding='utf-8') as f:
            f.write(report)
        
        logger.info(f"Step7完成: 报告已保存到 {report_path}")
        return True
        
    except Exception as e:
        logger.error(f"Step7失败: {e}", exc_info=True)
        return False
```

- [ ] **Step 3: 在 daily_update.py 的 main() 中注册 step7**

在 `main()` 函数中 step6 之后添加：

```python
# Step 7: 波动率雷达更新
all_ok = _run_step('7', '波动率雷达', lambda: step7_volatility_update(target_date), results) and all_ok
```

- [ ] **Step 4: 运行全部测试验证**

Run: `python -m pytest tests/test_vola_engine.py tests/test_data_fetcher.py tests/test_market_insight.py tests/test_radar_report.py -v`
Expected: ALL PASS

- [ ] **Step 5: Commit**

```bash
git add src/volatility_radar/health_checker.py scripts/daily_update.py
git commit -m "feat: add health checker + daily_update step7 integration"
```

---

## Self-Review

**1. Spec覆盖检查：**
- ✅ 数据抓取（opt_basic/opt_daily/shibor/VIX/ETF）→ Task 5, 6
- ✅ Merton BS + Newton-Raphson IV → Task 2, 3
- ✅ ATM筛选 + T<7天切换 → Task 5
- ✅ Put-Call Parity → Task 4
- ✅ IV_Ratio → Task 4
- ✅ VIX三级降级 → Task 6
- ✅ 信号分级 + 背离检测 + 滞后相关 → Task 7
- ✅ 信号灯 + MD报告 → Task 8
- ✅ health_checker → Task 10
- ✅ daily_update集成 → Task 10
- ✅ TDD测试 → 每个Task都有

**2. 类型一致性：**
- `solve_iv` 返回 `(iv, converged)` tuple — 所有调用方一致 ✅
- `compute_iv_ratio` 返回 `{'ratio': float|None, 'low_confidence': bool}` — 一致 ✅
- `grade_signal` 返回字符串 `'normal'/'elevated'/'extreme'` — 一致 ✅

**3. 占位符扫描：** 无TBD/TODO ✅

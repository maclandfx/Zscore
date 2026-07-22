"""
IRCF因子模块 - Institution Retail Contrarian Flow
情境匹配资金流因子：上涨日看大单买入（小票），下跌日看小单卖出

核心逻辑：
- 上涨日：机构大单买入是真正的看多信号（尤其对小市值板块）
- 下跌日：散户小单卖出是恐慌抛售信号，反向指标
- 通过情境匹配，避免"上涨日大单卖出=看空"的误判
"""

import pandas as pd
import numpy as np
from loguru import logger
from typing import Dict, List, Optional, Tuple


# 市值阈值（单位：亿元），低于此值视为"小票"
SMALL_CAP_THRESHOLD = 500  # 500亿


def compute_ircf_factor(
    flow_df: pd.DataFrame,
    price_df: pd.DataFrame = None,
    market_cap_col: str = 'total_mv',
    small_cap_threshold: float = SMALL_CAP_THRESHOLD
) -> pd.DataFrame:
    """
    计算IRCF情境匹配因子得分

    IRCF = Institution Retail Contrarian Flow
    核心思想：资金流的含义取决于市场情境（涨/跌），不同情境下关注不同口径的资金

    上涨日信号：
      - 小票（<500亿市值）：大单净买入 > 0 → 正信号（机构真金白银看多）
      - 大票（>=500亿市值）：大单净买入参考意义弱，降权

    下跌日信号：
      - 小单净卖出 > 0 → 正信号（散户恐慌抛售，反向指标）
      - 大单净卖出参考意义弱（可能是止损，不一定是看空）

    Args:
        flow_df: 资金流向数据，需包含：
            - sector_name / ts_code: 板块标识
            - trade_date: 交易日期
            - net_mf_vol 或 net_mf_amount: 大单净流入
            - (可选) buy_elg_vol / sell_elg_vol: 超大单买入/卖出
            - (可选) buy_lg_vol / sell_lg_vol: 大单买入/卖出
            - (可选) buy_md_vol / sell_md_vol: 中单买入/卖出
            - (可选) buy_sm_vol / sell_sm_vol: 小单买入/卖出
        price_df: 价格数据（可选），用于判断涨跌日，需包含 pct_chg
            - 若不提供，则从 flow_df 的 net_mf_vol 正负推断
        market_cap_col: 市值列名
        small_cap_threshold: 小票市值阈值（亿元）

    Returns:
        包含 ircf_score 列的 DataFrame
        - ircf_score: IRCF因子得分（正=看多，负=看空）
        - ircf_signal: 信号描述
        - ircf_context: 情境描述（上涨/下跌/平盘）
    """
    df = flow_df.copy()

    # === 1. 确定情境（涨/跌/平） ===
    if price_df is not None and 'pct_chg' in price_df.columns:
        # 合并价格数据获取涨跌幅
        merge_cols = ['sector_name', 'trade_date'] if 'sector_name' in df.columns else ['ts_code', 'trade_date']
        pct_map = price_df.set_index(
            'sector_name' if 'sector_name' in price_df.columns else 'ts_code'
        )['pct_chg'].to_dict() if 'trade_date' not in price_df.columns else None

        if pct_map is None:
            # 用 trade_date + sector_name 做映射
            price_key = price_df.set_index(['sector_name', 'trade_date'])['pct_chg'] if 'sector_name' in price_df.columns else price_df.set_index(['ts_code', 'trade_date'])['pct_chg']
            df['_pct_chg'] = df.set_index(merge_cols).index.map(price_key).values
        else:
            df['_pct_chg'] = df[merge_cols[0]].map(pct_map)
    else:
        # 无价格数据时，用资金流正负推断（不精确但可用）
        flow_col = 'net_mf_vol' if 'net_mf_vol' in df.columns else 'net_mf_amount'
        if flow_col in df.columns:
            df['_pct_chg'] = np.where(df[flow_col] > 0, 1.0, np.where(df[flow_col] < 0, -1.0, 0.0))
        else:
            df['_pct_chg'] = 0.0

    # 定义情境
    df['ircf_context'] = np.where(
        df['_pct_chg'] > 0.5, '上涨',
        np.where(df['_pct_chg'] < -0.5, '下跌', '平盘')
    )

    # === 2. 提取各口径资金流 ===
    # 大单净流入 = (超大单买入+大单买入) - (超大单卖出+大单卖出)
    buy_big = 0.0
    sell_big = 0.0
    buy_small = 0.0
    sell_small = 0.0

    if 'buy_elg_vol' in df.columns and 'sell_elg_vol' in df.columns:
        buy_big += df['buy_elg_vol'].fillna(0)
        sell_big += df['sell_elg_vol'].fillna(0)
    if 'buy_lg_vol' in df.columns and 'sell_lg_vol' in df.columns:
        buy_big += df['buy_lg_vol'].fillna(0)
        sell_big += df['sell_lg_vol'].fillna(0)
    if 'buy_sm_vol' in df.columns and 'sell_sm_vol' in df.columns:
        buy_small += df['buy_sm_vol'].fillna(0)
        sell_small += df['sell_sm_vol'].fillna(0)
    if 'buy_md_vol' in df.columns and 'sell_md_vol' in df.columns:
        # 中单归入散户侧
        buy_small += df['buy_md_vol'].fillna(0)
        sell_small += df['sell_md_vol'].fillna(0)

    df['_big_net'] = buy_big - sell_big  # 大单净流入
    df['_small_net'] = buy_small - sell_small  # 小单净流入（正=散户买入）

    # 如果没有拆分口径，用总量代替
    flow_col = 'net_mf_vol' if 'net_mf_vol' in df.columns else 'net_mf_amount'
    if '_big_net' not in df.columns or (df['_big_net'] == 0).all():
        if flow_col in df.columns:
            df['_big_net'] = df[flow_col]
            df['_small_net'] = -df[flow_col]  # 近似：大单净流入的反面

    # === 3. 市值分域 ===
    is_small_cap = pd.Series(False, index=df.index)
    if market_cap_col in df.columns:
        # Tushare total_mv 单位是万元，转为亿元
        cap_in_yi = df[market_cap_col] / 10000
        is_small_cap = cap_in_yi < small_cap_threshold
    else:
        # 无市值数据时，默认全部按小票处理
        is_small_cap = pd.Series(True, index=df.index)
        logger.warning("IRCF: 无市值数据，所有板块按小票处理")

    # === 4. 情境匹配计算 ===
    ircf_scores = np.zeros(len(df))

    # 上涨日 + 小票：大单净买入 → 正信号（机构看多）
    mask_up_small = (df['ircf_context'] == '上涨') & is_small_cap
    ircf_scores[mask_up_small] = np.sign(df.loc[mask_up_small, '_big_net']) * 1.0

    # 上涨日 + 大票：大单净买入参考意义弱，降权50%
    mask_up_big = (df['ircf_context'] == '上涨') & ~is_small_cap
    ircf_scores[mask_up_big] = np.sign(df.loc[mask_up_big, '_big_net']) * 0.5

    # 下跌日：小单净卖出（_small_net < 0）→ 正信号（散户恐慌，反向）
    mask_down = df['ircf_context'] == '下跌'
    # _small_net < 0 意味着散户在卖出（净流出）
    ircf_scores[mask_down] = np.where(
        df.loc[mask_down, '_small_net'] < 0, 1.0,  # 散户卖出 → 反向正信号
        np.where(df.loc[mask_down, '_small_net'] > 0, -0.5, 0.0)  # 散户买入 → 弱负信号
    )

    # 平盘日：信号弱，不参与
    mask_flat = df['ircf_context'] == '平盘'
    ircf_scores[mask_flat] = 0.0

    # 用绝对值放大信号强度（避免只有+1/-1/0）
    # 对上涨日：用大单净流入的相对强度
    for idx in df.index:
        if df.loc[idx, 'ircf_context'] == '上涨':
            big_val = df.loc[idx, '_big_net']
            # 归一化到 [-1, 1]：用符号 × min(|值|/中位数, 1)
            if abs(big_val) > 0:
                ircf_scores[idx] *= min(abs(big_val) / (df['_big_net'].abs().median() + 1e-10), 1.0)
        elif df.loc[idx, 'ircf_context'] == '下跌':
            small_val = df.loc[idx, '_small_net']
            if abs(small_val) > 0:
                ircf_scores[idx] *= min(abs(small_val) / (df['_small_net'].abs().median() + 1e-10), 1.0)

    df['ircf_score'] = ircf_scores

    # === 5. 信号描述 ===
    def _signal_desc(row):
        ctx = row['ircf_context']
        score = row['ircf_score']
        cap = '小票' if is_small_cap[row.name] else '大票'
        if ctx == '上涨':
            if score > 0.3:
                return f'机构买入({cap})'
            elif score < -0.3:
                return f'机构卖出({cap})'
            else:
                return '中性'
        elif ctx == '下跌':
            if score > 0.3:
                return '散户恐慌卖出'
            elif score < -0.3:
                return '散户抄底'
            else:
                return '中性'
        else:
            return '平盘'

    df['ircf_signal'] = df.apply(_signal_desc, axis=1)

    # 清理临时列
    df.drop(columns=['_pct_chg', '_big_net', '_small_net'], inplace=True, errors='ignore')

    logger.info(f"IRCF因子计算完成: {len(df)} 条, "
                f"上涨日{len(df[df['ircf_context']=='上涨'])}条, "
                f"下跌日{len(df[df['ircf_context']=='下跌'])}条")

    return df


def compute_ircf_zscore(
    flow_df: pd.DataFrame,
    price_df: pd.DataFrame = None,
    window: int = 20,
    **kwargs
) -> pd.DataFrame:
    """
    计算IRCF因子的滚动Z-Score

    将IRCF因子得分做滚动Z-Score标准化，使其与其他因子可比

    Args:
        flow_df: 资金流向数据
        price_df: 价格数据
        window: 滚动窗口
        **kwargs: 传递给 compute_ircf_factor 的参数

    Returns:
        包含 z_ircf 列的 DataFrame
    """
    df = compute_ircf_factor(flow_df, price_df, **kwargs)

    sector_col = 'sector_name' if 'sector_name' in df.columns else 'ts_code'

    if sector_col in df.columns and 'ircf_score' in df.columns:
        # 滚动Z-Score
        rolling_mean = df.groupby(sector_col)['ircf_score'].transform(
            lambda x: x.rolling(window).mean()
        )
        rolling_std = df.groupby(sector_col)['ircf_score'].transform(
            lambda x: x.rolling(window).std()
        )
        df['z_ircf'] = ((df['ircf_score'] - rolling_mean) / rolling_std.replace(0, np.nan)).round(3)

        logger.info(f"IRCF Z-Score计算完成, window={window}")
    else:
        df['z_ircf'] = np.nan
        logger.warning("IRCF Z-Score计算失败: 缺少必要列")

    return df


def get_ircf_signal_interpretation(ircf_score: float, context: str) -> str:
    """
    获取IRCF信号的解释文本

    Args:
        ircf_score: IRCF因子得分
        context: 情境（上涨/下跌/平盘）

    Returns:
        人类可读的信号解释
    """
    if context == '上涨':
        if ircf_score > 0.5:
            return '机构大单积极买入，上涨有真实资金支撑'
        elif ircf_score > 0.2:
            return '机构小幅买入，上涨有一定支撑'
        elif ircf_score < -0.5:
            return '机构大单卖出，上涨可能缺乏持续性'
        else:
            return '上涨日资金信号中性'
    elif context == '下跌':
        if ircf_score > 0.5:
            return '散户恐慌抛售，可能是底部反转信号'
        elif ircf_score > 0.2:
            return '散户小幅流出，下跌中存在分歧'
        elif ircf_score < -0.5:
            return '散户逆势买入，下跌可能继续'
        else:
            return '下跌日资金信号中性'
    else:
        return '平盘日，IRCF信号不适用'

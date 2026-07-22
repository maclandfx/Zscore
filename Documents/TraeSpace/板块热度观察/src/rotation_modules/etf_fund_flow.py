"""
ETF资金流模块 - 基于ETF成交数据估算板块资金关注度
降级方案: 使用AKShare替代Tushare fund_share (避免积分限制)

原理: ETF成交额和涨跌幅反映市场对该板块的"资金关注度"。
注意：这是基于量价趋势的代理指标，非真实资金净流入/流出。
真实资金流需要基金份额变化数据（需Tushare 6000积分）。
"""

import pandas as pd
import numpy as np
from loguru import logger


def fetch_etf_flow_akshare(
    etf_codes: list = None,
    lookback_days: int = 10
) -> pd.DataFrame:
    """
    通过AKShare获取ETF实时数据并估算资金流

    Args:
        etf_codes: ETF代码列表 (如 ['512480.SH', '512800.SH'])
        lookback_days: 回溯天数

    Returns:
        DataFrame: ETF代码 x 字段 (最新价、成交额、估算份额变化)
    """
    try:
        import akshare as ak
    except ImportError:
        logger.warning("AKShare未安装，ETF资金流模块不可用")
        return pd.DataFrame()

    all_data = []

    # 获取ETF实时行情
    try:
        # AKShare ETF实时行情
        etf_spot = ak.fund_etf_spot_em()
        if etf_spot is not None and len(etf_spot) > 0:
            # 筛选关注的ETF
            if etf_codes:
                # 转换代码格式
                code_list = [c.split('.')[0] for c in etf_codes]
                etf_spot = etf_spot[etf_spot['代码'].isin(code_list)]

            # 提取关键字段
            df = etf_spot[['代码', '名称', '最新价', '涨跌幅', '成交额']].copy()
            df['etf_code'] = df['代码']
            df['price'] = pd.to_numeric(df['最新价'], errors='coerce')
            df['pct_chg'] = pd.to_numeric(df['涨跌幅'], errors='coerce')
            df['amount'] = pd.to_numeric(df['成交额'], errors='coerce')
            all_data.append(df[['etf_code', 'price', 'pct_chg', 'amount']])
    except Exception as e:
        logger.warning(f"AKShare ETF数据获取失败: {e}")

    if not all_data:
        return pd.DataFrame()

    return pd.concat(all_data, ignore_index=True)


def calc_sector_etf_flow(
    etf_flow_df: pd.DataFrame,
    sector_etf_mapping: dict
) -> pd.Series:
    """
    计算板块ETF资金关注度得分

    使用成交额(对数)和涨跌幅加权计算，反映量价趋势。
    注意：这是代理指标，非真实资金流。

    Args:
        etf_flow_df: ETF数据 DataFrame (含 pct_chg, amount)
        sector_etf_mapping: {板块名称: [ETF代码列表]} 映射

    Returns:
        各板块ETF资金关注度得分 (标准化到0-100)
    """
    if etf_flow_df is None or etf_flow_df.empty:
        return pd.Series(dtype=float)

    sector_scores = {}

    for sector, etfs in sector_etf_mapping.items():
        # 匹配ETF代码
        available = etf_flow_df[etf_flow_df['etf_code'].isin(etfs)]
        if len(available) == 0:
            continue

        # 综合评分: 成交额(对数)为主 + 涨跌幅为辅
        avg_chg = available['pct_chg'].mean()
        total_amount = available['amount'].sum()

        # 成交额对数得分 (0-100): 成交额越大 = 资金关注度越高
        amount_score = min(100, np.log1p(total_amount / 1e8) * 5)
        # 涨跌幅方向调整: 涨则加分，跌则减分
        direction_adj = np.clip(avg_chg, -5, 5) * 2  # -10 to +10

        score = amount_score + direction_adj
        sector_scores[sector] = score

    if not sector_scores:
        return pd.Series(dtype=float)

    score_series = pd.Series(sector_scores)
    # 标准化到0-100
    min_s, max_s = score_series.min(), score_series.max()
    if max_s > min_s:
        normalized = (score_series - min_s) / (max_s - min_s) * 100
    else:
        normalized = pd.Series(50, index=score_series.index)
    return normalized


# 默认ETF映射 (与申万一级行业对齐)
DEFAULT_SECTOR_ETF_MAP = {
    # 周期
    '有色金属': ['512400'],
    '煤炭': ['515220'],
    '钢铁': ['515210'],
    '石油石化': ['159863'],
    '基础化工': ['516120'],
    '建筑材料': ['159745'],
    # 金融
    '银行': ['512800'],
    '非银金融': ['512070'],
    '证券': ['512880'],
    '房地产': ['512200'],
    # 消费
    '食品饮料': ['512170', '515170'],
    '医药生物': ['512010', '512170'],
    '家用电器': ['159996'],
    '农林牧渔': ['159825'],
    '商贸零售': ['159879'],
    '社会服务': ['516150'],
    '纺织服饰': ['159611'],
    '轻工制造': ['159973'],
    # 科技
    '电子': ['512760', '159811'],
    '计算机': ['512720'],
    '通信': ['515880'],
    '传媒': ['512980'],
    '半导体': ['512480'],
    '芯片': ['159995'],
    '人工智能': ['159819'],
    '5G': ['515050'],
    # 制造
    '电力设备': ['516160'],
    '新能源': ['516160', '159875'],
    '机械设备': ['159886'],
    '汽车': ['516110'],
    '国防军工': ['512660'],
    '军工': ['512660'],
    # 公用事业
    '公用事业': ['561190'],
    '电力': ['561560', '159611'],
    '交通运输': ['159662'],
    '建筑装饰': ['516970'],
    '环保': ['159861'],
    # 宽基/红利
    '红利': ['510880'],
    '科创50': ['588000'],
    '创业板': ['159915'],
    '沪深300': ['510300'],
    '中证500': ['510500'],
    '上证50': ['510050'],
}

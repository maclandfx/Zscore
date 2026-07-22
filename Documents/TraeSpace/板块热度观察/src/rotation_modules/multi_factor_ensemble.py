"""
多因子集成模块 - 综合轮动评分
支持等权、IC加权、PCA降维三种权重模式
"""

import pandas as pd
import numpy as np
from loguru import logger
from typing import Optional


# 默认权重配置
DEFAULT_WEIGHTS = {
    'residual_momentum': 0.20,
    'rrg_leading': 0.20,
    'etf_flow': 0.20,
    'crowding_penalty': 0.20,
    'macro_match': 0.20
}


def calc_rrg_leading_score(rrg_quadrant: str) -> float:
    """RRG象限转评分"""
    scores = {
        'Leading': 100,
        'Improving': 75,
        'Weakening': 50,
        'Lagging': 25
    }
    return float(scores.get(rrg_quadrant, 50))


def calc_crowding_penalty_score(crowding_level: str) -> float:
    """拥挤度转评分 (越高越扣分)"""
    penalties = {
        'none': 100,
        'mild': 75,
        'moderate': 40,
        'high': 0
    }
    return float(penalties.get(crowding_level, 50))


def calc_macro_match_score(sector_name: str, favored: list, avoid: list) -> float:
    """宏观匹配度评分"""
    if sector_name in favored:
        return 100.0
    elif sector_name in avoid:
        return 0.0

    # 部分匹配
    for f in favored:
        if f in sector_name or sector_name in f:
            return 80.0
    for a in avoid:
        if a in sector_name or sector_name in a:
            return 20.0

    return 50.0


def _pca_optimize_weights(factor_matrix: pd.DataFrame,
                          n_components: int = None) -> dict:
    """
    使用PCA提取隐含因子，反推各原始因子的信息贡献权重

    原理：
    - 对标准化后的因子矩阵做PCA
    - 第一主成分（PC1）代表各因子共享的最大方差方向
    - PC1的载荷（loadings）绝对值反映各因子对主成分的贡献度
    - 将载荷绝对值归一化为权重

    Args:
        factor_matrix: DataFrame, 行=板块, 列=因子得分 (已标准化到0-100)
        n_components: 保留的主成分数（默认自动选择解释方差>60%的成分数）

    Returns:
        权重字典 {factor_name: weight}
    """
    from sklearn.decomposition import PCA
    from sklearn.preprocessing import StandardScaler

    if factor_matrix.empty or len(factor_matrix) < 5:
        logger.warning("PCA: 数据不足，回退到等权")
        return None

    # 标准化
    scaler = StandardScaler()
    try:
        X_scaled = scaler.fit_transform(factor_matrix.values)
    except Exception as e:
        logger.warning(f"PCA: 标准化失败: {e}, 回退到等权")
        return None

    n_factors = X_scaled.shape[1]
    max_components = min(n_factors, X_scaled.shape[0] - 1)

    if n_components is None:
        n_components = max(1, max_components)

    n_components = min(n_components, max_components)

    try:
        pca = PCA(n_components=n_components)
        pca.fit(X_scaled)

        # 选择解释方差累计 > 60% 的主成分数
        cumvar = np.cumsum(pca.explained_variance_ratio_)
        n_selected = max(1, np.searchsorted(cumvar, 0.60) + 1)
        n_selected = min(n_selected, n_components)

        if n_selected < n_components:
            pca = PCA(n_components=n_selected)
            pca.fit(X_scaled)

        # 使用第一主成分的载荷作为权重依据
        loadings = np.abs(pca.components_[0])

        # 如果有多个主成分，加权平均各主成分的载荷（按解释方差比加权）
        if n_selected > 1:
            weighted_loadings = np.zeros(n_factors)
            for i in range(n_selected):
                weighted_loadings += pca.explained_variance_ratio_[i] * np.abs(pca.components_[i])
            loadings = weighted_loadings

        # 归一化
        total = loadings.sum()
        if total == 0:
            logger.warning("PCA: 载荷总和为0，回退到等权")
            return None

        weights = loadings / total

        # 构建权重字典
        factor_names = factor_matrix.columns.tolist()
        weight_dict = {name: round(float(w), 4) for name, w in zip(factor_names, weights)}

        logger.info(f"PCA权重优化完成: {weight_dict}")
        logger.info(f"PCA解释方差: {cumvar[:n_selected]}")

        return weight_dict

    except ImportError:
        logger.warning("PCA: sklearn未安装，回退到等权")
        return None
    except Exception as e:
        logger.warning(f"PCA: 计算失败: {e}, 回退到等权")
        return None


def _ic_weighted_weights(factor_matrix: pd.DataFrame,
                         forward_returns: pd.Series) -> dict:
    """
    使用IC（Information Coefficient）加权优化因子权重

    IC = corr(factor_score, forward_return)
    IC绝对值越大的因子预测力越强，应赋予更高权重

    Args:
        factor_matrix: DataFrame, 行=板块, 列=因子得分
        forward_returns: Series, 板块未来收益率（行索引与factor_matrix对齐）

    Returns:
        权重字典 {factor_name: weight}
    """
    if forward_returns is None or forward_returns.empty:
        logger.warning("IC加权: 无前瞻收益率数据，回退到等权")
        return None

    # 对齐索引
    common_idx = factor_matrix.index.intersection(forward_returns.index)
    if len(common_idx) < 10:
        logger.warning("IC加权: 对齐样本不足，回退到等权")
        return None

    ic_dict = {}
    for col in factor_matrix.columns:
        ic = factor_matrix.loc[common_idx, col].corr(forward_returns.loc[common_idx])
        ic_dict[col] = abs(ic) if not pd.isna(ic) else 0.0

    total_ic = sum(ic_dict.values())
    if total_ic == 0:
        logger.warning("IC加权: 所有因子IC为0，回退到等权")
        return None

    weight_dict = {k: round(v / total_ic, 4) for k, v in ic_dict.items()}
    logger.info(f"IC加权完成: {weight_dict}")
    return weight_dict


def ensemble_score(
    sector: str,
    residual_mom_score: float,
    rrg_quadrant: str,
    etf_flow_score: float,
    crowding_level: str,
    macro_favored: list,
    macro_avoid: list,
    weights: dict = None
) -> dict:
    """
    计算综合轮动评分

    Args:
        sector: 板块名称
        residual_mom_score: 残差动量得分 (0-100)
        rrg_quadrant: RRG象限 ('Leading'/'Improving'/'Weakening'/'Lagging')
        etf_flow_score: ETF资金流得分 (0-100)
        crowding_level: 拥挤度等级 ('none'/'mild'/'moderate'/'high')
        macro_favored: 宏观regime推荐板块列表
        macro_avoid: 宏观regime回避板块列表
        weights: 自定义权重，默认等权

    Returns:
        {
            'composite_score': float,  # 0-100
            'residual_momentum': float,
            'rrg_score': float,
            'etf_flow': float,
            'crowding_penalty': float,
            'macro_match': float,
            'weights_used': dict
        }
    """
    w = weights or DEFAULT_WEIGHTS

    rrg_score = calc_rrg_leading_score(rrg_quadrant)
    crowding_score = calc_crowding_penalty_score(crowding_level)
    macro_score = calc_macro_match_score(sector, macro_favored, macro_avoid)

    # 处理NaN值
    residual_mom_score = residual_mom_score if not pd.isna(residual_mom_score) else 50
    etf_flow_score = etf_flow_score if not pd.isna(etf_flow_score) else 50

    composite = (
        w.get('residual_momentum', 0.20) * residual_mom_score +
        w.get('rrg_leading', 0.20) * rrg_score +
        w.get('etf_flow', 0.20) * etf_flow_score +
        w.get('crowding_penalty', 0.20) * crowding_score +
        w.get('macro_match', 0.20) * macro_score
    )

    return {
        'composite_score': round(composite, 2),
        'residual_momentum': round(residual_mom_score, 2),
        'rrg_score': round(rrg_score, 2),
        'etf_flow': round(etf_flow_score, 2),
        'crowding_penalty': round(crowding_score, 2),
        'macro_match': round(macro_score, 2),
        'weights_used': w
    }


def batch_ensemble(
    sectors: list,
    residual_mom_scores: pd.Series,
    rrg_df: pd.DataFrame,
    etf_flow_scores: pd.Series,
    crowding_df: pd.DataFrame,
    regime_info: dict,
    weights: dict = None,
    weight_mode: str = 'equal',
    forward_returns: pd.Series = None
) -> pd.DataFrame:
    """
    批量计算综合评分

    Args:
        sectors: 板块名称列表
        residual_mom_scores: 残差动量得分 Series (sector -> score)
        rrg_df: RRG结果 DataFrame (含 sector, quadrant 列)
        etf_flow_scores: ETF资金流得分 Series
        crowding_df: 拥挤度结果 DataFrame (含 sector, level 列)
        regime_info: 宏观regime dict
        weights: 自定义权重
        weight_mode: 权重模式
            - 'equal': 等权（默认）
            - 'pca': PCA降维自动优化权重
            - 'ic': IC加权（需要 forward_returns）
        forward_returns: 前瞻收益率 Series（IC加权模式需要）

    Returns:
        DataFrame with all factor scores and composite score
    """
    results = []
    favored = regime_info.get('favored_sectors', [])
    avoid = regime_info.get('avoid_sectors', [])

    # 构建查找字典
    rrg_map = dict(zip(rrg_df['sector'], rrg_df['quadrant'])) if 'quadrant' in rrg_df.columns else {}
    crowd_map = dict(zip(crowding_df['sector'], crowding_df['level'])) if 'level' in crowding_df.columns else {}

    # === PCA/IC 权重优化 ===
    effective_weights = weights

    if weight_mode == 'pca' and weights is None:
        # 先用等权计算一轮，收集因子矩阵
        temp_results = []
        for sector in sectors:
            rrg_score = calc_rrg_leading_score(rrg_map.get(sector, 'Weakening'))
            crowd_score = calc_crowding_penalty_score(crowd_map.get(sector, 'none'))
            macro_score = calc_macro_match_score(sector, favored, avoid)
            rm_score = residual_mom_scores.get(sector, 50)
            ef_score = etf_flow_scores.get(sector, 50)
            temp_results.append({
                'sector': sector,
                'residual_momentum': rm_score if not pd.isna(rm_score) else 50,
                'rrg_leading': rrg_score,
                'etf_flow': ef_score if not pd.isna(ef_score) else 50,
                'crowding_penalty': crowd_score,
                'macro_match': macro_score,
            })
        temp_df = pd.DataFrame(temp_results).set_index('sector')
        factor_cols = ['residual_momentum', 'rrg_leading', 'etf_flow',
                       'crowding_penalty', 'macro_match']
        factor_matrix = temp_df[factor_cols]

        pca_weights = _pca_optimize_weights(factor_matrix)
        if pca_weights:
            effective_weights = pca_weights
            logger.info(f"使用PCA优化权重: {effective_weights}")
        else:
            effective_weights = DEFAULT_WEIGHTS
            logger.info("PCA优化失败，使用默认等权")

    elif weight_mode == 'ic' and weights is None:
        # 先用等权计算一轮，收集因子矩阵
        temp_results = []
        for sector in sectors:
            rrg_score = calc_rrg_leading_score(rrg_map.get(sector, 'Weakening'))
            crowd_score = calc_crowding_penalty_score(crowd_map.get(sector, 'none'))
            macro_score = calc_macro_match_score(sector, favored, avoid)
            rm_score = residual_mom_scores.get(sector, 50)
            ef_score = etf_flow_scores.get(sector, 50)
            temp_results.append({
                'sector': sector,
                'residual_momentum': rm_score if not pd.isna(rm_score) else 50,
                'rrg_leading': rrg_score,
                'etf_flow': ef_score if not pd.isna(ef_score) else 50,
                'crowding_penalty': crowd_score,
                'macro_match': macro_score,
            })
        temp_df = pd.DataFrame(temp_results).set_index('sector')
        factor_cols = ['residual_momentum', 'rrg_leading', 'etf_flow',
                       'crowding_penalty', 'macro_match']
        factor_matrix = temp_df[factor_cols]

        ic_weights = _ic_weighted_weights(factor_matrix, forward_returns)
        if ic_weights:
            effective_weights = ic_weights
            logger.info(f"使用IC优化权重: {effective_weights}")
        else:
            effective_weights = DEFAULT_WEIGHTS
            logger.info("IC优化失败，使用默认等权")

    # === 使用有效权重计算最终评分 ===
    for sector in sectors:
        score = ensemble_score(
            sector=sector,
            residual_mom_score=residual_mom_scores.get(sector, 50),
            rrg_quadrant=rrg_map.get(sector, 'Weakening'),
            etf_flow_score=etf_flow_scores.get(sector, 50),
            crowding_level=crowd_map.get(sector, 'none'),
            macro_favored=favored,
            macro_avoid=avoid,
            weights=effective_weights
        )
        score['sector'] = sector
        score['weight_mode'] = weight_mode
        results.append(score)

    df = pd.DataFrame(results)
    # 按综合评分排序
    df = df.sort_values('composite_score', ascending=False).reset_index(drop=True)
    df['rank'] = range(1, len(df) + 1)
    return df

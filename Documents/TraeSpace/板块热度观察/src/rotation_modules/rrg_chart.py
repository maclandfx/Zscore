"""
RRG相对旋转图模块
参考: Julius de Kempenaer, Relative Rotation Graphs (RRG)

原理: 用RS-Ratio（相对强度）和RS-Momentum（相对动量）将板块映射到
Leading/Improving/Lagging/Weakening四象限。
"""

import pandas as pd
import numpy as np
from loguru import logger


def calc_rrg(
    sector_close: pd.DataFrame,
    benchmark_close: pd.Series,
    ratio_lookback: int = 10,
    momentum_lookback: int = 5
) -> pd.DataFrame:
    """
    计算RRG坐标

    Args:
        sector_close: 行业收盘价 DataFrame (日期 x 行业)
        benchmark_close: 基准收盘价 Series
        ratio_lookback: RS-Ratio计算窗口
        momentum_lookback: RS-Momentum计算窗口

    Returns:
        DataFrame with columns ['sector', 'rs_ratio', 'rs_momentum', 'quadrant']
    """
    results = []

    for sector in sector_close.columns:
        # 相对强度 RS = 行业收盘价 / 基准收盘价
        rs_raw = sector_close[sector] / benchmark_close
        rs = rs_raw.dropna()

        if len(rs) < ratio_lookback + 10:
            # 数据不足，返回默认值
            results.append({
                'sector': sector,
                'rs_ratio': 100.0,
                'rs_momentum': 0.0,
                'quadrant': 'Weakening'
            })
            continue

        # RS-Ratio: 标准化相对强度 (基准100)
        rs_sma = rs.rolling(ratio_lookback, min_periods=ratio_lookback).mean()
        rs_std = rs.rolling(ratio_lookback, min_periods=ratio_lookback).std()
        # 避免除零和NaN
        valid_std = rs_std.where(rs_std > 1e-10, np.nan)
        rs_ratio = 100 + ((rs - rs_sma) / valid_std) * 10
        rs_ratio = rs_ratio.fillna(100)  # 无数据时默认100

        # RS-Momentum: RS-Ratio的5日变化率，再标准化
        rs_momentum_raw = rs_ratio.diff(momentum_lookback)
        mom_sma = rs_momentum_raw.rolling(ratio_lookback, min_periods=ratio_lookback).mean()
        mom_std = rs_momentum_raw.rolling(ratio_lookback, min_periods=ratio_lookback).std()
        valid_mom_std = mom_std.where(mom_std > 1e-10, np.nan)
        rs_momentum = ((rs_momentum_raw - mom_sma) / valid_mom_std) * 10
        rs_momentum = rs_momentum.fillna(0)  # 无数据时默认0

        latest_ratio = float(rs_ratio.iloc[-1])
        latest_momentum = float(rs_momentum.iloc[-1])

        # 判定象限
        if latest_ratio >= 100 and latest_momentum >= 0:
            quadrant = 'Leading'
        elif latest_ratio >= 100 and latest_momentum < 0:
            quadrant = 'Weakening'
        elif latest_ratio < 100 and latest_momentum < 0:
            quadrant = 'Lagging'
        else:
            quadrant = 'Improving'

        results.append({
            'sector': sector,
            'rs_ratio': round(float(latest_ratio), 2) if not pd.isna(latest_ratio) else 100,
            'rs_momentum': round(float(latest_momentum), 2) if not pd.isna(latest_momentum) else 0,
            'quadrant': quadrant
        })

    return pd.DataFrame(results)


def build_rrg_scatter_option(rrg_df: pd.DataFrame, title: str = "板块RRG轮动图") -> dict:
    """构建ECharts RRG散点图配置"""
    quadrant_colors = {
        'Leading': '#22c55e',
        'Weakening': '#f59e0b',
        'Lagging': '#ef4444',
        'Improving': '#3b82f6'
    }

    series_data = []
    for _, row in rrg_df.iterrows():
        series_data.append({
            'name': row['sector'],
            'value': [row['rs_ratio'], row['rs_momentum']],
            'itemStyle': {'color': quadrant_colors.get(row['quadrant'], '#999')}
        })

    return {
        'title': {
            'text': title,
            'left': 'center',
            'textStyle': {'fontSize': 16, 'color': '#e2e8f0'}
        },
        'tooltip': {
            'formatter': '{b}: RS-Ratio={c[0]}, RS-Momentum={c[1]}'
        },
        'xAxis': {
            'name': 'RS-Ratio（>100=强于基准）',
            'nameTextStyle': {'color': '#94a3b8', 'fontSize': 12},
            'type': 'value',
            'min': 80,
            'max': 120,
            'splitLine': {'show': True, 'lineStyle': {'type': 'dashed', 'color': '#334155'}},
            'axisLine': {'onZero': False, 'lineStyle': {'color': '#64748b'}},
            'axisLabel': {'color': '#94a3b8'}
        },
        'yAxis': {
            'name': 'RS-Momentum（>0=加速走强）',
            'nameTextStyle': {'color': '#94a3b8', 'fontSize': 12},
            'type': 'value',
            'splitLine': {'show': True, 'lineStyle': {'type': 'dashed', 'color': '#334155'}},
            'axisLine': {'onZero': False, 'lineStyle': {'color': '#64748b'}},
            'axisLabel': {'color': '#94a3b8'}
        },
        'series': [{
            'type': 'scatter',
            'symbolSize': 26,
            'data': series_data,
            'label': {
                'show': True,
                'formatter': '{b}',
                'fontSize': 14,
                'fontWeight': 'bold',
                'color': '#ffffff',
                'backgroundColor': 'rgba(15, 23, 42, 0.85)',
                'borderColor': '#64748b',
                'borderWidth': 1,
                'borderRadius': 4,
                'padding': [4, 8],
                'position': 'top',
                'distance': 12
            },
            'labelLayout': {
                'moveOverlap': 'shiftY'
            },
            'emphasis': {
                'focus': 'series',
                'label': {'fontSize': 16, 'fontWeight': 'bold'}
            }
        }],
        'grid': {'top': 60, 'bottom': 30, 'left': 60, 'right': 40},
        'graphic': [
            {'type': 'rect', 'left': '51%', 'top': '5%',
             'shape': {'width': 140, 'height': 28},
             'style': {'fill': 'rgba(34,197,94,0.15)', 'stroke': '#22c55e', 'lineWidth': 1, 'borderRadius': 6}},
            {'type': 'text', 'left': '55%', 'top': '5%',
             'style': {'text': 'Leading 领先', 'fill': '#22c55e', 'fontSize': 14, 'fontWeight': 'bold'}},
            {'type': 'rect', 'left': '51%', 'top': '88%',
             'shape': {'width': 160, 'height': 28},
             'style': {'fill': 'rgba(245,158,11,0.15)', 'stroke': '#f59e0b', 'lineWidth': 1, 'borderRadius': 6}},
            {'type': 'text', 'left': '55%', 'top': '88%',
             'style': {'text': 'Weakening 弱化', 'fill': '#f59e0b', 'fontSize': 14, 'fontWeight': 'bold'}},
            {'type': 'rect', 'left': '8%', 'top': '88%',
             'shape': {'width': 140, 'height': 28},
             'style': {'fill': 'rgba(239,68,68,0.15)', 'stroke': '#ef4444', 'lineWidth': 1, 'borderRadius': 6}},
            {'type': 'text', 'left': '12%', 'top': '88%',
             'style': {'text': 'Lagging 落后', 'fill': '#ef4444', 'fontSize': 14, 'fontWeight': 'bold'}},
            {'type': 'rect', 'left': '8%', 'top': '5%',
             'shape': {'width': 160, 'height': 28},
             'style': {'fill': 'rgba(59,130,246,0.15)', 'stroke': '#3b82f6', 'lineWidth': 1, 'borderRadius': 6}},
            {'type': 'text', 'left': '12%', 'top': '5%',
             'style': {'text': 'Improving 改善', 'fill': '#3b82f6', 'fontSize': 14, 'fontWeight': 'bold'}},
            {'type': 'line', 'x': '47%', 'y': '30%', 'x2': '47%', 'y2': '30%',
             'style': {'stroke': '#475569', 'lineWidth': 1, 'lineDash': [4, 4]}},
            {'type': 'rect', 'left': '47%', 'top': '30%',
             'shape': {'width': 1, 'height': 1},
             'style': {'fill': 'transparent'}}
        ]
    }

"""
FFC (Fund Flow Coefficient) 专用可视化组件
为Dashboard生成ECharts配置
"""
import pandas as pd
import numpy as np
from typing import Optional


def make_ffc_radar_option(sector_name: str, fi: float, fs: float, ff: float, fd: float,
                          title: str = None) -> dict:
    """
    生成单个板块的四维雷达图配置
    所有因子先归一化到 [0, 1] 区间再展示
    FS需要反向（越小越好 -> 越大展示值越好）
    """
    # 因子值映射到 [0, 1] 用于雷达图展示
    # FI: 典型范围 [-0.1, 0.1] -> [0, 1]
    fi_display = min(max((fi + 0.1) / 0.2, 0), 1)
    # FS: 原始值越小越好，反向映射 -> [0, 1]
    fs_display = min(max(1 - fs / 10, 0), 1)
    # FF: 典型范围 [-50, 50] -> [0, 1]
    ff_display = min(max((ff + 50) / 100, 0), 1)
    # FD: 范围 [-1, 1] -> [0, 1]
    fd_display = min(max((fd + 1) / 2, 0), 1)

    return {
        'title': {
            'text': title or f'{sector_name} FFC雷达图',
            'left': 'center',
            'textStyle': {'fontSize': 14, 'color': '#e2e8f0'}
        },
        'tooltip': {},
        'radar': {
            'indicator': [
                {'name': 'FI\n强度', 'max': 1},
                {'name': 'FS\n持续', 'max': 1},
                {'name': 'FF\n效率', 'max': 1},
                {'name': 'FD\n方向', 'max': 1},
            ],
            'shape': 'polygon',
            'splitNumber': 4,
            'axisName': {'color': '#94a3b8', 'fontSize': 11},
            'splitLine': {'lineStyle': {'color': 'rgba(148, 163, 184, 0.2)'}},
            'splitArea': {'show': True, 'areaStyle': {'color': ['rgba(15,23,42,0.3)', 'rgba(15,23,42,0.5)']}},
            'axisLine': {'lineStyle': {'color': 'rgba(148, 163, 184, 0.3)'}}
        },
        'series': [{
            'type': 'radar',
            'data': [{
                'value': [fi_display, fs_display, ff_display, fd_display],
                'name': sector_name,
                'areaStyle': {'color': 'rgba(59, 130, 246, 0.3)'},
                'lineStyle': {'color': '#3b82f6', 'width': 2},
                'itemStyle': {'color': '#3b82f6'}
            }],
            'symbolSize': 8
        }]
    }


def make_ffc_bar_option(matrix_df: pd.DataFrame, factor: str, title: str,
                        desc: str, ascending: bool = True, top_n: int = 15) -> dict:
    """
    生成FFC单项因子横向条形图配置
    """
    if matrix_df.empty or factor not in matrix_df.columns:
        return {}

    # 排序
    if ascending:
        sorted_df = matrix_df.nsmallest(top_n, factor)
    else:
        sorted_df = matrix_df.nlargest(top_n, factor)

    names = sorted_df['sector_name'].tolist()[::-1]
    values = sorted_df[factor].tolist()[::-1]

    # 根据因子值设置颜色
    def _get_color(val):
        if factor == 'fs':
            # FS越小越好，绿色=好，红色=差
            return '#22c55e' if val < 0.5 else '#ef4444'
        else:
            # 其他越大越好
            return '#22c55e' if val > 0 else '#ef4444'

    colors = [_get_color(v) for v in values]

    return {
        'title': {
            'text': title,
            'subtext': desc,
            'left': 'center',
            'textStyle': {'fontSize': 14, 'color': '#e2e8f0'},
            'subtextStyle': {'fontSize': 11, 'color': '#94a3b8'}
        },
        'tooltip': {
            'trigger': 'axis',
            'axisPointer': {'type': 'shadow'}
        },
        'grid': {'left': '25%', 'right': '10%', 'top': '15%', 'bottom': '5%'},
        'xAxis': {
            'type': 'value',
            'axisLabel': {'color': '#94a3b8', 'fontSize': 10},
            'splitLine': {'lineStyle': {'color': 'rgba(148,163,184,0.1)'}}
        },
        'yAxis': {
            'type': 'category',
            'data': names,
            'axisLabel': {'color': '#e2e8f0', 'fontSize': 11, 'width': 90, 'overflow': 'truncate'},
            'axisLine': {'lineStyle': {'color': 'rgba(148,163,184,0.3)'}}
        },
        'series': [{
            'type': 'bar',
            'data': [{'value': v, 'itemStyle': {'color': c}} for v, c in zip(values, colors)],
            'barWidth': '60%',
            'label': {
                'show': True,
                'position': 'right',
                'fontSize': 10,
                'color': '#e2e8f0',
                'formatter': '{c:.4f}' if factor in ['fi', 'fs', 'fd'] else '{c:.2f}'
            }
        }]
    }


def make_ffc_heatmap_option(matrix_df: pd.DataFrame, title: str = "FFC因子热力图") -> dict:
    """
    生成FFC因子热力图配置（板块 x 因子值）
    """
    if matrix_df.empty:
        return {}

    sectors = matrix_df['sector_name'].tolist()
    factors = ['fi', 'fs', 'ff', 'fd']
    factor_labels = ['FI强度', 'FS持续', 'FF效率', 'FD方向']

    # 数据归一化到 [0, 1] 用于热力图颜色
    data = []
    for i, sector in enumerate(sectors):
        for j, f in enumerate(factors):
            val = matrix_df.iloc[i].get(f, 0)
            # FS反向处理
            if f == 'fs':
                display_val = 1 - min(val / 10, 1)
            elif f == 'fd':
                display_val = (val + 1) / 2
            elif f == 'fi':
                display_val = min(max((val + 0.1) / 0.2, 0), 1)
            elif f == 'ff':
                display_val = min(max((val + 50) / 100, 0), 1)
            else:
                display_val = 0.5
            data.append([j, i, round(display_val, 3)])

    return {
        'title': {
            'text': title,
            'left': 'center',
            'textStyle': {'fontSize': 14, 'color': '#e2e8f0'}
        },
        'tooltip': {
            'position': 'top',
            'formatter': lambda params: f"{sectors[params.value[1]]}<br/>{factor_labels[params.value[0]]}: {params.value[2]}"
        },
        'grid': {'left': '20%', 'right': '10%', 'top': '10%', 'bottom': '15%'},
        'xAxis': {
            'type': 'category',
            'data': factor_labels,
            'axisLabel': {'color': '#94a3b8', 'fontSize': 11},
            'axisLine': {'lineStyle': {'color': 'rgba(148,163,184,0.3)'}}
        },
        'yAxis': {
            'type': 'category',
            'data': sectors,
            'axisLabel': {'color': '#e2e8f0', 'fontSize': 10, 'width': 80, 'overflow': 'truncate'},
            'axisLine': {'lineStyle': {'color': 'rgba(148,163,184,0.3)'}}
        },
        'visualMap': {
            'min': 0,
            'max': 1,
            'calculable': True,
            'orient': 'horizontal',
            'left': 'center',
            'bottom': '0%',
            'inRange': {
                'color': ['#ef4444', '#f59e0b', '#22c55e']
            },
            'textStyle': {'color': '#94a3b8'}
        },
        'series': [{
            'type': 'heatmap',
            'data': data,
            'label': {'show': False},
            'emphasis': {
                'itemStyle': {'shadowBlur': 10, 'shadowColor': 'rgba(0,0,0,0.5)'}
            }
        }]
    }


def make_ffc_scatter_option(matrix_df: pd.DataFrame, x_factor: str, y_factor: str,
                            title: str, x_desc: str, y_desc: str) -> dict:
    """
    生成FFC双因子散点图配置
    """
    if matrix_df.empty:
        return {}

    series_data = []
    for _, row in matrix_df.iterrows():
        series_data.append({
            'name': row['sector_name'],
            'value': [round(row.get(x_factor, 0), 4), round(row.get(y_factor, 0), 4)]
        })

    return {
        'title': {
            'text': title,
            'subtext': f'X轴: {x_desc} | Y轴: {y_desc}',
            'left': 'center',
            'textStyle': {'fontSize': 14, 'color': '#e2e8f0'},
            'subtextStyle': {'fontSize': 11, 'color': '#94a3b8'}
        },
        'tooltip': {
            'formatter': '{b}: {c[0]}, {c[1]}'
        },
        'xAxis': {
            'name': x_desc,
            'type': 'value',
            'splitLine': {'lineStyle': {'type': 'dashed', 'color': '#334155'}},
            'axisLine': {'lineStyle': {'color': '#64748b'}},
            'axisLabel': {'color': '#94a3b8'}
        },
        'yAxis': {
            'name': y_desc,
            'type': 'value',
            'splitLine': {'lineStyle': {'type': 'dashed', 'color': '#334155'}},
            'axisLine': {'lineStyle': {'color': '#64748b'}},
            'axisLabel': {'color': '#94a3b8'}
        },
        'series': [{
            'type': 'scatter',
            'symbolSize': 18,
            'data': series_data,
            'label': {
                'show': True,
                'formatter': '{b}',
                'fontSize': 11,
                'fontWeight': 'bold',
                'color': '#ffffff',
                'backgroundColor': 'rgba(15, 23, 42, 0.85)',
                'borderColor': '#64748b',
                'borderWidth': 1,
                'borderRadius': 4,
                'padding': [3, 6],
                'position': 'top',
                'distance': 8
            },
            'labelLayout': {'moveOverlap': 'shiftY'},
            'itemStyle': {'color': '#3b82f6'}
        }]
    }

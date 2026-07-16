"""
波动率雷达仪表板页面模块

提供波动率雷达的可视化渲染函数，输出 HTML 字符串供 st.components.v1.html 使用。
不 import streamlit，避免在非 streamlit 环境中报错。

函数:
1. load_vol_data             — 从 vol_cache 读取波动率数据
2. build_signal_lights_html  — 生成信号灯仪表盘 HTML
3. build_iv_comparison_chart — 生成 IV 对比柱状图 ECharts HTML
4. build_iv_ratio_timeline   — 生成 IV_Ratio 30天时序图 ECharts HTML
5. render_volatility_radar  — 主渲染函数，组合所有组件
"""

import math
import json
from typing import Optional

import pandas as pd


# ============================================================
# 内部工具函数
# ============================================================

def _is_valid_num(v):
    """检查数值是否有效（非 None/NaN/非数字）"""
    return isinstance(v, (int, float)) and not math.isnan(v)


def _signal_color(value, normal_max, elevated_max):
    """根据阈值返回信号灯颜色代码

    Args:
        value: 数值
        normal_max: 正常上限（低于此值为绿色）
        elevated_max: 偏高上限（低于此值为黄色，高于为红色）

    Returns:
        颜色代码字符串
    """
    if not _is_valid_num(value):
        return '#94A3B8'  # 中灰，NA（与主仪表板 .signal-legend 一致）
    if value < normal_max:
        return '#16A34A'  # 绿色（与主仪表板 .tag-buy 一致）
    elif value <= elevated_max:
        return '#D97706'  # 琥珀色（与主仪表板 .tag-warn 一致）
    else:
        return '#DC2626'  # 红色（与主仪表板 .tag-sell 一致）


def _echarts_container_html(option_dict, chart_id, height=320):
    """生成包含 ECharts 图表的 HTML 容器

    Args:
        option_dict: ECharts option 字典
        chart_id: 图表 DOM id
        height: 图表高度(px)

    Returns:
        HTML 字符串
    """
    option_json = json.dumps(option_dict, ensure_ascii=False, default=str)
    return (
        f'<div id="{chart_id}" style="width:100%;height:{height}px;"></div>\n'
        f'<script>\n'
        f'var chart_{chart_id} = echarts.init(document.getElementById("{chart_id}"));\n'
        f'chart_{chart_id}.setOption({option_json});\n'
        f'window.addEventListener("resize", function(){{chart_{chart_id}.resize();}});\n'
        f'</script>\n'
    )


# ============================================================
# 函数1: load_vol_data
# ============================================================

def load_vol_data(cache_manager, trade_date=None):
    """从 vol_cache 读取最新波动率数据

    Args:
        cache_manager: 缓存管理器对象，需提供 get_vol_conn() 方法
            返回 sqlite3.Connection（已启用 vol_cache 表）
        trade_date: 指定交易日期（可选），为 None 时自动取最新

    Returns:
        dict: {
            'iv_history': pd.DataFrame,   # iv_ratio_history 最近30天
            'vix_history': pd.DataFrame,  # vix_daily_cache 最近5天
            'trade_date': str or None      # 使用的交易日期
        }
    """
    # 延迟导入，兼容 dashboard/ 和 project_root 两种运行路径
    try:
        from src.volatility_radar.vol_cache import read_vol_table
    except ImportError:
        from volatility_radar.vol_cache import read_vol_table

    iv_history = pd.DataFrame()
    vix_history = pd.DataFrame()
    effective_date = trade_date

    conn = None
    try:
        conn = cache_manager.get_vol_conn()

        # 如果未指定 trade_date，从 iv_ratio_history 取最新日期
        if trade_date is None:
            latest_df = read_vol_table(conn, 'iv_ratio_history')
            if latest_df.empty:
                return {
                    'iv_history': iv_history,
                    'vix_history': vix_history,
                    'trade_date': None,
                }
            effective_date = latest_df['trade_date'].max()
            # 用 sort_values + tail 替代 nlargest（trade_date是字符串类型）
            if len(latest_df) > 30:
                latest_df = latest_df.sort_values('trade_date').tail(30)
            iv_history = latest_df.sort_values('trade_date')
        else:
            iv_history = read_vol_table(conn, 'iv_ratio_history', start_date=trade_date)
            iv_history = iv_history.head(30).sort_values('trade_date')
            effective_date = trade_date

        # 读取 vix_daily_cache 最近5天
        vix_history = read_vol_table(conn, 'vix_daily_cache')
        if not vix_history.empty and len(vix_history) > 10:
            vix_history = vix_history.sort_values('trade_date').tail(10)
        vix_history = vix_history.sort_values(['trade_date', 'symbol'])

    except Exception:
        # 任何异常返回空数据
        return {
            'iv_history': pd.DataFrame(),
            'vix_history': pd.DataFrame(),
            'trade_date': None,
        }
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass

    return {
        'iv_history': iv_history,
        'vix_history': vix_history,
        'trade_date': effective_date,
    }


# ============================================================
# 函数2: build_signal_lights_html
# ============================================================

def build_signal_lights_html(signal_data) -> str:
    """生成信号灯仪表盘的 HTML（用于 st.components.v1.html）

    Args:
        signal_data: dict，包含:
            - iv_ratio: float           # IV比值
            - vxn_vix: float             # VXN/VIX比值
            - term_structure: float      # 期限结构比值
            - cross_market: str          # 跨市场联动状态

    Returns:
        HTML 字符串
    """
    iv_ratio = signal_data.get('iv_ratio')
    vxn_vix = signal_data.get('vxn_vix')
    term_structure = signal_data.get('term_structure')
    cross_market = signal_data.get('cross_market', 'unknown')

    # 计算颜色
    iv_color = _signal_color(iv_ratio, 1.3, 1.5)
    vxn_color = _signal_color(vxn_vix, 1.2, 1.3)
    ts_color = _signal_color(term_structure, 1.0, 1.1)

    # 跨市场联动颜色（与主仪表板信号色一致）
    if cross_market in ('sync', 'independent'):
        cm_color = '#16A34A'
    elif cross_market == 'slight_divergence':
        cm_color = '#D97706'
    else:
        cm_color = '#DC2626'

    # 格式化数值显示
    iv_display = f'{iv_ratio:.2f}' if _is_valid_num(iv_ratio) else 'N/A'
    vxn_display = f'{vxn_vix:.2f}' if _is_valid_num(vxn_vix) else 'N/A'
    ts_display = f'{term_structure:.2f}' if _is_valid_num(term_structure) else 'N/A'
    cm_display = cross_market if cross_market else 'N/A'

    # 跨市场联动中文映射
    cm_label_map = {
        'sync': '同步',
        'independent': '独立',
        'slight_divergence': '轻微背离',
        'severe_divergence': '严重背离',
        'unknown': '未知',
    }
    cm_label = cm_label_map.get(cross_market, str(cross_market))

    html = f'''<div style="
        background: #fff;
        border: 1px solid #e2e8f0;
        border-radius: 12px;
        padding: 20px 24px;
        margin-bottom: 16px;
        box-shadow: 0 1px 4px rgba(0,0,0,.06);
        display: flex;
        flex-wrap: wrap;
        gap: 24px;
        justify-content: center;
        align-items: center;
    ">
        <!-- IV_Ratio 信号灯 -->
        <div style="display:flex;align-items:center;gap:10px;">
            <div style="width:16px;height:16px;border-radius:50%;background:{iv_color};box-shadow:0 0 8px {iv_color};"></div>
            <div>
                <div style="color:#64748B;font-size:12px;font-weight:500;">IV_Ratio</div>
                <div style="color:#1e293b;font-size:18px;font-weight:600;">{iv_display}</div>
            </div>
        </div>

        <!-- 分隔线 -->
        <div style="width:1px;height:40px;background:#e2e8f0;"></div>

        <!-- VXN/VIX 信号灯 -->
        <div style="display:flex;align-items:center;gap:10px;">
            <div style="width:16px;height:16px;border-radius:50%;background:{vxn_color};box-shadow:0 0 8px {vxn_color};"></div>
            <div>
                <div style="color:#64748B;font-size:12px;font-weight:500;">VXN/VIX</div>
                <div style="color:#1e293b;font-size:18px;font-weight:600;">{vxn_display}</div>
            </div>
        </div>

        <!-- 分隔线 -->
        <div style="width:1px;height:40px;background:#e2e8f0;"></div>

        <!-- 期限结构信号灯 -->
        <div style="display:flex;align-items:center;gap:10px;">
            <div style="width:16px;height:16px;border-radius:50%;background:{ts_color};box-shadow:0 0 8px {ts_color};"></div>
            <div>
                <div style="color:#64748B;font-size:12px;font-weight:500;">期限结构</div>
                <div style="color:#1e293b;font-size:18px;font-weight:600;">{ts_display}</div>
            </div>
        </div>

        <!-- 分隔线 -->
        <div style="width:1px;height:40px;background:#e2e8f0;"></div>

        <!-- 跨市场联动信号灯 -->
        <div style="display:flex;align-items:center;gap:10px;">
            <div style="width:16px;height:16px;border-radius:50%;background:{cm_color};box-shadow:0 0 8px {cm_color};"></div>
            <div>
                <div style="color:#64748B;font-size:12px;font-weight:500;">跨市场联动</div>
                <div style="color:#1e293b;font-size:18px;font-weight:600;">{cm_label}</div>
            </div>
        </div>
    </div>'''

    return html


# ============================================================
# 函数3: build_iv_comparison_chart
# ============================================================

def build_iv_comparison_chart(iv_data) -> str:
    """生成 IV 对比柱状图 HTML（ECharts），对比3个ETF的ATM IV + VIX + VXN

    Args:
        iv_data: dict，包含:
            - iv_matrix: list[dict]    # 每个ETF: {etf, atm_put_iv, spot, strike}
            - vix_history: pd.DataFrame # 可选，VIX/VXN数据

    Returns:
        ECharts option JSON 的 HTML 片段
    """
    iv_matrix = iv_data.get('iv_matrix', [])
    vix_history = iv_data.get('vix_history')

    if not iv_matrix:
        return '<div style="color:#64748B;text-align:center;padding:40px;">暂无IV数据</div>'

    # 构建 ETF 数据
    categories = []
    iv_values = []

    for item in iv_matrix:
        etf_name = item.get('etf', 'Unknown')
        atm_iv = item.get('atm_put_iv', 0)
        categories.append(etf_name)
        # 转换为百分比显示
        iv_values.append(round(atm_iv * 100, 2) if _is_valid_num(atm_iv) else 0)

    # 构建 series
    series = [
        {
            'name': 'ATM Put IV',
            'type': 'bar',
            'data': iv_values,
            'itemStyle': {
                'color': '#2563EB',
                'borderRadius': [4, 4, 0, 0],
            },
            'label': {
                'show': True,
                'position': 'top',
                'color': '#1e293b',
                'fontSize': 12,
                'formatter': '{c}%',
            },
            'barMaxWidth': 60,
        }
    ]

    # 如果有 vix_history 数据，加入 VIX/VXN
    if vix_history is not None and not vix_history.empty:
        # 取最新日期的数据
        latest_date = vix_history['trade_date'].max()
        latest_vix = vix_history[vix_history['trade_date'] == latest_date]

        vix_row = latest_vix[latest_vix['symbol'] == 'VIX']
        vxn_row = latest_vix[latest_vix['symbol'] == 'VXN']

        if not vix_row.empty:
            vix_val = float(vix_row.iloc[0]['value'])
            categories.append('VIX')
            iv_values.append(round(vix_val, 2))

        if not vxn_row.empty:
            vxn_val = float(vxn_row.iloc[0]['value'])
            categories.append('VXN')
            iv_values.append(round(vxn_val, 2))

    # 使用颜色数组（ETF蓝与主仪表板一致、VIX绿、VXN琥珀）
    colors = ['#2563EB'] * len(iv_matrix) + ['#16A34A', '#D97706']
    series[0]['data'] = iv_values
    series[0]['itemStyle'] = {
        'borderRadius': [4, 4, 0, 0],
        'color': colors[:len(categories)],
    }

    option = {
        'backgroundColor': 'transparent',
        'title': {
            'text': '隐含波动率(IV)对比',
            'left': 'center',
            'textStyle': {
                'color': '#1e293b',
                'fontSize': 14,
                'fontWeight': 700,
            },
        },
        'tooltip': {
            'trigger': 'axis',
            'axisPointer': {'type': 'shadow'},
            'formatter': '{b}: {c}%',
        },
        'grid': {
            'left': '8%',
            'right': '5%',
            'bottom': '8%',
            'top': '15%',
            'containLabel': True,
        },
        'xAxis': {
            'type': 'category',
            'data': categories,
            'axisLabel': {
                'color': '#475569',
                'fontSize': 13,
                'fontWeight': 500,
            },
            'axisLine': {'lineStyle': {'color': '#e2e8f0'}},
        },
        'yAxis': {
            'type': 'value',
            'name': 'IV (%)',
            'nameTextStyle': {'color': '#64748B', 'fontSize': 12},
            'axisLabel': {
                'color': '#64748B',
                'formatter': '{value}%',
            },
            'splitLine': {'lineStyle': {'color': '#f1f5f9'}},
            'axisLine': {'lineStyle': {'color': '#e2e8f0'}},
        },
        'series': series,
    }

    return _echarts_container_html(option, 'iv_comparison_chart', height=320)


def _get_bar_color(params, total):
    """ECharts 系列颜色回调（保留接口，实际用数组替代）"""
    idx = params.get('dataIndex', 0)
    if idx < total - 2:
        return '#3B82F6'
    elif idx == total - 2:
        return '#10B981'
    else:
        return '#F59E0B'


# ============================================================
# 函数4: build_iv_ratio_timeline
# ============================================================

def build_iv_ratio_timeline(iv_history_df) -> str:
    """生成 IV_Ratio 30天时序图 HTML（ECharts line chart）

    Args:
        iv_history_df: pd.DataFrame，列: trade_date, iv_ratio

    Returns:
        ECharts line chart HTML
    """
    if iv_history_df is None or iv_history_df.empty:
        return '<div style="color:#64748B;text-align:center;padding:40px;">暂无IV_Ratio历史数据</div>'

    # 确保有需要的列
    if 'trade_date' not in iv_history_df.columns or 'iv_ratio' not in iv_history_df.columns:
        return '<div style="color:#64748B;text-align:center;padding:40px;">数据格式不正确</div>'

    df = iv_history_df.sort_values('trade_date').copy()
    dates = df['trade_date'].tolist()
    values = df['iv_ratio'].tolist()

    # 格式化日期显示
    display_dates = []
    for d in dates:
        s = str(d)
        if len(s) == 8:
            display_dates.append(f'{s[:4]}-{s[4:6]}-{s[6:8]}')
        else:
            display_dates.append(s)

    option = {
        'backgroundColor': 'transparent',
        'title': {
            'text': 'IV_Ratio 30日走势',
            'left': 'center',
            'textStyle': {
                'color': '#1e293b',
                'fontSize': 14,
                'fontWeight': 700,
            },
        },
        'tooltip': {
            'trigger': 'axis',
            'formatter': '日期: {b}<br/>IV_Ratio: {c}',
        },
        'grid': {
            'left': '8%',
            'right': '5%',
            'bottom': '8%',
            'top': '15%',
            'containLabel': True,
        },
        'xAxis': {
            'type': 'category',
            'data': display_dates,
            'axisLabel': {
                'color': '#475569',
                'fontSize': 11,
                'rotate': 45,
            },
            'axisLine': {'lineStyle': {'color': '#e2e8f0'}},
        },
        'yAxis': {
            'type': 'value',
            'name': 'IV_Ratio',
            'nameTextStyle': {'color': '#64748B', 'fontSize': 12},
            'axisLabel': {'color': '#64748B'},
            'splitLine': {'lineStyle': {'color': '#f1f5f9'}},
            'axisLine': {'lineStyle': {'color': '#e2e8f0'}},
        },
        'series': [
            {
                'name': 'IV_Ratio',
                'type': 'line',
                'data': values,
                'smooth': True,
                'symbol': 'circle',
                'symbolSize': 6,
                'lineStyle': {
                    'color': '#7C3AED',
                    'width': 2.5,
                },
                'itemStyle': {
                    'color': '#7C3AED',
                },
                'areaStyle': {
                    'color': {
                        'type': 'linear',
                        'x': 0, 'y': 0, 'x2': 0, 'y2': 1,
                        'colorStops': [
                            {'offset': 0, 'color': 'rgba(124,58,237,0.15)'},
                            {'offset': 1, 'color': 'rgba(124,58,237,0.01)'},
                        ],
                    },
                },
                'markLine': {
                    'silent': True,
                    'data': [
                        {
                            'yAxis': 1.3,
                            'lineStyle': {'color': '#D97706', 'type': 'dashed', 'width': 1},
                            'label': {
                                'show': True,
                                'formatter': '偏高 1.3',
                                'color': '#D97706',
                                'fontSize': 11,
                            },
                        },
                        {
                            'yAxis': 1.5,
                            'lineStyle': {'color': '#DC2626', 'type': 'dashed', 'width': 1},
                            'label': {
                                'show': True,
                                'formatter': '极端 1.5',
                                'color': '#DC2626',
                                'fontSize': 11,
                            },
                        },
                    ],
                },
            },
        ],
    }

    return _echarts_container_html(option, 'iv_ratio_timeline', height=320)


# ============================================================
# 函数5: render_volatility_radar
# ============================================================

def render_volatility_radar(cache_manager, trade_date=None) -> dict:
    """主渲染函数，组合所有组件

    Args:
        cache_manager: 缓存管理器对象，需提供 get_vol_conn() 方法
        trade_date: 指定交易日期（可选）

    Returns:
        dict: {
            'section_html': str,   # 完整的 HTML 片段
            'data': dict,          # 原始数据
        }
    """
    # 1. 加载数据
    vol_data = load_vol_data(cache_manager, trade_date)
    iv_history = vol_data['iv_history']
    vix_history = vol_data['vix_history']
    effective_date = vol_data['trade_date']

    # 2. 计算信号灯数据
    signal_data = {
        'iv_ratio': None,
        'vxn_vix': None,
        'term_structure': None,
        'cross_market': 'unknown',
    }

    if not iv_history.empty:
        latest_iv = iv_history.iloc[-1]
        signal_data['iv_ratio'] = latest_iv.get('iv_ratio')

    if not vix_history.empty:
        latest_date = vix_history['trade_date'].max()
        latest_vix_df = vix_history[vix_history['trade_date'] == latest_date]
        vix_row = latest_vix_df[latest_vix_df['symbol'] == 'VIX']
        vxn_row = latest_vix_df[latest_vix_df['symbol'] == 'VXN']

        if not vix_row.empty and not vxn_row.empty:
            vix_val = float(vix_row.iloc[0]['value'])
            vxn_val = float(vxn_row.iloc[0]['value'])
            if vix_val > 0:
                signal_data['vxn_vix'] = vxn_val / vix_val

    # 3. 构建 IV 对比数据
    iv_data = {'iv_matrix': [], 'vix_history': vix_history}

    if not iv_history.empty:
        latest_iv = iv_history.iloc[-1]
        # 从历史数据构建 iv_matrix
        etf_names = ['科创50', '沪深300', '50ETF']
        iv_cols = ['iv_kechuang', 'iv_hs300', 'iv_50etf']
        for etf_name, iv_col in zip(etf_names, iv_cols):
            iv_val = latest_iv.get(iv_col)
            if _is_valid_num(iv_val):
                iv_data['iv_matrix'].append({
                    'etf': etf_name,
                    'atm_put_iv': iv_val,
                    'spot': 0,
                    'strike': 0,
                })

    # 4. 渲染 HTML
    signal_html = build_signal_lights_html(signal_data)
    comparison_html = build_iv_comparison_chart(iv_data)
    timeline_html = build_iv_ratio_timeline(iv_history)

    section_html = f'''<div style="font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;">
        <div style="
            background: #fff;
            border: 1px solid #e2e8f0;
            border-radius: 12px;
            padding: 20px 24px;
            margin-bottom: 16px;
            box-shadow: 0 1px 4px rgba(0,0,0,.06);
        ">
            <h2 style="
                color: #1e293b;
                font-size: 14px;
                font-weight: 700;
                margin: 0 0 16px 0;
                padding-bottom: 12px;
                border-bottom: 1px solid #e2e8f0;
                display: flex;
                align-items: center;
                gap: 8px;
            ">
                <span style="display:inline-block;width:3px;height:15px;background:#2563eb;border-radius:2px;flex-shrink:0;"></span>
                波动率雷达
                <span style="color:#64748B;font-size:12px;font-weight:400;margin-left:4px;">
                    {effective_date or '暂无数据'}
                </span>
            </h2>

            <!-- 信号灯仪表盘 -->
            {signal_html}

            <!-- IV 对比柱状图 -->
            <div style="
                background: #f8fafc;
                border-radius: 10px;
                padding: 16px;
                margin-bottom: 16px;
            ">
                {comparison_html}
            </div>

            <!-- IV_Ratio 时序图 -->
            <div style="
                background: #f8fafc;
                border-radius: 10px;
                padding: 16px;
            ">
                {timeline_html}
            </div>
        </div>

        <!-- ECharts CDN -->
        <script src="https://cdn.jsdelivr.net/npm/echarts@5.5.0/dist/echarts.min.js"></script>
    </div>'''

    return {
        'section_html': section_html,
        'data': {
            'iv_history': iv_history,
            'vix_history': vix_history,
            'signal_data': signal_data,
            'trade_date': effective_date,
        },
    }

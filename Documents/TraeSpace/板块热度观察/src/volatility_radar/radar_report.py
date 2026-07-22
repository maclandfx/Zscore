"""
报告输出层 (radar_report.py)

职责:
  - generate_signal_lights: 生成信号灯仪表盘字符串
  - generate_report:        生成完整 Markdown 日报

信号灯规则:
  - IV_Ratio:   <1.3 绿, 1.3-1.5 黄, >1.5 红
  - VXN/VIX:    <1.2 绿, 1.2-1.3 黄, >1.3 红
  - 期限结构:    <1.0 绿, 1.0-1.1 黄, >1.1 红
  - 跨市场联动:  sync/independent 绿, slight_divergence 黄, 其他 红
"""

import math
from typing import Dict, List, Optional


# ---------------------------------------------------------------------------
# 函数1: generate_signal_lights
# ---------------------------------------------------------------------------
def _is_valid_num(v):
    """检查数值是否有效（非None/NaN/非数字）"""
    return isinstance(v, (int, float)) and not math.isnan(v)


def generate_signal_lights(data: dict) -> str:
    """
    生成信号灯仪表盘字符串。

    data 包含: iv_ratio, vxn_vix, term_structure, cross_market

    Returns:
        用 '  |  ' 连接的信号灯字符串, 例如:
        '🟢 IV_Ratio: 1.12  |  🟡 VXN/VIX: 1.28  |  🟢 期限结构: 0.95  |  🟢 跨市场: sync'
    """
    parts = []

    # --- IV_Ratio ---
    iv_ratio = data.get('iv_ratio', 0)
    if _is_valid_num(iv_ratio):
        if iv_ratio < 1.3:
            light = '🟢'
        elif iv_ratio <= 1.5:
            light = '🟡'
        else:
            light = '🔴'
        parts.append(f"{light} IV_Ratio: {iv_ratio:.2f}")
    else:
        parts.append("⚪ IV_Ratio: N/A")

    # --- VXN/VIX ---
    vxn_vix = data.get('vxn_vix', 0)
    if _is_valid_num(vxn_vix):
        if vxn_vix < 1.2:
            light = '🟢'
        elif vxn_vix <= 1.3:
            light = '🟡'
        else:
            light = '🔴'
        parts.append(f"{light} VXN/VIX: {vxn_vix:.2f}")
    else:
        parts.append("⚪ VXN/VIX: N/A")

    # --- 期限结构 ---
    ts = data.get('term_structure', 0)
    if _is_valid_num(ts):
        if ts < 1.0:
            light = '🟢'
        elif ts <= 1.1:
            light = '🟡'
        else:
            light = '🔴'
        parts.append(f"{light} 期限结构: {ts:.2f}")
    else:
        parts.append("⚪ 期限结构: N/A")

    # --- 跨市场联动 ---
    cm = data.get('cross_market', 'unknown')
    if cm in ('sync', 'independent'):
        light = '🟢'
    elif cm == 'slight_divergence':
        light = '🟡'
    else:
        light = '🔴'

    # 当 cross_market='sync' 但缺少验证历史时标注(待验证)
    verified = data.get('_cross_market_verified')
    pending_suffix = ''
    if cm == 'sync' and verified is False:
        pending_suffix = '(待验证)'

    parts.append(f"{light} 跨市场: {cm}{pending_suffix}")

    return '  |  '.join(parts)


# ---------------------------------------------------------------------------
# 函数2: generate_report
# ---------------------------------------------------------------------------
def _format_iv_matrix(iv_matrix: List[Dict]) -> str:
    """生成 A股波动率矩阵表格"""
    if not iv_matrix:
        return "| ETF | ATM Put IV | 合约月份 | T(天) | 现货价 | 行权价 | 数据质量 |\n|---|---|---|---|---|---|---|\n| _暂无数据_ | | | | | | |"

    lines = [
        "| ETF | ATM Put IV | 合约月份 | T(天) | 现货价 | 行权价 | 数据质量 |",
        "|---|---|---|---|---|---|---|",
    ]
    for row in iv_matrix:
        etf = row.get('etf', 'N/A')
        iv = row.get('atm_put_iv', 0)
        iv_str = f"{iv:.2%}" if isinstance(iv, (int, float)) else str(iv)
        month = row.get('contract_month', 'N/A')
        t_days = row.get('t_days', 'N/A')
        spot = row.get('spot', 'N/A')
        spot_str = f"{spot:.4f}" if isinstance(spot, (int, float)) else str(spot)
        strike = row.get('strike', 'N/A')
        strike_str = f"{strike:.4f}" if isinstance(strike, (int, float)) else str(strike)
        quality = row.get('quality', 'N/A')
        lines.append(f"| {etf} | {iv_str} | {month} | {t_days} | {spot_str} | {strike_str} | {quality} |")

    return '\n'.join(lines)


def _format_comparison_table(iv_ratio: float, vix: float, vxn: float) -> str:
    """生成 IV_Ratio 与美股对比表格 (含除零保护 + NaN保护 + 零值保护)"""
    iv_str = f"{iv_ratio:.2f}" if _is_valid_num(iv_ratio) else "N/A"
    # vix=0 视为无效值，显示 N/A
    vix_str = f"{vix:.2f}" if (_is_valid_num(vix) and abs(vix) > 1e-10) else "N/A"
    vxn_str = f"{vxn:.2f}" if (_is_valid_num(vxn) and abs(vxn) > 1e-10) else "N/A"

    us_str = "N/A"
    ratio_str = "N/A"
    us_ratio = None

    if _is_valid_num(vix) and abs(vix) > 1e-10:
        if _is_valid_num(vxn):
            us_ratio = vxn / vix
            us_str = f"{us_ratio:.2f}"
        else:
            us_str = "N/A (VXN缺失)"

    if us_ratio is not None and _is_valid_num(iv_ratio) and abs(us_ratio) > 1e-10:
        ratio_str = f"{iv_ratio / us_ratio:.2f}"

    lines = [
        "| 指标 | A股 | 美股 | 比值 |",
        "|---|---|---|---|",
        f"| IV_Ratio / VXN_VIX | {iv_str} | {us_str} | {ratio_str} |",
        f"| 科创50IV / VIX | — | VIX={vix_str} | — |",
        f"| VXN | — | {vxn_str} | — |",
    ]
    return '\n'.join(lines)


def _format_divergence_signals(signals: List[Dict]) -> str:
    """格式化背离信号"""
    if not signals:
        return "**检测到背离信号**: 无"

    lines = ["**检测到背离信号**:"]
    for sig in signals:
        sig_type = sig.get('type', 'unknown')
        desc = sig.get('desc', '')
        days = sig.get('days', 0)
        lines.append(f"- [{sig_type}] {desc} (持续{days}天)")
    return '\n'.join(lines)


def _format_freshness(freshness: List[Dict]) -> str:
    """格式化数据新鲜度"""
    if not freshness:
        return "| 数据表 | 最新日期 | 状态 |\n|---|---|---|\n| _暂无数据_ | | |"

    lines = [
        "| 数据表 | 最新日期 | 状态 |",
        "|---|---|---|",
    ]
    for item in freshness:
        table = item.get('table', 'N/A')
        latest = item.get('latest_date', 'N/A')
        status = item.get('status', 'N/A')
        # 状态 emoji 映射
        if status == 'green':
            status_display = f"🟢 {status}"
        elif status == 'yellow':
            status_display = f"🟡 {status}"
        elif status == 'red':
            status_display = f"🔴 {status}"
        else:
            status_display = status
        lines.append(f"| {table} | {latest} | {status_display} |")

    return '\n'.join(lines)


def generate_report(data: dict) -> str:
    """
    生成完整 Markdown 日报。

    data 包含:
        trade_date:          交易日 (str)
        signal_lights:       信号灯字符串 (str)
        iv_matrix:           A股波动率矩阵 (list[dict])
        iv_ratio:            IV_Ratio 值 (float)
        vix:                 VIX 值 (float)
        vxn:                 VXN 值 (float)
        assessment:          总评文字 (str)
        divergence_signals:  背离信号列表 (list[dict])
        lag_analysis:        滞后相关分析结果 (dict)
        freshness:           数据新鲜度列表 (list[dict])

    Returns:
        Markdown 格式的完整报告字符串
    """
    trade_date = data.get('trade_date', 'N/A')
    signal_lights = data.get('signal_lights', '')
    iv_matrix = data.get('iv_matrix', [])
    iv_ratio = data.get('iv_ratio', 0)
    vix = data.get('vix', 0)
    vxn = data.get('vxn', 0)
    assessment = data.get('assessment', '暂无评估')
    divergence_signals = data.get('divergence_signals', [])
    lag_analysis = data.get('lag_analysis', {})
    freshness = data.get('freshness', [])

    # 滞后分析信息
    lag_direction = lag_analysis.get('direction', 'N/A')
    peak_corr = lag_analysis.get('peak_corr', 'N/A')
    if isinstance(peak_corr, (int, float)):
        peak_corr_str = f"{peak_corr:.2f}"
    else:
        peak_corr_str = str(peak_corr)

    # 组装报告
    sections = []

    # 标题
    sections.append(f"# 全球波动率雷达日报 — {trade_date}\n")

    # 信号灯
    sections.append(f"## 信号灯\n\n{signal_lights}\n")

    # 总评与操作提示
    sections.append(
        f"## 总评与操作提示\n\n"
        f"{assessment}\n\n"
        f"**跨市场联动**: {lag_direction} (相关系数: {peak_corr_str})\n\n"
        f"{_format_divergence_signals(divergence_signals)}\n"
    )

    # A股波动率矩阵
    sections.append(f"## A股波动率矩阵\n\n{_format_iv_matrix(iv_matrix)}\n")

    # IV_Ratio 与美股对比
    sections.append(
        f"## IV_Ratio 与美股对比\n\n{_format_comparison_table(iv_ratio, vix, vxn)}\n"
    )

    # 数据新鲜度
    sections.append(f"## 数据新鲜度\n\n{_format_freshness(freshness)}\n")

    return '\n'.join(sections)

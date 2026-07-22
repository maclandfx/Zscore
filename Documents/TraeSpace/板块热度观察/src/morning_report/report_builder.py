"""Markdown报告组装模块"""

import sys
import base64
from pathlib import Path
from datetime import datetime
from typing import Dict, List, Optional
from loguru import logger
import pandas as pd

project_root = Path(__file__).parent.parent.parent.absolute()
src_path = project_root / 'src'
if str(src_path) not in sys.path:
    sys.path.insert(0, str(src_path))

from utils import load_config


class ReportBuilder:
    """Markdown报告构建器"""

    def __init__(self, config: dict = None, output_dir: Path = None):
        self.config = config or load_config()
        self.output_dir = output_dir or (project_root / 'output' / 'reports')
        self.output_dir.mkdir(parents=True, exist_ok=True)

    def build(self, health: dict, signals: dict, flow: dict,
              cross: dict, chart_paths: List[str], target_date: str = None) -> str:
        """组装完整报告并写入文件"""
        if target_date is None:
            target_date = datetime.now().strftime('%Y%m%d')

        lines = []
        lines.append(f"# 每日早盘报告 ({target_date})")
        lines.append(f"\n> 生成时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
        lines.append(f"> 数据日期: {target_date}\n")

        # 整体状态提示
        overall = health.get('overall_status', 'unknown')
        if overall == 'critical':
            lines.append("⚠️ **系统状态: 严重异常** - 数据严重滞后，建议先修复数据再参考下方分析\n")
        elif overall == 'warning':
            lines.append("⚠️ **系统状态: 警告** - 部分数据滞后，分析结果可能受影响\n")
        else:
            lines.append("✅ **系统状态: 健康**\n")

        # 第一部分：系统健康检查
        lines.extend(self._build_part_a(health))

        # 第二部分：交易决策分析
        if signals.get('has_data'):
            lines.extend(self._build_part_b(signals, flow, cross, chart_paths))
        else:
            lines.append("\n---\n\n## 第二部分：交易决策分析\n\n> ⚠️ Z-Score数据不可用，跳过交易分析。常见原因：1）daily_update.py未执行或执行失败；2）Z-Score计算依赖的benchmark数据缺失；3）非交易日无新数据。请先检查第一部分中的健康状态，确认数据更新正常后再试。\n")

        # 写入文件
        content = '\n'.join(lines)
        report_path = self.output_dir / f'{target_date}_morning_report.md'
        with open(report_path, 'w', encoding='utf-8') as f:
            f.write(content)

        logger.info(f"报告已生成: {report_path}")
        return str(report_path)

    def _build_part_a(self, health: dict) -> List[str]:
        """构建第一部分：系统健康检查"""
        lines = []
        lines.append("\n---\n\n## 第一部分：系统健康检查\n")

        # A1: 数据新鲜度
        lines.append("### A1 数据新鲜度\n")
        lines.append(f"| 数据表 | 最新日期 | 目标日期 | 状态 | 记录数 |")
        lines.append(f"|--------|---------|---------|------|--------|")
        for item in health.get('freshness', []):
            status_icon = {'green': '✅', 'yellow': '⚠️', 'red': '🔴'}.get(item['status'], '?')
            table_cn = item.get('table_cn', item['table'])
            lines.append(f"| {table_cn} | {item['latest_date'] or 'N/A'} | {item['target_date']} | {status_icon} | {item['record_count']:,} |")
        lines.append("")

        # A2: 任务状态
        task = health.get('task_status', {})
        task_status_map = {'success': '✅ 成功', 'warning': '⚠️ 警告', 'error': '🔴 异常', 'unknown': '❓ 未知'}
        task_status_display = task_status_map.get(task.get('status', 'unknown'), task.get('status', 'unknown'))
        lines.append("### A2 定时任务状态\n")
        lines.append(f"- 状态: {task_status_display}")
        lines.append(f"- 消息: {task.get('message', 'N/A')}\n")

        # A3: Z-Score质量
        lines.append("### A3 Z-Score数据质量\n")
        quality = health.get('zscore_quality', {})
        if 'note' in quality or 'error' in quality:
            lines.append(f"> {quality.get('note', quality.get('error', ''))}\n")
        else:
            lines.append("| 维度 | 可用率 | 状态 |")
            lines.append("|------|--------|------|")
            for dim, info in quality.items():
                if isinstance(info, dict):
                    rate = info.get('available_rate', 0)
                    status = info.get('status', 'unknown')
                    icon = {'green': '✅', 'yellow': '⚠️', 'red': '❌'}.get(status, '?')
                    lines.append(f"| {dim} | {rate:.1%} | {icon} |")
            lines.append("")

        # A4: 异常汇总
        lines.append("### A4 异常与根因汇总\n")
        anomalies = health.get('anomalies', [])
        if not anomalies:
            lines.append("✅ 未发现异常\n")
        else:
            for a in anomalies:
                icon = {'high': '🔴', 'medium': '⚠️', 'low': '💡'}.get(a['severity'], '?')
                lines.append(f"{icon} **{a['description']}** (严重程度: {a['severity']})")
                lines.append(f"- 根因: {a['root_cause']}")
                lines.append(f"- 建议: {a['fix']}\n")

        return lines

    def _build_part_b(self, signals: dict, flow: dict, cross: dict, chart_paths: List[str]) -> List[str]:
        """构建第二部分：交易决策分析"""
        lines = []
        lines.append("\n---\n\n## 第二部分：交易决策分析\n")

        # B1: 市场全景
        ov = signals.get('market_overview', {})
        lines.append("### B1 市场全景\n")
        lines.append(f"> {ov.get('summary', 'N/A')}\n")
        lines.append(f"- Z-Score均值: {ov.get('mean_z', 'N/A'):.2f}")
        lines.append(f"- Z-Score中位数: {ov.get('median_z', 'N/A'):.2f}")
        lines.append(f"- 超买板块: {ov.get('overheat_count', 0)}个")
        lines.append(f"- 超卖板块: {ov.get('oversold_count', 0)}个")
        lines.append(f"- 宏观市场周期: {ov.get('regime', 'N/A')}\n")

        # B2: Z-Score排行榜
        lines.append("### B2 Z-Score排行榜\n")
        ranking = signals.get('zscore_ranking')
        if isinstance(ranking, pd.DataFrame) and not ranking.empty:
            lines.append(ranking.head(15).to_markdown(index=False))
            lines.append("")

        # 插入图表（base64内嵌）
        for p in chart_paths:
            if 'zscore_bar' in p:
                lines.append(self._embed_image(p, "Z-Score排名"))

        # B3: ETF信号
        etf = signals.get('etf_signals', {})
        lines.append("### B3 ETF信号面板\n")
        counts = etf.get('signal_counts', {})
        if counts:
            lines.append("| 信号 | 数量 |")
            lines.append("|------|------|")
            for sig, cnt in sorted(counts.items(), key=lambda x: -x[1]):
                emoji = {'进场': '🟢', '加仓': '🟢', '持有': '🔵', '减仓': '🔴',
                         '出场': '🔴', '关注': '🟡', '观望': '⚪'}.get(sig, '')
                lines.append(f"| {emoji} {sig} | {cnt} |")
            lines.append("")

        entry = etf.get('entry_top5', [])
        if entry:
            lines.append("**进场/加仓 TOP5:**\n")
            lines.append("| 板块 | Z-Score | 仓位 | ETF | 理由 |")
            lines.append("|------|---------|------|-----|------|")
            for e in entry:
                lines.append(f"| {e['sector']} | {e['z_composite']} | {e['position']} | {e['etf']} | {e['reason']} |")
            lines.append("")

        # B4: 资金流轮动
        if flow.get('has_data'):
            lines.append("### B4 资金流轮动预测\n")

            accel = flow.get('inflow_accel')
            if isinstance(accel, pd.DataFrame) and not accel.empty:
                lines.append("**资金流入加速 TOP5:**\n")
                lines.append(accel.to_markdown(index=False))
                lines.append("")

            conv = flow.get('outflow_converge')
            if isinstance(conv, pd.DataFrame) and not conv.empty:
                lines.append("**资金流出收敛 TOP5:**\n")
                lines.append(conv.to_markdown(index=False))
                lines.append("")

            lines.append(f"**资金迁移方向:** {flow.get('migration', 'N/A')}\n")

            cross_sig = flow.get('cross_signals')
            if isinstance(cross_sig, pd.DataFrame) and not cross_sig.empty:
                lines.append("**资金面+Z-Score交叉信号:**\n")
                lines.append(cross_sig.to_markdown(index=False))
                lines.append("")

            for p in chart_paths:
                if 'flow_trend' in p:
                    lines.append(self._embed_image(p, "资金流向趋势"))

        # B5: 交叉验证
        lines.append("### B5 多体系交叉验证\n")
        matrix = cross.get('matrix')
        if isinstance(matrix, pd.DataFrame) and not matrix.empty:
            # 简化输出
            lines.append(matrix[['维度', '结果']].to_markdown(index=False))
            lines.append("")
        else:
            lines.append("> 交叉验证数据暂不可用\n")

        # B6: 操作建议
        lines.append("### B6 操作建议与逻辑路径\n")
        lines.append(self._build_recommendations(signals, flow, cross))

        # 插入热力图（base64内嵌）
        for p in chart_paths:
            if 'heatmap' in p:
                lines.append(self._embed_image(p, "Z-Score热力图"))

        return lines

    def _embed_image(self, img_path: str, alt_text: str) -> str:
        """将图片转为base64内嵌到Markdown中"""
        try:
            p = Path(img_path)
            if not p.exists():
                # 尝试在output_dir下查找
                p = self.output_dir / p.name
            if p.exists():
                data = p.read_bytes()
                b64 = base64.b64encode(data).decode('ascii')
                return f"![{alt_text}](data:image/png;base64,{b64})\n"
            else:
                logger.warning(f"图片不存在: {img_path}")
                return f"![{alt_text}]({Path(img_path).name})\n"
        except Exception as e:
            logger.warning(f"图片嵌入失败: {e}")
            return f"![{alt_text}]({Path(img_path).name})\n"

    def _build_recommendations(self, signals: dict, flow: dict, cross: dict) -> str:
        """构建操作建议（简化版）"""
        lines = []
        ov = signals.get('market_overview', {})
        mean_z = ov.get('mean_z', 0)

        lines.append("#### 综合判断\n")
        if mean_z > 1.0:
            lines.append("市场整体偏强，关注强势板块的加仓机会，同时警惕超买板块的回调风险。\n")
        elif mean_z < -1.0:
            lines.append("市场整体偏弱，以防御为主，可关注超跌板块的左侧布局机会。\n")
        else:
            lines.append("市场处于震荡格局，建议控制仓位，等待明确方向信号。\n")

        # 风险提示
        lines.append("#### ⚠️ 风险提示\n")
        lines.append("1. 本报告基于历史数据计算，不构成投资建议。")
        lines.append("2. 数据新鲜度问题可能影响信号准确度，请优先参考第一部分（系统健康检查）的结果。")
        lines.append("3. 外部验证数据（北向/融资/涨停）不可用时，信号置信度会相应降低。\n")

        return '\n'.join(lines)

"""
推送格式化器

功能：
1. 晨报格式化（08:00 无条件推送）
2. 事件快报格式化（信号变化时推送）
3. 周末复盘格式化（周日推送）

输出：Markdown格式，适配Telegram推送
"""

from datetime import datetime
from typing import Dict, List, Optional
import pandas as pd


class ReportFormatter:
    """报告格式化器"""

    # 信号等级到emoji的映射
    SIGNAL_EMOJI = {
        '超买': '🔥', '加仓': '📈', '进场': '🟢',
        '持有': '⚪', '关注': '🟡', '观望': '⚪',
        '减仓': '🔴', '出场': '❌',
    }

    @staticmethod
    def format_morning_digest(
        portfolio_summary: Dict,
        signals_df: Optional[pd.DataFrame],
        actions: List[Dict],
        market_data: Dict,
        trade_date: str,
    ) -> str:
        """格式化晨报

        Args:
            portfolio_summary: PortfolioManager._get_summary() 输出
            signals_df: 当日信号DataFrame
            actions: PortfolioManager.run() 输出的actions
            market_data: 市场数据，含 ffc_top3, flow_top3, overnight_signals
            trade_date: YYYYMMDD
        """
        dt = _parse_date(trade_date)
        date_str = dt.strftime('%Y-%m-%d') if dt else trade_date
        weekday = _weekday_cn(dt) if dt else ''

        lines = [
            f"📊 智能晨报 | {date_str} 周{weekday}",
            "",
            "━" * 20,
            "",
        ]

        # 持仓摘要
        lines.extend(_format_portfolio_summary(portfolio_summary))
        lines.append("")

        # 今日操作计划
        lines.extend(_format_action_plan(actions, portfolio_summary.get('holdings', [])))
        lines.append("")

        # 市场全景
        lines.extend(_format_market_overview(market_data, signals_df))
        lines.append("")

        # 免责声明
        lines.append("━" * 20)
        lines.append("⚠️ 模拟组合，仅供研究参考，不构成投资建议")

        return "\n".join(lines)

    @staticmethod
    def format_event_alert(
        events: List[str],
        actions: List[Dict],
        portfolio_summary: Dict,
        trade_date: str,
    ) -> str:
        """格式化事件快报

        Args:
            events: PortfolioManager.run() 输出的event_messages
            actions: 具体操作列表
            portfolio_summary: 组合摘要
            trade_date: YYYYMMDD
        """
        if not events and not actions:
            return ""

        dt = _parse_date(trade_date)
        date_str = dt.strftime('%Y-%m-%d') if dt else trade_date
        weekday = _weekday_cn(dt) if dt else ''

        lines = [
            f"⚡ 信号变化快报 | {date_str} 周{weekday}",
            "",
            "━" * 20,
            "",
        ]

        # 信号变化事件
        if events:
            lines.append("【信号变化】")
            for msg in events:
                lines.append(f"• {msg}")
            lines.append("")

        # 具体操作
        if actions:
            lines.append("【已执行操作】")
            for act in actions:
                emoji = '🟢' if act.get('action') in ('buy', 'add') else '🔴' if act.get('action') in ('sell', 'liquidate') else '⚪'
                name = act.get('name', act.get('ts_code', 'Unknown'))
                action_cn = _action_cn(act.get('action', ''))
                qty = act.get('quantity', 0)
                price = act.get('price', 0)
                reason = act.get('reason', '')
                line = f"{emoji} {name} {action_cn} {qty}股 @ ¥{price:.2f}"
                if reason:
                    line += f" ({reason})"
                lines.append(f"• {line}")
            lines.append("")

        # 持仓快照
        lines.extend(_format_portfolio_summary(portfolio_summary, compact=True))

        lines.append("")
        lines.append("━" * 20)
        lines.append("⚠️ 模拟组合，仅供研究参考")

        return "\n".join(lines)

    @staticmethod
    def format_weekly_review(
        accuracy_report: Dict,
        portfolio_summary: Dict,
        weekly_actions: List[Dict],
        trade_date: str,
    ) -> str:
        """格式化周末复盘

        Args:
            accuracy_report: SignalTracker.get_accuracy_report() 输出
            portfolio_summary: 当前组合摘要
            weekly_actions: 本周所有操作
            trade_date: YYYYMMDD
        """
        dt = _parse_date(trade_date)
        date_str = dt.strftime('%Y-%m-%d') if dt else trade_date
        week_num = dt.isocalendar()[1] if dt else ''

        lines = [
            f"📈 周末复盘 | 第{week_num}周 ({date_str})",
            "",
            "━" * 20,
            "",
        ]

        # 组合表现
        lines.append("【组合表现】")
        total = portfolio_summary.get('total_asset', 0)
        cash = portfolio_summary.get('cash', 0)
        init = portfolio_summary.get('initial_capital', 500000)
        ret_pct = portfolio_summary.get('return_pct', 0)
        emoji = '🟢' if ret_pct >= 0 else '🔴'
        lines.append(f"{emoji} 总资产: ¥{total:,.0f} | 现金: ¥{cash:,.0f}")
        lines.append(f"📊 累计收益: {ret_pct:+.2f}% (本金¥{init:,.0f})")
        lines.append(f"📦 当前持仓: {portfolio_summary.get('num_holdings', 0)} 只")
        lines.append("")

        # 本周操作回顾
        if weekly_actions:
            lines.append("【本周操作】")
            for act in weekly_actions:
                name = act.get('name', act.get('ts_code', 'Unknown'))
                action_cn = _action_cn(act.get('action', ''))
                lines.append(f"• {act.get('trade_date', '')} {name} {action_cn}")
            lines.append("")
        else:
            lines.append("【本周操作】")
            lines.append("• 无操作")
            lines.append("")

        # 信号准确率
        lines.append("【信号准确率】")
        total_sig = accuracy_report.get('total_signals', 0)
        if total_sig > 0:
            acc_5d = accuracy_report.get('accuracy_5d_pct', 0)
            acc_10d = accuracy_report.get('accuracy_10d_pct', 0)
            ret_5d = accuracy_report.get('avg_return_5d_pct', 0)
            ret_10d = accuracy_report.get('avg_return_10d_pct', 0)
            eval_5d = accuracy_report.get('evaluated_5d', 0)
            eval_10d = accuracy_report.get('evaluated_10d', 0)

            lines.append(f"📌 总信号数: {total_sig} 条")
            lines.append(f"• 5日准确率: {acc_5d:.1f}% (样本{eval_5d}) | 平均收益: {ret_5d:+.2f}%")
            lines.append(f"• 10日准确率: {acc_10d:.1f}% (样本{eval_10d}) | 平均收益: {ret_10d:+.2f}%")
            lines.append("")

            # 按信号类型细分
            by_type = accuracy_report.get('by_signal_type', [])
            if by_type:
                lines.append("【分信号类型统计】")
                for item in by_type:
                    sig = item['signal_type']
                    cnt = item['count']
                    a5 = item.get('accuracy_5d')
                    a10 = item.get('accuracy_10d')
                    parts = [f"• {sig}: 共{cnt}条"]
                    if a5 is not None:
                        parts.append(f"5日{a5:.0f}%")
                    if a10 is not None:
                        parts.append(f"10日{a10:.0f}%")
                    lines.append(" | ".join(parts))
                lines.append("")
        else:
            lines.append("• 暂无足够数据评估信号准确率")
            lines.append("")

        # 下周展望
        lines.append("【下周展望】")
        if total_sig > 0:
            acc_10d = accuracy_report.get('accuracy_10d_pct', 0)
            if acc_10d >= 60:
                lines.append("• 信号体系表现良好，继续按规则执行")
            elif acc_10d >= 45:
                lines.append("• 信号准确率一般，建议适当收紧仓位")
            else:
                lines.append("• 信号准确率偏低，建议降低仓位或暂停新开仓")
        lines.append("• 关注Z-Score变化 ≥ 关注 的板块，及时响应信号变化")
        lines.append("")

        lines.append("━" * 20)
        lines.append("⚠️ 模拟组合，仅供研究参考，不构成投资建议")

        return "\n".join(lines)


# ==================== 私有辅助函数 ====================

def _parse_date(trade_date: str) -> Optional[datetime]:
    """解析日期字符串"""
    if not trade_date:
        return None
    try:
        return datetime.strptime(str(trade_date), '%Y%m%d')
    except Exception:
        return None


def _weekday_cn(dt: datetime) -> str:
    """返回中文星期"""
    return ['一', '二', '三', '四', '五', '六', '日'][dt.weekday()]


def _action_cn(action: str) -> str:
    """操作英文转中文"""
    mapping = {
        'buy': '买入', 'add': '加仓', 'sell': '卖出',
        'liquidate': '清仓', 'reduce': '减仓', 'hold': '持有',
        'liquidate_step1': '清仓(第一步)', 'liquidate_step2': '清仓(第二步)',
        'stop_loss': '止损卖出',
    }
    return mapping.get(action, action)


def _format_portfolio_summary(
    summary: Dict,
    compact: bool = False,
    current_prices: Optional[Dict[str, float]] = None,
) -> List[str]:
    """格式化持仓摘要

    Args:
        summary: PortfolioManager._get_summary() 输出
        compact: 是否精简模式
        current_prices: ts_code -> 当前价格 映射，用于计算浮盈/止损参考
    """
    if current_prices is None:
        current_prices = {}

    lines = []
    if compact:
        lines.append("【持仓快照】")
    else:
        lines.append("【持仓状态】")

    total = summary.get('total_asset', 0)
    cash = summary.get('cash', 0)
    holdings = summary.get('holdings', [])
    ret_pct = summary.get('return_pct', 0)

    emoji = '🟢' if ret_pct >= 0 else '🔴'
    lines.append(f"{emoji} 总资产: ¥{total:,.0f} | 现金: ¥{cash:,.0f} | 收益: {ret_pct:+.2f}%")

    if not holdings:
        lines.append("• 当前无持仓")
        return lines

    for h in holdings:
        ts_code = h.get('ts_code', '')
        name = h.get('name', ts_code or 'Unknown')
        qty = h.get('quantity', 0)
        ep = h.get('entry_price', 0)
        entry_sig = h.get('entry_signal', '')
        cur_sig = h.get('current_signal', '')
        sug = h.get('suggested_action', '')

        sig_emoji = ReportFormatter.SIGNAL_EMOJI.get(cur_sig, '⚪')
        sug_text = f" | 建议: {sug}" if sug else ""

        # 浮盈/浮亏计算
        cp = current_prices.get(ts_code)
        pnl_line = ""
        if cp and cp > 0:
            pnl_pct = (cp / ep - 1) * 100 if ep > 0 else 0.0
            pnl_emoji = '📈' if pnl_pct >= 0 else '📉'
            pnl_line = f" → ¥{cp:.2f} {pnl_emoji}{pnl_pct:+.1f}%"

            # 止盈参考: 信号从"进场"降为"关注"时考虑减仓（不输出具体止盈价，用文字提示）
            # 止损参考: -5%硬止损价
            stop_loss = ep * 0.95
            pnl_line += f" | 止损¥{stop_loss:.2f}"

        lines.append(
            f"• {sig_emoji} {name} {qty}股 @ ¥{ep:.2f}{pnl_line} "
            f"({entry_sig}→{cur_sig}){sug_text}"
        )

    return lines


def _format_action_plan(actions: List[Dict], holdings: List[Dict]) -> List[str]:
    """格式化今日操作计划"""
    lines = ["【今日操作计划】"]

    if not actions:
        lines.append("• 今日无操作，持有观望")
        return lines

    for act in actions:
        name = act.get('name', act.get('ts_code', 'Unknown'))
        action_cn = _action_cn(act.get('action', ''))
        qty = act.get('quantity', 0)
        price = act.get('price', 0)
        reason = act.get('reason', '')

        emoji = '🟢' if act.get('action') in ('buy', 'add') else '🔴' if act.get('action') in ('sell', 'liquidate', 'stop_loss') else '⚪'
        line = f"{emoji} {name} {action_cn} {qty}股"
        if price:
            line += f" @ ¥{price:.2f}"
        if reason:
            line += f" ({reason})"
        lines.append(f"• {line}")

    return lines


def _format_market_overview(
    market_data: Dict,
    signals_df: Optional[pd.DataFrame],
) -> List[str]:
    """格式化市场全景"""
    lines = ["【市场全景】"]

    # FFC TOP3
    ffc_top3 = market_data.get('ffc_top3', [])
    if ffc_top3:
        names = "、".join(f"{name}({ffc:+.2f})" for name, ffc in ffc_top3)
        lines.append(f"• 资金强度前3: {names}")
    else:
        lines.append("• 资金强度数据暂缺")

    # 资金流TOP3
    flow_top3 = market_data.get('flow_top3', [])
    if flow_top3:
        names = "、".join(f"{name}({amt:.1f}亿)" for name, amt in flow_top3)
        lines.append(f"• 资金流出TOP3: {names}")
    else:
        lines.append("• 资金流数据暂缺")

    # 今日信号
    if signals_df is not None and not signals_df.empty:
        entry_signals = signals_df[signals_df['signal'].isin(['进场', '加仓'])]
        if not entry_signals.empty:
            items = []
            for _, row in entry_signals.head(5).iterrows():
                sig = row.get('signal', '')
                name = row.get('sector_name', '')
                z = row.get('z_composite', 0)
                emoji = ReportFormatter.SIGNAL_EMOJI.get(sig, '⚪')
                items.append(f"{emoji}{name}({z:+.2f})")
            lines.append(f"• 今日进场信号: {' '.join(items)}")

    # 隔夜信号
    overnight = market_data.get('overnight_signals', '')
    if overnight:
        lines.append(overnight)

    return lines

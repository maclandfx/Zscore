"""每日波动率早报 — 散户友好Markdown文案组装"""
import json
import sqlite3
import os
from datetime import datetime
from typing import Dict, List, Any, Optional

import pandas as pd
from loguru import logger

from src.cache_manager import DataCacheManager
from src.volatility_radar.html_generator import load_report_data, build_term_structure
from src.volatility_radar.vol_cache import init_vol_tables, read_vol_table


class DigestBuilder:
    def __init__(self, project_root: str = "."):
        self.project_root = project_root
        self.cm = DataCacheManager(project_root=project_root)
        self.data: Dict[str, Any] = {}
        self.sector_data: Dict[str, Any] = {}

    def load_data(self) -> bool:
        """从两个数据库加载全部报告数据"""
        try:
            # vol_cache 数据库与 sector_cache.db 是同一个文件
            db_path = os.path.join(os.path.dirname(self.cm.db_path), 'sector_cache.db')
            if not os.path.exists(db_path):
                db_path = self.cm.db_path
            conn = sqlite3.connect(db_path)
            init_vol_tables(conn)
            self.data = load_report_data(conn)
            self.data['term_slope'] = build_term_structure(self.data)

            # 读取CN_VIX综合值（新表）
            try:
                cn_vix_comp = read_vol_table(conn, 'cn_vix_composite',
                                              start_date=self.data.get('trade_date', ''),
                                              end_date=self.data.get('trade_date', ''))
                if not cn_vix_comp.empty and 'cn_vix' in cn_vix_comp.columns:
                    latest = cn_vix_comp.iloc[0]
                    self.data['cn_vix_composite'] = {
                        'cn_vix': float(latest['cn_vix']),
                        'kechuang_vix': float(latest['kechuang_vix']) if pd.notna(latest.get('kechuang_vix')) else None,
                        'hs300_vix': float(latest['hs300_vix']) if pd.notna(latest.get('hs300_vix')) else None,
                        'etf50_vix': float(latest['etf50_vix']) if pd.notna(latest.get('etf50_vix')) else None,
                    }
            except Exception:
                pass

            # 读取联动数据（新表）
            try:
                linkage_df = read_vol_table(conn, 'linkage_daily',
                                             start_date=self.data.get('trade_date', ''),
                                             end_date=self.data.get('trade_date', ''))
                if not linkage_df.empty:
                    self.data['linkage'] = linkage_df.iloc[0].to_dict()
            except Exception:
                pass
            conn.close()

            # sector_cache 数据库（板块Z-Score/资金流）
            with self.cm._get_connection(readonly=True) as conn2:
                self._load_sector_data(conn2)

            return True
        except Exception as e:
            logger.error(f"加载报告数据失败: {e}")
            return False

    def _load_sector_data(self, conn):
        """读取FFC排行和资金流TOP3"""
        try:
            # FFC排行TOP3（综合因子排名最高的板块）
            ffc_df = pd.read_sql_query("""
                SELECT sector_name, ffc_composite, net_inflow, trade_date
                FROM ffc_daily
                WHERE sector_type = 'industry'
                ORDER BY trade_date DESC, ffc_composite DESC
            """, conn)
            if not ffc_df.empty:
                latest_date = ffc_df['trade_date'].iloc[0]
                latest_ffc = ffc_df[ffc_df['trade_date'] == latest_date].head(3)
                self.sector_data['ffc_top3'] = list(
                    latest_ffc[['sector_name', 'ffc_composite']].itertuples(index=False, name=None)
                )
            else:
                self.sector_data['ffc_top3'] = []

            # 资金流TOP3（流出最多）
            flow_df = pd.read_sql_query("""
                SELECT sector_name, main_net, trade_date
                FROM sector_flow_daily
                WHERE sector_type = 'concept'
                ORDER BY trade_date DESC, main_net ASC
            """, conn)
            if not flow_df.empty:
                latest_date = flow_df['trade_date'].iloc[0]
                latest_flow = flow_df[flow_df['trade_date'] == latest_date].head(3)
                self.sector_data['flow_top3'] = list(
                    latest_flow[['sector_name', 'main_net']].itertuples(index=False, name=None)
                )
            else:
                self.sector_data['flow_top3'] = []
        except Exception as e:
            logger.warning(f"加载板块数据失败: {e}")
            self.sector_data = {'ffc_top3': [], 'flow_top3': []}

    def get_risk_level(self) -> Dict[str, str]:
        iv_ratio = self.data.get('iv_ratio')
        iv_kc = self.data.get('iv_kechuang')
        vix = self.data.get('vix')

        risk_count = 0
        if iv_ratio and iv_ratio > 1.5:
            risk_count += 1
        if iv_ratio and iv_ratio > 1.3:
            risk_count += 1
        if vix and vix > 25:
            risk_count += 1

        if risk_count >= 2:
            return {'emoji': '🔴', 'label': '高'}
        elif risk_count >= 1:
            return {'emoji': '🟡', 'label': '中'}
        return {'emoji': '🟢', 'label': '低'}

    def build_key_point(self) -> str:
        iv_ratio = self.data.get('iv_ratio')
        iv_kc = self.data.get('iv_kechuang')
        risk = self.get_risk_level()

        parts = []
        if iv_kc is not None:
            pct = self._percentile(iv_kc / 100)
            parts.append(f"科创板恐慌指数{iv_kc:.0f}%，处于历史{pct:.0f}%分位。")
            if pct > 90:
                parts.append("极度罕见，短期恐慌尚未释放完毕。")
            elif pct > 70:
                parts.append("偏高，需警惕持续性。")
            else:
                parts.append("处于正常区间。")
        return "".join(parts)

    def build_iv_trend(self) -> str:
        iv_kc = self.data.get('iv_kechuang')
        iv_hs = self.data.get('iv_hs300')
        iv_etf = self.data.get('iv_50etf')
        vix = self.data.get('vix')
        vxn = self.data.get('vxn')
        iv_hist = self.data.get('iv_history', pd.DataFrame())

        lines = ["【IV趋势研判】"]

        # CN_VIX综合值
        cn_vix = self.data.get('cn_vix_composite', {}).get('cn_vix')
        if cn_vix is not None:
            lines.append(f"• 中国VIX: {cn_vix:.1f}% (综合: 科创50+沪深300+50ETF)")

        if iv_kc is not None:
            direction = self._trend_direction(iv_hist, 'iv_kechuang')
            lines.append(f"• 科创50IV: {iv_kc:.1f}% ({direction})")
        if iv_hs is not None:
            direction = self._trend_direction(iv_hist, 'iv_hs300')
            lines.append(f"• 沪深300IV: {iv_hs:.1f}% ({direction})")
        if vix is not None:
            lines.append(f"• VIX: {vix:.1f}% (美股{'恐慌偏高' if vix > 20 else '平稳'})")
        if vxn is not None:
            lines.append(f"• VXN: {vxn:.1f}% (纳指{'波动放大' if vxn > 25 else '正常'})")

        # SKEW
        cn_skew = self.data.get('cn_skew')
        if cn_skew is not None:
            skew_label = '极端尾部风险' if cn_skew > 150 else '偏高' if cn_skew > 120 else '正常'
            lines.append(f"• SKEW: {cn_skew:.0f} (尾部风险{skew_label})")

        # 中美联动
        linkage = self.data.get('linkage', {})
        if linkage:
            div_type = linkage.get('divergence_type', '')
            div_labels = {
                'us_shock_cn_calm': '美冲击中平稳',
                'cn_risk_us_calm': '中风险美平稳',
                'global_panic': '全球恐慌',
                'global_riskon': '全球Risk-On',
                'rotation_to_cn': '资金轮动至A股',
                'neutral': '无明显背离',
            }
            div_text = div_labels.get(div_type, div_type)
            corr60 = linkage.get('corr_60d')
            corr_text = f" | 60日相关性{corr60:.2f}" if corr60 else ""
            lines.append(f"• 中美联动: {div_text}{corr_text}")

        ts_slope = self.data.get('term_slope')
        if ts_slope is not None:
            per100 = ts_slope * 100
            if per100 > 2:
                lines.append(f"• 走势判断: IV加速上升，恐慌蔓延中，建议等待IV回落再入场")
            elif per100 > -2:
                lines.append(f"• 走势判断: IV横盘整理，市场情绪暂稳，可小仓位操作")
            elif per100 > -5:
                lines.append(f"• 走势判断: IV缓慢回落，恐慌消退中，逐步关注入场机会")
            else:
                lines.append(f"• 走势判断: IV快速回落，市场情绪改善，可积极布局")

        return "\n".join(lines)

    def build_sector_brief(self) -> str:
        lines = ["【板块热度快报】"]
        top3 = self.sector_data.get('ffc_top3', [])
        if top3:
            names = "、".join(f"{name}({ffc:+.2f})" for name, ffc in top3)
            lines.append(f"• 资金强度前3: {names}")
        else:
            lines.append("• 板块强度数据暂缺")

        flows = self.sector_data.get('flow_top3', [])
        if flows:
            names = "、".join(f"{name}({amt:.1f}亿)" for name, amt in flows)
            lines.append(f"• 资金流出TOP3: {names}")
        else:
            lines.append("• 资金流数据暂缺")

        return "\n".join(lines)

    def build_action_advice(self) -> str:
        """基于signal_mapper生成操作建议"""
        try:
            from src.volatility_radar.signal_mapper import map_signal

            cn_vix = self.data.get('cn_vix_composite', {}).get('cn_vix')
            linkage = self.data.get('linkage', {})
            div_type = linkage.get('divergence_type', 'neutral')
            cn_chg = linkage.get('cn_vix_weekly_chg', 0.0) if linkage else 0.0

            if cn_vix is not None:
                signal = map_signal(cn_vix, div_type, cn_chg)
                lines = [
                    "【操作建议】",
                    f"• 信号: {signal.signal_name} | 仓位建议: {signal.position_range[0]}-{signal.position_range[1]}%",
                    f"• 策略: {signal.strategy_text}",
                ]
                return "\n".join(lines)
        except Exception:
            pass

        # fallback: 原有逻辑
        risk = self.get_risk_level()
        lines = ["【操作建议】"]

        if risk['label'] == '高':
            lines.append("• 持仓者: 卖Covered Call锁定收益，买Put当保险")
            lines.append("• 空仓者: 别急，等IV回落到40%以下再考虑入场")
        elif risk['label'] == '中':
            lines.append("• 持仓者: 可卖远月虚值Call增收权利金")
            lines.append("• 空仓者: 关注回调机会，分批建仓")
        else:
            lines.append("• 适合卖出期权收取权利金（IV低=权利金便宜=卖方有利）")
            lines.append("• 可构建日历价差（卖近月+买远月）")

        return "\n".join(lines)

    def build_full_digest(self) -> str:
        trade_date = str(self.data.get('trade_date', ''))
        if len(trade_date) == 8:
            dt = datetime.strptime(trade_date, '%Y%m%d')
            date_str = dt.strftime('%Y-%m-%d')
            weekday = ['一', '二', '三', '四', '五', '六', '日'][dt.weekday()]
        else:
            date_str = trade_date
            weekday = ''

        risk = self.get_risk_level()
        iv_ratio = self.data.get('iv_ratio')

        parts = [
            f"📊 波动率早报 | {date_str} 周{weekday}",
            "",
            f"{risk['emoji']} 风险等级: {risk['label']} | IV_Ratio {iv_ratio:.2f} {'极端' if iv_ratio and iv_ratio > 1.5 else '警戒' if iv_ratio and iv_ratio > 1.3 else '正常'}",
            "",
            "【今日要点】",
            self.build_key_point(),
            "",
            self.build_iv_trend(),
            "",
            self.build_sector_brief(),
            "",
            self.build_action_advice(),
            "",
            f"数据时间: {trade_date} | 下次更新: 下一交易日",
            "",
            self._build_overnight_signals(),
        ]

        # 追加组合管理信息（如启用）
        portfolio_section = self._build_portfolio_section()
        if portfolio_section:
            parts.extend(["", portfolio_section])

        return "\n".join(parts)

    def _build_portfolio_section(self) -> str:
        """构建组合管理摘要（晨报追加段）"""
        try:
            from src.portfolio.portfolio_manager import PortfolioManager
            from src.portfolio.report_formatter import _format_portfolio_summary

            pm = PortfolioManager(project_root=self.project_root)
            summary = pm._get_summary()
            lines = _format_portfolio_summary(summary)
            return "\n".join(lines)
        except Exception as e:
            logger.warning(f"加载组合信息失败: {e}")
            return ""

    def _percentile(self, current_val: float) -> float:
        hist = self.data.get('iv_history', pd.DataFrame())
        if hist.empty or 'iv_kechuang' not in hist.columns:
            return 50.0
        return (hist['iv_kechuang'] < current_val).mean() * 100

    def _trend_direction(self, hist: pd.DataFrame, col: str) -> str:
        if hist.empty or len(hist) < 5 or col not in hist.columns:
            return "数据不足"
        recent = hist.tail(5)[col]
        chg = (recent.iloc[-1] / recent.iloc[0] - 1) * 100
        if chg > 5:
            return f"↑{abs(chg):.1f}%周内加速"
        elif chg > 1:
            return f"↑{abs(chg):.1f}%周内温和"
        elif chg > -1:
            return "横盘"
        elif chg > -5:
            return f"↓{abs(chg):.1f}%周内回落"
        else:
            return f"↓{abs(chg):.1f}%周内急跌"

    def _build_overnight_signals(self) -> str:
        """从short_signal_cache读取昨日盘后信号摘要"""
        try:
            conn = self.cm._get_connection(readonly=True)
            row = pd.read_sql(
                "SELECT trade_date, summary_json FROM short_signal_cache "
                "ORDER BY trade_date DESC LIMIT 1",
                conn
            )
            conn.close()

            if row.empty:
                return ''

            trade_date = str(row.iloc[0]['trade_date'])
            summary = json.loads(row.iloc[0]['summary_json'])

            if not summary:
                return ''

            _emoji = {'进场': '🟢', '加仓': '🟢', '减仓': '🔴', '出场': '🔴', '关注': '🟡'}

            items = []
            for s in summary:
                emoji = _emoji.get(s['signal'], '⚪')
                items.append(f"{emoji}{s['sector']}({s['signal']})")

            if len(trade_date) == 8:
                dt = datetime.strptime(trade_date, '%Y%m%d')
                date_label = dt.strftime('%m-%d')
            else:
                date_label = trade_date

            lines = [
                f"【{date_label}隔夜信号回顾】",
                ' '.join(items),
                "关注今日开盘后这些板块的延续性。",
            ]
            return "\n".join(lines)
        except Exception:
            return ''

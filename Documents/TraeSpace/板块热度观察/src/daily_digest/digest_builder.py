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
        """精简IV趋势为2行核心数字"""
        lines = ["【IV波动率背景】"]

        # CN_VIX综合值 + 风险等级
        cn_vix = self.data.get('cn_vix_composite', {}).get('cn_vix')
        if cn_vix is not None:
            if cn_vix >= 30:
                vix_label = '极端'
            elif cn_vix >= 20:
                vix_label = '偏高'
            else:
                vix_label = '正常'
            lines.append(f"CN_VIX: {cn_vix:.2f} ({vix_label})")
        else:
            lines.append("CN_VIX: 暂无数据")

        # IV_Ratio
        iv_ratio = self.data.get('iv_ratio')
        if iv_ratio is not None:
            if iv_ratio > 1.5:
                ratio_label = '极端'
            elif iv_ratio > 1.3:
                ratio_label = '警戒'
            else:
                ratio_label = '正常'
            lines.append(f"IV_Ratio: {iv_ratio:.2f} ({ratio_label})")
        else:
            lines.append("IV_Ratio: 暂无数据")

        return "\n".join(lines)

    def build_sector_brief(self) -> str:
        lines = ["【板块热度】"]
        top3 = self.sector_data.get('ffc_top3', [])
        if top3:
            names = "、".join(f"{name}({ffc:+.2f})" for name, ffc in top3)
            lines.append(f"• 资金强度TOP3: {names}")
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
        """基于signal_mapper生成详细操作建议"""
        try:
            from src.volatility_radar.signal_mapper import map_signal

            cn_vix = self.data.get('cn_vix_composite', {}).get('cn_vix')
            linkage = self.data.get('linkage', {})
            div_type = linkage.get('divergence_type', 'neutral')
            cn_chg = linkage.get('cn_vix_weekly_chg', 0.0) if linkage else 0.0

            if cn_vix is not None:
                signal = map_signal(cn_vix, div_type, cn_chg)
                lines = [
                    "【详细操作建议】",
                    f"• 信号: {signal.signal_name} | 仓位建议: {signal.position_range[0]}-{signal.position_range[1]}%",
                    f"• 策略: {signal.strategy_text}",
                ]
                return "\n".join(lines)
        except Exception:
            pass

        # fallback: 原有逻辑
        risk = self.get_risk_level()
        lines = ["【详细操作建议】"]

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
        """结论先行结构的智能晨报"""
        trade_date = str(self.data.get('trade_date', ''))
        if len(trade_date) == 8:
            dt = datetime.strptime(trade_date, '%Y%m%d')
            date_str = dt.strftime('%Y-%m-%d')
            weekday = ['一', '二', '三', '四', '五', '六', '日'][dt.weekday()]
        else:
            date_str = trade_date
            weekday = ''

        parts = [
            f"📊 智能晨报 | {date_str} 周{weekday}",
            "",
            "━" * 20,
            "",
            self._build_today_conclusion(),
            "",
            "━" * 20,
            "",
            self._build_portfolio_section(),
            "",
            self.build_sector_brief(),
            "",
            self.build_iv_trend(),
            "",
            self.build_action_advice(),
            "",
            f"数据时间: {trade_date} | 下次更新: 下一交易日",
            "",
            self._build_overnight_signals(),
        ]

        return "\n".join(parts)

    def _build_portfolio_section(self) -> str:
        """构建持仓状态段落（含止盈止损参考）"""
        try:
            from src.portfolio.portfolio_manager import PortfolioManager
            from src.portfolio.report_formatter import _format_portfolio_summary

            pm = PortfolioManager(project_root=self.project_root)
            summary = pm._get_summary()

            # 获取持仓当前价格
            current_prices = self._load_current_prices(summary.get('holdings', []))

            lines = _format_portfolio_summary(summary, current_prices=current_prices)
            return "\n".join(lines)
        except Exception as e:
            logger.warning(f"加载组合信息失败: {e}")
            return ""

    def _load_current_prices(self, holdings: List[Dict]) -> Dict[str, float]:
        """尝试加载持仓的当前价格。ETF查fund_daily/index_daily，行业指数查sw_daily。"""
        prices: Dict[str, float] = {}
        if not holdings:
            return prices
        try:
            ts_codes = [h.get('ts_code', '') for h in holdings if h.get('ts_code')]
            if not ts_codes:
                return prices
            with self.cm._get_connection(readonly=True) as conn:
                placeholders = ','.join(['?'] * len(ts_codes))
                # ETF代码优先查fund_daily/index_daily，行业指数查sw_daily
                for table in ['fund_daily', 'index_daily', 'sw_daily']:
                    try:
                        df = pd.read_sql(
                            f"SELECT ts_code, close FROM {table} "
                            f"WHERE ts_code IN ({placeholders}) "
                            f"ORDER BY trade_date DESC",
                            conn,
                            params=ts_codes,
                        )
                        if not df.empty:
                            latest = df.drop_duplicates(subset='ts_code', keep='first')
                            for _, row in latest.iterrows():
                                if row['ts_code'] not in prices:
                                    prices[row['ts_code']] = float(row['close'])
                    except Exception:
                        continue
        except Exception as e:
            logger.debug(f"加载当前价格失败: {e}")
        return prices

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

    def _build_today_conclusion(self) -> str:
        """生成'今日结论'段落 -- 结论先行，放在晨报最前面。
        注：晨报08:00推送时，使用的信号数据是前一交易日15:30 Pipeline生成的，
        因此结论标注为'基于昨日收盘数据'，避免误导为今日实时信号。"""
        # 获取信号数据的日期
        signal_date = self._get_signal_cache_date()
        date_label = f"({signal_date}收盘)" if signal_date else "(昨日收盘)"
        lines = [f"【今日结论】{date_label}"]

        # --- 1. 信号判断：是否有进场/加仓信号 ---
        entry_signals = self._load_entry_signals()
        if entry_signals:
            lines.append("• 操作建议: 关注以下板块")
            for sector_name, etf_code, z_score in entry_signals[:3]:
                clean_code = etf_code.replace('.SH', '').replace('.SZ', '')
                lines.append(
                    f"  🟢 建议关注: {sector_name} ({clean_code}) Z-Score {z_score:+.2f}"
                )
            # 仓位建议
            pos_range = self._get_position_range()
            if pos_range:
                lines.append(
                    f"• 仓位建议: 建议仓位 {pos_range[0]}-{pos_range[1]}%"
                )
        else:
            lines.append("• 操作建议: 建议空仓观望，不操作")
            lines.append("⚪ 昨日无明确方向信号，建议维持当前仓位不变")

        # --- 2. 关注板块：从FFC TOP3取 ---
        top3 = self.sector_data.get('ffc_top3', [])
        if top3:
            sector_names = "、".join(name for name, _ in top3[:3])
            lines.append(f"• 关注板块: {sector_names}")

        # --- 3. 持仓信号恶化检查 ---
        warning = self._check_holding_warnings()
        if warning:
            lines.append(warning)

        # --- 4. 风险环境 ---
        cn_vix = self.data.get('cn_vix_composite', {}).get('cn_vix')
        iv_ratio = self.data.get('iv_ratio')
        cn_vix_str = f"{cn_vix:.2f}" if cn_vix is not None else "N/A"
        iv_ratio_str = f"{iv_ratio:.2f}" if iv_ratio is not None else "N/A"

        if cn_vix is not None:
            if cn_vix >= 30:
                env = "极端"
            elif cn_vix >= 20:
                env = "偏高"
            else:
                env = "正常"
        else:
            env = "未知"

        lines.append(
            f"• 风险环境: CN_VIX={cn_vix_str}, IV_Ratio={iv_ratio_str}, {env}"
        )

        return "\n".join(lines)

    def _get_signal_cache_date(self) -> Optional[str]:
        """获取short_signal_cache中最新的信号日期（YYYYMMDD格式）"""
        try:
            conn = self.cm._get_connection(readonly=True)
            row = pd.read_sql(
                "SELECT trade_date FROM short_signal_cache ORDER BY trade_date DESC LIMIT 1",
                conn
            )
            conn.close()
            if not row.empty:
                d = str(row.iloc[0]['trade_date'])
                if len(d) == 8:
                    return f"{d[:4]}-{d[4:6]}-{d[6:]}"
                return d
            return None
        except Exception:
            return None

    def _load_entry_signals(self) -> List:
        """从short_signal_cache读取进场/加仓信号，返回 (sector_name, etf_code, z_score) 列表"""
        try:
            conn = self.cm._get_connection(readonly=True)
            row = pd.read_sql(
                "SELECT summary_json FROM short_signal_cache "
                "ORDER BY trade_date DESC LIMIT 1",
                conn
            )
            conn.close()

            if row.empty:
                return []

            summary = json.loads(row.iloc[0]['summary_json'])
            if not summary:
                return []

            results = []
            for s in summary:
                sig = s.get('signal', '')
                if sig not in ('进场', '加仓'):
                    continue
                sector = s.get('sector', '')
                z = s.get('z')
                if z is None:
                    z = 0.0
                etfs = s.get('etfs', [])
                etf_code = etfs[0] if etfs else ''
                results.append((sector, etf_code, float(z)))

            # 按Z-Score绝对值降序
            results.sort(key=lambda x: abs(x[2]), reverse=True)
            return results
        except Exception:
            return []

    def _get_position_range(self) -> Optional[tuple]:
        """获取仓位建议区间"""
        try:
            from src.volatility_radar.signal_mapper import map_signal

            cn_vix = self.data.get('cn_vix_composite', {}).get('cn_vix')
            linkage = self.data.get('linkage', {})
            div_type = linkage.get('divergence_type', 'neutral')
            cn_chg = linkage.get('cn_vix_weekly_chg', 0.0) if linkage else 0.0

            if cn_vix is not None:
                signal = map_signal(cn_vix, div_type, cn_chg)
                return signal.position_range
        except Exception:
            pass
        return None

    def _check_holding_warnings(self) -> str:
        """检查是否有信号恶化的持仓"""
        try:
            from src.portfolio.portfolio_manager import PortfolioManager

            pm = PortfolioManager(project_root=self.project_root)
            summary = pm._get_summary()
            holdings = summary.get('holdings', [])

            _signal_level = {
                '进场': 3, '加仓': 4, '持有': 2,
                '关注': 1, '观望': 0, '减仓': -1, '出场': -2,
            }

            warnings = []
            for h in holdings:
                entry_sig = h.get('entry_signal', '')
                cur_sig = h.get('current_signal', '')
                name = h.get('name', h.get('ts_code', ''))
                entry_level = _signal_level.get(entry_sig, 0)
                cur_level = _signal_level.get(cur_sig, 0)
                if cur_level < entry_level and cur_sig in ('减仓', '出场'):
                    warnings.append(f"⚠️ {name} 信号从{entry_sig}降至{cur_sig}，注意风险")

            if warnings:
                return "• " + "; ".join(warnings)
        except Exception:
            pass
        return ""

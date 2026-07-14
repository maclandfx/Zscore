"""短线ETF信号构建器 — Z-Score信号 + 资金流交叉验证 → Telegram Markdown"""

import json
import os
from datetime import datetime
from typing import Dict, List

import pandas as pd
from loguru import logger

from cache_manager import DataCacheManager
from etf_signal_generator import ETFSignalGenerator, ETF_MAPPING
from utils import load_config, PROJECT_ROOT


# ETF映射键 → 资金流表板块名（显式覆盖模糊匹配无法处理的场景）
_ETF_KEY_TO_FLOW = {
    '军工': '国防军工',
    '券商': '非银金融',
    '保险': '非银金融',
    '医药': '医药',       # 资金流表中可能无此行，但保留映射
    '新能源': '电力设备',  # 资金流表中可能无此行
    '化工': '基础化工',    # 资金流表中可能无此行
    '电子': '电子',       # 资金流表中可能无此行
}


# 信号→emoji映射
_SIGNAL_EMOJI = {
    '进场': '🟢',
    '加仓': '🟢',
    '减仓': '🔴',
    '出场': '🔴',
    '关注': '🟡',
}

# 推送分组顺序
_SIGNAL_GROUPS = [
    ('进场/加仓', ['进场', '加仓']),
    ('减仓/出场', ['减仓', '出场']),
    ('关注', ['关注']),
]


class ShortSignalBuilder:
    """构建盘后短线ETF信号Telegram消息"""

    def __init__(self, project_root: str = '.'):
        self.cm = DataCacheManager(project_root=project_root)
        self.config = load_config()
        self.gen = ETFSignalGenerator()
        self.skip_signals = {'持有', '观望'}  # 默认跳过

        # 读取配置覆盖
        ss_cfg = self.config.get('daily_digest', {}).get('short_signal', {})
        if ss_cfg:
            extra_skips = ss_cfg.get('skip_signals', [])
            if extra_skips:
                self.skip_signals = set(extra_skips)

    def get_signals_df(self) -> pd.DataFrame:
        """获取处理后的信号DataFrame（供PortfolioManager使用）"""
        zscore_df = self._load_zscore_data()
        if zscore_df.empty:
            return pd.DataFrame()

        signals_df = self.gen.generate_all_signals(zscore_df)

        # 过滤：仅保留能找到对应ETF的板块
        def _has_etf(name):
            result = self.gen.find_etf(name)
            return bool(result) and '未找到' not in str(result)

        signals_df = signals_df[signals_df['sector_name'].apply(_has_etf)]

        # 去重：同一ETF映射键下仅保留|z_composite|最大的一个
        def _etf_key(name):
            for key in ETF_MAPPING:
                if key in name or name in key:
                    return key
            return name

        signals_df = signals_df.copy()
        signals_df['_etf_key'] = signals_df['sector_name'].apply(_etf_key)
        signals_df['_z_abs'] = signals_df['z_composite'].abs()
        signals_df = signals_df.sort_values('_z_abs', ascending=False).drop_duplicates(subset='_etf_key', keep='first')
        signals_df = signals_df.drop(columns=['_etf_key', '_z_abs'])

        # 不过滤skip_signals，让PortfolioManager看到所有信号
        return signals_df

    def build(self) -> str:
        """构建短线ETF信号Markdown消息。无信号时返回空字符串。"""
        zscore_df = self._load_zscore_data()
        if zscore_df.empty:
            logger.warning("Z-Score数据为空，跳过短线信号构建")
            return ''

        signals_df = self.gen.generate_all_signals(zscore_df)

        # 过滤：仅保留能找到对应ETF的板块
        def _has_etf(name):
            result = self.gen.find_etf(name)
            return bool(result) and '未找到' not in str(result)

        signals_df = signals_df[signals_df['sector_name'].apply(_has_etf)]

        # 去重：同一ETF映射键下仅保留|z_composite|最大的一个
        def _etf_key(name):
            for key in ETF_MAPPING:
                if key in name or name in key:
                    return key
            return name

        signals_df = signals_df.copy()
        signals_df['_etf_key'] = signals_df['sector_name'].apply(_etf_key)
        signals_df['_z_abs'] = signals_df['z_composite'].abs()
        signals_df = signals_df.sort_values('_z_abs', ascending=False).drop_duplicates(subset='_etf_key', keep='first')
        signals_df = signals_df.drop(columns=['_etf_key', '_z_abs'])

        # 过滤跳过的信号类型
        signals_df = signals_df[~signals_df['signal'].isin(self.skip_signals)]
        if signals_df.empty:
            return self._build_empty_message(zscore_df)

        # 读取当日资金流
        flow_map = self._load_flow_data()
        has_flow = bool(flow_map)

        # 叠加资金流验证，构建消息
        return self._build_signal_message(signals_df, flow_map, has_flow, zscore_df)

    def _load_zscore_data(self) -> pd.DataFrame:
        """从缓存读取最新行业板块Z-Score数据"""
        try:
            # 读取sw_daily获取最新日期
            with self.cm._get_connection(readonly=True) as conn:
                latest = pd.read_sql(
                    "SELECT MAX(trade_date) as max_date FROM sw_daily", conn
                )

            if latest.empty or pd.isna(latest.iloc[0]['max_date']):
                return pd.DataFrame()

            latest_date = str(latest.iloc[0]['max_date'])

            # 从processed目录读取最新zscore CSV（step5生成）
            processed_dir = PROJECT_ROOT / 'data' / 'processed'
            if not processed_dir.exists():
                return pd.DataFrame()

            zscore_files = [
                f for f in os.listdir(str(processed_dir))
                if f.startswith('zscore_data_') and f.endswith('.csv')
            ]
            if not zscore_files:
                return pd.DataFrame()

            zscore_files.sort(reverse=True)
            df = pd.read_csv(str(processed_dir / zscore_files[0]))
            # 仅保留最新日期
            df = df[df['trade_date'] == int(latest_date)]
            return df
        except Exception as e:
            logger.warning(f"读取Z-Score数据失败: {e}")
            return pd.DataFrame()

    def _load_flow_data(self) -> Dict[str, float]:
        """从sector_flow_daily读取当日行业板块主力净流入（亿元）"""
        try:
            with self.cm._get_connection(readonly=True) as conn:
                latest = pd.read_sql(
                    "SELECT MAX(trade_date) as max_date FROM sector_flow_daily WHERE sector_type='industry'",
                    conn
                )

            if latest.empty or pd.isna(latest.iloc[0]['max_date']):
                return {}

            latest_date = str(latest.iloc[0]['max_date'])
            with self.cm._get_connection(readonly=True) as conn:
                df = pd.read_sql(
                    "SELECT sector_name, main_net FROM sector_flow_daily "
                    "WHERE trade_date=? AND sector_type='industry'",
                    conn, params=(latest_date,)
                )

            return dict(zip(df['sector_name'], df['main_net']))
        except Exception as e:
            logger.warning(f"读取资金流数据失败: {e}")
            return {}

    def _build_signal_message(
        self, signals_df: pd.DataFrame, flow_map: Dict[str, float],
        has_flow: bool, zscore_df: pd.DataFrame
    ) -> str:
        """构建完整信号消息"""
        # 获取交易日期
        trade_date = zscore_df['trade_date'].max()
        if len(str(int(trade_date))) == 8:
            dt = datetime.strptime(str(int(trade_date)), '%Y%m%d')
            date_str = dt.strftime('%Y-%m-%d')
            weekday = ['一', '二', '三', '四', '五', '六', '日'][dt.weekday()]
        else:
            date_str = str(trade_date)
            weekday = ''

        lines = [f"🎯 短线ETF操作建议 | {date_str} 周{weekday}", ""]

        # 缓存摘要（用于08:00早报回顾）
        summary = []

        for group_label, signal_types in _SIGNAL_GROUPS:
            group_df = signals_df[signals_df['signal'].isin(signal_types)]
            if group_df.empty:
                continue

            # 限制每组最多5个，避免消息过长
            display_df = group_df.head(5)
            total_count = len(group_df)

            count_label = f"({total_count}个)" if total_count > 5 else f"({total_count}个)"
            lines.append(f"【{group_label}】{count_label}")

            for _, row in display_df.iterrows():
                name = row['sector_name']
                signal = row['signal']
                z_val = row.get('z_composite', 0)
                position = row.get('position', '')
                etfs = row.get('etfs', [])
                reason = row.get('reason', '')

                emoji = _SIGNAL_EMOJI.get(signal, '⚪')
                z_display = f"{z_val:.2f}" if pd.notna(z_val) else 'N/A'

                # ETF显示：代码→名称简化
                etf_str = self._format_etfs(etfs)

                # 资金流验证
                flow_str = self._format_flow_verification(name, signal, flow_map, has_flow)

                lines.append(f"{emoji} {name} Z={z_display} {signal} | 仓位{position}")
                if etf_str:
                    lines.append(f"   ETF: {etf_str}")
                if flow_str:
                    lines.append(f"   资金: {flow_str}")
                if reason:
                    lines.append(f"   理由: {reason}")
                lines.append("")

                # 摘要
                summary.append({
                    'signal': signal,
                    'sector': name,
                    'z': round(z_val, 2) if pd.notna(z_val) else None,
                    'etfs': etfs,
                })

        lines.append(f"数据时间: {int(trade_date)} | 信号基于Z-Score四维模型+资金流确认")

        # 缓存摘要
        self._cache_summary(str(int(trade_date)), summary)

        return "\n".join(lines)

    def _build_empty_message(self, zscore_df: pd.DataFrame) -> str:
        """无明确信号时的精简消息"""
        trade_date = zscore_df['trade_date'].max()
        avg_z = zscore_df['z_composite'].mean() if 'z_composite' in zscore_df.columns else 0

        if len(str(int(trade_date))) == 8:
            dt = datetime.strptime(str(int(trade_date)), '%Y%m%d')
            date_str = dt.strftime('%Y-%m-%d')
            weekday = ['一', '二', '三', '四', '五', '六', '日'][dt.weekday()]
        else:
            date_str = str(trade_date)
            weekday = ''

        return (
            f"📊 短线ETF操作建议 | {date_str} 周{weekday}\n"
            f"今日无明确信号，市场处于观望状态。"
            f"平均Z-Score: {avg_z:.2f}"
        )

    def _format_etfs(self, etfs) -> str:
        """格式化ETF列表为可读字符串"""
        if not etfs:
            return ''
        # etfs 来自 ETF_MAPPING，格式如 "512400.SH"
        # 简化显示：去掉交易所后缀
        names = []
        for code in etfs:
            clean = code.replace('.SH', '').replace('.SZ', '')
            names.append(clean)
        return ' '.join(names)

    def _format_flow_verification(
        self, sector_name: str, signal: str,
        flow_map: Dict[str, float], has_flow: bool
    ) -> str:
        """生成资金流验证文本"""
        if not has_flow:
            return '数据暂缺'

        # 三级匹配策略：精确 → ETF键映射 → 模糊包含
        main_net = flow_map.get(sector_name)
        if main_net is None:
            # 找到该板块对应的ETF映射键，再映射到资金流名
            for etf_key, flow_name in _ETF_KEY_TO_FLOW.items():
                if etf_key in sector_name or sector_name in etf_key:
                    main_net = flow_map.get(flow_name)
                    if main_net is not None:
                        break
        if main_net is None:
            # 最后尝试模糊包含
            for flow_name, val in flow_map.items():
                if flow_name in sector_name or sector_name in flow_name:
                    main_net = val
                    break
        if main_net is None:
            return '数据暂缺'

        # main_net 单位：亿元
        abs_val = abs(main_net)
        if abs_val >= 1:
            amount_str = f"{abs_val:.1f}亿"
        else:
            amount_str = f"{abs_val * 10000:.0f}万"

        if signal in ('进场', '加仓'):
            if main_net > 0:
                return f"主力净流入{amount_str} ✅"
            else:
                return f"主力净流出{amount_str} ⚠️背离"
        elif signal in ('减仓', '出场'):
            if main_net < 0:
                return f"主力净流出{amount_str} ✅"
            else:
                return f"主力净流入{amount_str} ⚠️背离"
        elif signal == '关注':
            if main_net > 0:
                return f"主力净流入{amount_str} ✅"
            else:
                return ''
        return ''

    def _cache_summary(self, trade_date: str, summary: List[Dict]):
        """将信号摘要写入缓存表，供08:00早报读取"""
        try:
            with self.cm._get_connection(readonly=False) as conn:
                conn.execute(
                    "INSERT OR REPLACE INTO short_signal_cache (trade_date, summary_json, pushed_at) "
                    "VALUES (?, ?, ?)",
                    (trade_date, json.dumps(summary, ensure_ascii=False),
                     datetime.now().isoformat())
                )
        except Exception as e:
            logger.warning(f"缓存信号摘要失败: {e}")
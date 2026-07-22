"""图表生成模块 (matplotlib -> PNG)"""

import sys
from pathlib import Path
from typing import Dict, List
from loguru import logger
import pandas as pd
import numpy as np

project_root = Path(__file__).parent.parent.parent.absolute()
src_path = project_root / 'src'
if str(src_path) not in sys.path:
    sys.path.insert(0, str(src_path))

from utils import load_config

# Matplotlib配置
import matplotlib
matplotlib.use('Agg')  # 无头模式
import matplotlib.pyplot as plt
import matplotlib.dates as mdates


class ChartGenerator:
    """PNG图表生成器"""

    def __init__(self, config: dict = None):
        self.config = config or load_config()
        self.output_dir = project_root / 'output' / 'reports'
        self.output_dir.mkdir(parents=True, exist_ok=True)

        # 配色
        plt.rcParams['font.sans-serif'] = ['SimHei', 'DejaVu Sans']
        plt.rcParams['axes.unicode_minus'] = False

    def generate(self, signal_result: dict, flow_result: dict, target_date: str = None) -> List[str]:
        """生成所有图表，返回文件路径列表"""
        if target_date is None:
            from datetime import datetime
            target_date = datetime.now().strftime('%Y%m%d')

        paths = []

        # 图表1: Z-Score水平条形图
        if signal_result.get('has_data') and 'zscore_ranking' in signal_result:
            p = self._chart_zscore_bar(signal_result['zscore_ranking'], target_date)
            if p:
                paths.append(p)

        # 图表2: 资金流趋势图
        if flow_result.get('has_data'):
            p = self._chart_flow_trend(flow_result, target_date)
            if p:
                paths.append(p)

        # 图表3: Z-Score热力图（简化版横截面）
        if signal_result.get('has_data') and 'zscore_ranking' in signal_result:
            p = self._chart_heatmap(signal_result['zscore_ranking'], target_date)
            if p:
                paths.append(p)

        return paths

    def _chart_zscore_bar(self, ranking_df: pd.DataFrame, date: str) -> str:
        """Z-Score TOP10 + BOTTOM10 水平条形图"""
        df = ranking_df.copy()
        if 'z_composite' not in df.columns:
            return None

        top = df.nlargest(10, 'z_composite')
        bottom = df.nsmallest(10, 'z_composite')
        plot_df = pd.concat([bottom.iloc[::-1], top])

        fig, ax = plt.subplots(figsize=(12, 8))
        colors = ['#d73027' if x < 0 else '#1a9850' for x in plot_df['z_composite']]
        bars = ax.barh(range(len(plot_df)), plot_df['z_composite'], color=colors)
        ax.set_yticks(range(len(plot_df)))
        ax.set_yticklabels(plot_df['sector_name'], fontsize=10)
        ax.axvline(0, color='black', linewidth=0.8)
        ax.set_xlabel('Z-Score (Composite)', fontsize=12)
        ax.set_title(f'板块Z-Score排名 ({date})', fontsize=14, fontweight='bold')
        ax.set_xlim(-3, 3)

        # 添加数值标签
        for i, (idx, row) in enumerate(plot_df.iterrows()):
            val = row['z_composite']
            ax.text(val + 0.05 if val >= 0 else val - 0.15, i, f'{val:.2f}',
                    va='center', fontsize=9)

        plt.tight_layout()
        path = self.output_dir / f'{date}_chart_zscore_bar.png'
        fig.savefig(path, dpi=150, bbox_inches='tight')
        plt.close(fig)
        logger.info(f"图表已保存: {path}")
        return str(path)

    def _chart_flow_trend(self, flow_result: dict, date: str) -> str:
        """近10日资金净流入TOP5板块折线图"""
        from cache_manager import DataCacheManager
        cache = DataCacheManager()

        # 读取近10日数据
        end = pd.Timestamp(date)
        start = (end - pd.Timedelta(days=10)).strftime('%Y%m%d')
        flow_df = cache.read_data('sector_flow_daily', start_date=start, end_date=date)

        if flow_df.empty or 'sector_name' not in flow_df.columns:
            return None

        flow_df = flow_df[flow_df['sector_type'] == 'industry']

        # 取最新日资金流入TOP5板块
        latest = flow_df[flow_df['trade_date'] == flow_df['trade_date'].max()]
        top5 = latest.nlargest(5, 'main_net')['sector_name'].tolist()

        fig, ax = plt.subplots(figsize=(12, 5))
        for sector in top5:
            df = flow_df[flow_df['sector_name'] == sector].sort_values('trade_date')
            if len(df) > 1:
                dates = pd.to_datetime(df['trade_date'], format='%Y%m%d')
                ax.plot(dates, df['main_net'].fillna(0), marker='o', label=sector, linewidth=2)

        ax.axhline(0, color='gray', linestyle='--', linewidth=0.8)
        ax.set_title(f'资金净流入趋势 - TOP5板块 ({date})', fontsize=14, fontweight='bold')
        ax.set_xlabel('日期', fontsize=11)
        ax.set_ylabel('净流入 (亿元)', fontsize=11)
        ax.legend(loc='upper left', fontsize=9)
        ax.xaxis.set_major_formatter(mdates.DateFormatter('%m-%d'))
        plt.xticks(rotation=30)
        plt.tight_layout()

        path = self.output_dir / f'{date}_chart_flow_trend.png'
        fig.savefig(path, dpi=150, bbox_inches='tight')
        plt.close(fig)
        logger.info(f"图表已保存: {path}")
        return str(path)

    def _chart_heatmap(self, ranking_df: pd.DataFrame, date: str) -> str:
        """Z-Score热力图（极简版：只看最强/最弱各15个板块的综合Z-Score）"""
        df = ranking_df.copy()
        if 'z_composite' not in df.columns:
            return None

        # 只取最强15 + 最弱15，共30个板块
        top15 = df.nlargest(15, 'z_composite')
        bottom15 = df.nsmallest(15, 'z_composite')
        plot_df = pd.concat([bottom15.iloc[::-1], top15])

        data = plot_df[['z_composite']].fillna(0).values
        y_labels = plot_df['sector_name'].tolist()

        # 每个板块占0.5英寸高度，宽度固定8英寸，字体放大
        fig, ax = plt.subplots(figsize=(8, max(8, len(plot_df) * 0.5)))
        im = ax.imshow(data, cmap='RdYlGn', aspect='auto', vmin=-3, vmax=3)

        # 只显示一列：综合Z-Score
        ax.set_xticks([0])
        ax.set_xticklabels(['综合Z-Score'], fontsize=12)
        ax.set_yticks(range(len(y_labels)))
        ax.set_yticklabels(y_labels, fontsize=11)

        # 数值标签放大
        for i in range(len(y_labels)):
            val = data[i, 0]
            text_color = 'white' if abs(val) > 1.5 else 'black'
            ax.text(0, i, f'{val:.2f}',
                    ha="center", va="center", color=text_color, fontsize=11, fontweight='bold')

        ax.set_title(f'板块Z-Score热力图 ({date})  — 最强15 vs 最弱15', fontsize=14, fontweight='bold')
        fig.colorbar(im, ax=ax, label='Z-Score')
        plt.tight_layout()

        path = self.output_dir / f'{date}_chart_heatmap.png'
        fig.savefig(path, dpi=120, bbox_inches='tight')
        plt.close(fig)
        logger.info(f"图表已保存: {path}")
        return str(path)

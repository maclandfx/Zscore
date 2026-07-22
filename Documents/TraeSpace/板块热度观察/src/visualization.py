"""
可视化模块
使用Plotly创建热力图、时间序列图等可视化组件
"""

import pandas as pd
import numpy as np
import plotly.graph_objects as go
import plotly.express as px
from plotly.subplots import make_subplots
from loguru import logger
from typing import List, Optional
from pathlib import Path

from utils import load_config, PROJECT_ROOT


class SectorHeatmap:
    """板块热力图生成器"""
    
    def __init__(self, config: dict = None):
        """
        初始化
        
        Args:
            config: 配置字典
        """
        self.config = config or load_config()
        self.colorscale = self.config['visualization']['heatmap_colorscheme']
        self.width = self.config['visualization']['heatmap_width']
        self.height = self.config['visualization']['heatmap_height']
    
    def create_heatmap(self, matrix: pd.DataFrame,
                       title: str = "板块Z-Score热力图") -> go.Figure:
        """
        创建板块热力图
        
        Args:
            matrix: 比价矩阵，包含各板块的Z-Score值
            title: 图表标题
        
        Returns:
            Plotly热力图对象
        """
        # 准备数据
        zscore_cols = ['z_price', 'z_flow', 'z_turnover', 'z_vol', 'z_composite']
        available_cols = [col for col in zscore_cols if col in matrix.columns]
        
        if len(available_cols) == 0:
            logger.warning("没有可用的Z-Score数据")
            return None
        
        # 提取数据
        z_values = matrix[available_cols].values
        sector_names = matrix.index.tolist()
        dimension_names = [col.replace('z_', '').replace('_', ' ') for col in available_cols]
        
        # 创建热力图
        fig = go.Figure(data=go.Heatmap(
            z=z_values,
            x=dimension_names,
            y=sector_names,
            colorscale=self.colorscale,
            zmid=0,  # 以0为中心
            zmin=-3,
            zmax=3,
            text=np.round(z_values, 2),
            texttemplate="%{text}",
            textfont={"size": 10},
            hovertemplate="板块: %{y}<br>维度: %{x}<br>Z-Score: %{z:.2f}<extra></extra>",
            colorbar=dict(
                title=dict(text="Z-Score", side="right"),
                thickness=20,
                len=0.8
            )
        ))
        
        # 更新布局
        fig.update_layout(
            title=dict(
                text=title,
                x=0.5,
                xanchor='center',
                font=dict(size=20)
            ),
            xaxis=dict(
                title="维度",
                tickangle=0,
                side='top'
            ),
            yaxis=dict(
                title="板块",
                autorange='reversed'  # 从上到下排列
            ),
            width=self.width,
            height=self.height,
            margin=dict(l=100, r=50, t=100, b=50),
            paper_bgcolor='white',
            plot_bgcolor='white'
        )
        
        logger.info(f"热力图创建完成，共{len(sector_names)}个板块")
        return fig
    
    def create_ranking_heatmap(self, matrix: pd.DataFrame,
                               top_n: int = 10,
                               bottom_n: int = 10) -> go.Figure:
        """
        创建排名热力图（只显示TOP和BOTTOM）
        
        Args:
            matrix: 比价矩阵
            top_n: 显示前N名
            bottom_n: 显示后N名
        
        Returns:
            Plotly热力图
        """
        # 获取TOP和BOTTOM
        top_sectors = matrix.nlargest(top_n, 'z_composite')
        bottom_sectors = matrix.nsmallest(bottom_n, 'z_composite')
        
        # 合并
        combined = pd.concat([top_sectors, bottom_sectors])
        
        # 创建热力图
        fig = self.create_heatmap(combined, title="板块Z-Score排名热力图")
        
        return fig
    
    def save_heatmap(self, fig: go.Figure, filename: str):
        """
        保存热力图
        
        Args:
            fig: Plotly图表对象
            filename: 文件名
        """
        output_dir = PROJECT_ROOT / "output" / "heatmaps"
        output_dir.mkdir(parents=True, exist_ok=True)
        
        filepath = output_dir / filename
        
        # 保存为HTML（交互式）
        fig.write_html(str(filepath.with_suffix('.html')))
        
        # 保存为PNG（静态）
        try:
            fig.write_image(str(filepath.with_suffix('.png')))
        except Exception as e:
            logger.warning(f"保存PNG失败: {e}")
        
        logger.info(f"热力图已保存: {filepath}")


class TimeSeriesChart:
    """时间序列图生成器"""
    
    def __init__(self, config: dict = None):
        """
        初始化
        
        Args:
            config: 配置字典
        """
        self.config = config or load_config()
        self.window = self.config['visualization']['timeseries_window']
    
    def create_sector_timeseries(self, zscore_df: pd.DataFrame,
                                  sector_name: str,
                                  dimensions: List[str] = None) -> go.Figure:
        """
        创建单个板块的Z-Score时间序列图
        
        Args:
            zscore_df: Z-Score历史数据
            sector_name: 板块名称
            dimensions: 要显示的维度列表
        
        Returns:
            Plotly时间序列图
        """
        # 筛选板块数据
        sector_col = 'sector_name' if 'sector_name' in zscore_df.columns else 'sector_code'
        sector_data = zscore_df[zscore_df[sector_col] == sector_name].sort_values('trade_date')
        
        if len(sector_data) == 0:
            logger.warning(f"板块 {sector_name} 无数据")
            return None
        
        # 默认维度
        if dimensions is None:
            dimensions = ['z_price', 'z_flow', 'z_turnover', 'z_vol', 'z_composite']
        
        available_dims = [d for d in dimensions if d in sector_data.columns]
        
        # 创建图表
        fig = go.Figure()
        
        # 颜色映射
        colors = {
            'z_price': '#1f77b4',
            'z_flow': '#ff7f0e',
            'z_turnover': '#2ca02c',
            'z_vol': '#d62728',
            'z_composite': '#9467bd'
        }
        
        # 添加各维度曲线
        for dim in available_dims:
            fig.add_trace(go.Scatter(
                x=sector_data['trade_date'],
                y=sector_data[dim],
                name=dim.replace('z_', ''),
                line=dict(color=colors.get(dim, 'gray'), width=2),
                mode='lines',
                hovertemplate=dim + ": %{y:.2f}<extra></extra>"
            ))
        
        # 添加阈值线
        fig.add_hline(y=2, line_dash="dash", line_color="red",
                      annotation_text="过热阈值(+2)", annotation_position="right")
        fig.add_hline(y=-2, line_dash="dash", line_color="green",
                      annotation_text="冷门阈值(-2)", annotation_position="right")
        fig.add_hline(y=0, line_dash="dot", line_color="gray",
                      annotation_text="中性", annotation_position="right")
        
        # 更新布局
        fig.update_layout(
            title=dict(
                text=f"{sector_name} Z-Score历史走势",
                x=0.5,
                xanchor='center'
            ),
            xaxis=dict(title="日期"),
            yaxis=dict(title="Z-Score", range=[-3.5, 3.5]),
            hovermode='x unified',
            legend=dict(
                orientation="h",
                yanchor="bottom",
                y=1.02,
                xanchor="right",
                x=1
            ),
            height=500,
            width=900,
            margin=dict(l=50, r=50, t=80, b=50)
        )
        
        return fig
    
    def create_multi_sector_timeseries(self, zscore_df: pd.DataFrame,
                                        sectors: List[str],
                                        dimension: str = 'z_composite') -> go.Figure:
        """
        创建多板块对比时间序列图
        
        Args:
            zscore_df: Z-Score历史数据
            sectors: 板块列表
            dimension: 对比的维度
        
        Returns:
            Plotly时间序列图
        """
        sector_col = 'sector_name' if 'sector_name' in zscore_df.columns else 'sector_code'
        
        fig = go.Figure()
        
        # 颜色列表
        colors = px.colors.qualitative.Plotly
        
        for i, sector in enumerate(sectors):
            sector_data = zscore_df[zscore_df[sector_col] == sector].sort_values('trade_date')
            
            if len(sector_data) == 0 or dimension not in sector_data.columns:
                continue
            
            fig.add_trace(go.Scatter(
                x=sector_data['trade_date'],
                y=sector_data[dimension],
                name=sector,
                line=dict(color=colors[i % len(colors)], width=2),
                mode='lines',
                hovertemplate=sector + ": %{y:.2f}<extra></extra>"
            ))
        
        # 添加阈值线
        fig.add_hline(y=2, line_dash="dash", line_color="red",
                      annotation_text="过热")
        fig.add_hline(y=-2, line_dash="dash", line_color="green",
                      annotation_text="冷门")
        
        # 更新布局
        fig.update_layout(
            title=dict(
                text=f"板块{dimension.replace('z_', '')}对比走势",
                x=0.5,
                xanchor='center'
            ),
            xaxis=dict(title="日期"),
            yaxis=dict(title="Z-Score", range=[-3.5, 3.5]),
            hovermode='x unified',
            legend=dict(
                orientation="h",
                yanchor="bottom",
                y=1.02,
                xanchor="right",
                x=1
            ),
            height=500,
            width=1000
        )
        
        return fig
    
    def create_scissors_chart(self, zscore_df: pd.DataFrame,
                              top_sectors: List[str],
                              bottom_sectors: List[str]) -> go.Figure:
        """
        创建剪刀差图（强势板块与弱势板块的分化）
        
        Args:
            zscore_df: Z-Score数据
            top_sectors: 强势板块列表
            bottom_sectors: 弱势板块列表
        
        Returns:
            Plotly图表
        """
        sector_col = 'sector_name' if 'sector_name' in zscore_df.columns else 'sector_code'
        
        # 计算强势板块平均值
        top_data = zscore_df[zscore_df[sector_col].isin(top_sectors)]
        top_avg = top_data.groupby('trade_date')['z_composite'].mean()
        
        # 计算弱势板块平均值
        bottom_data = zscore_df[zscore_df[sector_col].isin(bottom_sectors)]
        bottom_avg = bottom_data.groupby('trade_date')['z_composite'].mean()
        
        # 计算剪刀差
        scissors_diff = top_avg - bottom_avg
        
        # 创建子图
        fig = make_subplots(rows=2, cols=1,
                           subplot_titles=('强势vs弱势板块', '剪刀差'),
                           vertical_spacing=0.15)
        
        # 第一子图：强势和弱势曲线
        fig.add_trace(go.Scatter(
            x=top_avg.index, y=top_avg,
            name='强势板块平均',
            line=dict(color='red', width=2),
            mode='lines'
        ), row=1, col=1)
        
        fig.add_trace(go.Scatter(
            x=bottom_avg.index, y=bottom_avg,
            name='弱势板块平均',
            line=dict(color='green', width=2),
            mode='lines'
        ), row=1, col=1)
        
        # 第二子图：剪刀差
        fig.add_trace(go.Scatter(
            x=scissors_diff.index, y=scissors_diff,
            name='剪刀差',
            line=dict(color='blue', width=2),
            mode='lines',
            fill='tozeroy',
            fillcolor='rgba(0,100,255,0.2)'
        ), row=2, col=1)
        
        # 更新布局
        fig.update_layout(
            title=dict(
                text="板块剪刀差分析",
                x=0.5,
                xanchor='center'
            ),
            height=700,
            width=1000,
            showlegend=True
        )
        
        fig.update_xaxes(title_text="日期", row=2, col=1)
        fig.update_yaxes(title_text="Z-Score", row=1, col=1)
        fig.update_yaxes(title_text="剪刀差", row=2, col=1)
        
        return fig


class RankingTable:
    """排名表格生成器"""
    
    def __init__(self):
        pass
    
    def create_ranking_table(self, matrix: pd.DataFrame,
                             sort_by: str = 'z_composite') -> go.Figure:
        """
        创建排名表格
        
        Args:
            matrix: 比价矩阵
            sort_by: 排序字段
        
        Returns:
            Plotly表格图
        """
        # 排序
        sorted_df = matrix.sort_values(sort_by, ascending=False).reset_index()
        
        # 添加排名列
        sorted_df['排名'] = range(1, len(sorted_df) + 1)
        
        # 添加信号状态列
        sorted_df['信号'] = sorted_df['z_composite'].apply(self._get_signal_status)
        
        # 选择显示列
        display_cols = ['排名', sorted_df.columns[0], 'z_price', 'z_flow', 
                       'z_turnover', 'z_vol', 'z_composite', '信号']
        available_cols = [col for col in display_cols if col in sorted_df.columns]
        
        # 创建表格
        fig = go.Figure(data=[go.Table(
            header=dict(
                values=available_cols,
                fill_color='paleturquoise',
                align='center',
                font=dict(size=12, weight='bold')
            ),
            cells=dict(
                values=[sorted_df[col] for col in available_cols],
                fill_color=[
                    ['white' if i % 2 == 0 else 'lightgrey' 
                     for i in range(len(sorted_df))]
                    for _ in available_cols
                ],
                align='center',
                font=dict(size=11),
                format=['', '', '.2f', '.2f', '.2f', '.2f', '.2f', '']
            )
        )])
        
        fig.update_layout(
            title=dict(
                text="板块Z-Score排名",
                x=0.5,
                xanchor='center'
            ),
            height=600,
            width=800
        )
        
        return fig
    
    def _get_signal_status(self, zscore: float) -> str:
        """获取信号状态"""
        if zscore > 2.5:
            return '🔴极度过热'
        elif zscore > 2.0:
            return '🟠过热预警'
        elif zscore > 1.0:
            return '🟢正常强势'
        elif zscore > -0.5:
            return '⚪正常区间'
        elif zscore > -2.0:
            return '🔵即将启动'
        else:
            return '🟣极度低迷'


class ZScoreBarChart:
    """Z-Score横向条形图 - 直观对比各板块超买超卖"""
    
    def __init__(self):
        pass
    
    def create_zscore_bar(self, matrix: pd.DataFrame, 
                          title: str = "板块Z-Score对比") -> go.Figure:
        """
        创建Z-Score横向条形图
        
        Args:
            matrix: 比价矩阵，需包含z_composite列
            title: 图表标题
        
        Returns:
            Plotly条形图
        """
        # 按Z-Score排序
        df = matrix.copy()
        df = df.sort_values('z_composite', ascending=True)
        
        # 根据Z-Score值设置颜色
        colors = []
        for z in df['z_composite']:
            if z > 2.0:
                colors.append('#d73027')  # 深红 - 极度过热
            elif z > 1.0:
                colors.append('#fc8d59')  # 橙红 - 过热
            elif z > 0:
                colors.append('#fee08b')  # 黄 - 偏强
            elif z > -1.0:
                colors.append('#e0f3f8')  # 浅蓝 - 偏弱
            elif z > -2.0:
                colors.append('#91bfdb')  # 蓝 - 偏冷
            else:
                colors.append('#4575b4')  # 深蓝 - 极度过冷
        
        # 创建条形图
        fig = go.Figure()
        
        fig.add_trace(go.Bar(
            y=df.index,
            x=df['z_composite'],
            orientation='h',
            marker=dict(
                color=colors,
                line=dict(color='rgba(0,0,0,0.3)', width=1)
            ),
            text=[f"{z:.2f}" for z in df['z_composite']],
            textposition='outside',
            textfont=dict(size=11),
            hovertemplate="%{y}<br>Z-Score: %{x:.2f}<extra></extra>"
        ))
        
        # 添加超买超卖区域背景
        fig.add_vrect(x0=2, x1=3.5, fillcolor="red", opacity=0.1, 
                      annotation_text="超买区", annotation_position="top right")
        fig.add_vrect(x0=-3.5, x1=-2, fillcolor="blue", opacity=0.1,
                      annotation_text="超卖区", annotation_position="top left")
        
        # 添加零线
        fig.add_vline(x=0, line_dash="solid", line_color="gray", line_width=2)
        
        # 添加阈值线
        fig.add_vline(x=2, line_dash="dash", line_color="red", line_width=1.5)
        fig.add_vline(x=-2, line_dash="dash", line_color="blue", line_width=1.5)
        
        # 更新布局
        fig.update_layout(
            title=dict(
                text=title,
                x=0.5,
                xanchor='center',
                font=dict(size=18, color='#333')
            ),
            xaxis=dict(
                title="Z-Score (标准化得分)",
                range=[-3.5, 3.5],
                zeroline=True,
                zerolinecolor='gray',
                zerolinewidth=2,
                gridcolor='lightgray'
            ),
            yaxis=dict(
                title="",
                tickfont=dict(size=12)
            ),
            plot_bgcolor='white',
            paper_bgcolor='white',
            height=max(600, len(df) * 25),  # 根据板块数量调整高度
            width=900,
            margin=dict(l=120, r=80, t=80, b=60),
            showlegend=False
        )
        
        return fig


class KlineWithZScore:
    """K线图叠加Z-Score - 价格与Z-Score偏离对比（A股风格）"""
    
    def __init__(self):
        pass
    
    def create_kline_zscore_chart(self, price_df: pd.DataFrame,
                                   zscore_series: pd.Series,
                                   sector_name: str) -> go.Figure:
        """
        创建K线图叠加Z-Score图（参考sector_v11风格：分色区域填充）
        """
        # 优先使用复权价格列
        close_col = 'close_adj' if 'close_adj' in price_df.columns else 'close'
        open_col = 'open_adj' if 'open_adj' in price_df.columns else 'open'
        high_col = 'high_adj' if 'high_adj' in price_df.columns else 'high'
        low_col = 'low_adj' if 'low_adj' in price_df.columns else 'low'
        
        # 创建子图，共享X轴
        fig = make_subplots(
            rows=2, cols=1,
            shared_xaxes=True,
            vertical_spacing=0.04,
            row_heights=[0.6, 0.4],
            subplot_titles=(f'{sector_name}', 'Z-Score')
        )
        
        # 第一子图：K线（A股风格：红涨绿跌）
        fig.add_trace(go.Candlestick(
            x=price_df['trade_date'],
            open=price_df[open_col],
            high=price_df[high_col],
            low=price_df[low_col],
            close=price_df[close_col],
            name='K线',
            increasing_line_color='#dc2626',
            decreasing_line_color='#16a34a',
            increasing_fillcolor='#dc2626',
            decreasing_fillcolor='#16a34a'
        ), row=1, col=1)
        
        # MA均线（参考图配色：MA5蓝、MA10绿、MA20橙）
        if close_col in price_df.columns:
            price_df['ma5'] = price_df[close_col].rolling(5).mean()
            price_df['ma10'] = price_df[close_col].rolling(10).mean()
            price_df['ma20'] = price_df[close_col].rolling(20).mean()
            
            fig.add_trace(go.Scatter(
                x=price_df['trade_date'], y=price_df['ma5'], name='MA5',
                line=dict(color='#4472C4', width=1.2), hoverinfo='skip'
            ), row=1, col=1)
            fig.add_trace(go.Scatter(
                x=price_df['trade_date'], y=price_df['ma10'], name='MA10',
                line=dict(color='#70AD47', width=1.2), hoverinfo='skip'
            ), row=1, col=1)
            fig.add_trace(go.Scatter(
                x=price_df['trade_date'], y=price_df['ma20'], name='MA20',
                line=dict(color='#FFC000', width=1.2), hoverinfo='skip'
            ), row=1, col=1)
        
        # 第二子图：Z-Score（参考图风格：分色区域填充）
        dates = zscore_series.index
        zs = zscore_series.values
        
        # 超买区域填充（Z > +2，红色）
        zs_clipped_high = np.where(zs > 2, zs, 2)
        fig.add_trace(go.Scatter(
            x=dates, y=zs_clipped_high, name='超买区',
            fill='tozeroy', fillcolor='rgba(220,38,38,0.15)',
            line=dict(color='rgba(0,0,0,0)'), hoverinfo='skip', showlegend=False
        ), row=2, col=1)
        
        # 超卖区域填充（Z < -2，绿色）
        zs_clipped_low = np.where(zs < -2, zs, -2)
        fig.add_trace(go.Scatter(
            x=dates, y=zs_clipped_low, name='超卖区',
            fill='tozeroy', fillcolor='rgba(22,163,74,0.15)',
            line=dict(color='rgba(0,0,0,0)'), hoverinfo='skip', showlegend=False
        ), row=2, col=1)
        
        # Z-Score主线（紫色）
        fig.add_trace(go.Scatter(
            x=dates, y=zs, name='Z-Score',
            line=dict(color='#7030A0', width=1.5),
            hovertemplate='Z-Score: %{y:.2f}<extra></extra>'
        ), row=2, col=1)
        
        # 阈值线
        fig.add_hline(y=2, line_dash="dash", line_color="#dc2626",
                      line_width=1, row=2, col=1)
        fig.add_hline(y=1, line_dash="dash", line_color="rgba(220,38,38,0.5)",
                      line_width=0.8, row=2, col=1)
        fig.add_hline(y=0, line_dash="solid", line_color="#94a3b8",
                      line_width=0.8, row=2, col=1)
        fig.add_hline(y=-1, line_dash="dash", line_color="rgba(22,163,74,0.5)",
                      line_width=0.8, row=2, col=1)
        fig.add_hline(y=-2, line_dash="dash", line_color="#16a34a",
                      line_width=1, row=2, col=1)
        
        # 更新布局
        fig.update_layout(
            title=dict(
                text=f"{sector_name} - 价格与Z-Score偏离分析",
                x=0.5, xanchor='center', font=dict(size=16)
            ),
            height=700, width=1000,
            showlegend=True,
            legend=dict(orientation="h", yanchor="bottom", y=1.02,
                       xanchor="right", x=1),
            xaxis_rangeslider_visible=False,
            hovermode='x unified',
            plot_bgcolor='white', paper_bgcolor='white'
        )
        
        # 更新Y轴
        fig.update_yaxes(title_text="价格", row=1, col=1, gridcolor='#f1f5f9')
        fig.update_yaxes(title_text="Z-Score", range=[-4, 4], row=2, col=1,
                         gridcolor='#f1f5f9')
        fig.update_xaxes(title_text="日期", row=2, col=1)
        
        return fig


def create_demo_visualization():
    """
    创建演示可视化
    """
    logger.info("=== 可视化演示 ===")
    
    # 创建模拟数据
    np.random.seed(42)
    dates = pd.date_range('2024-01-01', '2024-03-31', freq='B')
    sectors = ['半导体', '银行', '医药', '新能源', '食品饮料', '有色金属', 
               '计算机', '通信', '军工', '房地产']
    
    # 模拟Z-Score数据
    zscore_data = []
    for sector in sectors:
        base_z = np.random.uniform(-1, 1)
        for date in dates:
            zscore_data.append({
                'sector_name': sector,
                'trade_date': date.strftime('%Y%m%d'),
                'z_price': base_z + np.random.normal(0, 0.3),
                'z_flow': base_z + np.random.normal(0, 0.4),
                'z_turnover': np.random.normal(0, 0.5),
                'z_vol': np.random.normal(0, 0.3),
                'z_composite': base_z + np.random.normal(0, 0.2)
            })
    
    zscore_df = pd.DataFrame(zscore_data)
    
    # 构建最新比价矩阵
    latest_date = zscore_df['trade_date'].max()
    matrix = zscore_df[zscore_df['trade_date'] == latest_date].set_index('sector_name')
    matrix = matrix[['z_price', 'z_flow', 'z_turnover', 'z_vol', 'z_composite']]
    
    # 1. 创建热力图
    heatmap = SectorHeatmap()
    fig_heatmap = heatmap.create_heatmap(matrix)
    heatmap.save_heatmap(fig_heatmap, "demo_heatmap")
    
    # 2. 创建时间序列图
    timeseries = TimeSeriesChart()
    fig_ts = timeseries.create_sector_timeseries(zscore_df, '半导体')
    
    # 3. 创建多板块对比图
    fig_multi = timeseries.create_multi_sector_timeseries(
        zscore_df, 
        ['半导体', '银行', '医药', '新能源'],
        'z_composite'
    )
    
    # 4. 创建排名表格
    ranking = RankingTable()
    fig_table = ranking.create_ranking_table(matrix)
    
    logger.info("演示可视化创建完成")
    
    return fig_heatmap, fig_ts, fig_multi, fig_table


if __name__ == '__main__':
    from utils import setup_logger
    setup_logger()
    
    create_demo_visualization()
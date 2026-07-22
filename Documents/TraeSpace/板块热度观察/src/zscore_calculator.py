"""
Z-Score计算模块
实现四维偏差信号计算和综合比价得分
"""

import pandas as pd
import numpy as np
from loguru import logger
from typing import Dict, List, Optional

from utils import load_config, save_data, PROJECT_ROOT

import re


def _normalize_sector_name(name: str) -> str:
    """去掉板块名称中的罗马数字后缀（如 Ⅱ/Ⅲ/Ⅱ级/Ⅲ级）"""
    if not isinstance(name, str):
        return name
    return re.sub(r'[ⅡⅢⅠⅣⅤⅥⅶⅷⅸⅩ]+级?$', '', name).strip()


class ZScoreCalculator:
    """Z-Score计算器"""
    
    def __init__(self, config: dict = None):
        """
        初始化计算器
        
        Args:
            config: 配置字典
        """
        self.config = config or load_config()
        self.window = self.config['zscore']['window']
        self.weights = self.config['zscore']['weights']
        self.thresholds = self.config['zscore']['thresholds']
    
    def compute_rolling_zscore(self, series: pd.Series,
                               window: int = None) -> pd.Series:
        """
        计算滚动Z-Score

        Args:
            series: 输入序列
            window: 滚动窗口

        Returns:
            Z-Score序列
        """
        if window is None:
            window = self.window

        # 动态调整窗口：不超过可用数据长度（至少3条才能计算有意义的ZSCORE）
        effective_window = min(window, max(3, len(series)))

        # min_periods 允许部分数据计算（至少1条），避免全NaN导致结果缺失
        min_periods = max(1, effective_window // 2)
        rolling_mean = series.rolling(effective_window, min_periods=min_periods).mean()
        rolling_std = series.rolling(effective_window, min_periods=min_periods).std()

        # 避免除零
        zscore = (series - rolling_mean) / rolling_std.replace(0, np.nan)

        return zscore
    
    def compute_price_zscore(self, price_df: pd.DataFrame,
                             benchmark_df: pd.DataFrame = None) -> pd.DataFrame:
        """
        计算价格强度Z-Score
        
        Args:
            price_df: 板块价格数据，需包含 pct_chg, close, trade_date, sector_code
            benchmark_df: 基准指数数据
        
        Returns:
            包含价格Z-Score的数据框
        """
        df = price_df.copy()
        
        # 列名兼容性处理（Tushare sw_daily 使用 ts_code/name，而非 sector_code/sector_name）
        if 'sector_code' not in df.columns and 'ts_code' in df.columns:
            df['sector_code'] = df['ts_code']
        if 'sector_name' not in df.columns and 'name' in df.columns:
            df['sector_name'] = df['name']
        
        # pct_chg 兜底计算：如果全部为 null，从 close 列计算
        if 'pct_chg' in df.columns and df['pct_chg'].isna().all() and 'close' in df.columns:
            logger.warning("pct_chg 全部为 null，从 close 列计算涨跌幅")
            df = df.sort_values(['sector_code', 'trade_date'])
            df['pct_chg'] = df.groupby('sector_code')['close'].pct_change() * 100
        
        if benchmark_df is not None and 'pct_chg' in benchmark_df.columns:
            # 计算相对基准的涨跌幅
            benchmark_pct = benchmark_df.set_index('trade_date')['pct_chg']
            df['relative_pct'] = df.apply(
                lambda row: (row['pct_chg'] if pd.notna(row['pct_chg']) else 0)
                            - (benchmark_pct.get(row['trade_date'], 0)
                               if pd.notna(benchmark_pct.get(row['trade_date'], 0)) else 0),
                axis=1
            )
            # 计算相对强度的累积值
            df['relative_strength'] = df.groupby('sector_code')['relative_pct'].cumsum()
            # 计算相对强度的Z-Score
            df['z_price'] = df.groupby('sector_code')['relative_strength'].transform(
                lambda x: self.compute_rolling_zscore(x, self.window)
            )
        else:
            # 直接计算涨跌幅的Z-Score
            df['z_price'] = df.groupby('sector_code')['pct_chg'].transform(
                lambda x: self.compute_rolling_zscore(x, self.window)
            )
        
        logger.info(f"价格强度Z-Score计算完成")
        return df
    
    def compute_flow_zscore(self, flow_df: pd.DataFrame,
                            market_cap_col: str = None) -> pd.DataFrame:
        """
        计算资金流Z-Score（支持市值标准化）
        
        Args:
            flow_df: 资金流向数据，需包含 net_mf_vol 或 net_mf_amount
            market_cap_col: 市值列名（如 'total_mv'），提供时自动做市值标准化
        
        Returns:
            包含资金流Z-Score的数据框
        """
        df = flow_df.copy()
        
        # 使用大单净流入量计算Z-Score
        flow_col = 'net_mf_vol' if 'net_mf_vol' in df.columns else 'net_mf_amount'
        
        if flow_col in df.columns:
            # 市值标准化：将绝对金额转为流通市值比例，消除大市值偏差
            if market_cap_col and market_cap_col in df.columns:
                # net_inflow / total_mv → 资金流入强度（单位：元/元市值）
                df['_flow_intensity'] = df[flow_col] / df[market_cap_col].replace(0, np.nan)
                df['z_flow'] = df.groupby('sector_name')['_flow_intensity'].transform(
                    lambda x: self.compute_rolling_zscore(x, self.window)
                )
                df.drop(columns=['_flow_intensity'], inplace=True, errors='ignore')
                logger.info(f"资金流Z-Score计算完成（市值标准化，除以 {market_cap_col}）")
            else:
                df['z_flow'] = df.groupby('sector_name')[flow_col].transform(
                    lambda x: self.compute_rolling_zscore(x, self.window)
                )
                logger.info(f"资金流Z-Score计算完成（绝对金额模式）")
        else:
            df['z_flow'] = np.nan
            logger.info(f"资金流Z-Score计算完成（无资金流数据，填充NaN）")
        
        return df
    
    def compute_turnover_zscore(self, turnover_df: pd.DataFrame) -> pd.DataFrame:
        """
        计算拥挤度Z-Score（基于换手率）
        
        Args:
            turnover_df: 换手率数据
        
        Returns:
            包含拥挤度Z-Score的数据框
        """
        df = turnover_df.copy()
        
        turnover_col = 'avg_turnover_rate' if 'avg_turnover_rate' in df.columns else 'turnover_rate'
        
        if turnover_col in df.columns:
            df['z_turnover'] = df.groupby('sector_name')[turnover_col].transform(
                lambda x: self.compute_rolling_zscore(x, self.window)
            )
        else:
            df['z_turnover'] = np.nan
        
        logger.info(f"拥挤度Z-Score计算完成")
        return df
    
    def compute_volatility_zscore(self, price_df: pd.DataFrame) -> pd.DataFrame:
        """
        计算波动率Z-Score
        
        Args:
            price_df: 价格数据
        
        Returns:
            包含波动率Z-Score的数据框
        """
        df = price_df.copy()
        
        # 列名兼容性处理
        if 'sector_code' not in df.columns and 'ts_code' in df.columns:
            df['sector_code'] = df['ts_code']
        if 'sector_name' not in df.columns and 'name' in df.columns:
            df['sector_name'] = df['name']
        
        if 'pct_chg' in df.columns:
            # 从配置读取波动率窗口参数
            vol_cfg = self.config.get('zscore', {}).get('volatility', {})
            vol_calc_window = vol_cfg.get('calc_window', 5)
            vol_z_window = vol_cfg.get('z_window', 10)

            df['volatility'] = df.groupby('sector_code')['pct_chg'].transform(
                lambda x: x.rolling(min(vol_calc_window, max(3, len(x)))).std() * np.sqrt(252)
            )
            df['z_vol'] = df.groupby('sector_code')['volatility'].transform(
                lambda x: self.compute_rolling_zscore(x, min(vol_z_window, max(3, len(x))))
            )
        else:
            df['z_vol'] = np.nan
        
        logger.info(f"波动率Z-Score计算完成")
        return df
    
    def compute_composite_score(self, zscore_df: pd.DataFrame) -> pd.DataFrame:
        """
        计算综合比价得分（支持四因子/五因子自动切换）

        Args:
            zscore_df: 包含各维度Z-Score的数据框
        
        Returns:
            包含综合得分的数据框
        """
        df = zscore_df.copy()
        
        # 权重（兼容旧配置无margin字段）
        w_price = self.weights.get('price', 0.35)
        w_flow = self.weights.get('flow', 0.35)
        w_turnover = self.weights.get('turnover', -0.20)
        w_vol = self.weights.get('volatility', -0.10)
        w_margin = self.weights.get('margin', 0)
        
        # 安全获取各维度Z-Score（某些数据源可能不可用）
        z_price = df.get('z_price', pd.Series(0, index=df.index)).fillna(0)
        z_flow = df.get('z_flow', pd.Series(0, index=df.index)).fillna(0)
        z_turnover = df.get('z_turnover', pd.Series(0, index=df.index)).fillna(0)
        z_vol = df.get('z_vol', pd.Series(0, index=df.index)).fillna(0)
        z_margin = df.get('z_margin', pd.Series(0, index=df.index)).fillna(0)
        
        # 动态调整权重：缺失维度归零，权重重新归一化
        available_weights = 0
        if 'z_price' in df.columns:
            available_weights += w_price
        if 'z_flow' in df.columns:
            available_weights += w_flow
        if 'z_turnover' in df.columns:
            available_weights += w_turnover
        if 'z_vol' in df.columns:
            available_weights += w_vol
        if 'z_margin' in df.columns and w_margin != 0:
            available_weights += w_margin
        
        if available_weights > 0:
            scale = 1.0 / available_weights
        else:
            scale = 1.0
        
        # 计算综合得分
        composite = (
            z_price * w_price +
            z_flow * w_flow +
            z_turnover * w_turnover +
            z_vol * w_vol
        )
        if w_margin != 0:
            composite = composite + z_margin * w_margin
        df['z_composite'] = composite * scale
        
        dims = []
        if 'z_price' in df.columns: dims.append('price✓')
        else: dims.append('price✗')
        if 'z_flow' in df.columns: dims.append('flow✓')
        else: dims.append('flow✗')
        if 'z_turnover' in df.columns: dims.append('turnover✓')
        else: dims.append('turnover✗')
        if 'z_vol' in df.columns: dims.append('vol✓')
        else: dims.append('vol✗')
        if 'z_margin' in df.columns and w_margin != 0: dims.append('margin✓')
        
        logger.info(f"综合比价得分计算完成 ({', '.join(dims)})")
        return df
    
    def compute_all_zscores(self, price_df: pd.DataFrame,
                            flow_df: pd.DataFrame = None,
                            turnover_df: pd.DataFrame = None,
                            benchmark_df: pd.DataFrame = None,
                            margin_df: pd.DataFrame = None) -> pd.DataFrame:
        """
        计算所有维度的Z-Score
        
        Args:
            price_df: 价格数据
            flow_df: 资金流向数据
            turnover_df: 换手率数据
            benchmark_df: 基准指数数据
            margin_df: 板块级两融数据
        
        Returns:
            包含所有Z-Score的数据框
        """
        # 1. 价格强度Z-Score
        df = self.compute_price_zscore(price_df, benchmark_df)
        
        # 2. 波动率Z-Score
        df = self.compute_volatility_zscore(df)
        
        # 3. 合并资金流数据
        if flow_df is not None:
            flow_df = self.compute_flow_zscore(flow_df)
            # 合并到主数据框
            if 'sector_name' in df.columns and 'sector_name' in flow_df.columns:
                df['_name_key'] = df['sector_name'].apply(_normalize_sector_name)
                flow_df['_name_key'] = flow_df['sector_name'].apply(_normalize_sector_name)
                df = df.merge(
                    flow_df[['_name_key', 'trade_date', 'z_flow']],
                    on=['_name_key', 'trade_date'],
                    how='left'
                )
                df = df.drop(columns=['_name_key'])
                flow_df = flow_df.drop(columns=['_name_key'], errors='ignore')
                matched = df['z_flow'].notna().sum()
                logger.info(f"资金流合并完成: {matched}/{len(df)} 板块匹配成功 ({matched/len(df)*100:.0f}%)")
        
        # 4. 合并换手率数据
        if turnover_df is not None:
            turnover_df = self.compute_turnover_zscore(turnover_df)
            if 'sector_name' in df.columns and 'sector_name' in turnover_df.columns:
                df['_name_key_t'] = df['sector_name'].apply(_normalize_sector_name)
                turnover_df['_name_key_t'] = turnover_df['sector_name'].apply(_normalize_sector_name)
                df = df.merge(
                    turnover_df[['_name_key_t', 'trade_date', 'z_turnover']],
                    on=['_name_key_t', 'trade_date'],
                    how='left'
                )
                df = df.drop(columns=['_name_key_t'])
                turnover_df = turnover_df.drop(columns=['_name_key_t'], errors='ignore')
                matched_t = df['z_turnover'].notna().sum()
                logger.info(f"换手率合并完成: {matched_t}/{len(df)} 板块匹配成功 ({matched_t/len(df)*100:.0f}%)")
        
        # 4.5 合并两融数据
        if margin_df is not None and not margin_df.empty:
            margin_z = self.compute_margin_zscore(margin_df)
            if 'sector_name' in df.columns and 'sector_name' in margin_z.columns:
                df['_name_key_m'] = df['sector_name'].apply(_normalize_sector_name)
                margin_z['_name_key_m'] = margin_z['sector_name'].apply(_normalize_sector_name)
                df = df.merge(
                    margin_z[['_name_key_m', 'trade_date', 'z_margin']],
                    on=['_name_key_m', 'trade_date'],
                    how='left'
                )
                df = df.drop(columns=['_name_key_m'])
                matched_m = df['z_margin'].notna().sum()
                logger.info(f"两融合并完成: {matched_m}/{len(df)} 板块匹配成功 ({matched_m/len(df)*100:.0f}%)")
        
        # 5. 计算综合得分
        df = self.compute_composite_score(df)
        
        return df
    
    def compute_margin_zscore(self, margin_df: pd.DataFrame) -> pd.DataFrame:
        """
        计算融资情绪Z-Score（基于融资余额变化率）
        
        Args:
            margin_df: 板块级两融数据，需包含 sector_name, trade_date, rzye
        
        Returns:
            包含融资情绪Z-Score的数据框，新增 z_margin 列
        """
        df = margin_df.copy()
        
        if 'rzye' not in df.columns:
            df['z_margin'] = np.nan
            logger.info("融资情绪Z-Score计算完成（无rzye字段，填充NaN）")
            return df
        
        # 确保列名兼容
        if 'sector_name' not in df.columns and 'name' in df.columns:
            df['sector_name'] = df['name']
        
        # 按板块计算融资余额日变化率
        df = df.sort_values(['sector_name', 'trade_date'])
        df['rz_chg_rate'] = df.groupby('sector_name')['rzye'].pct_change()
        
        # 滚动Z-Score（与价格Z同窗口）
        df['z_margin'] = df.groupby('sector_name')['rz_chg_rate'].transform(
            lambda x: self.compute_rolling_zscore(x, self.window)
        )
        
        matched = df['z_margin'].notna().sum()
        logger.info(f"融资情绪Z-Score计算完成: {matched}/{len(df)} 板块有值")
        
        return df
    
    def get_signal_status(self, zscore: float) -> str:
        """
        根据Z-Score判断信号状态（六类信号系统）
        
        Args:
            zscore: Z-Score值
        
        Returns:
            信号状态描述
        """
        if zscore >= 2.0:
            return '超买'
        elif zscore >= 1.0:
            return '偏高'
        elif zscore >= 0:
            return '观望'
        elif zscore >= -1.0:
            return '观望'
        elif zscore >= -2.0:
            return '偏低'
        else:
            return '超卖'
    
    def get_signal_tag_class(self, zscore: float) -> str:
        """
        获取信号对应的CSS标签类名
        
        Args:
            zscore: Z-Score值
        
        Returns:
            CSS类名
        """
        signal = self.get_signal_status(zscore)
        tag_map = {
            '超买': 'tag-sell',
            '偏高': 'tag-neutral',
            '观望': 'tag-neutral',
            '偏低': 'tag-buy',
            '超卖': 'tag-buy',
        }
        return tag_map.get(signal, 'tag-neutral')
    
    def get_signal_position_advice(self, zscore: float) -> str:
        """
        根据信号获取建议仓位
        
        Args:
            zscore: Z-Score值
        
        Returns:
            建议仓位
        """
        signal = self.get_signal_status(zscore)
        advice_map = {
            '超买': '0%',
            '偏高': '10%',
            '观望': '-',
            '偏低': '10%',
            '超卖': '10%',
        }
        return advice_map.get(signal, '-')
    
    def build_comparison_matrix(self, zscore_df: pd.DataFrame,
                                trade_date: str) -> pd.DataFrame:
        """
        构建板块比价矩阵
        
        Args:
            zscore_df: Z-Score数据
            trade_date: 目标日期
        
        Returns:
            比价矩阵
        """
        # 提取当日数据
        daily_df = zscore_df[zscore_df['trade_date'] == trade_date].copy()
        
        if len(daily_df) == 0:
            logger.warning(f"日期 {trade_date} 无数据")
            return None
        
        # 构建矩阵（仅使用实际存在的列）
        all_cols = ['z_price', 'z_flow', 'z_turnover', 'z_vol', 'z_composite']
        matrix_cols = [c for c in all_cols if c in daily_df.columns]
        sector_col = 'sector_name' if 'sector_name' in daily_df.columns else 'sector_code'
        
        matrix = daily_df.set_index(sector_col)[matrix_cols].copy()
        
        # 添加信号状态
        matrix['signal'] = matrix['z_composite'].apply(self.get_signal_status)
        
        # 按综合得分排序
        matrix = matrix.sort_values('z_composite', ascending=False)
        
        logger.info(f"比价矩阵构建完成，共{len(matrix)}个板块")
        return matrix
    
    def get_top_sectors(self, matrix: pd.DataFrame, 
                        top_n: int = 5, 
                        by: str = 'z_composite') -> pd.DataFrame:
        """
        获取排名靠前的板块
        
        Args:
            matrix: 比价矩阵
            top_n: 数量
            by: 排序依据
        
        Returns:
            排名靠前的板块
        """
        return matrix.nlargest(top_n, by)
    
    def get_bottom_sectors(self, matrix: pd.DataFrame,
                           bottom_n: int = 5,
                           by: str = 'z_composite') -> pd.DataFrame:
        """
        获取排名靠后的板块
        
        Args:
            matrix: 比价矩阵
            bottom_n: 数量
            by: 排序依据
        
        Returns:
            排名靠后的板块
        """
        return matrix.nsmallest(bottom_n, by)
    
    def detect_launching_signals(self, zscore_df: pd.DataFrame,
                                  lookback: int = 5) -> pd.DataFrame:
        """
        检测即将启动信号（Z-Score从负转正）
        
        Args:
            zscore_df: Z-Score历史数据
            lookback: 回看天数
        
        Returns:
            检测到启动信号的板块
        """
        sector_col = 'sector_name' if 'sector_name' in zscore_df.columns else 'sector_code'
        
        launching_sectors = []
        
        for sector in zscore_df[sector_col].unique():
            sector_data = zscore_df[zscore_df[sector_col] == sector].sort_values('trade_date')
            
            if len(sector_data) < lookback + 1:
                continue
            
            recent = sector_data.tail(lookback + 1)
            
            # 检测条件：之前Z-Score < -1，最近突破 -0.5
            prev_z = recent.iloc[:-1]['z_composite'].mean()
            curr_z = recent.iloc[-1]['z_composite']
            
            if prev_z < -1 and curr_z > -0.5:
                launching_sectors.append({
                    'sector': sector,
                    'prev_z': prev_z,
                    'curr_z': curr_z,
                    'change': curr_z - prev_z,
                    'trade_date': recent.iloc[-1]['trade_date']
                })
        
        if launching_sectors:
            return pd.DataFrame(launching_sectors).sort_values('change', ascending=False)
        return None
    
    def detect_overheat_signals(self, matrix: pd.DataFrame) -> pd.DataFrame:
        """
        检测过热信号
        
        Args:
            matrix: 比价矩阵
        
        Returns:
            过热板块列表
        """
        overheat_threshold = self.thresholds['hot_warning']
        
        overheat = matrix[matrix['z_composite'] > overheat_threshold].copy()
        
        return overheat.sort_values('z_composite', ascending=False)


def calculate_zscore_for_demo():
    """
    演示Z-Score计算
    """
    logger.info("=== Z-Score计算演示 ===")
    
    # 创建模拟数据
    np.random.seed(42)
    dates = pd.date_range('2024-01-01', '2024-03-31', freq='B')
    sectors = ['半导体', '银行', '医药', '新能源', '食品饮料']
    
    # 模拟价格数据
    price_data = []
    for sector in sectors:
        base_price = 100
        for i, date in enumerate(dates):
            pct_chg = np.random.normal(0, 2)  # 模拟涨跌幅
            base_price = base_price * (1 + pct_chg/100)
            price_data.append({
                'sector_code': sector,
                'sector_name': sector,
                'trade_date': date.strftime('%Y%m%d'),
                'close': base_price,
                'pct_chg': pct_chg
            })
    
    price_df = pd.DataFrame(price_data)
    
    # 计算Z-Score
    calculator = ZScoreCalculator()
    zscore_df = calculator.compute_all_zscores(price_df)
    
    # 构建比价矩阵
    latest_date = zscore_df['trade_date'].max()
    matrix = calculator.build_comparison_matrix(zscore_df, latest_date)
    
    logger.info(f"\n最新比价矩阵 ({latest_date}):")
    print(matrix.round(2))
    
    # 检测信号
    top_sectors = calculator.get_top_sectors(matrix, 3)
    logger.info(f"\n强势板块TOP3:")
    print(top_sectors.round(2))
    
    return zscore_df, matrix


if __name__ == '__main__':
    from utils import setup_logger
    setup_logger()
    
    zscore_df, matrix = calculate_zscore_for_demo()
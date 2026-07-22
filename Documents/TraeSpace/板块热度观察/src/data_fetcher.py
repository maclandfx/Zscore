"""
数据获取模块
支持TUSHARE和必盈数据双数据源
"""

import time
import requests
import pandas as pd
import numpy as np
import tushare as ts
from pathlib import Path
from loguru import logger
from datetime import datetime, timedelta

from utils import (
    load_config, 
    rate_limit_delay, 
    save_data, 
    load_local_data,
    get_latest_trade_date,
    format_date,
    PROJECT_ROOT
)

from cache_manager import DataCacheManager
from tencent_api import fetch_tencent_realtime, fetch_tencent_valuation, fetch_index_realtime


class TushareDataFetcher:
    """TUSHARE数据获取器"""
    
    def __init__(self, token: str = None):
        """
        初始化TUSHARE API
        
        Args:
            token: TUSHARE token
        """
        config = load_config()
        self.token = token or config['api']['tushare']['token']
        self.pro = ts.pro_api(self.token)
        self.interval = config['api']['tushare'].get('interval', 0.1)
        logger.info("TUSHARE API初始化成功")
    
    def _call_with_limit(self, func, max_retries: int = 3, **kwargs):
        """
        带限流和指数退避重试的API调用

        Args:
            func: API函数
            max_retries: 最大重试次数
            **kwargs: 参数

        Returns:
            数据框
        """
        import time as _time
        for attempt in range(max_retries):
            rate_limit_delay(self.interval)
            try:
                result = func(**kwargs)
                return result
            except Exception as e:
                if attempt < max_retries - 1:
                    wait = 0.5 * (2 ** attempt)  # 0.5s, 1s, 2s
                    logger.warning(f"Tushare API 第{attempt+1}次调用失败，{wait:.1f}s 后重试: {e}")
                    _time.sleep(wait)
                else:
                    logger.error(f"Tushare API 调用失败(重试{max_retries}次): {e}")
                    return None
    
    def get_sw_industry_list(self) -> pd.DataFrame:
        """
        获取申万一级行业列表
        
        Returns:
            行业列表数据框
        """
        try:
            # 使用申万行业分类接口
            df = self._call_with_limit(
                self.pro.index_classify,
                level='L1',
                src='SW'
            )
            if df is not None and len(df) > 0:
                logger.info(f"获取申万一级行业列表成功，共{len(df)}个行业")
                return df
        except Exception as e:
            logger.warning(f"申万行业分类接口调用失败: {e}")
        
        # 备用方案：从本地配置加载
        logger.info("使用本地配置的行业列表")
        from utils import load_sectors_config
        sectors_config = load_sectors_config()
        sw_list = sectors_config.get('sw_industry_level1', [])
        return pd.DataFrame(sw_list)
    
    def get_sw_daily(self, trade_date: str = None, start_date: str = None, 
                     end_date: str = None) -> pd.DataFrame:
        """
        获取申万行业指数日线行情
        
        Args:
            trade_date: 单日日期 YYYYMMDD
            start_date: 开始日期
            end_date: 结束日期
        
        Returns:
            日线行情数据框
        """
        try:
            df = self._call_with_limit(
                self.pro.sw_daily,
                trade_date=trade_date,
                start_date=start_date,
                end_date=end_date
            )
            if df is not None and len(df) > 0:
                logger.info(f"获取申万行业日线数据成功，共{len(df)}条记录")
                return df
        except Exception as e:
            logger.error(f"获取申万行业日线失败: {e}")
        
        return None
    
    def get_index_daily(self, ts_code: str, start_date: str, 
                        end_date: str) -> pd.DataFrame:
        """
        获取指数日线行情
        
        Args:
            ts_code: 指数代码 如 000300.SH
            start_date: 开始日期 YYYYMMDD
            end_date: 结束日期 YYYYMMDD
        
        Returns:
            日线行情数据框
        """
        df = self._call_with_limit(
            self.pro.index_daily,
            ts_code=ts_code,
            start_date=start_date,
            end_date=end_date
        )
        return df
    
    def get_moneyflow(self, ts_code: str = None, trade_date: str = None,
                      start_date: str = None, end_date: str = None) -> pd.DataFrame:
        """
        获取个股资金流向
        
        Args:
            ts_code: 股票代码
            trade_date: 交易日期
            start_date: 开始日期
            end_date: 结束日期
        
        Returns:
            资金流向数据框
        """
        df = self._call_with_limit(
            self.pro.moneyflow,
            ts_code=ts_code,
            trade_date=trade_date,
            start_date=start_date,
            end_date=end_date
        )
        return df
    
    def get_daily_basic(self, ts_code: str = None, trade_date: str = None,
                        start_date: str = None, end_date: str = None,
                        fields: str = 'ts_code,trade_date,turnover_rate') -> pd.DataFrame:
        """
        获取每日基本面指标（换手率等）
        
        Args:
            ts_code: 股票代码
            trade_date: 交易日期
            start_date: 开始日期
            end_date: 结束日期
            fields: 需要的字段
        
        Returns:
            每日指标数据框
        """
        df = self._call_with_limit(
            self.pro.daily_basic,
            ts_code=ts_code,
            trade_date=trade_date,
            start_date=start_date,
            end_date=end_date,
            fields=fields
        )
        return df
    
    def get_adjusted_daily(self, ts_code: str, start_date: str,
                            end_date: str, adj_type: str = 'qfq') -> pd.DataFrame:
        """
        获取复权后的日线数据（用于K线图和Z-Score计算）
        
        Args:
            ts_code: 指数/股票代码 如 000300.SH
            start_date: 开始日期 YYYYMMDD
            end_date: 结束日期 YYYYMMDD
            adj_type: 复权类型 'qfq'(前复权) 或 'hfq'(后复权) 或 None(不复权)
        
        Returns:
            复权后的日线数据框，包含 open/high/low/close/vol/amount/pct_chg
        """
        try:
            df = self._call_with_limit(
                self.pro.index_daily,
                ts_code=ts_code,
                start_date=start_date,
                end_date=end_date
            )
            if df is not None and len(df) > 0:
                df = df.sort_values('trade_date').reset_index(drop=True)
                # 基于收盘价计算复权因子（指数本身不需要复权，但ETF/个股需要）
                # 对于指数，pct_chg已经由交易所计算，直接使用
                if 'pct_chg' not in df.columns and 'close' in df.columns:
                    df['pct_chg'] = df['close'].pct_change() * 100
                logger.info(f"获取{ts_code}复权日线数据成功，共{len(df)}条")
                return df
        except Exception as e:
            logger.error(f"获取复权日线数据失败: {e}")
        return None
    
    def get_etf_adjusted_daily(self, ts_code: str, start_date: str,
                               end_date: str, adj_type: str = 'qfq') -> pd.DataFrame:
        """
        获取ETF复权后的日线数据
        
        Args:
            ts_code: ETF代码 如 512480.SH
            start_date: 开始日期
            end_date: 结束日期
            adj_type: 复权类型
        
        Returns:
            复权后的日线数据框
        """
        try:
            df = self._call_with_limit(
                self.pro.fund_daily,
                ts_code=ts_code,
                start_date=start_date,
                end_date=end_date
            )
            if df is not None and len(df) > 0:
                df = df.sort_values('trade_date').reset_index(drop=True)
                # 获取复权因子
                adj_df = self._call_with_limit(
                    self.pro.adj_factor,
                    ts_code=ts_code,
                    start_date=start_date,
                    end_date=end_date
                )
                if adj_df is not None and len(adj_df) > 0:
                    adj_df = adj_df.sort_values('trade_date')
                    # 合并复权因子
                    df = df.merge(adj_df[['trade_date', 'adj_factor']], on='trade_date', how='left')
                    # 前复权计算
                    if adj_type == 'qfq':
                        latest_factor = df['adj_factor'].iloc[-1]
                        for col in ['open', 'high', 'low', 'close']:
                            if col in df.columns:
                                df[col + '_adj'] = df[col] * df['adj_factor'] / latest_factor
                    elif adj_type == 'hfq':
                        for col in ['open', 'high', 'low', 'close']:
                            if col in df.columns:
                                df[col + '_adj'] = df[col] * df['adj_factor']
                
                # 基于复权价计算涨跌幅
                if 'close_adj' in df.columns:
                    df['pct_chg'] = df['close_adj'].pct_change() * 100
                
                logger.info(f"获取ETF {ts_code} 复权日线数据成功，共{len(df)}条")
                return df
        except Exception as e:
            logger.error(f"获取ETF复权日线数据失败: {e}")
        return None

    def get_ths_index(self, exchange: str = 'A', type: str = 'N') -> pd.DataFrame:
        """
        获取同花顺概念指数列表
        
        Args:
            exchange: 交易所 A=A股
            type: 类型 N=概念指数
        
        Returns:
            概念指数列表
        """
        try:
            df = self._call_with_limit(
                self.pro.ths_index,
                exchange=exchange,
                type=type
            )
            return df
        except Exception as e:
            logger.error(f"获取同花顺概念指数失败: {e}")
            return None
    
    def get_ths_daily(self, ts_code: str, start_date: str = None,
                      end_date: str = None, trade_date: str = None) -> pd.DataFrame:
        """
        获取同花顺概念指数日线数据
        
        Args:
            ts_code: 同花顺指数代码 如 885728.TI
            start_date: 开始日期 YYYYMMDD
            end_date: 结束日期 YYYYMMDD
            trade_date: 指定交易日期（与start_date/end_date互斥）
        
        Returns:
            日线行情数据框，包含 open/high/low/close/vol/amount/pct_chg
        """
        try:
            if trade_date:
                df = self._call_with_limit(
                    self.pro.ths_daily,
                    ts_code=ts_code,
                    trade_date=trade_date
                )
            else:
                df = self._call_with_limit(
                    self.pro.ths_daily,
                    ts_code=ts_code,
                    start_date=start_date,
                    end_date=end_date
                )
            
            if df is not None and len(df) > 0:
                logger.info(f"获取同花顺指数 {ts_code} 日线数据成功，共{len(df)}条")
                # 确保字段名统一
                df = df.rename(columns={
                    'vol': 'volume',
                    'amount': 'amt'
                })
                return df
            return None
        except Exception as e:
            logger.error(f"获取同花顺指数 {ts_code} 日线失败: {e}")
            return None
    
    def get_hot_concept_daily(self, concept_code: str, trade_date: str = None,
                              start_date: str = None, end_date: str = None) -> pd.DataFrame:
        """
        获取热门概念板块日线数据（封装方法）
        
        Args:
            concept_code: 同花顺概念指数代码
            trade_date: 指定交易日期
            start_date: 开始日期
            end_date: 结束日期
        
        Returns:
            概念板块日线数据
        """
        return self.get_ths_daily(
            ts_code=concept_code,
            trade_date=trade_date,
            start_date=start_date,
            end_date=end_date
        )


class BiyingDataFetcher:
    """必盈数据获取器"""
    
    def __init__(self, license: str = None):
        """
        初始化必盈数据API
        
        Args:
            license: 必盈数据license
        """
        config = load_config()
        biying_cfg = config['api']['biying']
        # 兼容 licence/license 两种拼写
        self.license = license or biying_cfg.get('license') or biying_cfg.get('licence')
        self.base_url = biying_cfg['base_url']
        logger.info("必盈数据API初始化成功")
    
    def _request(self, endpoint: str) -> dict:
        """
        发送HTTP请求
        
        Args:
            endpoint: API端点
        
        Returns:
            响应数据
        """
        url = f"{self.base_url}/{endpoint}"
        try:
            response = requests.get(url, timeout=30)
            if response.status_code == 200:
                return response.json()
            else:
                logger.error(f"必盈API请求失败: {response.status_code}")
                return None
        except Exception as e:
            logger.error(f"必盈API请求异常: {e}")
            return None
    
    def get_concept_sectors_list(self) -> pd.DataFrame:
        """
        获取概念板块列表
        
        Returns:
            概念板块列表数据框
        """
        endpoint = f"hslt/sectorslist/{self.license}"
        data = self._request(endpoint)
        
        if data and isinstance(data, list):
            df = pd.DataFrame(data)
            logger.info(f"获取概念板块列表成功，共{len(df)}个板块")
            return df
        return None
    
    def get_etf_list(self) -> pd.DataFrame:
        """
        获取ETF基金列表
        
        Returns:
            ETF列表数据框
        """
        endpoint = f"fd/list/etf/{self.license}"
        data = self._request(endpoint)
        
        if data and isinstance(data, list):
            df = pd.DataFrame(data)
            logger.info(f"获取ETF列表成功，共{len(df)}只")
            return df
        return None
    
    def get_stock_history(self, code: str, days: int = 120) -> pd.DataFrame:
        """
        获取股票历史行情
        
        Args:
            code: 股票代码
            days: 天数
        
        Returns:
            历史行情数据框
        """
        endpoint = f"hsstock/history/{code}/d/{self.license}"
        data = self._request(endpoint)
        
        if data and isinstance(data, list):
            df = pd.DataFrame(data)
            return df
        return None
    
    def get_index_realtime(self, code: str) -> dict:
        """
        获取指数实时行情
        
        Args:
            code: 指数代码
        
        Returns:
            实时行情数据
        """
        endpoint = f"hsindex/real/time/{code}/{self.license}"
        return self._request(endpoint)


class SectorDataFetcher:
    """板块数据综合获取器"""
    
    def __init__(self):
        """初始化"""
        self.tushare = TushareDataFetcher()
        self.biying = BiyingDataFetcher()
        self.config = load_config()
    
    def fetch_all_sector_daily(self, days: int = 120) -> pd.DataFrame:
        """
        获取所有板块的日线数据（优先从缓存读取）
        """
        end_date = get_latest_trade_date()
        start_date_dt = datetime.strptime(end_date, '%Y%m%d') - timedelta(days=days)
        start_date = start_date_dt.strftime('%Y%m%d')

        logger.info(f"获取板块日线数据: {start_date} ~ {end_date}")

        # 优先从缓存读取（避免重复API调用，确保与daily_update数据一致）
        try:
            cache = DataCacheManager()
            cached = cache.read_data('sw_daily', start_date=start_date, end_date=end_date)
            if not cached.empty:
                logger.info(f"从缓存获取sw_daily成功: {len(cached)}条")
                df = self._process_sw_daily(cached)
                save_data(df, f"sector_daily_{end_date}.csv", 'raw')
                return df
        except Exception as e:
            logger.warning(f"缓存读取失败，回退到API: {e}")

        # 缓存未命中：从TUSHARE获取
        df = self.tushare.get_sw_daily(start_date=start_date, end_date=end_date)

        if df is not None and len(df) > 0:
            df = self._process_sw_daily(df)
            save_data(df, f"sector_daily_{end_date}.csv", 'raw')
            return df

        logger.warning("TUSHARE数据获取失败，尝试使用必盈数据")
        return self._fetch_from_biying(days)
    
    def _process_sw_daily(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        处理申万行业日线数据
        
        Args:
            df: 原始数据框
        
        Returns:
            处理后的数据框
        """
        # 标准化列名
        column_mapping = {
            'ts_code': 'sector_code',
            'name': 'sector_name',
            'trade_date': 'trade_date',
            'open': 'open',
            'high': 'high',
            'low': 'low',
            'close': 'close',
            'vol': 'volume',
            'amount': 'amount',
            'pct_chg': 'pct_chg',
            'pct_change': 'pct_chg',  # ← Tushare sw_daily 返回 pct_change
            'pe': 'pe',
            'pb': 'pb'
        }
        
        # 只保留存在的列（避免重复映射冲突：如果同时有 pct_chg 和 pct_change，优先用 pct_change）
        existing_cols = {k: v for k, v in column_mapping.items() if k in df.columns}
        if 'pct_chg' in existing_cols and 'pct_change' in existing_cols:
            del existing_cols['pct_chg']  # 保留 pct_change → pct_chg
        df = df.rename(columns=existing_cols)
        
        # 确保日期格式正确
        if 'trade_date' in df.columns:
            df['trade_date'] = df['trade_date'].astype(str)
        
        # 添加涨跌幅（如果没有）
        if 'pct_chg' not in df.columns and 'close' in df.columns:
            df['pct_chg'] = df.groupby('sector_code')['close'].pct_change() * 100
        
        # 按板块和日期升序排序（确保滚动计算基于正确的时间顺序）
        if 'trade_date' in df.columns and 'sector_code' in df.columns:
            df = df.sort_values(['sector_code', 'trade_date'], ascending=[True, True])
            df = df.reset_index(drop=True)
        
        return df
    
    def _fetch_from_biying(self, days: int) -> pd.DataFrame:
        """
        从必盈数据获取板块数据
        
        Args:
            days: 天数
        
        Returns:
            数据框
        """
        # 获取概念板块列表
        sectors = self.biying.get_concept_sectors_list()
        
        if sectors is None:
            return None
        
        # TODO: 需要根据必盈API实际情况调整
        return None
    
    def fetch_benchmark_daily(self, days: int = 120) -> pd.DataFrame:
        """
        获取基准指数日线数据
        
        Args:
            days: 历史天数
        
        Returns:
            基准指数日线数据
        """
        benchmark_code = self.config['data']['benchmark']['code']
        
        end_date = get_latest_trade_date()
        start_date_dt = datetime.strptime(end_date, '%Y%m%d') - timedelta(days=days)
        start_date = start_date_dt.strftime('%Y%m%d')
        
        df = self.tushare.get_index_daily(
            ts_code=benchmark_code,
            start_date=start_date,
            end_date=end_date
        )
        
        if df is not None:
            save_data(df, f"benchmark_daily_{end_date}.csv", 'raw')
        
        return df
    
    def fetch_sector_moneyflow(self, sector_stocks: dict, 
                               trade_date: str = None) -> pd.DataFrame:
        """
        获取板块成分股资金流向并汇总
        
        Args:
            sector_stocks: 板块-成分股映射字典
            trade_date: 交易日期
        
        Returns:
            板块资金流向汇总数据
        """
        if trade_date is None:
            trade_date = get_latest_trade_date()
        
        sector_flows = []
        
        for sector_name, stocks in sector_stocks.items():
            total_buy_elg_vol = 0
            total_buy_lg_vol = 0
            total_sell_elg_vol = 0
            total_sell_lg_vol = 0
            
            for stock_code in stocks[:10]:  # 只取前10只代表性股票
                df = self.tushare.get_moneyflow(
                    ts_code=stock_code,
                    trade_date=trade_date
                )
                
                if df is not None and len(df) > 0:
                    row = df.iloc[0]
                    total_buy_elg_vol += row.get('buy_elg_vol', 0) or 0
                    total_buy_lg_vol += row.get('buy_lg_vol', 0) or 0
                    total_sell_elg_vol += row.get('sell_elg_vol', 0) or 0
                    total_sell_lg_vol += row.get('sell_lg_vol', 0) or 0
                
                rate_limit_delay(self.config['api']['tushare']['interval'])
            
            # 计算大单净流入
            net_mf_vol = (total_buy_elg_vol + total_buy_lg_vol) - \
                        (total_sell_elg_vol + total_sell_lg_vol)
            
            sector_flows.append({
                'sector_name': sector_name,
                'trade_date': trade_date,
                'buy_elg_vol': total_buy_elg_vol,
                'buy_lg_vol': total_buy_lg_vol,
                'sell_elg_vol': total_sell_elg_vol,
                'sell_lg_vol': total_sell_lg_vol,
                'net_mf_vol': net_mf_vol,
                'net_mf_amount': net_mf_vol * 100  # 简化估算金额
            })
        
        return pd.DataFrame(sector_flows)
    
    def fetch_sector_turnover(self, sector_stocks: dict,
                              trade_date: str = None) -> pd.DataFrame:
        """
        获取板块换手率
        
        Args:
            sector_stocks: 板块-成分股映射
            trade_date: 交易日期
        
        Returns:
            板块换手率数据
        """
        if trade_date is None:
            trade_date = get_latest_trade_date()
        
        sector_turnover = []
        
        for sector_name, stocks in sector_stocks.items():
            turnover_rates = []
            
            for stock_code in stocks[:10]:
                df = self.tushare.get_daily_basic(
                    ts_code=stock_code,
                    trade_date=trade_date,
                    fields='ts_code,trade_date,turnover_rate'
                )
                
                if df is not None and len(df) > 0:
                    turnover_rates.append(df.iloc[0].get('turnover_rate', 0) or 0)
                
                rate_limit_delay(self.config['api']['tushare']['interval'])
            
            avg_turnover = np.mean(turnover_rates) if turnover_rates else 0
            
            sector_turnover.append({
                'sector_name': sector_name,
                'trade_date': trade_date,
                'avg_turnover_rate': avg_turnover
            })
        
        return pd.DataFrame(sector_turnover)

    def fetch_realtime_valuation(self, stock_codes: list = None) -> pd.DataFrame:
        """
        使用腾讯财经API获取实时估值数据（PE/PB/市值/换手率）
        替代 Tushare daily_basic，零鉴权、秒级返回
        
        Args:
            stock_codes: 股票代码列表（6位数字格式），如 ['000001', '600000']
                        如果为None，使用配置中的行业成分股
        
        Returns:
            DataFrame，列: ts_code, name, close, turnover_rate, pe_ttm, pb,
                         circ_mv, total_mv, trade_date
        """
        if not stock_codes:
            logger.warning("未提供股票代码列表")
            return pd.DataFrame()
        
        try:
            df = fetch_tencent_valuation(stock_codes)
            if not df.empty:
                logger.info(f"腾讯财经API获取实时估值成功，共{len(df)}只股票")
            return df
        except Exception as e:
            logger.error(f"腾讯财经API获取估值失败: {e}")
            return pd.DataFrame()
    
    def fetch_index_realtime_data(self, index_codes: list = None) -> pd.DataFrame:
        """
        使用腾讯财经API获取指数实时行情
        替代必盈 hsindex/real/time 接口
        
        Args:
            index_codes: 指数代码列表，如 ['000001', '000300', '399006', '399001']
                        如果为None，使用默认主要指数
        
        Returns:
            DataFrame
        """
        if not index_codes:
            index_codes = ['000001', '000300', '399006', '399001', '000016']
        
        try:
            df = fetch_index_realtime(index_codes)
            if not df.empty:
                logger.info(f"腾讯财经API获取指数实时行情成功，共{len(df)}个指数")
            return df
        except Exception as e:
            logger.error(f"腾讯财经API获取指数行情失败: {e}")
            return pd.DataFrame()


def test_api_connection():
    """测试API连接"""
    logger.info("=== 测试TUSHARE API连接 ===")
    
    try:
        fetcher = TushareDataFetcher()
        
        # 测试获取交易日历
        trade_cal = fetcher.pro.trade_cal(exchange='SSE', start_date='20240101', end_date='20240110')
        if trade_cal is not None:
            logger.info(f"✓ 交易日历接口正常，返回{len(trade_cal)}条记录")
        
        # 测试获取指数日线
        index_df = fetcher.get_index_daily('000300.SH', '20240101', '20240110')
        if index_df is not None:
            logger.info(f"✓ 指数日线接口正常，返回{len(index_df)}条记录")
        
        logger.info("TUSHARE API连接测试完成")
        
    except Exception as e:
        logger.error(f"TUSHARE API连接失败: {e}")
    
    logger.info("=== 测试必盈数据API连接 ===")
    
    try:
        biying = BiyingDataFetcher()
        
        # 测试获取概念板块列表
        sectors = biying.get_concept_sectors_list()
        if sectors is not None:
            logger.info(f"✓ 概念板块接口正常，返回{len(sectors)}个板块")
        
        logger.info("必盈数据API连接测试完成")
        
    except Exception as e:
        logger.error(f"必盈数据API连接失败: {e}")
    
    logger.info("=== 测试腾讯财经API连接 ===")
    try:
        # 测试获取主要指数实时行情
        index_df = fetch_index_realtime(['000001', '000300'])
        if index_df is not None and not index_df.empty:
            logger.info(f"✓ 腾讯指数行情接口正常，返回{len(index_df)}个指数")
        
        # 测试获取个股估值
        val_df = fetch_tencent_valuation(['000001', '600000'])
        if val_df is not None and not val_df.empty:
            logger.info(f"✓ 腾讯估值接口正常，返回{len(val_df)}只股票")
        
        logger.info("腾讯财经API连接测试完成")
    except Exception as e:
        logger.error(f"腾讯财经API连接失败: {e}")


if __name__ == '__main__':
    from utils import setup_logger
    setup_logger()
    test_api_connection()
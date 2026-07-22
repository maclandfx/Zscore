"""一次性回填 VIX/VXN 3年历史数据到 vix_daily_cache。"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.volatility_radar.data_fetcher import fetch_vix_history_yfinance
from src.cache_manager import DataCacheManager
from src.volatility_radar.vol_cache import init_vol_tables, write_vix_daily

def main():
    start_date = '2023-07-01'
    print(f"正在获取 {start_date} 至今的 VIX/VXN 历史数据...")
    df = fetch_vix_history_yfinance(start_date)
    if df.empty:
        print("未获取到数据，退出。")
        return
    print(f"获取到 {len(df)} 条记录。")

    cm = DataCacheManager(project_root=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    with cm._get_connection() as conn:
        init_vol_tables(conn)
        count = write_vix_daily(conn, df)
    print(f"已写入 {count} 条到 vix_daily_cache。")

if __name__ == '__main__':
    main()

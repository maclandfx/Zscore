"""
板块Z-Score比价系统 - Streamlit主程序（ECharts版本）
接入真实Tushare数据
"""

import streamlit as st
import streamlit.components.v1 as components
import pandas as pd
import numpy as np
import sys

import math
import yaml
from pathlib import Path
from datetime import datetime, timedelta

sys.path.insert(0, str(Path(__file__).parent.parent / 'src'))

import tushare as ts
from utils import load_config, load_sectors_config, PROJECT_ROOT
from loguru import logger

import sys
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))
from cache_manager import DataCacheManager

_cache_manager = None

def get_cache_manager() -> DataCacheManager:
    """获取缓存管理器单例"""
    global _cache_manager
    if _cache_manager is None:
        _cache_manager = DataCacheManager(project_root=str(PROJECT_ROOT))
    return _cache_manager

# ============================================================
# ECharts渲染（替代不兼容的streamlit_echarts）
# ============================================================
import json
def st_echarts(option: dict, height: str = "600px", key: str = None):
    """用st.components.v1.html渲染ECharts（替代streamlit_echarts）"""
    if key is None:
        import random
        key = f"echarts_{random.randint(0, 999999)}"
    option_json = json.dumps(option, ensure_ascii=False, default=str)
    h = int(height.replace("px", ""))
    html = f"""<!DOCTYPE html><html><head><meta charset="UTF-8">
<script src="https://cdn.jsdelivr.net/npm/echarts@5.5.0/dist/echarts.min.js"></script>
</head><body><div id="{key}" style="width:100%;height:{h}px;"></div>
<script>
var chart = echarts.init(document.getElementById('{key}'));
chart.setOption({option_json});
chart.on('click', function(params) {{
    if (params.seriesType === 'sankey' && params.data && params.data.name) {{
        var name = params.data.raw_name || params.data.name.split('\\n')[0];
        var stype = params.data.sector_type || 'industry';
        var url = window.location.origin + window.location.pathname + '?sector_click=' + encodeURIComponent(name) + '&sector_type=' + stype;
        window.top.location.href = url;
    }}
}});
window.addEventListener('resize', function(){{chart.resize();}});
</script></body></html>"""
    st.components.v1.html(html, height=h, scrolling=False)

# ============================================================
# 配置
# ============================================================
config = load_config()
sectors_config = load_sectors_config()
TUSHARE_TOKEN = config['api']['tushare']['token']

st.set_page_config(
    page_title=config['streamlit']['page_title'],
    page_icon=config['streamlit']['page_icon'],
    layout=config['streamlit']['layout'],
    initial_sidebar_state="expanded"
)

# 注入 viewport meta 确保移动端缩放正确
st.markdown(
    '<meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no">',
    unsafe_allow_html=True
)

# ============================================================
# 申万一级行业映射（31个标准一级行业）
# ============================================================
# 从tushare sw_daily实际数据中确认的一级行业名称
SW_L1_NAMES = [
    '农林牧渔', '基础化工', '钢铁', '有色金属', '电子', '家用电器',
    '食品饮料', '纺织服饰', '轻工制造', '医药生物', '公用事业',
    '交通运输', '房地产', '商贸零售', '社会服务', '银行',
    '非银金融', '建筑材料', '建筑装饰', '电力设备', '国防军工',
    '计算机', '传媒', '通信', '机械设备', '汽车', '环保',
    '美容护理', '石油石化', '煤炭', '综合',
]

def _load_sw_sectors():
    """从tushare sw_daily动态获取一级行业代码映射"""
    try:
        pro = ts.pro_api(TUSHARE_TOKEN)
        df = pro.sw_daily(start_date='20260501', end_date='20260531')
        if df is not None and len(df) > 0:
            sectors = {}
            for name in SW_L1_NAMES:
                match = df[df['name'] == name]
                if len(match) > 0:
                    ts_code = match.iloc[0]['ts_code']
                    sectors[name] = {'code': ts_code.replace('.SI',''), 'ts_code': ts_code}
            if len(sectors) >= 20:
                return sectors
    except Exception:
        pass
    # 回退到配置文件
    sectors = {}
    for item in sectors_config.get('sw_industry_level1', []):
        code = item['code']
        name = item['name']
        sectors[name] = {'code': code, 'ts_code': f"{code}.SI"}
    return sectors

SW_SECTORS = _load_sw_sectors()

# ============================================================
# 多指数映射
# ============================================================
MARKET_INDICES = {
    '上证指数': '000001.SH',
    '深证成指': '399001.SZ',
    '沪深300': '000300.SH',
    '上证50': '000016.SH',
    '中证500': '000905.SH',
    '中证1000': '000852.SH',
    '科创50': '000688.SH',
    '创业板指': '399006.SZ',
}

# ============================================================
# sector_v11 风格 CSS
# ============================================================
st.markdown("""
<style>
.block-container{padding-top:1rem;padding-bottom:2rem;max-width:1400px}
.stApp{background:#f0f4f8}
.hdr{background:linear-gradient(135deg,#1e3a8a,#2563eb);padding:16px 32px;color:#fff;border-radius:10px;margin-bottom:16px}
.hdr h1{font-size:20px;font-weight:800;margin:0 0 2px 0}
.hdr p{font-size:12px;color:#bfdbfe;opacity:.9;margin:0}
.card{background:#fff;border-radius:12px;padding:16px;margin-bottom:12px;border:1px solid #e2e8f0;box-shadow:0 1px 4px rgba(0,0,0,.06)}
.card h2{font-size:14px;font-weight:700;color:#1e293b;margin:0 0 10px 0;display:flex;align-items:center;gap:8px}
.card h2::before{content:"";display:inline-block;width:3px;height:15px;background:#2563eb;border-radius:2px;flex-shrink:0}
.tag{padding:2px 10px;border-radius:20px;font-size:10px;font-weight:700;display:inline-block}
.tag-sell{background:#fee2e2;color:#dc2626}
.tag-buy{background:#d1fae5;color:#065f46}
.tag-neutral{background:#f1f5f9;color:#64748b}
.tag-warn{background:#fef3c7;color:#d97706}
.regime-box{padding:8px 14px;border-radius:8px;margin-bottom:12px;font-size:13px;font-weight:600}
.regime-bear{background:#fee2e2;border-left:4px solid #dc2626;color:#991b1b}
.regime-bull{background:#d1fae5;border-left:4px solid #16a34a;color:#065f46}
.regime-neutral{background:#fef9c3;border-left:4px solid #ca8a04;color:#854d0e}
.signal-legend{font-size:11px;color:#94a3b8;margin-top:6px;line-height:1.8}
#MainMenu{visibility:hidden}
footer{visibility:hidden}
.stDeployButton,[data-testid="stDeployButton"],.stDeployButton button{display:none !important}
header [data-testid="stToolbar"]{display:none !important}
[data-testid="stHeader"]{display:none !important}
.stAppHeader{display:none !important}
header{visibility:hidden;height:0;min-height:0}

/* 参考专业表格样式 - 适度紧凑 */
[data-testid="stButton"] > button {
    padding: 4px 8px !important;
    min-height: 32px !important;
    height: 32px !important;
    line-height: 1.4 !important;
    margin: 0 !important;
}
[data-testid="stButton"] > button p {
    margin: 0 !important;
    line-height: 1.4 !important;
    padding: 0 !important;
    font-size: 14px !important;
}
[data-testid="stButton"] {
    margin: 0 !important;
    padding: 0 !important;
    height: 32px !important;
}
/* 表格行间距 - 参考图片约32px行高 */
.stVerticalBlock, div[data-testid="stVerticalBlock"] {
    gap: 2px !important;
}
/* columns间距 */
.stColumns, div[data-testid="stColumns"] {
    gap: 4px !important;
}
/* caption样式 */
.stCaption, p[data-testid="stCaption"] {
    margin: 2px 0 !important;
    padding: 0 !important;
    line-height: 1.4 !important;
}
/* 侧边栏radio样式 */
[data-testid="stRadio"] > div {
    gap: 2px !important;
    padding: 0 !important;
}
[data-testid="stRadio"] label {
    padding: 2px 4px !important;
    margin: 0 !important;
    min-height: 28px !important;
}
[data-testid="stRadio"] label input {
    margin: 0 4px !important;
}
/* 侧边栏整体 */
section[data-testid="stSidebar"] > div > div {
    gap: 8px !important;
    padding: 8px !important;
}
/* 减小标题栏间距 */
.stMarkdown h1, .stMarkdown h2, .stMarkdown h3, .stMarkdown h4 {
    margin-top: 4px !important;
    margin-bottom: 4px !important;
}
/* 确保标题文字不被截断 */
.stMarkdown div, .stMarkdown span, .stMarkdown p {
    overflow: visible !important;
    text-overflow: unset !important;
}
/* 确保列内容不溢出隐藏 */
[data-testid="stColumn"] {
    overflow: visible !important;
}
[data-testid="stColumn"] > div {
    overflow: visible !important;
}
/* 确保按钮文字不被截断 */
[data-testid="stButton"] button {
    overflow: visible !important;
    text-overflow: unset !important;
}
[data-testid="stButton"] button p {
    overflow: visible !important;
    text-overflow: unset !important;
    white-space: normal !important;
}
/* 确保表格容器不截断 */
[data-testid="stVerticalBlock"] {
    overflow: visible !important;
}

/* 独立表格样式 */
.table-header-block {
    display: grid;
    grid-template-columns: 2fr 0.8fr 0.8fr 0.6fr 0.8fr;
    background: #f1f5f9;
    padding: 10px 12px;
    font-size: 14px;
    font-weight: 600;
    border-radius: 4px 4px 0 0;
    border-bottom: 2px solid #e2e8f0;
    margin-top: 8px;
}
.top5-header {
    font-size: 16px;
    font-weight: 600;
    margin: 4px 0 2px 0;
    white-space: nowrap;
    overflow: visible;
    text-overflow: unset;
    line-height: 1.5;
}
.filter-header {
    font-size: 15px;
    font-weight: 600;
    margin: 4px 0 2px 0;
    white-space: nowrap;
    overflow: visible;
    text-overflow: unset;
    line-height: 1.5;
}
.header-cell {
    padding: 0 4px;
    overflow: visible;
    white-space: nowrap;
}
.table-row {
    display: grid;
    grid-template-columns: 2fr 0.8fr 0.8fr 0.6fr 0.8fr;
    padding: 6px 12px;
    border-bottom: 1px solid #e2e8f0;
    align-items: center;
    background: #fff;
}
.table-row:hover {
    background: #f8fafc;
}
.cell {
    padding: 0 4px;
    font-size: 13px;
    color: #334155;
}
.cell-name {
    padding: 0 4px;
}
.cell-name button {
    transition: all 0.2s;
}
.cell-name button:hover {
    background: #f1f5f9 !important;
    border-color: #94a3b8 !important;
}

/* 标签按钮组样式 */
.pill-container {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    margin-bottom: 12px;
}
.pill-btn {
    padding: 6px 16px;
    border-radius: 20px;
    font-size: 13px;
    font-weight: 600;
    cursor: pointer;
    border: 1.5px solid #e2e8f0;
    background: #fff;
    color: #475569;
    transition: all 0.2s ease;
    white-space: nowrap;
}
.pill-btn:hover {
    border-color: #2563eb;
    color: #2563eb;
    background: #eff6ff;
}
.pill-btn.active {
    background: #2563eb;
    color: #fff;
    border-color: #2563eb;
}

/* 板块标签横向滚动 - 更紧凑 */
.sector-pills-container {
    display: flex;
    flex-wrap: wrap;
    gap: 4px;
    margin-bottom: 8px;
    max-height: 60px;
    overflow-y: auto;
    padding: 2px 0;
}
.sector-pills-container::-webkit-scrollbar {
    width: 3px;
}
.sector-pills-container::-webkit-scrollbar-thumb {
    background: #cbd5e1;
    border-radius: 2px;
}
.sector-pill {
    padding: 2px 8px;
    border-radius: 12px;
    font-size: 11px;
    font-weight: 500;
    cursor: pointer;
    border: 1px solid #e2e8f0;
    background: #fff;
    color: #475569;
    transition: all 0.2s ease;
    white-space: nowrap;
}
.sector-pill:hover {
    border-color: #7c3aed;
    color: #7c3aed;
    background: #f5f3ff;
}
.sector-pill.active {
    background: #7c3aed;
    color: #fff;
    border-color: #7c3aed;
}

/* 筛选按钮样式 */
.filter-btn {
    padding: 6px 18px;
    border-radius: 20px;
    font-size: 12px;
    font-weight: 600;
    cursor: pointer;
    border: 1.5px solid #e2e8f0;
    background: #fff;
    color: #475569;
    transition: all 0.2s ease;
}
.filter-btn:hover {
    border-color: #2563eb;
    color: #2563eb;
}
.filter-btn.active {
    background: #2563eb;
    color: #fff;
    border-color: #2563eb;
}
.filter-btn.active-sell {
    background: #dc2626;
    color: #fff;
    border-color: #dc2626;
}
.filter-btn.active-warn {
    background: #f59e0b;
    color: #fff;
    border-color: #f59e0b;
}
.filter-btn.active-neutral {
    background: #64748b;
    color: #fff;
    border-color: #64748b;
}
.filter-btn.active-buy {
    background: #16a34a;
    color: #fff;
    border-color: #16a34a;
}
</style>
""", unsafe_allow_html=True)

# ============================================================
# 数据获取（真实Tushare数据）
# ============================================================
@st.cache_data(ttl=3600)
def fetch_sw_daily_data(start_date: str, end_date: str) -> pd.DataFrame:
    """获取申万一级行业指数日线数据（支持本地缓存+增量更新）"""
    cache = get_cache_manager()
    pro = ts.pro_api(TUSHARE_TOKEN)

    # 1. 从缓存读取已有数据（直接使用sqlite3避免cache_manager中的锁问题）
    cached_df = pd.DataFrame()
    cached_latest = None
    db_paths = [
        r"C:\Windows\Temp\trae_sector_cache\sector_cache_readonly.db",
        r"c:\Users\Admin\stock_cache\data\cache\sector_cache.db",
    ]
    for db_path in db_paths:
        import sqlite3
        conn = None
        try:
            conn = sqlite3.connect(f'file:{db_path}?mode=ro&nolock=1', uri=True, timeout=10.0)
            query = "SELECT * FROM sw_daily WHERE trade_date >= ? AND trade_date <= ? ORDER BY ts_code, trade_date"
            cursor = conn.execute(query, (start_date, end_date))
            rows = cursor.fetchall()
            if rows:
                columns = [desc[0] for desc in cursor.description]
                cached_df = pd.DataFrame(rows, columns=columns)
                # 获取最新日期
                c = conn.execute("SELECT MAX(trade_date) FROM sw_daily")
                cached_latest = c.fetchone()[0]
                logger.info(f"直接读取sw_daily成功: {db_path}, {len(cached_df)} 行, latest={cached_latest}")
                break
            else:
                logger.warning(f"直接读取sw_daily: {db_path} 返回空结果")
        except Exception as e:
            logger.warning(f"直接读取sw_daily失败: {db_path}: {e}")
        finally:
            if conn:
                try:
                    conn.close()
                except Exception:
                    pass

    # 2. 判断是否需要增量获取
    if cached_latest and cached_latest >= end_date:
        logger.info(f"申万数据完全命中缓存: {len(cached_df)} 条")
        return _process_sw_daily(cached_df)

    # 3. 计算需要获取的日期范围
    if cached_latest and cached_latest >= start_date:
        fetch_start = (pd.Timestamp(cached_latest) + pd.Timedelta(days=1)).strftime('%Y%m%d')
        logger.info(f"申万数据增量获取: {fetch_start} ~ {end_date}")
    else:
        fetch_start = start_date
        logger.info(f"申万数据全量获取: {start_date} ~ {end_date}")

    # 4. 从API获取缺失数据
    try:
        all_dfs = []
        current = pd.Timestamp(fetch_start)
        end = pd.Timestamp(end_date)
        while current <= end:
            batch_end = min(current + pd.DateOffset(months=1) - pd.DateOffset(days=1), end)
            batch_start_str = current.strftime('%Y%m%d')
            batch_end_str = batch_end.strftime('%Y%m%d')
            df = pro.sw_daily(start_date=batch_start_str, end_date=batch_end_str)
            if df is not None and len(df) > 0:
                all_dfs.append(df)
            current = batch_end + pd.DateOffset(days=1)

        if all_dfs:
            new_df = pd.concat(all_dfs, ignore_index=True)
            # 写入缓存
            cache.write_data('sw_daily', new_df)
            # 合并缓存和新数据
            if not cached_df.empty:
                combined = pd.concat([cached_df, new_df], ignore_index=True)
                combined = combined.drop_duplicates(subset=['ts_code', 'trade_date'], keep='last')
            else:
                combined = new_df
            return _process_sw_daily(combined)
        elif not cached_df.empty:
            return _process_sw_daily(cached_df)
    except Exception as e:
        logger.error(f"获取申万行业日线数据失败: {e}")
        if not cached_df.empty:
            return _process_sw_daily(cached_df)
    return pd.DataFrame()


def _process_sw_daily(df: pd.DataFrame) -> pd.DataFrame:
    """处理申万日线数据格式"""
    if df.empty:
        return df
    df['trade_date'] = df['trade_date'].astype(str)
    if 'name' in df.columns:
        df['sector_name'] = df['name'].astype(str)
    elif 'sector_name' in df.columns:
        df['name'] = df['sector_name'].astype(str)
    if 'sector_name' in df.columns:
        df = df[df['sector_name'].isin(SW_L1_NAMES)]
    return df.sort_values(['ts_code', 'trade_date']).reset_index(drop=True)


@st.cache_data(ttl=3600)
def fetch_index_daily_data(ts_code: str, start_date: str, end_date: str) -> pd.DataFrame:
    """获取单个指数日线数据"""
    pro = ts.pro_api(TUSHARE_TOKEN)
    try:
        df = pro.index_daily(ts_code=ts_code, start_date=start_date, end_date=end_date)
        if df is not None and len(df) > 0:
            df['trade_date'] = df['trade_date'].astype(str)
            df = df.sort_values('trade_date').reset_index(drop=True)
            return df
    except Exception as e:
        st.error(f"获取指数 {ts_code} 日线数据失败: {e}")
    return pd.DataFrame()


def fetch_all_index_data(start_date: str, end_date: str) -> dict:
    """获取所有市场指数日线数据，返回 {name: DataFrame} 字典"""
    result = {}
    for name, ts_code in MARKET_INDICES.items():
        df = fetch_index_daily_data(ts_code, start_date, end_date)
        if len(df) > 0:
            df['sector_name'] = name
            df['sector_code'] = ts_code
            result[name] = df
    return result


def _fetch_single_concept(concept: dict, start_date: str, end_date: str, cache) -> pd.DataFrame:
    """获取单个概念板块数据（用于线程池并发）"""
    import time as _time
    pro = ts.pro_api(TUSHARE_TOKEN)
    ths_code = concept.get('ths_code', '')
    name = concept.get('name', '')
    if not ths_code:
        return pd.DataFrame()

    # 检查该概念的缓存
    cached_latest = cache.get_latest_date('ths_daily', ts_code=ths_code)

    # 判断是否需要增量获取
    if cached_latest and cached_latest >= end_date:
        cached_df = cache.read_data('ths_daily', start_date, end_date, ts_code=ths_code)
        if not cached_df.empty:
            return cached_df
        return pd.DataFrame()

    if cached_latest and cached_latest >= start_date:
        fetch_start = (pd.Timestamp(cached_latest) + pd.Timedelta(days=1)).strftime('%Y%m%d')
    else:
        fetch_start = start_date

    try:
        _time.sleep(0.05)  # 轻微限流
        df = pro.ths_daily(ts_code=ths_code, start_date=fetch_start, end_date=end_date)

        if df is not None and len(df) > 0:
            df['sector_name'] = name
            df['sector_code'] = ths_code
            cache.write_data('ths_daily', df)
            if cached_latest:
                cached_df = cache.read_data('ths_daily', start_date, end_date, ts_code=ths_code)
                if not cached_df.empty:
                    combined = pd.concat([cached_df, df], ignore_index=True)
                    combined = combined.drop_duplicates(subset=['ts_code', 'trade_date'], keep='last')
                    return combined
            return df
        else:
            if cached_latest:
                cached_df = cache.read_data('ths_daily', start_date, end_date, ts_code=ths_code)
                if not cached_df.empty:
                    return cached_df
    except Exception as e:
        logger.warning(f"获取概念 {name}({ths_code}) 数据失败: {e}")
        if cached_latest:
            cached_df = cache.read_data('ths_daily', start_date, end_date, ts_code=ths_code)
            if not cached_df.empty:
                return cached_df
    return pd.DataFrame()


@st.cache_data(ttl=1800)
def fetch_ths_daily_data(start_date: str, end_date: str) -> pd.DataFrame:
    """获取所有配置的热门概念板块日线数据（支持本地缓存+增量更新，并发获取）"""
    from concurrent.futures import ThreadPoolExecutor, as_completed
    cache = get_cache_manager()
    hot_concepts = load_sectors_config().get('hot_concept_sectors', [])
    if not hot_concepts:
        return pd.DataFrame()

    all_results = []
    # 使用线程池并发获取概念数据（最多5并发，避免API限流）
    with ThreadPoolExecutor(max_workers=5) as executor:
        future_to_concept = {
            executor.submit(_fetch_single_concept, concept, start_date, end_date, cache): concept
            for concept in hot_concepts
        }
        for future in as_completed(future_to_concept):
            try:
                df = future.result(timeout=30)
                if not df.empty:
                    all_results.append(df)
            except Exception as e:
                concept = future_to_concept[future]
                logger.warning(f"概念 {concept.get('name', '')} 获取失败: {e}")

    if all_results:
        result = pd.concat(all_results, ignore_index=True)
        result['trade_date'] = result['trade_date'].astype(str)
        return result.sort_values(['ts_code', 'trade_date']).reset_index(drop=True)
    return pd.DataFrame()


@st.cache_data(ttl=3600)
def compute_zscore(price_df: pd.DataFrame, window: int = 20) -> pd.DataFrame:
    """
    对价格数据计算Z-Score和MAD-Z
    z_price = (close - MA20) / STD20
    z_composite = z_price (简化版)
    mad_z = 0.6745 * (close - median) / MAD  (对异常值更鲁棒)
    """
    if price_df is None or len(price_df) == 0:
        return pd.DataFrame()

    df = price_df.copy()
    df = df.sort_values('trade_date').reset_index(drop=True)

    # 标准Z-Score
    ma = df['close'].rolling(window=window, min_periods=window).mean()
    std = df['close'].rolling(window=window, min_periods=window).std()
    df['z_price'] = ((df['close'] - ma) / std).round(3)
    df['z_composite'] = df['z_price'].round(3)

    # MAD-Z: 基于中位数绝对偏差的Z-Score，对异常值更鲁棒
    def rolling_mad_z(series, win):
        result = []
        for i in range(len(series)):
            if i < win - 1:
                result.append(np.nan)
                continue
            window_data = series.iloc[i - win + 1:i + 1].values
            median = np.median(window_data)
            mad = np.median(np.abs(window_data - median))
            if mad == 0:
                result.append(0)
            else:
                result.append(round(0.6745 * (series.iloc[i] - median) / mad, 3))
        return result

    df['mad_z'] = rolling_mad_z(df['close'], window)

    return df


def get_all_sector_zscore(sw_daily_df: pd.DataFrame, window: int = 20) -> pd.DataFrame:
    """对所有申万行业计算Z-Score，返回合并的DataFrame"""
    if sw_daily_df is None or len(sw_daily_df) == 0:
        return pd.DataFrame()

    all_zscore = []
    for ts_code, group in sw_daily_df.groupby('ts_code'):
        zscore_df = compute_zscore(group, window=window)
        if len(zscore_df) > 0:
            all_zscore.append(zscore_df)

    if all_zscore:
        result = pd.concat(all_zscore, ignore_index=True)
        return result
    return pd.DataFrame()


def get_latest_zscore_matrix(zscore_df: pd.DataFrame) -> tuple:
    """获取最新日期的Z-Score矩阵"""
    if zscore_df is None or len(zscore_df) == 0:
        return pd.DataFrame(), ""

    latest_date = zscore_df['trade_date'].max()
    matrix = zscore_df[zscore_df['trade_date'] == latest_date].copy()

    # 优先用sector_name，没有则用ts_code
    if 'sector_name' in matrix.columns and matrix['sector_name'].notna().any():
        name_col = 'sector_name'
    else:
        matrix['sector_name'] = matrix['ts_code']
        name_col = 'sector_name'

    matrix = matrix.set_index(name_col)
    cols = [c for c in ['z_price', 'z_composite', 'z_margin', 'ts_code', 'close'] if c in matrix.columns]
    matrix = matrix[cols].sort_values('z_composite', ascending=False)
    return matrix, latest_date


# ============================================================
# 辅助函数
# ============================================================
def sanitize_for_echarts(obj):
    """递归清理NaN/Inf为None，确保JSON可序列化"""
    if isinstance(obj, dict):
        return {k: sanitize_for_echarts(v) for k, v in obj.items()}
    elif isinstance(obj, (list, tuple)):
        return [sanitize_for_echarts(v) for v in obj]
    elif isinstance(obj, (np.floating, float)):
        v = float(obj)
        if math.isnan(v) or math.isinf(v):
            return None
        return v
    elif isinstance(obj, (np.integer,)):
        return int(obj)
    return obj


def get_signal_tag(z):
    if z >= 2.0: return '<span class="tag tag-sell">超买</span>'
    elif z >= 1.0: return '<span class="tag tag-warn">偏高</span>'
    elif z >= -1.0: return '<span class="tag tag-neutral">观望</span>'
    elif z >= -2.0: return '<span class="tag tag-buy">偏低</span>'
    else: return '<span class="tag tag-buy">超卖</span>'


def get_regime(avg_z):
    if avg_z > 0.5: return ('regime-bull', '📈 市场偏强（多头氛围）')
    elif avg_z < -0.5: return ('regime-bear', '📉 市场偏弱（空头氛围）')
    else: return ('regime-neutral', '⚖️ 市场中性（震荡格局）')


def get_position_advice(z):
    if z >= 2.0: return '0%'
    elif z >= 1.0: return '10%'
    elif z >= -1.0: return '-'
    elif z >= -2.0: return '10%'
    else: return '10%'


def get_signal_label(z):
    if z >= 2.0: return '超买'
    elif z >= 1.0: return '偏高'
    elif z >= -1.0: return '观望'
    elif z >= -2.0: return '偏低'
    else: return '超卖'


def get_zscore_color(z):
    if z > 2: return '#dc2626'
    elif z > 1: return '#f59e0b'
    elif z > 0: return '#fbbf24'
    elif z > -1: return '#93c5fd'
    elif z > -2: return '#60a5fa'
    else: return '#2563eb'


# ============================================================
# ECharts 图表配置
# ============================================================
def make_zscore_bar_option(matrix):
    """ECharts横向条形图：板块Z-Score对比（可选双柱z_composite + z_margin）"""
    df = matrix.sort_values('z_composite', ascending=True)
    names = df.index.tolist()
    values = df['z_composite'].round(2).tolist()

    # 检查是否有z_margin列且非全NaN
    _has_zmargin = 'z_margin' in df.columns and not df['z_margin'].isna().all()
    _x_max = 4.0 if _has_zmargin else 3.5

    colors = [get_zscore_color(v) for v in values]

    items = []
    for i, v in enumerate(values):
        items.append({"value": v, "itemStyle": {"color": colors[i], "borderRadius": [0, 4, 4, 0]}})

    _series_list = [{
        "name": "z_composite", "type": "bar", "data": items,
        "label": {"show": True, "position": "right", "fontSize": 11,
                  "formatter": "{c}", "color": "#475569"},
        "barMaxWidth": 10 if _has_zmargin else 18,
        "markLine": {
            "silent": True, "symbol": "none",
            "data": [
                {"xAxis": 0, "lineStyle": {"color": "#94a3b8", "width": 2, "type": "solid"}},
                {"xAxis": 2, "lineStyle": {"color": "#dc2626", "width": 1.5, "type": "dashed"}},
                {"xAxis": -2, "lineStyle": {"color": "#2563eb", "width": 1.5, "type": "dashed"}},
            ]
        }
    }]

    if _has_zmargin:
        _margin_items = []
        for _, row in df.iterrows():
            v = row['z_margin']
            if pd.notna(v):
                _margin_items.append({"value": round(v, 2), "itemStyle": {"color": "#e11d48", "borderRadius": [0, 4, 4, 0]}})
            else:
                _margin_items.append({"value": 0, "itemStyle": {"color": "transparent"}})
        _series_list.append({
            "name": "z_margin", "type": "bar", "data": _margin_items,
            "label": {"show": True, "position": "right", "fontSize": 11,
                      "formatter": "{c}", "color": "#e11d48"},
            "barMaxWidth": 10,
        })

    return {
        "tooltip": {"trigger": "axis", "axisPointer": {"type": "shadow"}},
        "grid": {"left": 120, "right": 60, "top": 10, "bottom": 20},
        "xAxis": {
            "type": "value", "min": -3.5, "max": _x_max,
            "splitLine": {"show": True, "lineStyle": {"color": "#f1f5f9"}},
            "axisLine": {"lineStyle": {"color": "#cbd5e1"}}
        },
        "yAxis": {
            "type": "category", "data": names,
            "axisLabel": {"fontSize": 11, "color": "#334155"},
            "axisLine": {"show": False}, "axisTick": {"show": False}
        },
        "series": _series_list
    }


def make_kline_zscore_option(price_df, zscore_df, name, margin_z_vals=None):
    """ECharts K线 + Z-Score + MAD-Z 三图叠加（可选两融Z-Score副图）"""
    sp = price_df.sort_values('trade_date')
    sz = zscore_df.sort_values('trade_date')

    # 日期格式
    dates_raw = pd.to_datetime(sp['trade_date']).dt.strftime('%Y-%m-%d').tolist()
    dates = dates_raw.copy()
    # 每隔20个交易日显示一个标签
    for i in range(len(dates)):
        if i % 20 != 0:
            dates[i] = ''

    ohlc = [[round(sp.iloc[i]['open'], 2), round(sp.iloc[i]['close'], 2),
              round(sp.iloc[i]['low'], 2), round(sp.iloc[i]['high'], 2)] for i in range(len(sp))]

    # MA均线
    closes = sp['close'].values
    ma5 = pd.Series(closes).rolling(5).mean().round(2).tolist()
    ma10 = pd.Series(closes).rolling(10).mean().round(2).tolist()
    ma20 = pd.Series(closes).rolling(20).mean().round(2).tolist()

    # Z-Score
    zs_vals = sz['z_composite'].round(2).tolist()
    # MAD-Z
    madz_vals = sz['mad_z'].round(2).tolist() if 'mad_z' in sz.columns else []

    # 计算默认显示范围（近一年约250个交易日）
    total_len = len(dates)
    start_idx = max(0, total_len - 250)
    start_percent = round(start_idx / total_len * 100, 1)

    # grid的高度分配: K线300 + Z-Score100 + MAD-Z100 + (可选两融Z100) + 间距
    _has_margin = margin_z_vals is not None
    _dz_indices = [0, 1, 2, 3] if _has_margin else [0, 1, 2]
    _ap_link = [{"xAxisIndex": 0}, {"xAxisIndex": 1}, {"xAxisIndex": 2}]
    if _has_margin:
        _ap_link.append({"xAxisIndex": 3})

    _grid_list = [
        {"left": 70, "right": 50, "top": 30, "height": 300},
        {"left": 70, "right": 50, "top": 350, "height": 100},
        {"left": 70, "right": 50, "top": 470, "height": 100},
    ]
    if _has_margin:
        _grid_list.append({"left": 70, "right": 50, "top": 590, "height": 100})

    _xaxis_list = [
        {"type": "category", "data": dates, "gridIndex": 0,
         "axisLabel": {"show": False}, "axisLine": {"lineStyle": {"color": "#cbd5e1"}},
         "axisTick": {"show": False}, "splitLine": {"show": False}},
        {"type": "category", "data": dates, "gridIndex": 1,
         "axisLabel": {"show": False}, "axisLine": {"lineStyle": {"color": "#cbd5e1"}},
         "axisTick": {"show": False}, "splitLine": {"show": False}},
        {"type": "category", "data": dates, "gridIndex": 2,
         "axisLabel": {"fontSize": 10, "color": "#94a3b8"} if not _has_margin else {"show": False},
         "axisLine": {"lineStyle": {"color": "#cbd5e1"}},
         "axisTick": {"show": False}, "splitLine": {"show": False}},
    ]
    if _has_margin:
        _xaxis_list.append(
            {"type": "category", "data": dates, "gridIndex": 3,
             "axisLabel": {"fontSize": 10, "color": "#94a3b8"},
             "axisLine": {"lineStyle": {"color": "#cbd5e1"}},
             "axisTick": {"show": False}, "splitLine": {"show": False}}
        )

    _yaxis_list = [
        {"type": "value", "gridIndex": 0, "scale": True,
         "splitLine": {"lineStyle": {"color": "#f1f5f9"}},
         "axisLabel": {"fontSize": 10, "color": "#94a3b8"}},
        {"type": "value", "gridIndex": 1, "scale": True,
         "splitLine": {"lineStyle": {"color": "#f1f5f9"}},
         "axisLabel": {"fontSize": 9, "color": "#94a3b8"}},
        {"type": "value", "gridIndex": 2, "scale": True,
         "splitLine": {"lineStyle": {"color": "#f1f5f9"}},
         "axisLabel": {"fontSize": 9, "color": "#94a3b8"}},
    ]
    if _has_margin:
        _yaxis_list.append(
            {"type": "value", "gridIndex": 3, "scale": True,
             "splitLine": {"lineStyle": {"color": "#f1f5f9"}},
             "axisLabel": {"fontSize": 9, "color": "#94a3b8"}}
        )

    return {
        "backgroundColor": "#fff",
        "tooltip": {"trigger": "axis", "axisPointer": {"type": "cross"}},
        "axisPointer": {"link": _ap_link},
        "dataZoom": [
            {"type": "slider", "xAxisIndex": _dz_indices, "start": start_percent, "end": 100,
             "height": 28, "bottom": 8, "borderColor": "#e2e8f0",
             "backgroundColor": "#f8fafc", "dataBackground": {"lineStyle": {"color": "#94a3b8"}, "areaStyle": {"color": "#e2e8f0"}},
             "selectedDataBackground": {"lineStyle": {"color": "#2563eb"}, "areaStyle": {"color": "#bfdbfe"}},
             "handleStyle": {"color": "#2563eb"}, "textStyle": {"color": "#475569", "fontSize": 11}},
            {"type": "inside", "xAxisIndex": _dz_indices, "start": start_percent, "end": 100}
        ],
        "grid": _grid_list,
        "xAxis": _xaxis_list,
        "yAxis": _yaxis_list,
        "series": [
            # K线
            {"name": "K线", "type": "candlestick", "xAxisIndex": 0, "yAxisIndex": 0,
             "data": ohlc,
             "itemStyle": {"color": "#dc2626", "color0": "#16a34a",
                          "borderColor": "#dc2626", "borderColor0": "#16a34a"},
             "barMaxWidth": 8},
            # MA5
            {"name": "MA5", "type": "line", "xAxisIndex": 0, "yAxisIndex": 0,
             "data": ma5, "smooth": True,
             "lineStyle": {"width": 1.2, "color": "#4472C4"},
             "symbol": "none"},
            # MA10
            {"name": "MA10", "type": "line", "xAxisIndex": 0, "yAxisIndex": 0,
             "data": ma10, "smooth": True,
             "lineStyle": {"width": 1.2, "color": "#70AD47"},
             "symbol": "none"},
            # MA20
            {"name": "MA20", "type": "line", "xAxisIndex": 0, "yAxisIndex": 0,
             "data": ma20, "smooth": True,
             "lineStyle": {"width": 1.2, "color": "#FFC000"},
             "symbol": "none"},
            # Z-Score
            {"name": "Z-Score", "type": "line", "xAxisIndex": 1, "yAxisIndex": 1,
             "data": zs_vals,
             "lineStyle": {"width": 1.5, "color": "#7030A0"},
             "areaStyle": {
                 "color": {"type": "linear", "x": 0, "y": 0, "x2": 0, "y2": 1,
                           "colorStops": [
                               {"offset": 0, "color": "rgba(220,38,38,0.12)"},
                               {"offset": 0.5, "color": "rgba(148,163,184,0.05)"},
                               {"offset": 1, "color": "rgba(22,163,74,0.12)"}]
                           }},
             "symbol": "none",
             "markLine": {
                 "silent": True, "symbol": "none",
                 "data": [
                     {"yAxis": 2, "lineStyle": {"color": "#dc2626", "type": "dashed", "width": 1}},
                     {"yAxis": 1, "lineStyle": {"color": "rgba(220,38,38,0.4)", "type": "dashed", "width": 0.8}},
                     {"yAxis": 0, "lineStyle": {"color": "#94a3b8", "type": "solid", "width": 0.8}},
                     {"yAxis": -1, "lineStyle": {"color": "rgba(22,163,74,0.4)", "type": "dashed", "width": 0.8}},
                     {"yAxis": -2, "lineStyle": {"color": "#16a34a", "type": "dashed", "width": 1}},
                 ]
             }},
            # MAD-Z
            {"name": "MAD-Z", "type": "line", "xAxisIndex": 2, "yAxisIndex": 2,
             "data": madz_vals,
             "lineStyle": {"width": 1.5, "color": "#0891b2"},
             "areaStyle": {
                 "color": {"type": "linear", "x": 0, "y": 0, "x2": 0, "y2": 1,
                           "colorStops": [
                               {"offset": 0, "color": "rgba(8,145,178,0.10)"},
                               {"offset": 0.5, "color": "rgba(148,163,184,0.03)"},
                               {"offset": 1, "color": "rgba(8,145,178,0.10)"}]
                           }},
             "symbol": "none",
             "markLine": {
                 "silent": True, "symbol": "none",
                 "data": [
                     {"yAxis": 2, "lineStyle": {"color": "#dc2626", "type": "dashed", "width": 1}},
                     {"yAxis": 1, "lineStyle": {"color": "rgba(220,38,38,0.4)", "type": "dashed", "width": 0.8}},
                     {"yAxis": 0, "lineStyle": {"color": "#94a3b8", "type": "solid", "width": 0.8}},
                     {"yAxis": -1, "lineStyle": {"color": "rgba(22,163,74,0.4)", "type": "dashed", "width": 0.8}},
                     {"yAxis": -2, "lineStyle": {"color": "#16a34a", "type": "dashed", "width": 1}},
                 ]
             }},
        ] + ([{"name": "两融Z", "type": "line", "xAxisIndex": 3, "yAxisIndex": 3,
             "data": margin_z_vals,
             "lineStyle": {"width": 1.5, "color": "#e11d48"},
             "symbol": "none",
             "markLine": {
                 "silent": True, "symbol": "none",
                 "data": [
                     {"yAxis": 2, "lineStyle": {"color": "#dc2626", "type": "dashed", "width": 1}},
                     {"yAxis": 1, "lineStyle": {"color": "rgba(220,38,38,0.4)", "type": "dashed", "width": 0.8}},
                     {"yAxis": 0, "lineStyle": {"color": "#94a3b8", "type": "solid", "width": 0.8}},
                     {"yAxis": -1, "lineStyle": {"color": "rgba(22,163,74,0.4)", "type": "dashed", "width": 0.8}},
                     {"yAxis": -2, "lineStyle": {"color": "#16a34a", "type": "dashed", "width": 1}},
                 ]
             }}] if _has_margin else [])
    }


# ============================================================
# 标签按钮渲染辅助
# ============================================================
def render_index_pills(current_index: str) -> str:
    """渲染指数选择标签组（紧凑样式），返回选中的指数名称"""
    all_indices = ['行业板块'] + list(MARKET_INDICES.keys())
    # 一行显示所有9个指数
    cols = st.columns(len(all_indices), gap="small")
    for i, idx_name in enumerate(all_indices):
        with cols[i]:
            if st.button(idx_name, key=f"idx_{idx_name}", use_container_width=True):
                st.session_state['selected_index'] = idx_name
                st.rerun()
    return current_index


def render_sector_pills(sector_names: list, current_sector: str) -> str:
    """渲染行业板块标签组（紧凑样式），返回选中的板块名称"""
    cols_per_row = 10  # 每行10个，更紧凑
    rows = [sector_names[i:i + cols_per_row] for i in range(0, len(sector_names), cols_per_row)]

    for row_items in rows:
        cols = st.columns(len(row_items), gap="small")  # 减小列间距
        for i, s_name in enumerate(row_items):
            s_name = str(s_name)
            is_active = (s_name == current_sector)
            with cols[i]:
                btn_label = s_name[:4] if len(s_name) > 4 else s_name  # 截断长名称
                if st.button(btn_label, key=f"sec_{s_name}", use_container_width=True):
                    st.session_state['selected_sector'] = s_name
                    st.rerun()

    return current_sector


def render_filter_buttons(current_filter: str) -> str:
    """渲染超买超卖筛选按钮，返回选中的筛选条件"""
    filter_options = [
        ('all', '全部', ''),
        ('超买', '超买', 'active-sell'),
        ('偏高', '偏高', 'active-warn'),
        ('观望', '观望', 'active-neutral'),
        ('偏低', '偏低', 'active-buy'),
        ('超卖', '超卖', 'active-buy'),
    ]
    cols = st.columns(len(filter_options))
    for i, (sig_key, sig_label, active_cls) in enumerate(filter_options):
        is_active = (sig_key == current_filter)
        with cols[i]:
            if st.button(sig_label, key=f"sig_{sig_key}", use_container_width=True):
                st.session_state['signal_filter'] = sig_key
                st.rerun()

    return current_filter


def _render_clickable_top10(df, columns, data_source, key_prefix):
    """渲染可点击的 TOP10 表格（板块名称为按钮，点击跳转 K 线）

    Args:
        df: DataFrame，必须含 sector_name 列
        columns: list of (col_key, col_label, width_ratio) 元组
        data_source: '申万行业' 或 '热门概念'
        key_prefix: 按钮key前缀（如 'entry'/'exit'/'watch'）
    """
    width_ratios = [r for _, _, r in columns]

    # 表头行
    header_cols = st.columns(width_ratios)
    for i, (_, col_label, _) in enumerate(columns):
        with header_cols[i]:
            st.markdown(f"**{col_label}**")

    # 数据行
    for idx, (_, row) in enumerate(df.iterrows()):
        name = row['sector_name']
        cols = st.columns(width_ratios)
        for i, (col_key, _, _) in enumerate(columns):
            with cols[i]:
                if col_key == 'sector_name':
                    if st.button(name, key=f"{key_prefix}_{idx}_{name}", use_container_width=True):
                        if data_source == '热门概念':
                            st.session_state['selected_concept'] = name
                            st.session_state['selected_index'] = '概念板块'
                        else:
                            st.session_state['selected_sector'] = name
                            st.session_state['selected_index'] = '行业板块'
                        st.rerun()
                else:
                    val = row.get(col_key, '')
                    if col_key == 'etfs':
                        display = ', '.join(val) if isinstance(val, list) else str(val)
                    elif col_key == 'z_composite':
                        display = f"{val:.2f}" if isinstance(val, (int, float)) and val == val else str(val)
                    else:
                        display = str(val)
                    st.text(display)


# ============================================================
# 主页面
# ============================================================
def main():
    # ============================================================
    # 布局版本与密度/主题系统初始化
    # ============================================================
    if 'layout_version' not in st.session_state:
        st.session_state['layout_version'] = 'industrial'
    if 'density_mode' not in st.session_state:
        st.session_state['density_mode'] = 'standard'
    if 'theme_mode' not in st.session_state:
        st.session_state['theme_mode'] = 'light'

    # ============================================================
    # 初始化session_state（在侧边栏之前）
    # ============================================================
    if 'selected_index' not in st.session_state:
        st.session_state['selected_index'] = '行业板块'
    if 'selected_sector' not in st.session_state:
        st.session_state['selected_sector'] = ''
    if 'signal_filter' not in st.session_state:
        st.session_state['signal_filter'] = 'all'
    if 'window' not in st.session_state:
        st.session_state['window'] = 20
    if 'enable_stock_selection' not in st.session_state:
        st.session_state['enable_stock_selection'] = True
    if 'selected_stock' not in st.session_state:
        st.session_state['selected_stock'] = ''
    if 'selected_stock_name' not in st.session_state:
        st.session_state['selected_stock_name'] = ''

    # 处理桑基图点击跳转（从URL参数读取）
    if 'sector_click' in st.query_params:
        clicked = st.query_params['sector_click']
        clicked_type = st.query_params.get('sector_type', 'industry')
        if clicked and clicked != st.session_state.get('_last_sankey_click', ''):
            st.session_state['_last_sankey_click'] = clicked
            st.session_state['selected_sector'] = clicked
            if clicked_type == 'concept':
                st.session_state['selected_index'] = '概念板块'
                st.session_state['selected_concept'] = clicked
            else:
                st.session_state['selected_index'] = '行业板块'
            # 清除URL参数
            st.query_params.clear()

    # ============================================================
    # 数据预加载（带缓存，避免重复加载）
    # ============================================================
    end_date = datetime.now().strftime('%Y%m%d')
    start_date = (datetime.now() - timedelta(days=365 * 3)).strftime('%Y%m%d')

    # 使用缓存加载数据
    sw_daily_df = fetch_sw_daily_data(start_date, end_date)
    all_index_data = fetch_all_index_data(start_date, end_date)

    # 如果数据为空，显示错误
    if len(sw_daily_df) == 0 and len(all_index_data) == 0:
        st.error("未能获取任何数据，请检查网络连接或Tushare Token。")
        return

    # 获取窗口参数（用于Z-Score计算）
    window = st.session_state.get('window', 20)

    # 优先加载scheduler生成的完整五因子Z-Score CSV（含z_margin），fallback到实时计算
    sector_zscore_df = pd.DataFrame()
    try:
        from pathlib import Path as _Path_app
        _proc_dir = _Path_app(r'c:\Users\Admin\Documents\TraeSpace\板块热度观察\data\processed')
        _zscore_files = sorted(_proc_dir.glob('zscore_data_*.csv'), reverse=True)
        if _zscore_files:
            sector_zscore_df = pd.read_csv(_zscore_files[0])
            # 标准化列名
            if 'name' in sector_zscore_df.columns and 'sector_name' not in sector_zscore_df.columns:
                sector_zscore_df['sector_name'] = sector_zscore_df['name']
            st.info(f'已加载scheduler Z-Score: {_zscore_files[0].name} ({len(sector_zscore_df)}条)')
    except Exception:
        pass
    if sector_zscore_df.empty:
        sector_zscore_df = get_all_sector_zscore(sw_daily_df, window=window)
    index_zscore_dict = {}
    for idx_name, idx_df in all_index_data.items():
        zscore_df = compute_zscore(idx_df, window=window)
        if len(zscore_df) > 0:
            index_zscore_dict[idx_name] = zscore_df

    # 获取最新矩阵
    sector_matrix, latest_date = get_latest_zscore_matrix(sector_zscore_df)
    index_matrix_rows = []
    for idx_name, zscore_df in index_zscore_dict.items():
        if len(zscore_df) > 0:
            latest = zscore_df.iloc[-1]
            index_matrix_rows.append({
                'sector_name': idx_name,
                'sector_code': MARKET_INDICES[idx_name],
                'z_price': latest.get('z_price', 0),
                'z_composite': latest.get('z_composite', 0),
                'close': latest.get('close', 0),
            })
    index_matrix = pd.DataFrame(index_matrix_rows).set_index('sector_name') if index_matrix_rows else pd.DataFrame()

    # 概念板块数据加载与Z-Score计算
    ths_daily_df = fetch_ths_daily_data(start_date, end_date)
    concept_zscore_df = get_all_sector_zscore(ths_daily_df, window=window) if len(ths_daily_df) > 0 else pd.DataFrame()
    concept_matrix = pd.DataFrame()
    if len(concept_zscore_df) > 0:
        concept_matrix, _ = get_latest_zscore_matrix(concept_zscore_df)

    # 更新默认行业选择
    if len(sector_matrix) > 0 and not st.session_state['selected_sector']:
        st.session_state['selected_sector'] = sector_matrix.index[0]

    # ============================================================
    # 侧边栏第一部分：标题 + 指数选择 + 参数配置
    # ============================================================
    with st.sidebar:
        # 侧边栏顶部标题
        st.markdown("### 📊 板块Z-Score比价")
        st.caption("申万一级行业 + 热门概念 · 20日滚动Z-Score")
        date_display = latest_date if latest_date else 'N/A'
        st.markdown(f"<p style='font-size:12px;color:#64748b;margin:4px 0;'>📅 数据日期: {date_display}</p>", unsafe_allow_html=True)

        # ====== 布局版本切换 ======
        st.markdown("---")
        st.caption("🎨 布局版本")
        layout_ver = st.segmented_control(
            "布局", options=['legacy', 'industrial'],
            format_func=lambda x: '原版' if x == 'legacy' else '工业级',
            key='layout_version', label_visibility="collapsed"
        )
        if layout_ver == 'industrial':
            st.caption("🏷️ 密度模式")
            st.segmented_control(
                "密度", options=['compact', 'standard', 'comfortable'],
                format_func=lambda x: {'compact': '紧凑', 'standard': '标准', 'comfortable': '舒适'}[x],
                key='density_mode', label_visibility="collapsed"
            )
            st.caption("🌓 主题")
            st.segmented_control(
                "主题", options=['light', 'dark'],
                format_func=lambda x: '浅色' if x == 'light' else '深色',
                key='theme_mode', label_visibility="collapsed"
            )
        st.markdown("---")

        # 数据源选择
        st.header("📊 数据源")
        data_source_options = ['申万行业', '热门概念']
        current_source = st.session_state.get('data_source', '申万行业')
        if current_source not in data_source_options:
            current_source = '申万行业'
        data_source = st.radio(
            "选择数据源",
            data_source_options,
            index=data_source_options.index(current_source),
            label_visibility="collapsed"
        )
        st.session_state['data_source'] = data_source

        # 根据数据源显示不同选择
        selected_index = None
        if data_source == '申万行业':
            # 指数选择
            st.markdown("---")
            st.header("📈 指数选择")
            all_indices = ['行业板块'] + list(MARKET_INDICES.keys())
            current_idx = st.session_state.get('selected_index', '行业板块')
            if current_idx not in all_indices:
                current_idx = '行业板块'
            selected_index = st.radio(
                "选择指数",
                all_indices,
                index=all_indices.index(current_idx),
                label_visibility="collapsed"
            )
            st.session_state['selected_index'] = selected_index
        else:
            # 热门概念选择
            st.markdown("---")
            st.header("🔥 热门概念")
            hot_concepts = load_sectors_config().get('hot_concept_sectors', [])
            concept_names = [c['name'] for c in hot_concepts]
            current_concept = st.session_state.get('selected_concept', concept_names[0] if concept_names else '')
            if current_concept not in concept_names:
                current_concept = concept_names[0] if concept_names else ''
            selected_concept = st.radio(
                "选择概念",
                concept_names,
                index=concept_names.index(current_concept) if current_concept in concept_names else 0,
                label_visibility="collapsed"
            )
            st.session_state['selected_concept'] = selected_concept
            selected_index = '概念板块'
            st.session_state['selected_index'] = selected_index

        # 参数配置
        st.markdown("---")
        st.header("⚙️ 参数配置")
        window = st.select_slider("滚动窗口", options=[10, 20, 30, 60, 90], value=st.session_state.get('window', 20))
        st.session_state['window'] = window

        # 选股模式开关
        st.markdown("---")
        st.header("🎯 选股模式")
        enable_selection = st.toggle("开启板块资金选股", value=st.session_state.get('enable_stock_selection', False))
        st.session_state['enable_stock_selection'] = enable_selection
        if enable_selection:
            inflow_days = st.slider("资金连续流入天数", min_value=2, max_value=10, value=2, key="inflow_days")

        # 刷新数据按钮
        st.markdown("---")
        if st.button("🔄 刷新数据", use_container_width=True):
            st.cache_data.clear()
            # 同时清理本地缓存
            cm = get_cache_manager()
            cm.clear_cache()
            st.rerun()

    # ============================================================
    # 侧边栏第二部分：行业板块选择 + 信号说明
    # ============================================================
    with st.sidebar:
        # 行业板块选择（仅当选择"行业板块"时显示）
        if selected_index == '行业板块':
            st.markdown("---")
            st.header("🏭 行业板块")
            sector_names = sector_matrix.index.tolist() if len(sector_matrix) > 0 else []
            current_sector = st.session_state.get('selected_sector', sector_names[0] if sector_names else '')
            if sector_names:
                if current_sector not in sector_names:
                    current_sector = sector_names[0]
                selected_sector = st.radio(
                    "选择行业",
                    sector_names,
                    index=sector_names.index(current_sector) if current_sector in sector_names else 0,
                    label_visibility="collapsed"
                )
                st.session_state['selected_sector'] = selected_sector

        # 信号说明
        st.markdown("---")
        st.caption("信号说明")
        st.markdown("""<div class="signal-legend">
<b>五类信号</b><br>
<span class="tag tag-buy">超卖</span> Z&lt;-2 · 仓位10%<br>
<span class="tag tag-buy">偏低</span> -2≤Z&lt;-1 · 仓位10%<br>
<span class="tag tag-neutral">观望</span> -1≤Z&lt;1 · 信号不明<br>
<span class="tag tag-warn">偏高</span> 1≤Z&lt;2 · 仓位10%<br>
<span class="tag tag-sell">超买</span> Z≥2 · 仓位0%
</div>""", unsafe_allow_html=True)

    # ============================================================
    # 数据逻辑区块（不渲染UI，仅确定数据状态）
    # ============================================================
    current_index = st.session_state['selected_index']
    data_source = st.session_state.get('data_source', '申万行业')

    # 确定当前显示的数据（三路分支）
    if data_source == '热门概念' and current_index == '概念板块':
        # ===== 概念板块模式 =====
        current_matrix = concept_matrix
        current_name = st.session_state.get('selected_concept', '')

        if current_name and len(ths_daily_df) > 0:
            kline_price = ths_daily_df[ths_daily_df['sector_name'] == current_name].copy()
            kline_zscore = concept_zscore_df[concept_zscore_df['sector_name'] == current_name].copy() if len(concept_zscore_df) > 0 else pd.DataFrame()
        else:
            kline_price = pd.DataFrame()
            kline_zscore = pd.DataFrame()
    elif current_index == '行业板块':
        # ===== 行业板块模式 =====
        current_matrix = sector_matrix
        current_name = st.session_state['selected_sector']

        if current_name and len(sw_daily_df) > 0:
            kline_price = sw_daily_df[sw_daily_df['sector_name'] == current_name].copy()
            kline_zscore = sector_zscore_df[sector_zscore_df['sector_name'] == current_name].copy() if len(sector_zscore_df) > 0 else pd.DataFrame()
        else:
            kline_price = pd.DataFrame()
            kline_zscore = pd.DataFrame()
    else:
        # ===== 市场指数模式 =====
        current_matrix = index_matrix
        current_name = current_index

        if current_name in all_index_data:
            kline_price = all_index_data[current_name].copy()
            kline_zscore = index_zscore_dict.get(current_name, pd.DataFrame()).copy()
        else:
            kline_price = pd.DataFrame()
            kline_zscore = pd.DataFrame()

    # 计算市场状态指标（供后续UI使用）
    if len(current_matrix) > 0:
        avg_z = current_matrix['z_composite'].mean()
        regime_cls, regime_text = get_regime(avg_z)
        overbought_count = len(current_matrix[current_matrix['z_composite'] > 2])
        oversold_count = len(current_matrix[current_matrix['z_composite'] < -2])
        total_count = len(current_matrix)
    else:
        avg_z = 0
        regime_cls, regime_text = get_regime(0)
        overbought_count = 0
        oversold_count = 0
        total_count = 0

    # 计算涨跌幅映射（供板块详情使用）
    pct_chg_map = {}
    if data_source == '热门概念' and len(ths_daily_df) > 0:
        for ts_code, group in ths_daily_df.groupby('ts_code'):
            g = group.sort_values('trade_date')
            if len(g) >= 2:
                pct_chg_map[ts_code] = round((g.iloc[-1]['close'] - g.iloc[-2]['close']) / g.iloc[-2]['close'] * 100, 2)
            elif len(g) == 1:
                pct_chg_map[ts_code] = 0.0
    elif len(sw_daily_df) > 0:
        for ts_code, group in sw_daily_df.groupby('ts_code'):
            g = group.sort_values('trade_date')
            if len(g) >= 2:
                pct_chg_map[ts_code] = round((g.iloc[-1]['close'] - g.iloc[-2]['close']) / g.iloc[-2]['close'] * 100, 2)
            elif len(g) == 1:
                pct_chg_map[ts_code] = 0.0

    # ============================================================
    # UI渲染区块
    # ============================================================

    # 注入动态CSS变量（必须在sidebar渲染之后）
    _inject_dynamic_css()

    # 注入JS强制展开侧边栏（防止浏览器缓存导致侧边栏折叠后无法展开）
    st.components.v1.html("""
<script>
(function() {
    // 尝试通过DOM操作展开侧边栏
    function expandSidebar() {
        var expandBtn = document.querySelector('[data-testid="stExpandSidebarButton"]');
        if (expandBtn) {
            expandBtn.click();
            return true;
        }
        return false;
    }
    // 立即尝试
    expandSidebar();
    // 延迟再试（等React渲染完成）
    setTimeout(expandSidebar, 500);
    setTimeout(expandSidebar, 1500);
    setTimeout(expandSidebar, 3000);
})();
</script>
""", height=0)

    _layout_ver = st.session_state.get('layout_version', 'industrial')

    # Section 1: 强势TOP5 vs 弱势TOP5
    if len(current_matrix) > 0:
        # 按Z-Score排序
        sorted_matrix = current_matrix.sort_values('z_composite', ascending=False)
        top5 = sorted_matrix.head(5)
        bottom5 = sorted_matrix.tail(5).iloc[::-1]

        col1, col2 = st.columns(2, gap="large")

        with col1:
            st.subheader("📈 强势TOP5")
            for idx, (name, row) in enumerate(top5.iterrows(), 1):
                z_val = row['z_composite']
                close_val = row.get('close', 0)
                signal_tag = get_signal_tag(z_val)
                btn_col, info_col = st.columns([0.6, 0.4])
                with btn_col:
                    if st.button(f"{idx}. {name}", key=f"top5_{idx}_{name}", use_container_width=True):
                        if data_source == '热门概念':
                            st.session_state['selected_concept'] = name
                            st.session_state['selected_index'] = '概念板块'
                        else:
                            st.session_state['selected_sector'] = name
                            st.session_state['selected_index'] = '行业板块'
                        st.rerun()
                with info_col:
                    st.markdown(f"<div style='padding:2px 0;font-size:12px;color:#64748b'>{signal_tag} Z:{z_val:.2f} | {close_val:.2f}</div>", unsafe_allow_html=True)

        with col2:
            st.subheader("📉 弱势TOP5")
            for idx, (name, row) in enumerate(bottom5.iterrows(), 1):
                z_val = row['z_composite']
                close_val = row.get('close', 0)
                signal_tag = get_signal_tag(z_val)
                btn_col, info_col = st.columns([0.6, 0.4])
                with btn_col:
                    if st.button(f"{idx}. {name}", key=f"bot5_{idx}_{name}", use_container_width=True):
                        if data_source == '热门概念':
                            st.session_state['selected_concept'] = name
                            st.session_state['selected_index'] = '概念板块'
                        else:
                            st.session_state['selected_sector'] = name
                            st.session_state['selected_index'] = '行业板块'
                        st.rerun()
                with info_col:
                    st.markdown(f"<div style='padding:2px 0;font-size:12px;color:#64748b'>{signal_tag} Z:{z_val:.2f} | {close_val:.2f}</div>", unsafe_allow_html=True)

    # Section 2: 板块详情表格
    if len(current_matrix) > 0:
        # 筛选按钮
        st.subheader("信号筛选")
        current_filter = st.session_state.get('signal_filter', 'all')
        filter_cols = st.columns(6)
        filter_options = [('all', '全部'), ('超买', '超买'), ('偏高', '偏高'), ('观望', '观望'), ('偏低', '偏低'), ('超卖', '超卖')]
        for i, (sig_key, sig_label) in enumerate(filter_options):
            with filter_cols[i]:
                if st.button(sig_label, key=f"filter_{sig_key}", use_container_width=True):
                    st.session_state['signal_filter'] = sig_key
                    st.rerun()

        # 应用筛选
        display_matrix = current_matrix.copy()
        if current_filter != 'all':
            signal_map = {
                '超买': lambda z: z >= 2.0,
                '偏高': lambda z: 1.0 <= z < 2.0,
                '观望': lambda z: -1.0 <= z < 1.0,
                '偏低': lambda z: -2.0 <= z < -1.0,
                '超卖': lambda z: z < -2.0,
            }
            if current_filter in signal_map:
                display_matrix = display_matrix[display_matrix['z_composite'].apply(signal_map[current_filter])]

        # 显示表格（板块名称可点击跳转K线图）—— 默认折叠，点击筛选后自动展开
        is_filter_active = current_filter != 'all'
        expander_label = f"📋 板块列表 ({len(display_matrix)}个)"
        if is_filter_active:
            expander_label += f" - 已筛选: {current_filter}"
        with st.expander(expander_label, expanded=is_filter_active):
            if len(display_matrix) > 0:
                table_df = display_matrix.copy()
                table_df = table_df.reset_index()
                table_df.columns = ['板块名称', 'z_price', 'z_composite', 'ts_code', 'close']
                table_df['信号'] = table_df['z_composite'].apply(get_signal_label)
                table_df['建议仓位'] = table_df['z_composite'].apply(get_position_advice)
                table_df = table_df[['板块名称', 'close', 'z_composite', '信号', '建议仓位']]
                table_df.columns = ['板块名称', '收盘价', 'Z-Score', '信号', '建议仓位']
                table_df = table_df.sort_values('Z-Score', ascending=False).reset_index(drop=True)

                # 独立标题块
                st.markdown("""
                <div class="table-header-block">
                    <div class="header-cell">板块名称</div>
                    <div class="header-cell">收盘价</div>
                    <div class="header-cell">Z-Score</div>
                    <div class="header-cell">信号</div>
                    <div class="header-cell">建议仓位</div>
                </div>
                """, unsafe_allow_html=True)

                # 使用Streamlit原生columns实现可点击的表格行
                for tbl_idx, (_, r) in enumerate(table_df.iterrows()):
                    name = r['板块名称']
                    close_val = r['收盘价']
                    z_val = r['Z-Score']
                    signal_val = r['信号']
                    position_val = r['建议仓位']
                    
                    # 创建表格行
                    cols = st.columns([2, 0.8, 0.8, 0.6, 0.8])
                    with cols[0]:
                        if st.button(name, key=f"tbl_{tbl_idx}_{name}", use_container_width=True):
                            if data_source == '热门概念':
                                st.session_state['selected_concept'] = name
                                st.session_state['selected_index'] = '概念板块'
                            else:
                                st.session_state['selected_sector'] = name
                                st.session_state['selected_index'] = '行业板块'
                            st.rerun()
                    with cols[1]:
                        st.text(f"{close_val:.2f}")
                    with cols[2]:
                        st.text(f"{z_val:.2f}")
                    with cols[3]:
                        st.text(signal_val)
                    with cols[4]:
                        st.text(position_val)
            else:
                st.info("没有符合筛选条件的板块。")

    # Section 4: 市场状态和指标概览（精简显示）
    if len(current_matrix) > 0:
        st.markdown(f'<div class="regime-box {regime_cls}">{regime_text}</div>', unsafe_allow_html=True)

        col1, col2, col3, col4 = st.columns(4)
        with col1:
            st.metric("平均Z-Score", f"{avg_z:.2f}")
        with col2:
            st.metric("超买数量", overbought_count, delta_color="inverse")
        with col3:
            st.metric("超卖数量", oversold_count)
        with col4:
            st.metric("总数", total_count)

    # ===== ETF交易信号面板（基于Z-Score） =====
    st.divider()
    st.markdown("<div class='card'><h2>🎯 ETF交易信号面板</h2></div>", unsafe_allow_html=True)
    st.caption("基于Z-Score位置生成进出场、加减仓信号 | 窗口=5日（数据有限，仅供参考）")

    try:
        from etf_signal_generator import ETFSignalGenerator, get_signal_color

        gen = ETFSignalGenerator()
        # 使用已计算的zscore数据
        if data_source == '热门概念' and current_index == '概念板块' and len(concept_zscore_df) > 0:
            zscore_for_signal = concept_zscore_df
        elif current_index == '行业板块' and len(sector_zscore_df) > 0:
            zscore_for_signal = sector_zscore_df
        else:
            zscore_for_signal = pd.DataFrame()

        if not zscore_for_signal.empty:
            signals_df = gen.generate_all_signals(zscore_for_signal)

            # 信号统计
            sig_counts = signals_df['signal'].value_counts()
            col1, col2, col3, col4, col5 = st.columns(5)
            with col1:
                st.metric("进场", sig_counts.get('进场', 0), delta_color="normal")
            with col2:
                st.metric("加仓", sig_counts.get('加仓', 0), delta_color="normal")
            with col3:
                st.metric("持有", sig_counts.get('持有', 0))
            with col4:
                st.metric("减仓", sig_counts.get('减仓', 0), delta_color="inverse")
            with col5:
                st.metric("出场", sig_counts.get('出场', 0), delta_color="inverse")

            # 进场机会TOP10
            st.markdown("**🟢 进场/加仓机会 TOP10**")
            entry_df = signals_df[signals_df['signal'].isin(['进场', '加仓'])].head(10)
            if not entry_df.empty:
                _render_clickable_top10(entry_df, [
                    ('sector_name', '板块', 2),
                    ('signal', '信号', 0.7),
                    ('z_composite', 'Z-Score', 0.7),
                    ('position', '建议仓位', 0.7),
                    ('etfs', '对应ETF', 1.5),
                    ('reason', '理由', 2),
                ], data_source, 'entry')
            else:
                st.info("当前无进场/加仓信号")

            # 出场预警TOP10
            st.markdown("**🔴 出场/减仓预警 TOP10**")
            exit_df = signals_df[signals_df['signal'].isin(['出场', '减仓'])].head(10)
            if not exit_df.empty:
                _render_clickable_top10(exit_df, [
                    ('sector_name', '板块', 2),
                    ('signal', '信号', 0.7),
                    ('z_composite', 'Z-Score', 0.7),
                    ('position', '建议仓位', 0.7),
                    ('etfs', '对应ETF', 1.5),
                    ('reason', '理由', 2),
                ], data_source, 'exit')
            else:
                st.info("当前无出场/减仓信号")

            # 关注列表
            st.markdown("**🟡 重点关注列表（底部转暖）**")
            watch_df = signals_df[signals_df['signal'] == '关注'].head(10)
            if not watch_df.empty:
                _render_clickable_top10(watch_df, [
                    ('sector_name', '板块', 2),
                    ('z_composite', 'Z-Score', 0.8),
                    ('position', '建议仓位', 0.8),
                    ('etfs', '对应ETF', 1.5),
                    ('reason', '理由', 2),
                ], data_source, 'watch')
            else:
                st.info("当前无关注信号")
        else:
            st.info("Z-Score数据不足，无法生成ETF交易信号")
    except Exception as e:
        st.error(f"ETF信号生成失败: {e}")

    # K线图锚点（用于侧边栏选择后自动滚动）
    st.markdown('<a name="kline"></a>', unsafe_allow_html=True)

    # 提前获取缓存管理器（K线图下方代表性个股和个股K线需要）
    cache = get_cache_manager()
    
    # 检测选择变化并滚动到K线图锚点
    if 'prev_index' not in st.session_state:
        st.session_state['prev_index'] = current_index
    if 'prev_sector' not in st.session_state:
        st.session_state['prev_sector'] = st.session_state.get('selected_sector', '')
    
    # 如果选择发生变化，添加滚动脚本
    if (st.session_state['prev_index'] != current_index or 
        st.session_state.get('prev_sector', '') != st.session_state.get('selected_sector', '')):
        st.session_state['prev_index'] = current_index
        st.session_state['prev_sector'] = st.session_state.get('selected_sector', '')
        # JavaScript滚动到K线图锚点
        components.html("""
        <script>
            window.parent.document.querySelector('a[name="kline"]').scrollIntoView({behavior: 'smooth', block: 'start'});
        </script>
        """, height=0)

    # Section 5: K线图 + Z-Score叠加
    if len(kline_price) > 0 and len(kline_zscore) > 0:
        st.markdown(f'<div class="card"><h2>📈 {current_name} K线 + Z-Score叠加</h2></div>', unsafe_allow_html=True)
        # 构建两融Z-Score数据
        margin_z_vals = None
        try:
            from cache_manager import DataCacheManager as _DCM_app
            _cm = _DCM_app()
            _margin_hist = _cm.read_data('margin_daily', start_date=kline_price['trade_date'].min(), end_date=kline_price['trade_date'].max())
            if not _margin_hist.empty and 'sector_name' in _margin_hist.columns:
                import re
                _clean = lambda n: re.sub(r'[ⅡⅢⅠⅣⅤⅥⅶⅷⅸⅩ]+级?$', '', str(n)).strip() if isinstance(n, str) else n
                _mz = _margin_hist[_margin_hist['sector_name'].apply(_clean) == _clean(current_name)].copy()
                if not _mz.empty:
                    _mz = _mz.sort_values('trade_date')
                    _mz['rz_chg'] = _mz['rzye'].pct_change()
                    _rz_chg = _mz['rz_chg']
                    _mean = _rz_chg.rolling(20, min_periods=10).mean()
                    _std = _rz_chg.rolling(20, min_periods=10).std()
                    _mz['z_m'] = (_rz_chg - _mean) / _std.replace(0, np.nan)
                    # 对齐到kline日期
                    _mz_date = _mz.set_index('trade_date')['z_m']
                    _kline_dates = kline_price.sort_values('trade_date')['trade_date'].tolist()
                    margin_z_vals = [_mz_date.get(d, None) for d in _kline_dates]
                    if all(v is None for v in margin_z_vals):
                        margin_z_vals = None
        except Exception:
            pass
        _kline_height = "820px" if margin_z_vals is not None else "680px"
        st_echarts(sanitize_for_echarts(make_kline_zscore_option(kline_price, kline_zscore, current_name, margin_z_vals)), height=_kline_height)

        # 板块状态摘要
        latest_z = kline_zscore.iloc[-1]['z_composite'] if len(kline_zscore) > 0 else 0
        latest_close = kline_price.iloc[-1]['close'] if len(kline_price) > 0 else 0
        latest_pct = kline_price.iloc[-1].get('pct_chg', 0) if len(kline_price) > 0 else 0

        # 确保值不为None
        latest_z = latest_z or 0
        latest_close = latest_close or 0
        latest_pct = latest_pct or 0

        st.markdown(f"""
        <div style="background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;padding:12px;margin-bottom:16px">
            <strong>{current_name}</strong> &nbsp; {get_signal_tag(latest_z)} &nbsp;|&nbsp;
            Z-Score: <strong>{latest_z:.2f}</strong> &nbsp;|&nbsp;
            收盘: <strong>{latest_close:.2f}</strong> &nbsp;|&nbsp;
            涨跌幅: <strong>{latest_pct:.2f}%</strong> &nbsp;|&nbsp;
            建议仓位: <strong>{get_position_advice(latest_z)}</strong>
        </div>
        """, unsafe_allow_html=True)
    else:
        st.info("请选择一个板块或指数查看K线图。")

    # Section 5.3: 当前板块代表性个股（K线下方，可折叠）
    if current_name and current_index in ('行业板块', '概念板块') and len(kline_price) > 0:
        # 获取当前板块的ts_code
        sector_code = str(kline_price.iloc[0].get('ts_code', '')) if 'ts_code' in kline_price.columns else ''
        if sector_code:
            from stock_selector import get_sector_stocks, filter_strong_stocks
            with st.expander(f"📋 {current_name} — 代表性个股", expanded=False):
                # 获取成分股
                members = get_sector_stocks(cache, sector_code, current_name)
                if not members.empty:
                    stock_codes = [str(c) for c in members['ts_code'].tolist()]
                    # 兼容缓存数据可能没有 stock_name 列的情况
                    if 'stock_name' in members.columns:
                        name_map = dict(zip(members['ts_code'].astype(str), members['stock_name']))
                    else:
                        name_map = {}
                    strong = filter_strong_stocks(cache, stock_codes, current_name)
                    if not strong.empty:
                        # 用名称替换
                        strong['display_name'] = strong['ts_code'].apply(
                            lambda x: name_map.get(str(x), str(x))
                        )
                        # 表头
                        cols = st.columns([1.5, 0.5, 0.7, 0.6, 0.6, 0.5, 0.7])
                        cols[0].markdown("**股票名称**")
                        cols[1].markdown("**代码**")
                        cols[2].markdown("**收盘价**")
                        cols[3].markdown("**涨跌幅**")
                        cols[4].markdown("**换手率**")
                        cols[5].markdown("**量比**")
                        cols[6].markdown("**5日涨幅**")
                        st.divider()
                        for idx, row in strong.iterrows():
                            cols = st.columns([1.5, 0.5, 0.7, 0.6, 0.6, 0.5, 0.7])
                            with cols[0]:
                                unique_key = f"sector_stock_{row['ts_code']}_{idx}"
                                if st.button(row['display_name'], key=unique_key):
                                    st.session_state['selected_stock'] = str(row['ts_code'])
                                    st.session_state['selected_stock_name'] = row['display_name']
                                    st.rerun()
                            with cols[1]:
                                st.text(str(row['ts_code']))
                            with cols[2]:
                                st.text(f"{row['close']:.1f}" if row['close'] is not None else "-")
                            with cols[3]:
                                color = "🟢" if row['pct_chg'] is not None and row['pct_chg'] > 0 else "🔴" if row['pct_chg'] is not None and row['pct_chg'] < 0 else "⚪"
                                st.text(f"{color} {row['pct_chg']:+.1f}%" if row['pct_chg'] is not None else f"{color} -")
                            with cols[4]:
                                st.text(f"{row['turnover']:.1f}" if row['turnover'] is not None else "-")
                            with cols[5]:
                                st.text(f"{row['vol_ratio']:.2f}" if row['vol_ratio'] is not None else "-")
                            with cols[6]:
                                st.text(f"{row['pct_5d']:+.1f}%" if row['pct_5d'] is not None else "-")
                    else:
                        st.info("当前没有符合筛选条件的强势个股")
                else:
                    st.info("未获取到该板块成分股数据")

    # Section 5.4: 个股K线图（可折叠）
    if st.session_state.get('selected_stock', ''):
        selected_stock = st.session_state['selected_stock']
        selected_stock_name = st.session_state.get('selected_stock_name', selected_stock)
        with st.expander(f"📈 {selected_stock_name} ({selected_stock}) — K线图", expanded=True):
            from stock_selector import _get_pro
            try:
                pro = _get_pro()
                stock_df = pro.daily(ts_code=selected_stock, limit=120)
                if stock_df is not None and len(stock_df) > 0:
                    stock_df = stock_df.sort_values('trade_date')
                    stock_df.rename(columns={'pct_change': 'pct_chg'}, inplace=True)
                    # 构建简版K线图
                    sp = stock_df
                    dates_raw = pd.to_datetime(sp['trade_date']).dt.strftime('%Y-%m-%d').tolist()
                    dates = dates_raw.copy()
                    for i in range(len(dates)):
                        if i % 15 != 0:
                            dates[i] = ''
                    ohlc = [[round(sp.iloc[i]['open'], 2), round(sp.iloc[i]['close'], 2),
                              round(sp.iloc[i]['low'], 2), round(sp.iloc[i]['high'], 2)] for i in range(len(sp))]
                    closes = sp['close'].values
                    ma5 = pd.Series(closes).rolling(5).mean().round(2).tolist()
                    ma10 = pd.Series(closes).rolling(10).mean().round(2).tolist()
                    ma20 = pd.Series(closes).rolling(20).mean().round(2).tolist()
                    vols = sp['vol'].values.tolist() if 'vol' in sp.columns else [0]*len(sp)

                    total_len = len(dates)
                    start_percent = round(max(0, total_len - 120) / total_len * 100, 1)

                    stock_option = {
                        "backgroundColor": "#fff",
                        "tooltip": {"trigger": "axis", "axisPointer": {"type": "cross"}},
                        "dataZoom": [
                            {"type": "slider", "xAxisIndex": [0, 1], "start": start_percent, "end": 100,
                             "height": 28, "bottom": 8, "borderColor": "#e2e8f0"},
                            {"type": "inside", "xAxisIndex": [0, 1], "start": start_percent, "end": 100}
                        ],
                        "grid": [
                            {"left": 70, "right": 50, "top": 30, "height": 300},
                            {"left": 70, "right": 50, "top": 370, "height": 80},
                        ],
                        "xAxis": [
                            {"type": "category", "data": dates, "gridIndex": 0,
                             "axisLabel": {"show": False}, "axisLine": {"show": False}},
                            {"type": "category", "data": dates, "gridIndex": 1,
                             "axisLabel": {"fontSize": 10, "color": "#94a3b8"}, "axisLine": {"show": False}},
                        ],
                        "yAxis": [
                            {"type": "value", "gridIndex": 0, "scale": True,
                             "axisLabel": {"fontSize": 10, "color": "#94a3b8"}},
                            {"type": "value", "gridIndex": 1, "scale": True,
                             "axisLabel": {"fontSize": 10, "color": "#94a3b8"}},
                        ],
                        "series": [
                            {"name": "K线", "type": "candlestick", "xAxisIndex": 0, "yAxisIndex": 0,
                             "data": ohlc,
                             "itemStyle": {"color": "#ef4444", "color0": "#22c55e",
                                           "borderColor": "#ef4444", "borderColor0": "#22c55e"}},
                            {"name": "MA5", "type": "line", "xAxisIndex": 0, "yAxisIndex": 0,
                             "data": ma5, "lineStyle": {"color": "#f59e0b", "width": 1},
                             "symbol": "none", "smooth": True},
                            {"name": "MA10", "type": "line", "xAxisIndex": 0, "yAxisIndex": 0,
                             "data": ma10, "lineStyle": {"color": "#3b82f6", "width": 1},
                             "symbol": "none", "smooth": True},
                            {"name": "MA20", "type": "line", "xAxisIndex": 0, "yAxisIndex": 0,
                             "data": ma20, "lineStyle": {"color": "#8b5cf6", "width": 1},
                             "symbol": "none", "smooth": True},
                            {"name": "成交量", "type": "bar", "xAxisIndex": 1, "yAxisIndex": 1,
                             "data": vols, "itemStyle": {"color": "#94a3b8"}},
                        ]
                    }
                    st_echarts(stock_option, height="520px")
                    # 摘要
                    latest_c = closes[-1]
                    pct_5d = (closes[-1] / closes[-5] - 1) * 100 if len(closes) >= 5 else 0
                    pct_20d = (closes[-1] / closes[-20] - 1) * 100 if len(closes) >= 20 else 0
                    st.markdown(f"""
                    <div style="background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;padding:12px;margin-bottom:8px">
                        收盘: <strong>{latest_c:.2f}</strong> &nbsp;|&nbsp;
                        5日涨幅: <strong>{pct_5d:+.2f}%</strong> &nbsp;|&nbsp;
                        20日涨幅: <strong>{pct_20d:+.2f}%</strong>
                    </div>
                    """, unsafe_allow_html=True)
                else:
                    st.warning(f"未获取到 {selected_stock} 的日线数据")
            except Exception as e:
                st.warning(f"获取个股K线数据失败: {e}")

    # Section 5.5: 板块资金选股（可选）
    if st.session_state.get('enable_stock_selection', False):
        st.markdown('<div class="card"><h2>🎯 板块资金选股</h2></div>', unsafe_allow_html=True)

        from cache_manager import DataCacheManager
        from stock_selector import get_sector_moneyflow, rank_sectors_by_inflow, select_representative_stocks
        from enhanced_analysis import calc_rps_batch, get_rps_grade, classify_sector_phase, get_phase_color

        inflow_days = st.session_state.get('inflow_days', 3) or 3
        cache = get_cache_manager()

        with st.spinner("正在获取资金流向数据并选股..."):
            # 获取资金流向数据
            moneyflow_df = get_sector_moneyflow(cache, sector_type='concept', start_date='20250101', end_date=end_date)

            if moneyflow_df is not None and not moneyflow_df.empty:
                # 按资金流入排序板块
                strong_sectors = rank_sectors_by_inflow(moneyflow_df, days=inflow_days, top_n=10)

                if not strong_sectors.empty:
                    # 展示资金流向排名（含RPS和阶段）
                    st.subheader("资金连续流入板块 TOP10")

                    # 计算RPS和阶段
                    ths_daily = cache.read_data('ths_daily') if data_source == "热门概念" else pd.DataFrame()
                    rps_dict = {}
                    phase_dict = {}
                    if not ths_daily.empty:
                        # 构建收盘价矩阵
                        pivot = ths_daily.pivot_table(index='trade_date', columns='ts_code', values='close')
                        rps_result = calc_rps_batch(pivot, period=20)
                        rps_dict = rps_result.to_dict()

                        # 计算阶段
                        for code in pivot.columns:
                            sector_close = pivot[code].dropna().values
                            sector_vol = ths_daily[ths_daily['ts_code'] == code].sort_values('trade_date')['vol'].values
                            z_val = rps_dict.get(code, None)
                            phase_dict[code] = classify_sector_phase(sector_close, sector_vol, rps_value=z_val)

                    # 构建展示表格
                    inflow_display = strong_sectors.copy()
                    inflow_display['RPS'] = inflow_display['ts_code'].map(lambda c: f"{rps_dict.get(c, 0):.0f}" if rps_dict.get(c) is not None and not pd.isna(rps_dict.get(c)) else "N/A")
                    inflow_display['等级'] = inflow_display['ts_code'].map(lambda c: get_rps_grade(rps_dict.get(c))[0] if rps_dict.get(c) is not None and not pd.isna(rps_dict.get(c)) else "N/A")
                    inflow_display['阶段'] = inflow_display['ts_code'].map(lambda c: phase_dict.get(c, '观望'))
                    inflow_display['累计净流入'] = inflow_display['cumulative_inflow'].apply(lambda x: f"{x/10000:.1f}亿" if abs(x) > 10000 else f"{x:.0f}万")

                    display_cols = inflow_display[['sector_name', 'consecutive_days', '累计净流入', 'RPS', '等级', '阶段']].copy()
                    display_cols.columns = ['板块名称', f'连续流入({inflow_days}日)', '累计净流入', 'RPS20', '等级', '阶段']
                    st.dataframe(display_cols.style.hide(axis="index"), use_container_width=True, height=min(len(display_cols)*35, 350))

                    # 选股结果 - 只展示前3个板块
                    stock_results = select_representative_stocks(cache, strong_sectors.head(3), inflow_days)
                    with st.expander("强势板块代表性个股 (TOP3)", expanded=not stock_results.empty):
                        if not stock_results.empty:
                            # 按板块分组展示
                            for sector_name, group in stock_results.groupby('sector_name'):
                                sector_code = group.iloc[0].get('ts_code', '')
                                phase = phase_dict.get(sector_code, '观望')
                                phase_color = get_phase_color(phase)
                                st.markdown(f"<div style='font-weight:600;color:#1e40af;margin:8px 0 4px 0'>{sector_name} <span style='color:{phase_color};font-size:12px'>[{phase}]</span> (连续{int(group['consecutive_days'].iloc[0])}日流入)</div>", unsafe_allow_html=True)

                                for idx, row in group.iterrows():
                                    cols = st.columns([1.5, 0.5, 0.7, 0.6, 0.6, 0.5, 0.7])
                                    with cols[0]:
                                        unique_key = f"stock_{row['ts_code']}_{idx}"
                                        if st.button(row['stock_name'], key=unique_key):
                                            st.session_state['selected_stock'] = str(row['ts_code'])
                                            st.session_state['selected_stock_name'] = row['stock_name']
                                            st.rerun()
                                    with cols[1]:
                                        st.text(str(row['ts_code']))
                                    with cols[2]:
                                        st.text(f"{(row['close'] or 0):.1f}")
                                    with cols[3]:
                                        color = "🟢" if (row['pct_chg'] or 0) > 0 else "🔴" if (row['pct_chg'] or 0) < 0 else "⚪"
                                        st.text(f"{color} {(row['pct_chg'] or 0):.1f}")
                                    with cols[4]:
                                        st.text(f"{(row['turnover'] or 0):.1f}")
                                    with cols[5]:
                                        st.text(f"{(row['vol_ratio'] or 0):.2f}")
                                    with cols[6]:
                                        st.text(f"{(row['pct_5d'] or 0):.1f}%")

                                st.markdown("<br>", unsafe_allow_html=True)
                        else:
                            st.info("当前没有符合筛选条件的强势个股（站上20日均线+量价合理）。")
                else:
                    st.info(f"当前没有连续{inflow_days}日资金净流入的板块。")
            else:
                st.warning("无法获取资金流向数据，请检查Tushare积分是否足够（需要6000积分）。")

    # Section 6: 全球波动率雷达
    try:
        from vol_radar_page import render_volatility_radar
        vol_cache = get_cache_manager()
        # 适配: vol_radar_page 需要 get_vol_conn() 返回裸连接
        # 直接创建独立连接，避免 context manager 与 load_vol_data 内部 conn.close() 冲突
        import sqlite3 as _sqlite3
        class _VolConnAdapter:
            def __init__(self, mgr):
                self._conn = _sqlite3.connect(str(mgr.db_path), timeout=30.0)
                self._conn.execute('PRAGMA busy_timeout=60000')
            def get_vol_conn(self):
                return self._conn
            def close(self):
                if self._conn:
                    try:
                        self._conn.close()
                    except Exception:
                        pass
        adapter = _VolConnAdapter(vol_cache)
        try:
            vol_result = render_volatility_radar(adapter)
            if vol_result.get('section_html'):
                st.markdown('<div class="card"><h2>🌐 全球波动率雷达</h2></div>', unsafe_allow_html=True)
                # CDN 在 section_html 内已包含，直接渲染
                st.components.v1.html(vol_result['section_html'], height=520)
        finally:
            adapter.close()
    except Exception as e:
        logger.warning(f"波动率雷达加载失败: {e}")

    # Section 6+: Z-Score横向对比
    if len(current_matrix) > 0:
        st.markdown('<div class="card"><h2>📊 Z-Score横向对比</h2></div>', unsafe_allow_html=True)
        st_echarts(sanitize_for_echarts(make_zscore_bar_option(current_matrix)), height="600px")

    # Section 5.6: 资金跨板块流动观察（放在Z-Score之后，避免API加载阻塞图表显示）
    st.markdown('<div class="card"><h2>💰 资金跨板块流动观察</h2></div>', unsafe_allow_html=True)

    from capital_flow_engine import (get_sector_flow_aggregated, analyze_fund_structure,
                                       detect_capital_rotation, build_sector_sankey_option,
                                       get_yesterday_flow)
    from sector_transfer_analyzer import (
        calculate_sector_flow_from_stocks, build_sector_transfer_matrix,
        build_transfer_sankey_option, build_rotation_sankey_option
    )
    from rotation_predictor import RotationPredictor

    # 获取缓存管理器
    cache = get_cache_manager()
    # 计算上一个交易日（避免导入私有函数引起兼容问题）
    from datetime import datetime as _dt, timedelta as _td
    _now = _dt.now(); _today = _now.date()
    if _today.weekday() == 5:      _last = _today - _td(days=1)
    elif _today.weekday() == 6:    _last = _today - _td(days=2)
    elif _today.weekday() == 0 and _now.hour < 15: _last = _today - _td(days=3)
    elif _now.hour < 15:
        _last = _today - _td(days=1)
        while _last.weekday() >= 5: _last -= _td(days=1)
    else: _last = _today
    target_date = _last.strftime('%Y%m%d')

    # ============================================================
    # 1. 先计算行业桑基图数据（纯Tushare API，不依赖东财/必盈，不会被阻塞）
    # ============================================================
    sw_industry_flow = pd.DataFrame()
    sankey_effective_date = target_date
    with st.spinner("正在从TUSHARE个股moneyflow汇总行业资金流向..."):
        sw_industry_flow = calculate_sector_flow_from_stocks(target_date, cache_manager=cache)
        if sw_industry_flow.empty:
            for _d in range(1, 6):
                _try_date = (pd.to_datetime(target_date) - pd.Timedelta(days=_d)).strftime('%Y%m%d')
                sw_industry_flow = calculate_sector_flow_from_stocks(_try_date, cache_manager=cache)
                if not sw_industry_flow.empty:
                    sankey_effective_date = _try_date
                    break
        # 数据合理性校验：流入板块<10或总净额>800亿说明Tushare数据不完整
        if not sw_industry_flow.empty:
            _inflow_n = (sw_industry_flow['main_net'] > 0).sum()
            _total_net = sw_industry_flow['main_net'].sum()
            if _inflow_n < 10 or abs(_total_net) > 800:
                st.warning(f"⚠ {sankey_effective_date} 资金流数据异常（流入{_inflow_n}个, 总净{_total_net:.0f}亿），正在回退...")
                for _d in range(1, 8):
                    _try_date = (pd.to_datetime(sankey_effective_date) - pd.Timedelta(days=_d)).strftime('%Y%m%d')
                    _test = calculate_sector_flow_from_stocks(_try_date, cache_manager=cache)
                    if _test.empty:
                        continue
                    _test_in = (_test['main_net'] > 0).sum()
                    _test_net = _test['main_net'].sum()
                    if _test_in >= 10 and abs(_test_net) < 800:
                        sw_industry_flow = _test
                        sankey_effective_date = _try_date
                        st.info(f"✓ 回退到 {sankey_effective_date}（流入{_test_in}个, 总净{_test_net:.0f}亿）")
                        break

    # ============================================================
    # 2. 获取东财/必盈概念板块数据（可能较慢，但不阻塞行业桑基图）
    # ============================================================
    cached_industry = cache.read_sector_flow(target_date, 'industry')
    cached_concept = cache.read_sector_flow(target_date, 'concept')
    has_cache = not cached_industry.empty or not cached_concept.empty

    if has_cache:
        st.info(f"📦 使用缓存数据（{target_date}），盘中不重复计算。如需刷新请15:00后再试。")

    with st.spinner("正在获取概念板块资金流向数据（东财push2/AKShare/必盈聚合）..."):
        industry_flow, industry_source = get_sector_flow_aggregated('industry', top_n=60, cache_manager=cache, use_cache=True)
        concept_flow, concept_source = get_sector_flow_aggregated('concept', top_n=50, cache_manager=cache, use_cache=True)

    # 数据源标注
    src_label = {'eastmoney': '东财push2', 'akshare': '东方财富(AKShare)', 'biying': '必盈聚合', 'cache': '本地缓存'}
    st.caption(
        f"📊 数据源: {src_label.get(industry_source, industry_source)}"
        f" | 日期: {target_date}"
        f" | 行业板块: {len(industry_flow)}个"
        f" | 概念板块: {len(concept_flow)}个"
    )

    # Tab选择 - 3个Tab（精简整合）
    flow_tab1, flow_tab2, flow_tab3 = st.tabs([
        "资金流向桑基图", "资金全景分析", "轮动预测雷达"
    ])

    with flow_tab1:
        st.info("💡 桑基图：左侧=主力流出板块（红色），右侧=主力流入板块（绿色），连线宽度=资金量")

        # 行业桑基图（使用预计算的 sw_industry_flow，不再嵌套spinner）
        st.subheader("🏭 行业板块资金流向桑基图（基于个股moneyflow汇总）")
        if not sw_industry_flow.empty:
            sankey_opt = build_sector_sankey_option(sw_industry_flow, f"申万行业板块资金流向 ({sankey_effective_date})", sector_type="industry")
            if sankey_opt:
                st_echarts(sankey_opt, height="550px")
                st.caption(f"📊 数据来源: TUSHARE个股moneyflow → 申万行业汇总 | 统计口径: 超大单+大单（主力）净流入 | 日期: {sankey_effective_date}")
            else:
                st.info("数据不足，无法生成桑基图（需要同时有流入和流出板块）")
        else:
            st.info("暂无行业板块数据")

            st.divider()

            # 概念桑基图（仍使用东财数据，因TUSHARE概念板块成分股映射不足）
            st.subheader("🔥 概念板块资金流向桑基图")
            st.caption("⚠️ 数据源: 东财push2 | 概念板块成分股映射有限，暂未与TUSHARE统一")
            if not concept_flow.empty:
                sankey_opt_c = build_sector_sankey_option(concept_flow, f"概念板块资金流向 ({target_date})", sector_type="concept")
                if sankey_opt_c:
                    st_echarts(sankey_opt_c, height="550px")
                else:
                    st.info("数据不足，无法生成桑基图（需要同时有流入和流出概念）")
            else:
                st.info("暂无概念板块数据")

            st.divider()

            # ===== 板块间资金转移桑基图（复用行业桑基图数据，避免重复计算） =====
            st.subheader("🔄 板块间资金转移桑基图")
            st.info(f"📊 数据来源: TUSHARE个股moneyflow → 申万行业汇总 | 模型: 比例分配法 | 日期: {sankey_effective_date}")

            if not sw_industry_flow.empty:
                transfer_data = build_sector_transfer_matrix(sw_industry_flow)
                if transfer_data['transfer_links']:
                    transfer_sankey = build_transfer_sankey_option(transfer_data, f"板块间资金转移 ({sankey_effective_date})")
                    if transfer_sankey:
                        st_echarts(transfer_sankey, height="600px")
                        # 显示统计信息
                        col1, col2, col3 = st.columns(3)
                        with col1:
                            st.metric("流出板块", len(transfer_data['outflow_sectors']))
                        with col2:
                            st.metric("流入板块", len(transfer_data['inflow_sectors']))
                        with col3:
                            st.metric("转移路径", len(transfer_data['transfer_links']))
                    else:
                        st.info("数据不足，无法生成转移桑基图")
                else:
                    st.info("今日板块资金流向同向（全部流入或全部流出），无法构建转移路径")

                # 显示TOP5转移
                if transfer_data['transfer_links']:
                    st.markdown("**💰 资金转移TOP10**")
                    top_links = sorted(transfer_data['transfer_links'], key=lambda x: x['value'], reverse=True)[:10]
                    link_df = pd.DataFrame(top_links)[['source', 'target', 'value']]
                    link_df.columns = ['流出板块', '流入板块', '转移金额(亿)']
                    st.dataframe(link_df, use_container_width=True)
            else:
                st.info("个股moneyflow数据不足，无法计算板块间资金流向")

        with flow_tab2:
            # 获取昨日数据做两日对比
            yesterday_industry = get_yesterday_flow(cache, 'industry')
            yesterday_concept = get_yesterday_flow(cache, 'concept')
            has_yesterday = not yesterday_industry.empty or not yesterday_concept.empty

            if has_yesterday:
                st.info("📊 已加载上一交易日数据，支持两日轮动对比")

            # ---- 资金轮动配对 ----
            st.markdown("### 🔄 资金轮动配对")
            col_r1, col_r2 = st.columns(2)
            with col_r1:
                st.markdown("**🏭 行业轮动**")
                if not industry_flow.empty:
                    if has_yesterday and not yesterday_industry.empty:
                        all_yesterday = yesterday_industry
                    else:
                        all_yesterday = None
                    rotation = detect_capital_rotation(industry_flow, all_yesterday)
                    if rotation['rotation_pairs']:
                        for i, pair in enumerate(rotation['rotation_pairs'][:8]):
                            st.markdown(
                                f"**{i+1}. {pair['source']}** → **{pair['target']}** "
                                f"| `{pair['out_amount']:+.1f}亿` → `{pair['in_amount']:+.1f}亿`"
                            )
                    else:
                        st.caption("暂无显著轮动配对")
                else:
                    st.info("暂无数据")

            with col_r2:
                st.markdown("**🔥 概念轮动**")
                if not concept_flow.empty:
                    if has_yesterday and not yesterday_concept.empty:
                        concept_yesterday = yesterday_concept
                    else:
                        concept_yesterday = None
                    rotation_c = detect_capital_rotation(concept_flow, concept_yesterday)
                    if rotation_c['rotation_pairs']:
                        for i, pair in enumerate(rotation_c['rotation_pairs'][:8]):
                            st.markdown(
                                f"**{i+1}. {pair['source']}** → **{pair['target']}** "
                                f"| `{pair['out_amount']:+.1f}亿` → `{pair['in_amount']:+.1f}亿`"
                            )
                    else:
                        st.caption("暂无显著轮动配对")
                else:
                    st.info("暂无数据")

            # ===== 新增: 板块轮动转移桑基图（方案2） =====
            if has_yesterday:
                st.divider()
                st.markdown("### 🔄 板块轮动转移桑基图（两日对比）")
                st.info("📊 模型: 昨日流入→今日流出 = 资金撤离 | 昨日流出→今日流入 = 资金涌入")

                # 使用基于个股moneyflow的汇总数据做轮动分析（复用已计算的 sw_industry_flow）
                with st.spinner("正在计算板块轮动转移..."):
                    today_flow = sw_industry_flow if not sw_industry_flow.empty else pd.DataFrame()
                    if not today_flow.empty:
                        yest_date = (pd.to_datetime(target_date) - pd.Timedelta(days=1)).strftime('%Y%m%d')
                        sector_flow_yest = calculate_sector_flow_from_stocks(yest_date, cache_manager=cache)

                        if not sector_flow_yest.empty:
                            transfer_matrix = build_sector_transfer_matrix(today_flow, sector_flow_yest)
                            if transfer_matrix['rotation_pairs']:
                                rotation_sankey = build_rotation_sankey_option(
                                    transfer_matrix['rotation_pairs'],
                                    f"板块轮动转移 ({yest_date} → {target_date})"
                                )
                                if rotation_sankey:
                                    st_echarts(rotation_sankey, height="450px")
                            else:
                                st.caption("暂无显著轮动转移")
                        else:
                            st.caption("昨日个股moneyflow数据不足")

            st.divider()

            # ---- 资金流入/流出TOP5 ----
            st.markdown("### 📊 资金流入/流出 TOP5")
            col_in1, col_in2 = st.columns(2)
            with col_in1:
                if not industry_flow.empty:
                    inflow = industry_flow[industry_flow['main_net'] > 0].sort_values('main_net', ascending=False).head(5)
                    if not inflow.empty:
                        st.caption("行业资金流入TOP5")
                        rows_html = "".join(
                            f"<tr><td style='padding:1px 8px;font-size:12px'>{i+1}. {row['sector_name']}</td>"
                            f"<td style='padding:1px 8px;text-align:right;font-size:12px;color:#22c55e'>+{row['main_net']:.1f}亿</td></tr>"
                            for i, (_, row) in enumerate(inflow.iterrows())
                        )
                        st.markdown(f"<table style='width:100%;border-collapse:collapse'>{rows_html}</table>", unsafe_allow_html=True)
            with col_in2:
                if not industry_flow.empty:
                    outflow = industry_flow[industry_flow['main_net'] < 0].sort_values('main_net').head(5)
                    if not outflow.empty:
                        st.caption("行业资金流出TOP5")
                        rows_html = "".join(
                            f"<tr><td style='padding:1px 8px;font-size:12px'>{i+1}. {row['sector_name']}</td>"
                            f"<td style='padding:1px 8px;text-align:right;font-size:12px;color:#ef4444'>{row['main_net']:.1f}亿</td></tr>"
                            for i, (_, row) in enumerate(outflow.iterrows())
                        )
                        st.markdown(f"<table style='width:100%;border-collapse:collapse'>{rows_html}</table>", unsafe_allow_html=True)

            # 概念板块TOP5
            if not concept_flow.empty:
                col_cin1, col_cin2 = st.columns(2)
                with col_cin1:
                    c_inflow = concept_flow[concept_flow['main_net'] > 0].sort_values('main_net', ascending=False).head(5)
                    if not c_inflow.empty:
                        st.caption("概念资金流入TOP5")
                        rows_html = "".join(
                            f"<tr><td style='padding:1px 8px;font-size:12px'>{i+1}. {row['sector_name']}</td>"
                            f"<td style='padding:1px 8px;text-align:right;font-size:12px;color:#22c55e'>+{row['main_net']:.1f}亿</td></tr>"
                            for i, (_, row) in enumerate(c_inflow.iterrows())
                        )
                        st.markdown(f"<table style='width:100%;border-collapse:collapse'>{rows_html}</table>", unsafe_allow_html=True)
                with col_cin2:
                    c_outflow = concept_flow[concept_flow['main_net'] < 0].sort_values('main_net').head(5)
                    if not c_outflow.empty:
                        st.caption("概念资金流出TOP5")
                        rows_html = "".join(
                            f"<tr><td style='padding:1px 8px;font-size:12px'>{i+1}. {row['sector_name']}</td>"
                            f"<td style='padding:1px 8px;text-align:right;font-size:12px;color:#ef4444'>{row['main_net']:.1f}亿</td></tr>"
                            for i, (_, row) in enumerate(c_outflow.iterrows())
                        )
                        st.markdown(f"<table style='width:100%;border-collapse:collapse'>{rows_html}</table>", unsafe_allow_html=True)

            st.divider()

            # ---- 资金动量排行 ----
            st.markdown("### 📈 资金动量排行")
            col_m1, col_m2 = st.columns(2)
            with col_m1:
                st.markdown("**🏭 行业板块**")
                if not industry_flow.empty:
                    momentum_df = industry_flow[['sector_name', 'main_net', 'super_net', 'large_net', 'medium_net', 'small_net', 'pct_chg']].copy()
                    momentum_df.columns = ['板块', '主力净流入', '超大单', '大单', '中单', '小单', '涨跌幅%']
                    momentum_df = momentum_df.fillna(0).sort_values('主力净流入', ascending=False).head(20)

                    chart_data = momentum_df.head(10).set_index('板块')['主力净流入']
                    st.bar_chart(chart_data, use_container_width=True)

                    st.dataframe(momentum_df.style.format({'主力净流入': '{:.2f}', '超大单': '{:.2f}', '大单': '{:.2f}', '中单': '{:.2f}', '小单': '{:.2f}', '涨跌幅%': '{:.1f}'}), use_container_width=True)
                else:
                    st.info("暂无数据")

            with col_m2:
                st.markdown("**🔥 概念板块**")
                if not concept_flow.empty:
                    momentum_df2 = concept_flow[['sector_name', 'main_net', 'super_net', 'large_net', 'medium_net', 'small_net', 'pct_chg']].copy()
                    momentum_df2.columns = ['概念', '主力净流入', '超大单', '大单', '中单', '小单', '涨跌幅%']
                    momentum_df2 = momentum_df2.fillna(0).sort_values('主力净流入', ascending=False).head(20)

                    chart_data2 = momentum_df2.head(10).set_index('概念')['主力净流入']
                    st.bar_chart(chart_data2, use_container_width=True)

                    st.dataframe(momentum_df2.style.format({'主力净流入': '{:.2f}', '超大单': '{:.2f}', '大单': '{:.2f}', '中单': '{:.2f}', '小单': '{:.2f}', '涨跌幅%': '{:.1f}'}), use_container_width=True)
                else:
                    st.info("暂无数据")

            st.divider()

            # ---- 资金结构信号 ----
            st.markdown("### 🎯 资金结构信号")
            def signal_color(val):
                colors = {'主力吸筹': 'background-color: #22c55e; color: white',
                          '主力出货': 'background-color: #ef4444; color: white',
                          '一致看多': 'background-color: #3b82f6; color: white',
                          '一致看空': 'background-color: #6b7280; color: white'}
                return colors.get(val, '')

            col_sig1, col_sig2 = st.columns(2)
            with col_sig1:
                st.markdown("**🏭 行业板块**")
                if not industry_flow.empty:
                    industry_analysis = analyze_fund_structure(industry_flow)
                    if not industry_analysis.empty:
                        display_df = industry_analysis.head(10)[['sector_name', 'main_net', 'retail_net', 'signal', 'main_pct', 'pct_chg']].copy()
                        display_df.columns = ['板块名称', '主力净流入(亿)', '散户净流入(亿)', '信号', '主力占比%', '涨跌幅%']
                        styled = display_df.style.map(signal_color, subset=['信号'])
                        st.dataframe(styled, use_container_width=True, height=400)
                        st.caption("🟢主力吸筹=主力流入+散户流出 | 🔴主力出货=主力流出+散户流入 | 🔵一致看多=全部流入 | ⚪一致看空=全部流出")
                else:
                    st.info("暂无数据")

            with col_sig2:
                st.markdown("**🔥 概念板块**")
                if not concept_flow.empty:
                    concept_analysis = analyze_fund_structure(concept_flow)
                    if not concept_analysis.empty:
                        display_df2 = concept_analysis.head(10)[['sector_name', 'main_net', 'retail_net', 'signal', 'main_pct', 'pct_chg']].copy()
                        display_df2.columns = ['概念名称', '主力净流入(亿)', '散户净流入(亿)', '信号', '主力占比%', '涨跌幅%']
                        styled2 = display_df2.style.map(signal_color, subset=['信号'])
                        st.dataframe(styled2, use_container_width=True, height=400)
                else:
                    st.info("暂无数据")

            # ========== FFC 资金流量系数面板 (新增) ==========
            st.markdown("---")
            st.markdown("### 💰 FFC 资金流量系数分析")
            st.caption("FI=强度系数 | FS=持续性系数(CV,越小越好) | FF=效率系数 | FD=方向系数")

            # 获取FFC数据
            ffc_industry = cache.read_ffc_daily(trade_date=target_date, sector_type='industry')
            ffc_concept = cache.read_ffc_daily(trade_date=target_date, sector_type='concept')

            if ffc_industry.empty and ffc_concept.empty:
                st.info("FFC数据尚未计算，请等待每日盘后更新（15:30后）")
            else:
                # --- FFC TOP排行 ---
                col_ffc1, col_ffc2 = st.columns(2)

                with col_ffc1:
                    st.markdown("**🏭 行业板块FFC排行**")
                    if not ffc_industry.empty:
                        ffc_i = ffc_industry.copy()
                        display_cols = ['sector_name', 'fi', 'fs', 'ff', 'fd', 'ffc_composite']
                        available = [c for c in display_cols if c in ffc_i.columns]
                        ffc_i_top = ffc_i.nlargest(10, 'ffc_composite') if 'ffc_composite' in ffc_i.columns else ffc_i.head(10)
                        display_df = ffc_i_top[available].copy()
                        display_df.columns = ['板块', 'FI强度', 'FS持续', 'FF效率', 'FD方向', '综合分'][:len(available)]
                        fmt = {}
                        for c in display_df.columns:
                            if c in ['FI强度', 'FD方向']:
                                fmt[c] = '{:.4f}'
                            elif c == 'FS持续':
                                fmt[c] = '{:.4f}'
                            elif c == 'FF效率':
                                fmt[c] = '{:.2f}'
                            elif c == '综合分':
                                fmt[c] = '{:.3f}'
                        st.dataframe(display_df.style.format(fmt), use_container_width=True, height=380)
                    else:
                        st.info("暂无行业FFC数据")

                with col_ffc2:
                    st.markdown("**🔥 概念板块FFC排行**")
                    if not ffc_concept.empty:
                        ffc_c = ffc_concept.copy()
                        display_cols = ['sector_name', 'fi', 'fs', 'ff', 'fd', 'ffc_composite']
                        available = [c for c in display_cols if c in ffc_c.columns]
                        ffc_c_top = ffc_c.nlargest(10, 'ffc_composite') if 'ffc_composite' in ffc_c.columns else ffc_c.head(10)
                        display_df2 = ffc_c_top[available].copy()
                        display_df2.columns = ['概念', 'FI强度', 'FS持续', 'FF效率', 'FD方向', '综合分'][:len(available)]
                        fmt2 = {}
                        for c in display_df2.columns:
                            if c in ['FI强度', 'FD方向']:
                                fmt2[c] = '{:.4f}'
                            elif c == 'FS持续':
                                fmt2[c] = '{:.4f}'
                            elif c == 'FF效率':
                                fmt2[c] = '{:.2f}'
                            elif c == '综合分':
                                fmt2[c] = '{:.3f}'
                        st.dataframe(display_df2.style.format(fmt2), use_container_width=True, height=380)
                    else:
                        st.info("暂无概念FFC数据")

                st.divider()

                # --- FFC 单项因子排行图 ---
                st.markdown("**📊 FFC单项因子TOP10**")
                ffc_tab1, ffc_tab2, ffc_tab3, ffc_tab4 = st.tabs([
                    "FI强度系数", "FS持续性系数", "FF效率系数", "FD方向系数"
                ])

                factor_config = {
                    'fi': ('FI强度系数', '越大=资金强度越高', True),
                    'fs': ('FS持续性系数', '越小=持续性越好(CV)', False),
                    'ff': ('FF效率系数', '越大=资金效率越高', True),
                    'fd': ('FD方向系数', '越大=主力方向越明确', True),
                }

                for tab, (factor, (title, desc, ascending)) in zip(
                    [ffc_tab1, ffc_tab2, ffc_tab3, ffc_tab4],
                    factor_config.items()
                ):
                    with tab:
                        col_i, col_c = st.columns(2)
                        with col_i:
                            st.caption(f"🏭 行业 - {desc}")
                            if not ffc_industry.empty and factor in ffc_industry.columns:
                                sorted_i = ffc_industry.nsmallest(10, factor) if not ascending else ffc_industry.nlargest(10, factor)
                                chart_data = sorted_i.set_index('sector_name')[factor].head(10)
                                st.bar_chart(chart_data, use_container_width=True)
                        with col_c:
                            st.caption(f"🔥 概念 - {desc}")
                            if not ffc_concept.empty and factor in ffc_concept.columns:
                                sorted_c = ffc_concept.nsmallest(10, factor) if not ascending else ffc_concept.nlargest(10, factor)
                                chart_data2 = sorted_c.set_index('sector_name')[factor].head(10)
                                st.bar_chart(chart_data2, use_container_width=True)

                st.divider()

                # --- FFC 与资金流结构交叉分析 ---
                st.markdown("**🔍 FFC x 资金结构交叉信号**")
                st.caption("高FI+高FD+主力吸筹 = 强信号 | 高FI+低FD+主力出货 = 诱多信号")

                if not ffc_industry.empty and not industry_flow.empty:
                    # 确保 industry_flow 有 signal 列（由 analyze_fund_structure 生成）
                    flow_cols = ['sector_name', 'main_net']
                    if 'signal' in industry_flow.columns:
                        flow_cols.append('signal')
                    cross_df = ffc_industry.merge(
                        industry_flow[flow_cols],
                        on='sector_name', how='inner'
                    )
                    if 'fi' in cross_df.columns and 'fd' in cross_df.columns and 'signal' in cross_df.columns:
                        fi_q70 = cross_df['fi'].quantile(0.7)
                        cross_df['strong_signal'] = (
                            (cross_df['fi'] > fi_q70) &
                            (cross_df['fd'] > 0.6) &
                            (cross_df['signal'] == '主力吸筹')
                        )
                        strong_sectors = cross_df[cross_df['strong_signal']].sort_values('fi', ascending=False)
                        if not strong_sectors.empty:
                            st.success(f"发现 {len(strong_sectors)} 个强信号板块（高资金强度+主力主导+吸筹）")
                            st.dataframe(
                                strong_sectors[['sector_name', 'fi', 'fd', 'main_net', 'signal']].head(8)
                                .rename(columns={
                                    'sector_name': '板块', 'fi': 'FI强度', 'fd': 'FD方向',
                                    'main_net': '主力净流入(亿)', 'signal': '资金结构'
                                }),
                                use_container_width=True
                            )
                        else:
                            st.caption("当前无显著强信号板块")
                else:
                    st.caption("数据不足，无法进行交叉分析")

        # ========== Tab 3: 轮动预测雷达 ==========
        with flow_tab3:
            st.info("🎯 轮动预测雷达：综合残差动量 + RRG + ETF资金流 + 拥挤度 + 宏观Regime五因子评分")

            # 解读指南（可折叠）
            with st.expander("📖 如何解读轮动预测雷达？", expanded=False):
                st.markdown("""
                **五因子模型评分（0-100分，越高越强）：**
                - **残差动量**（20日）：剔除了大盘Beta后的板块自身动量，越高代表内生趋势越强
                - **RRG评分**（相对旋转图）：基于RS-Ratio（相对强度）和RS-Momentum（相对动量），\\>100且\\>0为最强
                - **ETF资金流**：跟踪板块ETF的资金净流入/流出，得分越高代表资金越积极
                - **拥挤度**：检测板块交易拥挤程度（换手率+价格相关性），拥挤度高触发扣分
                - **宏观匹配**：基于当前宏观Regime（扩张/放缓/收缩/复苏）对板块的适配度打分

                **RRG四象限解读：**
                - 🟢 **Leading（领先）**：RS>100且动量>0 — 强势且加速，首选配置
                - 🔵 **Improving（改善）**：RS<100但动量>0 — 从弱势转向强势，关注建仓时机
                - 🟠 **Weakening（弱化）**：RS>100但动量<0 — 仍强势但动能衰减，考虑减仓
                - 🔴 **Lagging（落后）**：RS<100且动量<0 — 弱势且继续恶化，回避或做空
                """)

            def _render_prediction_panel(sector_type, label, icon):
                """渲染单个板块类型的预测结果"""
                data_table = 'sw_daily' if sector_type == 'industry' else 'ths_daily'
                sector_check = cache.read_data(data_table)
                idx_check = cache.read_data('index_daily')
                sector_count = len(sector_check) if sector_check is not None else 0
                idx_count = len(idx_check) if idx_check is not None else 0

                if sector_count == 0 or idx_count == 0:
                    st.warning(f"{label}数据不足：{data_table}={sector_count}条, index_daily={idx_count}条，请先运行 daily_update.py")
                    return

                with st.spinner(f"正在分析 {label}板块数据（{sector_count} 条） + {idx_count} 条指数数据..."):
                    predictor = RotationPredictor(cache)
                    pred_result = predictor.predict(sector_type=sector_type)

                if not pred_result or pred_result.get('ensemble_df', pd.DataFrame()).empty:
                    st.warning(f"{label}预测结果为空，请检查数据完整性")
                    return

                ensemble_df = pred_result['ensemble_df']
                regime_info = pred_result.get('regime_info', {})
                rrg_df = pred_result.get('rrg_df', pd.DataFrame())
                crowding_df = pred_result.get('crowding_df', pd.DataFrame())

                st.markdown(f"#### {icon} {label} 宏观环境")
                col_r1, col_r2, col_r3 = st.columns(3)
                with col_r1:
                    st.metric("经济周期", regime_info.get('regime_cn', '未知'))
                with col_r2:
                    st.metric("增长信号", "扩张" if regime_info.get('growth_signal') else "收缩")
                with col_r3:
                    st.metric("利率方向", "上行" if regime_info.get('rates_rising') else "下行")
                st.caption(f"{regime_info.get('description', '')}")

                col_fav, col_avoid = st.columns(2)
                with col_fav:
                    st.markdown("**推荐板块**")
                    for s in regime_info.get('favored_sectors', [])[:5]:
                        st.markdown(f"- {s}")
                with col_avoid:
                    st.markdown("**回避板块**")
                    for s in regime_info.get('avoid_sectors', [])[:5]:
                        st.markdown(f"- {s}")

                n = len(ensemble_df)
                col_top, col_bottom = st.columns(2)
                with col_top:
                    st.markdown(f"**强势板块 TOP10**（共{n}个）")
                    top10 = ensemble_df.head(min(10, n))[['sector', 'composite_score', 'rrg_score', 'crowding_penalty']].copy()
                    top10.columns = ['板块', '综合评分', 'RRG评分', '拥挤度']
                    st.dataframe(top10, use_container_width=True)
                with col_bottom:
                    st.markdown(f"**弱势板块 BOTTOM10**")
                    bottom10 = ensemble_df.tail(min(10, n))[['sector', 'composite_score', 'rrg_score', 'crowding_penalty']].copy()
                    bottom10.columns = ['板块', '综合评分', 'RRG评分', '拥挤度']
                    st.dataframe(bottom10, use_container_width=True)

                if not rrg_df.empty:
                    from rotation_modules.rrg_chart import build_rrg_scatter_option
                    rrg_option = build_rrg_scatter_option(rrg_df, f"{label}板块RRG轮动图")
                    st_echarts(rrg_option, height="480px")

                if not crowding_df.empty:
                    high_crowd = crowding_df[crowding_df['level'].isin(['moderate', 'high'])]
                    if not high_crowd.empty:
                        st.warning(f"⚠️ 检测到 {len(high_crowd)} 个{label}板块处于拥挤状态")
                        for _, row in high_crowd.iterrows():
                            level_icon = "高" if row['level'] == 'high' else "中"
                            st.markdown(f"- {level_icon} **{row['sector']}**: 拥挤度={row['level']}")
                    else:
                        st.success(f"{label}当前无板块处于拥挤状态")

                show_n = min(15, n)
                contrib_df = ensemble_df.head(show_n)[['sector', 'residual_momentum', 'rrg_score', 'etf_flow', 'crowding_penalty', 'macro_match']].copy()
                contrib_df = contrib_df.set_index('sector')
                st.caption(f"{label}因子贡献度（TOP{show_n}）")
                st.bar_chart(contrib_df, use_container_width=True, height=350)

            try:
                _render_prediction_panel('industry', '申万行业', '🏭')
                st.divider()
                _render_prediction_panel('concept', '热门概念', '🔥')
            except Exception as e:
                st.error(f"轮动预测模块出错: {e}")
                logger.error(f"Rotation predictor error: {e}", exc_info=True)

    st.markdown(f"""
    <div style="text-align:center;font-size:11px;color:#94a3b8;padding:12px 0">
        数据来源: Tushare · {"同花顺热门概念指数(15个)" if data_source == "热门概念" else "申万一级行业指数(31个) + 主要宽基指数(8个)"} · 数据日期: {latest_date if latest_date else 'N/A'} · 滚动窗口: {window}日
    </div>
    """, unsafe_allow_html=True)


def _inject_dynamic_css():
    """注入动态CSS变量（密度和主题）"""
    density = st.session_state.get('density_mode', 'standard')
    if not density or density not in ['compact', 'standard', 'comfortable']:
        density = 'standard'
    theme = st.session_state.get('theme_mode', 'light')
    if not theme or theme not in ['light', 'dark']:
        theme = 'light'

    density_css = {
        'compact': {'d-gap': '2px', 'd-padding': '8px', 'd-font': '12px', 'd-row-height': '28px', 'd-section-gap': '8px', 'd-chart-height-kline': '480px'},
        'standard': {'d-gap': '8px', 'd-padding': '16px', 'd-font': '14px', 'd-row-height': '40px', 'd-section-gap': '16px', 'd-chart-height-kline': '600px'},
        'comfortable': {'d-gap': '16px', 'd-padding': '24px', 'd-font': '14px', 'd-row-height': '56px', 'd-section-gap': '24px', 'd-chart-height-kline': '680px'},
    }[density]

    theme_css = {
        'light': {'bg-page': '#f0f4f8', 'bg-card': '#ffffff', 'bg-card-alt': '#f8fafc', 'text-primary': '#1e293b', 'text-secondary': '#64748b', 'border-color': '#e2e8f0', 'shadow': '0 1px 4px rgba(0,0,0,.06)'},
        'dark': {'bg-page': '#0d1117', 'bg-card': '#161b22', 'bg-card-alt': '#21262d', 'text-primary': '#c9d1d9', 'text-secondary': '#8b949e', 'border-color': '#30363d', 'shadow': '0 1px 4px rgba(0,0,0,.3)'},
    }[theme]

    css_vars = ''
    for k, v in density_css.items():
        css_vars += f'--{k}: {v};\n'
    for k, v in theme_css.items():
        css_vars += f'--{k}: {v};\n'

    css = f"""
<style>
:root {{
{css_vars}
}}
.stVerticalBlock, div[data-testid="stVerticalBlock"] {{
    gap: var(--d-gap) !important;
}}
.stColumns, div[data-testid="stColumns"] {{
    gap: calc(var(--d-gap) * 2) !important;
}}
/* 修复侧边栏收起后展开按钮不可见：强制侧边栏始终展开 */
[data-testid="stSidebarCollapseButton"] {{
    display: none !important;
}}
[data-testid="stSidebarCollapsedControl"] {{
    visibility: visible !important;
    display: flex !important;
    z-index: 999 !important;
}}
[data-testid="stSidebarCollapsedControl"] button,
button[data-testid="stExpandSidebarButton"] {{
    visibility: visible !important;
    display: flex !important;
    width: 36px !important;
    height: 36px !important;
    min-width: 36px !important;
    min-height: 36px !important;
    opacity: 1 !important;
    pointer-events: auto !important;
    position: fixed !important;
    left: 0 !important;
    top: 50% !important;
    transform: translateY(-50%) !important;
    background: #e0e7ff !important;
    border-radius: 0 8px 8px 0 !important;
    box-shadow: 2px 0 8px rgba(0,0,0,.15) !important;
    z-index: 9999 !important;
}}

/* ===== 移动端适配 ===== */
@media (max-width: 768px) {{
    /* 主内容区减少padding */
    .main .block-container {{
        padding-left: 8px !important;
        padding-right: 8px !important;
        max-width: 100% !important;
    }}
    /* 表格横向滚动 */
    .stDataFrame, div[data-testid="stDataFrame"] {{
        overflow-x: auto !important;
    }}
    /* 卡片内边距缩小 */
    .card {{
        padding: 12px !important;
        margin-bottom: 12px !important;
    }}
    /* 标题字号缩小 */
    h1 {{ font-size: 1.4rem !important; }}
    h2 {{ font-size: 1.2rem !important; }}
    h3 {{ font-size: 1.0rem !important; }}
    /* 信号灯仪表盘换行 */
    div[style*="flex-wrap: wrap"] {{
        gap: 12px !important;
        padding: 12px !important;
    }}
    /* 侧边栏在移动端默认收起 */
    [data-testid="stSidebar"] {{
        width: 0px !important;
        min-width: 0px !important;
    }}
}}
</style>
"""
    st.markdown(css, unsafe_allow_html=True)


if __name__ == '__main__':
    main()
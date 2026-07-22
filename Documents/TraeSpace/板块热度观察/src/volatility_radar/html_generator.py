"""
HTML报告生成器 (html_generator.py)

从 SQLite 缓存读取波动率数据，渲染 Jinja2 模板，输出静态 HTML 文件。

函数:
1. load_report_data — 从缓存加载全部报告所需数据
2. build_atm_details — 从缓存获取最新ATM合约详情(到期日/行权价/现货价)
3. build_term_structure — 从历史IV比值计算期限结构斜率
4. build_signal_lights — 构造信号灯数据(含颜色/数值/阈值)
5. build_radar_values — 构造雷达图6维归一化数据
6. build_iv_matrix — 构造IV矩阵表格数据(含合约详情)
7. build_comparison — 构造A股vs美股对比数据
8. build_trend_history — 构造3年趋势数据(从缓存读取真实数据)
9. build_freshness — 构造数据新鲜度状态
10. build_insight — 构造总评与操作提示文本
11. generate_html_report — 主函数: 加载数据+渲染模板+写出文件
"""

import json
import numpy as np
import math
import os
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Any

import pandas as pd
from jinja2 import Environment, FileSystemLoader

from volatility_radar.vol_cache import read_vol_table


def normalize_signal(value, elevated, extreme, cap, inverted=False):
    """归一化信号值到 0-100 分 (0=安全, 100=极端)"""
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return 0
    if inverted:
        value = 2 * elevated - value
    if value < elevated:
        return max(0, round((value / elevated) * 33, 1))
    if value < extreme:
        return round(33 + ((value - elevated) / (extreme - elevated)) * 33, 1)
    return round(min(100, 66 + ((value - extreme) / (cap - extreme)) * 34), 1)


def _signal_color(value, normal_max, elevated_max):
    """根据阈值返回颜色标识"""
    if value is None:
        return 'gray'
    if value < normal_max:
        return 'green'
    elif value <= elevated_max:
        return 'yellow'
    else:
        return 'red'


def load_report_data(conn) -> Dict[str, Any]:
    """从SQLite缓存加载全部报告数据"""
    data = {}

    # 1. IV历史 (最近3年)
    three_years_ago = (datetime.now() - timedelta(days=1095)).strftime('%Y%m%d')
    iv_history = read_vol_table(conn, 'iv_ratio_history', start_date=three_years_ago)
    data['iv_history'] = iv_history

    # 2. VIX/VXN历史 (最近3年)
    vix_history = read_vol_table(conn, 'vix_daily_cache', start_date=three_years_ago)
    data['vix_history'] = vix_history

    # 3. 取最新一行 (A股IV从solve_iv小数×100转为百分比，与VIX同尺度)
    if not iv_history.empty:
        latest = iv_history.iloc[-1]
        data['trade_date'] = str(latest['trade_date'])
        data['iv_kechuang'] = latest.get('iv_kechuang') * 100 if latest.get('iv_kechuang') is not None else None
        data['iv_hs300'] = latest.get('iv_hs300') * 100 if latest.get('iv_hs300') is not None else None
        data['iv_50etf'] = latest.get('iv_50etf') * 100 if latest.get('iv_50etf') is not None else None
        data['iv_ratio'] = latest.get('iv_ratio')
    else:
        data['trade_date'] = datetime.now().strftime('%Y%m%d')
        data['iv_kechuang'] = None
        data['iv_hs300'] = None
        data['iv_50etf'] = None
        data['iv_ratio'] = None

    # 4. VIX/VXN最新值
    data['vix'] = None
    data['vxn'] = None
    if not vix_history.empty:
        latest_vix = vix_history[vix_history['symbol'] == 'VIX']
        latest_vxn = vix_history[vix_history['symbol'] == 'VXN']
        if not latest_vix.empty:
            data['vix'] = float(latest_vix.iloc[-1]['value'])
        if not latest_vxn.empty:
            data['vxn'] = float(latest_vxn.iloc[-1]['value'])

    # 5. CN_VIX综合值 (最新行)
    cn_vix_df = read_vol_table(conn, 'cn_vix_composite', start_date=three_years_ago)
    data['cn_vix_history'] = cn_vix_df
    data['cn_vix'] = None
    data['kechuang_vix'] = None
    data['hs300_vix'] = None
    data['etf50_vix'] = None
    if not cn_vix_df.empty:
        latest_cn = cn_vix_df.iloc[-1]
        data['cn_vix'] = float(latest_cn['cn_vix']) if pd.notna(latest_cn.get('cn_vix')) else None
        data['kechuang_vix'] = float(latest_cn['kechuang_vix']) if pd.notna(latest_cn.get('kechuang_vix')) else None
        data['hs300_vix'] = float(latest_cn['hs300_vix']) if pd.notna(latest_cn.get('hs300_vix')) else None
        data['etf50_vix'] = float(latest_cn['etf50_vix']) if pd.notna(latest_cn.get('etf50_vix')) else None

    # 6. 中美联动 (最新行)
    linkage_df = read_vol_table(conn, 'linkage_daily', start_date=three_years_ago)
    data['linkage_history'] = linkage_df
    data['linkage'] = None
    if not linkage_df.empty:
        data['linkage'] = linkage_df.iloc[-1].to_dict() if isinstance(linkage_df.iloc[-1], pd.Series) else dict(linkage_df.iloc[-1])

    # 7. VVIX / SKEW (从vix_daily_cache的symbol字段)
    data['vvix'] = None
    data['skew'] = None
    if not vix_history.empty:
        vvix_rows = vix_history[vix_history['symbol'] == 'VVIX']
        skew_rows = vix_history[vix_history['symbol'] == 'SKEW']
        if not vvix_rows.empty:
            data['vvix'] = float(vvix_rows.iloc[-1]['value'])
        if not skew_rows.empty:
            data['skew'] = float(skew_rows.iloc[-1]['value'])

    return data


def build_atm_details(conn, trade_date: str) -> Dict[str, Dict]:
    """从缓存获取最新ATM合约详情(到期日/行权价/现货价/T天数)

    遍历每个ETF的期权合约，找当日的ATM Put合约，
    从opt_basic获取maturity_date和exercise_price，
    从opt_daily获取close价格。
    现货价从stock_daily或fund_daily获取。
    """
    # 合约详情映射: ts_code -> (opt_code)
    TARGET_MAP = {
        '588000.SH': ('OP588000.SH', '科创50ETF'),
        '510300.SH': ('OP510300.SH', '沪深300ETF'),
        '510050.SH': ('OP510050.SH', '50ETF'),
    }

    result = {}

    # 获取当日全部期权日线
    day_daily = read_vol_table(conn, 'opt_daily_cache', start_date=trade_date, end_date=trade_date)
    if day_daily.empty:
        return result

    # 获取合约基础信息
    basic = read_vol_table(conn, 'opt_basic_cache')
    if basic.empty:
        return result

    for etf_ts, (opt_code, etf_name) in TARGET_MAP.items():
        # 过滤该ETF的合约
        etf_basic = basic[basic.get('opt_code', pd.Series()) == opt_code] if 'opt_code' in basic.columns else pd.DataFrame()
        if etf_basic.empty:
            continue

        # 合并日线
        merged = day_daily.merge(etf_basic, on='ts_code', how='inner')
        if merged.empty:
            continue

        # 只要Put
        merged = merged[merged.get('call_put', pd.Series()) == 'P'] if 'call_put' in merged.columns else pd.DataFrame()
        if merged.empty:
            continue

        # 获取现货价（从fund_daily_cache或index_daily）
        spot = _get_etf_spot(conn, etf_ts, trade_date)
        if spot is None:
            # 从daily的close作为fallback
            continue

        # 选ATM: |exercise_price - spot| 最小
        if 'exercise_price' not in merged.columns:
            continue
        merged = merged.copy()
        merged['dist'] = (merged['exercise_price'] - spot).abs()
        merged = merged.sort_values('dist')
        atm_row = merged.iloc[0]

        # 计算T天数
        maturity = atm_row.get('maturity_date')
        if maturity and pd.notna(maturity):
            try:
                t_days = (pd.to_datetime(str(maturity), format='%Y%m%d') - pd.to_datetime(str(trade_date), format='%Y%m%d')).days
                if t_days < 0:
                    t_days = '已过期'
                else:
                    t_days = str(t_days)
                contract_month = str(maturity)[:6]  # YYYYMM
            except Exception:
                t_days = 'N/A'
                contract_month = 'N/A'
        else:
            t_days = 'N/A'
            contract_month = 'N/A'

        strike = float(atm_row.get('exercise_price', 0)) if pd.notna(atm_row.get('exercise_price')) else None

        result[etf_ts] = {
            'contract_month': contract_month,
            't_days': t_days,
            'spot': f"{spot:.3f}",
            'strike': f"{strike:.3f}" if strike else 'N/A',
        }

    return result


def _get_etf_spot(conn, etf_ts: str, trade_date: str) -> Optional[float]:
    """获取ETF现货价格（尝试多个缓存表，最后fallback到Tushare API）"""
    for table in ['stock_daily', 'index_daily']:
        try:
            df = read_vol_table(conn, table, start_date=trade_date, end_date=trade_date)
            if not df.empty and 'ts_code' in df.columns:
                row = df[df['ts_code'] == etf_ts]
                if not row.empty and 'close' in row.columns:
                    val = row.iloc[0]['close']
                    if pd.notna(val):
                        return float(val)
        except Exception:
            pass

    # Fallback: 通过 Tushare fund_daily 获取
    try:
        import yaml
        from pathlib import Path
        import tushare as ts
        config_path = Path(__file__).parent.parent.parent / 'config' / 'config.yaml'
        with open(config_path, 'r', encoding='utf-8') as f:
            config = yaml.safe_load(f)
        pro = ts.pro_api(config['api']['tushare']['token'])
        df = pro.fund_daily(ts_code=etf_ts, start_date=trade_date, end_date=trade_date)
        if df is not None and not df.empty and 'close' in df.columns:
            return float(df.iloc[0]['close'])
    except Exception:
        pass

    return None


def build_term_structure(data: Dict) -> float:
    """用历史iv_ratio计算期限结构斜率

    取最近20个交易日的iv_ratio，做线性回归，
    返回斜率（每日变化）。正斜率=IV上升=backwardation，负斜率=IV下降=contango。

    Returns:
        斜率值，None表示无法计算
    """
    iv_hist = data.get('iv_history', pd.DataFrame())
    if iv_hist.empty or len(iv_hist) < 10:
        return None

    recent = iv_hist.tail(20)
    ratios = recent['iv_ratio'].dropna()
    if len(ratios) < 10:
        return None

    n = len(ratios)
    x = list(range(n))
    y = ratios.values
    x_mean = sum(x) / n
    y_mean = sum(y) / n

    num = sum((x[i] - x_mean) * (y[i] - y_mean) for i in range(n))
    den = sum((x[i] - x_mean) ** 2 for i in range(n))
    if den < 1e-10:
        return 0.0

    slope = num / den
    return round(slope, 4)


def build_signal_lights(data: Dict) -> Dict[str, Dict]:
    """构造4个信号灯: iv_ratio, vxn_vix, term_structure, cross_market"""
    iv_ratio = data.get('iv_ratio')
    vix = data.get('vix')
    vxn = data.get('vxn')

    vxn_vix = None
    if vix and vxn and vix > 1e-10:
        vxn_vix = round(vxn / vix, 2)

    # 期限结构
    ts_slope = data.get('term_slope')
    if ts_slope is not None:
        ts_val = round(ts_slope * 100, 2)  # 转为每百日变化
        if ts_val > 5:
            ts_color = 'red'      # IV快速上升
            ts_label = f"+{abs(ts_val):.1f}"
        elif ts_val > 2:
            ts_color = 'yellow'   # IV缓慢上升
            ts_label = f"+{abs(ts_val):.1f}"
        elif ts_val > -2:
            ts_color = 'green'    # IV稳定
            ts_label = f"{ts_val:.1f}"
        elif ts_val > -5:
            ts_color = 'yellow'   # IV缓慢下降
            ts_label = f"{ts_val:.1f}"
        else:
            ts_color = 'green'    # IV快速下降
            ts_label = f"{ts_val:.1f}"
    else:
        ts_color = 'gray'
        ts_label = 'N/A'

    # 跨市场联动：用iv_ratio和kc_vix关系判断
    iv_kechuang = data.get('iv_kechuang')
    kc_vix = iv_kechuang / vix if (iv_kechuang and vix and vix > 1e-10) else None
    if kc_vix is not None:
        cross_val = round(kc_vix, 2)
        cross_color = 'green' if kc_vix < 3.0 else ('yellow' if kc_vix < 4.0 else 'red')
        cross_label = f"{cross_val:.1f}x"
    else:
        cross_color = 'gray'
        cross_label = 'N/A'

    # CN_VIX信号灯
    cn_vix_val = data.get('cn_vix')
    if cn_vix_val is not None:
        cn_vix_color = 'green' if cn_vix_val < 15 else ('yellow' if cn_vix_val < 25 else 'red')
        cn_vix_label = f"{cn_vix_val:.1f}%"
    else:
        cn_vix_color = 'gray'
        cn_vix_label = 'N/A'

    # SKEW信号灯
    skew_val = data.get('skew')
    if skew_val is not None:
        skew_color = 'green' if skew_val < 120 else ('yellow' if skew_val < 150 else 'red')
        skew_label = f"{skew_val:.0f}"
    else:
        skew_color = 'gray'
        skew_label = 'N/A'

    # 中美联动信号灯
    linkage = data.get('linkage')
    if linkage and isinstance(linkage, dict):
        corr_60d = linkage.get('corr_60d')
        divergence_type = linkage.get('divergence_type', '')
        if corr_60d is not None and not (isinstance(corr_60d, float) and math.isnan(corr_60d)):
            if abs(corr_60d) > 0.7:
                linkage_color = 'red' if divergence_type == 'global_panic' else 'yellow'
            elif abs(corr_60d) < 0.3:
                linkage_color = 'yellow'
            else:
                linkage_color = 'green'
            linkage_label = f"{corr_60d:.2f}"
        else:
            linkage_color = 'gray'
            linkage_label = 'N/A'
    else:
        linkage_color = 'gray'
        linkage_label = 'N/A'

    return {
        'iv_ratio': {
            'value': f"{iv_ratio:.2f}" if iv_ratio is not None and not (isinstance(iv_ratio, float) and math.isnan(iv_ratio)) else 'N/A',
            'color': _signal_color(iv_ratio, 1.3, 1.5)
        },
        'vxn_vix': {
            'value': f"{vxn_vix:.2f}" if vxn_vix is not None else 'N/A',
            'color': _signal_color(vxn_vix, 1.2, 1.3)
        },
        'term_structure': {
            'value': ts_label,
            'color': ts_color
        },
        'cross_market': {
            'value': cross_label,
            'color': cross_color
        },
        'cn_vix': {
            'value': cn_vix_label,
            'color': cn_vix_color
        },
        'skew': {
            'value': skew_label,
            'color': skew_color
        },
        'linkage_corr': {
            'value': linkage_label,
            'color': linkage_color
        },
    }


def build_radar_values(data: Dict) -> tuple:
    """构造雷达图6维归一化数据, 返回 (values_list, raw_list)"""
    iv_ratio = data.get('iv_ratio')
    vix = data.get('vix')
    vxn = data.get('vxn')
    iv_kechuang = data.get('iv_kechuang')

    vxn_vix = vxn / vix if (vix and vxn and vix > 1e-10) else None
    kc_vix = iv_kechuang / vix if (iv_kechuang and vix and vix > 1e-10) else None
    cross_div = iv_ratio / vxn_vix if (iv_ratio and vxn_vix and vxn_vix > 1e-10) else None

    # 期限结构斜率归一化
    ts_slope = data.get('term_slope')
    if ts_slope is not None:
        ts_per100 = abs(ts_slope * 100)  # 每百日变化绝对值
        ts_score = normalize_signal(ts_per100, 2, 5, 10)
    else:
        ts_score = 0

    # 跨市场联动归一化
    cross_score = normalize_signal(kc_vix, 2.5, 3.5, 5.0) if kc_vix is not None else 0

    values = [
        normalize_signal(iv_ratio, 1.3, 1.5, 2.0),
        normalize_signal(vxn_vix, 1.2, 1.3, 1.5),
        ts_score,
        cross_score,
        normalize_signal(kc_vix, 1.5, 2.0, 3.0),
        normalize_signal(cross_div, 1.0, 1.3, 1.6)
    ]

    raw = [
        f"{iv_ratio:.2f}" if iv_ratio is not None and not (isinstance(iv_ratio, float) and math.isnan(iv_ratio)) else 'N/A',
        f"{vxn_vix:.2f}" if vxn_vix is not None else 'N/A',
        f"{ts_slope * 100:.1f}/100d" if ts_slope is not None else 'N/A',
        f"{kc_vix:.1f}x" if kc_vix is not None else 'N/A',
        f"{kc_vix:.2f}" if kc_vix is not None else 'N/A',
        f"{cross_div:.2f}" if cross_div is not None else 'N/A'
    ]

    return values, raw


def build_iv_matrix(data: Dict, atm_details: Dict[str, Dict] = None) -> List[Dict]:
    """构造IV矩阵表格数据 (IV已乘100为百分比)"""
    rows = []
    etf_map = {
        '科创50ETF': ('iv_kechuang', '588000.SH'),
        '沪深300ETF': ('iv_hs300', '510300.SH'),
        '50ETF': ('iv_50etf', '510050.SH'),
    }
    for name, (key, etf_ts) in etf_map.items():
        iv = data.get(key)
        details = (atm_details or {}).get(etf_ts, {}) if atm_details else {}

        if iv is not None and not (isinstance(iv, float) and math.isnan(iv)):
            rows.append({
                'etf': name,
                'atm_put_iv': f"{iv:.2f}%",
                'contract_month': details.get('contract_month', 'N/A'),
                't_days': details.get('t_days', 'N/A'),
                'spot': details.get('spot', 'N/A'),
                'strike': details.get('strike', 'N/A'),
                'quality': '高质量' if details.get('strike') else '基础',
                'quality_color': 'green' if details.get('strike') else 'yellow'
            })
        else:
            rows.append({
                'etf': name, 'atm_put_iv': 'N/A', 'contract_month': 'N/A',
                't_days': 'N/A', 'spot': 'N/A', 'strike': 'N/A',
                'quality': '无数据', 'quality_color': 'yellow'
            })
    return rows


def build_comparison(data: Dict) -> Dict:
    """构造A股vs美股对比数据"""
    cn_vix_val = data.get('cn_vix')
    skew_val = data.get('skew')
    vvix_val = data.get('vvix')
    iv_ratio = data.get('iv_ratio')
    vix = data.get('vix')
    vxn = data.get('vxn')
    vxn_vix = vxn / vix if (vix and vxn and vix > 1e-10) else None
    ratio = iv_ratio / vxn_vix if (iv_ratio and vxn_vix and vxn_vix > 1e-10) else None

    return {
        'iv_ratio_str': f"{iv_ratio:.2f}" if iv_ratio is not None and not (isinstance(iv_ratio, float) and math.isnan(iv_ratio)) else 'N/A',
        'vxn_vix_str': f"{vxn_vix:.2f}" if vxn_vix is not None else 'N/A',
        'ratio_str': f"{ratio:.2f}" if ratio is not None else 'N/A',
        'ratio_color': 'red' if ratio and ratio > 1.3 else ('yellow' if ratio and ratio > 1.0 else 'green'),
        'vix_str': f"{vix:.2f}" if vix is not None else 'N/A',
        'vxn_str': f"{vxn:.2f}" if vxn is not None else 'N/A',
        'cn_vix_str': f"{cn_vix_val:.1f}%" if cn_vix_val is not None else 'N/A',
        'cn_vix_color': 'red' if cn_vix_val and cn_vix_val > 25 else ('yellow' if cn_vix_val and cn_vix_val > 15 else 'green'),
        'skew_str': f"{skew_val:.0f}" if skew_val is not None else 'N/A',
        'skew_color': 'red' if skew_val and skew_val > 150 else ('yellow' if skew_val and skew_val > 120 else 'green'),
        'vvix_str': f"{vvix_val:.1f}" if vvix_val is not None else 'N/A',
        'cn_vix_vs_vix_str': f"{cn_vix_val / vix:.2f}x" if (cn_vix_val and vix and vix > 1e-10) else 'N/A',
    }


def build_trend_history(data: Dict) -> List[Dict]:
    """构造3年趋势数据, 从iv_history和vix_history合并"""
    iv_hist = data.get('iv_history', pd.DataFrame())
    vix_hist = data.get('vix_history', pd.DataFrame())

    # 转换iv_history到dict, 按trade_date索引
    iv_by_date = {}
    if not iv_hist.empty and 'trade_date' in iv_hist.columns:
        for _, row in iv_hist.iterrows():
            iv_by_date[str(row['trade_date'])] = row

    # 转换vix_history到dict, 按trade_date+symbol索引
    vix_by_date = {}
    if not vix_hist.empty and 'trade_date' in vix_hist.columns:
        for _, row in vix_hist.iterrows():
            key = str(row['trade_date'])
            if key not in vix_by_date:
                vix_by_date[key] = {}
            vix_by_date[key][row['symbol']] = row['value']

    # 合并所有交易日
    all_dates = sorted(set(list(iv_by_date.keys()) + list(vix_by_date.keys())))

    # 转换cn_vix_history到dict
    cn_vix_by_date = {}
    cn_vix_hist = data.get('cn_vix_history', pd.DataFrame())
    if not cn_vix_hist.empty and 'trade_date' in cn_vix_hist.columns:
        for _, row in cn_vix_hist.iterrows():
            cn_vix_by_date[str(row['trade_date'])] = row['cn_vix']

    trend = []
    for d in all_dates:
        iv_row = iv_by_date.get(d, {})
        vix_row = vix_by_date.get(d, {})

        # 日期格式化为 YY-MM
        if len(d) == 8:
            ym = d[2:4] + '-' + d[4:6]
        else:
            ym = d[:5] if '-' in d else d

        trend.append({
            'd': ym,
            'kc': round(float(iv_row.get('iv_kechuang', 0)) * 100, 2) if iv_row.get('iv_kechuang') is not None else None,
            'hs': round(float(iv_row.get('iv_hs300', 0)) * 100, 2) if iv_row.get('iv_hs300') is not None else None,
            'etf': round(float(iv_row.get('iv_50etf', 0)) * 100, 2) if iv_row.get('iv_50etf') is not None else None,
            'vix': round(float(vix_row.get('VIX', 0)), 2) if vix_row.get('VIX') is not None else None,
            'vxn': round(float(vix_row.get('VXN', 0)), 2) if vix_row.get('VXN') is not None else None,
            'cn_vix': round(float(cn_vix_by_date.get(d, 0)), 2) if d in cn_vix_by_date else None,
            'vvix': round(float(vix_row.get('VVIX', 0)), 2) if vix_row.get('VVIX') is not None else None,
            'skew': round(float(vix_row.get('SKEW', 0)), 2) if vix_row.get('SKEW') is not None else None
        })

    return trend


def build_freshness(conn) -> List[Dict]:
    """构造数据新鲜度状态"""
    tables = [
        ('期权日线行情', 'opt_daily_cache'),
        ('Shibor利率', 'shibor_cache'),
        ('VIX/VXN数据', 'vix_daily_cache'),
        ('IV比值历史', 'iv_ratio_history'),
        ('中国VIX(日)', 'cn_vix_daily'),
        ('中国VIX(综合)', 'cn_vix_composite'),
        ('中美联动', 'linkage_daily'),
    ]
    freshness = []
    today_str = datetime.now().strftime('%Y%m%d')
    yesterday_str = (datetime.now() - timedelta(days=1)).strftime('%Y%m%d')

    for label, table in tables:
        df = read_vol_table(conn, table)
        if df.empty:
            freshness.append({'table': label, 'date': '无数据', 'color': 'red', 'status': '无数据'})
        else:
            date_col = 'trade_date' if 'trade_date' in df.columns else 'date'
            latest = str(df[date_col].max())
            if len(latest) >= 8:
                latest_display = f"{latest[:4]}-{latest[4:6]}-{latest[6:8]}"
            else:
                latest_display = latest
            if latest == today_str:
                freshness.append({'table': label, 'date': latest_display, 'color': 'green', 'status': '正常'})
            elif latest == yesterday_str:
                freshness.append({'table': label, 'date': latest_display, 'color': 'yellow', 'status': '延迟1天'})
            else:
                freshness.append({'table': label, 'date': latest_display, 'color': 'red', 'status': '过期'})
    return freshness


def build_insight(data: Dict) -> Dict:
    """构造六维雷达详细解读 + 精准期权操作指导"""
    iv_ratio = data.get('iv_ratio')
    vix = data.get('vix')
    vxn = data.get('vxn')
    iv_kechuang = data.get('iv_kechuang')
    iv_hs300 = data.get('iv_hs300')
    iv_50etf = data.get('iv_50etf')

    items = []       # 解读条目
    actions = []     # 期权操作建议

    # ========== 1. IV_Ratio (科创50IV / 沪深300IV) ==========
    if iv_ratio is not None and not (isinstance(iv_ratio, float) and math.isnan(iv_ratio)):
        if iv_ratio > 1.5:
            items.append({'color': 'red', 'emoji': '🔴',
                'text': f'IV_Ratio {iv_ratio:.2f} 极端 — 科创50波动率是沪深300的{iv_ratio:.2f}倍，'
                       f'科技赛道恐慌情绪远超大盘，结构性风险极高'})
            actions.append({'color': 'red',
                'text': f'【保护性Put】买入科创50ETF期权近月平值Put（当前IV≈{iv_kechuang:.0f}%偏高，权利金昂贵但风控必要）；'
                       f'或构建价差：买入宽跨式(Straddle)博方向+卖出远月虚值Call对冲成本'})
        elif iv_ratio > 1.3:
            items.append({'color': 'yellow', 'emoji': '🟡',
                'text': f'IV_Ratio {iv_ratio:.2f} 警戒 — 科创50波动率相对沪深300偏高，'
                       f'科技板块分歧加大，注意赛道轮动风险'})
            actions.append({'color': 'yellow',
                'text': f'【轻仓对冲】卖出科创50近月虚值Call（高IV环境下权利金收入可观），'
                       f'收取权利金降低持仓成本；同时持有沪深300 Put 作为大盘保险'})
        else:
            items.append({'color': 'green', 'emoji': '🟢',
                'text': f'IV_Ratio {iv_ratio:.2f} 正常 — 科创50与沪深300波动率均衡，'
                       f'市场结构性风险可控'})
            actions.append({'color': 'green',
                'text': '【常规操作】IV偏低环境适合卖出期权收取权利金，'
                       f'推荐卖出科创50/沪深300近月虚值Put（如Delta 0.2-0.25），安全边际充足'})
    else:
        items.append({'color': 'gray', 'emoji': '⚪', 'text': 'IV_Ratio 数据暂缺'})

    # ========== 2. VXN/VIX (美股纳指/大盘波动率比) ==========
    vxn_vix = (vxn or 0) / vix if (vix and vix > 1e-10) else None
    if vxn_vix is not None:
        if vxn_vix > 1.3:
            items.append({'color': 'red', 'emoji': '🔴',
                'text': f'VXN/VIX {vxn_vix:.2f} 极端 — 美股纳指波动率远超大盘，'
                       f'科技成长股恐慌情绪蔓延，关注跨境传导风险'})
            actions.append({'color': 'red',
                'text': '【防范传导】美股高波动可能传导至A股，'
                       f'建议提前布局沪深300近月Put对冲（Delta 0.3），'
                       f'同时关注VIX期货升水是否扩大（升水扩大=市场预期波动加剧）'})
        elif vxn_vix > 1.2:
            items.append({'color': 'yellow', 'emoji': '🟡',
                'text': f'VXN/VIX {vxn_vix:.2f} 警戒 — 美股纳指波动率偏高，'
                       f'成长板块不确定性增加'})
            actions.append({'color': 'yellow',
                'text': '【观察为主】暂不需大幅对冲，但可小幅增加Put仓位至Delta 0.15，'
                       f'作为尾部风险保险，成本可控'})
        else:
            items.append({'color': 'green', 'emoji': '🟢',
                'text': f'VXN/VIX {vxn_vix:.2f} 正常 — 美股大盘与纳指波动率均衡，'
                       f'全球风险偏好稳定'})

    # ========== 3. 期限结构 (IV趋势斜率) ==========
    ts_slope = data.get('term_slope')
    if ts_slope is not None:
        ts_per100 = ts_slope * 100
        if ts_per100 > 5:
            items.append({'color': 'red', 'emoji': '🔴',
                'text': f'期限斜率 +{abs(ts_per100):.1f}/100日 — IV快速攀升，'
                       f'市场恐慌加速扩散，近月合约IV飙升速度快于远月，contango加深'})
            actions.append({'color': 'red',
                'text': f'【紧急保护】IV急升时期权价格剧涨，此时买入Put成本极高。替代方案：'
                       f'① 买入近月Put价差（Buy ATM Put + Sell OTM Put）降低成本；'
                       f'② 如持有标的，卖出近月ATM Covered Call锁定收益'})
        elif ts_per100 > 2:
            items.append({'color': 'yellow', 'emoji': '🟡',
                'text': f'期限斜率 +{abs(ts_per100):.1f}/100日 — IV温和上升，'
                       f'市场波动率逐步走高，远期结构正常'})
            actions.append({'color': 'yellow',
                'text': f'【温和防守】IV上升期卖出期权需谨慎（Gamma风险加大），'
                       f'可卖远月虚值Put（Delta 0.15以下），期限长缓冲空间大'})
        elif ts_per100 > -2:
            items.append({'color': 'green', 'emoji': '🟢',
                'text': f'期限斜率 {ts_per100:.1f}/100日 — IV平稳，'
                       f'波动率期限结构正常，近远月无显著异常'})
            actions.append({'color': 'green',
                'text': f'【中性策略】IV平稳期适合日历价差(Calendar Spread)：'
                       f'卖出近月平值Call + 买入远月平值Call，赚取时间衰减差异'})
        elif ts_per100 > -5:
            items.append({'color': 'yellow', 'emoji': '🟡',
                'text': f'期限斜率 {ts_per100:.1f}/100日 — IV缓慢回落，'
                       f'市场恐慌情绪降温，波动率压缩中'})
            actions.append({'color': 'yellow',
                'text': f'【卖出时机】IV回落期权利金变便宜，可逐步建仓卖出远月虚值Put/Call，'
                       f'为下一轮波动做准备。避免卖近月（到期Gamma风险大）'})
        else:
            items.append({'color': 'green', 'emoji': '🟢',
                'text': f'期限斜率 {ts_per100:.1f}/100日 — IV快速回落，'
                       f'市场情绪显著改善，波动率压缩'})
            actions.append({'color': 'green',
                'text': f'【积极策略】IV大幅回落后期权便宜，适合买入长期期权（LEAPS），'
                       f'用少量权利金锁定长期方向敞口，盈亏比优异'})

    # ========== 4. 跨市场联动 (科创50IV / VIX) ==========
    kc_vix = iv_kechuang / vix if (iv_kechuang and vix and vix > 1e-10) else None
    if kc_vix is not None:
        if kc_vix > 4.0:
            items.append({'color': 'red', 'emoji': '🔴',
                'text': f'跨市场联动 {kc_vix:.1f}x 极端 — 科创50IV是VIX的{kc_vix:.1f}倍，'
                       f'A股科技板块独立于全球市场的恐慌情绪，风险高度孤立'})
            actions.append({'color': 'red',
                'text': f'【单向保护】A股与全球脱钩，海外对冲无效。'
                       f'必须使用A股本土期权对冲：买入科创50/沪深300近月Put（Delta 0.3），'
                       f'配合50ETF Put价差降低成本'})
        elif kc_vix > 3.0:
            items.append({'color': 'yellow', 'emoji': '🟡',
                'text': f'跨市场联动 {kc_vix:.1f}x 警戒 — A股科技波动率相对全球偏高，'
                       f'存在阶段性过热风险'})
            actions.append({'color': 'yellow',
                'text': f'【分步建仓】KC/VIX偏高但非极端，可分3笔逐步买入Put对冲，'
                       f'避免一次性高成本建仓。首笔Delta 0.1试探，确认方向后加仓'})
        else:
            items.append({'color': 'green', 'emoji': '🟢',
                'text': f'跨市场联动 {kc_vix:.1f}x 正常 — A股与全球波动率联动均衡'})
            actions.append({'color': 'green',
                'text': '【全球对冲有效】A股与全球联动正常，'
                       f'可同时使用A50期货/VIX期权交叉对冲，策略空间更大'})

    # ========== 5. CN_VIX 绝对水平 ==========
    cn_vix_val = data.get('cn_vix')
    if cn_vix_val is not None:
        if cn_vix_val > 30:
            items.append({'color': 'red', 'emoji': '🔴',
                'text': f'中国VIX {cn_vix_val:.1f}% 恐慌 — A股期权市场定价极端波动，'
                       f'历史分位极高，系统性风险释放中'})
        elif cn_vix_val > 25:
            items.append({'color': 'yellow', 'emoji': '🟡',
                'text': f'中国VIX {cn_vix_val:.1f}% 偏高 — 波动率环境紧张，'
                       f'期权成本上升，需控制卖方敞口'})
        elif cn_vix_val > 15:
            items.append({'color': 'green', 'emoji': '🟢',
                'text': f'中国VIX {cn_vix_val:.1f}% 中性 — A股波动率正常，'
                       f'期权定价合理，适合常规策略'})
        else:
            items.append({'color': 'green', 'emoji': '🟢',
                'text': f'中国VIX {cn_vix_val:.1f}% 低位 — 波动率极低，'
                       f'可考虑买入期权博取方向，卖方收益空间有限'})

    # ========== 6. 中美联动状态 ==========
    linkage = data.get('linkage')
    if linkage and isinstance(linkage, dict):
        divergence = linkage.get('divergence_type', '')
        regime = linkage.get('regime', '')
        corr_60d = linkage.get('corr_60d')
        _DIVERGENCE_LABELS = {
            'us_shock_cn_calm': ('美冲击中平稳', 'yellow'),
            'cn_risk_us_calm': ('中风险美平稳', 'red'),
            'global_panic': ('全球恐慌', 'red'),
            'global_riskon': ('全球风险偏好回升', 'green'),
            'rotation_to_cn': ('资金轮动至A股', 'green'),
            'neutral': ('无明显背离', 'green'),
        }
        label, color = _DIVERGENCE_LABELS.get(divergence, ('未知', 'gray'))
        if corr_60d is not None and not (isinstance(corr_60d, float) and math.isnan(corr_60d)):
            items.append({'color': color, 'emoji': '🔴' if color == 'red' else ('🟡' if color == 'yellow' else '🟢'),
                'text': f'中美联动: {label}（60日相关性{corr_60d:.2f}，{regime}）'})

    # ========== 7. 决策信号 ==========
    cn_vix_for_signal = data.get('cn_vix')
    divergence_for_signal = (linkage or {}).get('divergence_type', 'neutral') if linkage else 'neutral'
    vix_weekly_chg = (linkage or {}).get('us_vix_weekly_chg', 0) if linkage else 0
    if cn_vix_for_signal is not None and not (isinstance(cn_vix_for_signal, float) and math.isnan(cn_vix_for_signal)):
        try:
            from volatility_radar.signal_mapper import map_signal
            signal = map_signal(cn_vix_for_signal, divergence_for_signal,
                              vix_weekly_chg if not (isinstance(vix_weekly_chg, float) and math.isnan(vix_weekly_chg)) else 0)
            items.append({'color': 'red' if signal.risk_level == 'high' else ('yellow' if signal.risk_level == 'medium' else 'green'),
                'emoji': '🔴' if signal.risk_level == 'high' else ('🟡' if signal.risk_level == 'medium' else '🟢'),
                'text': f'决策信号: {signal.signal_name} — 建议{signal.position_range[0]}-{signal.position_range[1]}%仓位，'
                       f'{signal.strategy_text}'})
        except Exception:
            pass

    # ========== 总评 ==========
    summary_parts = []
    if iv_kechuang is not None and not (isinstance(iv_kechuang, float) and math.isnan(iv_kechuang)):
        summary_parts.append(f'科创板IV={iv_kechuang:.1f}%')
    if iv_hs300 is not None and not (isinstance(iv_hs300, float) and math.isnan(iv_hs300)):
        summary_parts.append(f'沪深300IV={iv_hs300:.1f}%')
    if vix is not None:
        summary_parts.append(f'VIX={vix:.1f}%')
    summary = ', '.join(summary_parts) if summary_parts else '数据不足'

    # 综合风险等级判断
    risk_count = sum(1 for i in items if i['color'] == 'red')
    warn_count = sum(1 for i in items if i['color'] == 'yellow')
    if risk_count >= 2:
        summary += f'。综合评级：🔴 高风险（{risk_count}个极端信号），'
        summary += '强烈建议买入保护性Put对冲，减少裸卖期权敞口，控制Gamma风险敞口。'
    elif risk_count >= 1 or warn_count >= 3:
        summary += f'。综合评级：🟡 中风险（{risk_count}极端+{warn_count}警戒），'
        summary += '适度对冲，卖出期权选择远月虚值，避免近月Gamma敞口过大。'
    elif warn_count >= 1:
        summary += f'。综合评级：🟡 低风险（{warn_count}个警戒信号），'
        summary += '可正常卖出期权，但需控制Delta敞口，备少量Put保险。'
    else:
        summary += '。综合评级：🟢 安全，波动率环境友好，适合卖出期权收取权利金或构建价差策略。'

    return {'insight_items': items, 'action_items': actions, 'summary': summary}


def generate_html_report(conn, output_path: str, template_path: str = None):
    """
    主函数: 加载数据 + 渲染模板 + 写出文件

    Args:
        conn: vol_cache数据库连接
        output_path: 输出HTML文件路径
        template_path: Jinja2模板路径(默认同目录html_template.html)
    """
    if template_path is None:
        template_path = os.path.join(os.path.dirname(__file__), 'html_template.html')

    # 加载数据
    data = load_report_data(conn)

    # 计算期限结构斜率
    data['term_slope'] = build_term_structure(data)

    # 获取ATM合约详情
    trade_date = str(data.get('trade_date', ''))
    atm_details = build_atm_details(conn, trade_date) if trade_date else {}

    signal_lights = build_signal_lights(data)
    radar_values, radar_raw = build_radar_values(data)
    iv_matrix = build_iv_matrix(data, atm_details)
    comparison = build_comparison(data)
    trend_history = build_trend_history(data)
    freshness = build_freshness(conn)
    insight = build_insight(data)

    # 格式化交易日
    if len(trade_date) == 8:
        display_date = f"{trade_date[:4]}-{trade_date[4:6]}-{trade_date[6:8]}"
    else:
        display_date = trade_date

    # 渲染模板
    env = Environment(
        loader=FileSystemLoader(os.path.dirname(template_path)),
        autoescape=True
    )
    template = env.get_template(os.path.basename(template_path))
    html_content = template.render(
        trade_date=display_date,
        signal_lights=signal_lights,
        radar_values=radar_values,
        radar_raw=json.dumps(radar_raw, ensure_ascii=False),
        iv_matrix=iv_matrix,  # Python list，Jinja2模板中{% for %}遍历，JS中用|tojson
        vix=data.get('vix') or 0,
        vxn=data.get('vxn') or 0,
        comparison=comparison,
        iv_trend_history=trend_history,  # Python list，JS中用|tojson
        freshness=freshness,
        insight=insight,
        cn_vix=data.get('cn_vix'),
        kechuang_vix=data.get('kechuang_vix'),
        hs300_vix=data.get('hs300_vix'),
        etf50_vix=data.get('etf50_vix'),
        linkage=data.get('linkage'),
        skew=data.get('skew'),
        vvix=data.get('vvix'),
        cn_vix_history_json=json.dumps([
            {'trade_date': str(r['trade_date']), 'cn_vix': float(r['cn_vix'])}
            for _, r in data.get('cn_vix_history', pd.DataFrame()).iterrows()
        ], ensure_ascii=False) if not data.get('cn_vix_history', pd.DataFrame()).empty else '[]',
        linkage_history_json=json.dumps([
            {k: (float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else str(v))
             for k, v in r.items()}
            for _, r in data.get('linkage_history', pd.DataFrame()).tail(250).iterrows()
        ], ensure_ascii=False) if not data.get('linkage_history', pd.DataFrame()).empty else '[]',
        generated_at=datetime.now().strftime('%Y-%m-%d %H:%M')
    )

    # 写出文件
    out_dir = os.path.dirname(output_path)
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    with open(output_path, 'w', encoding='utf-8') as f:
        f.write(html_content)

    return output_path

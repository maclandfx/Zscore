"""实盘验证脚本 — 全球波动率雷达 V1.0"""
import sys, os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
os.chdir(str(PROJECT_ROOT))
sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(PROJECT_ROOT / 'src'))

import pandas as pd
from datetime import datetime, timedelta
from loguru import logger

logger.remove()
logger.add(sys.stdout, level="INFO", format="{time:HH:mm:ss} | {level} | {message}")


def main():
    logger.info("=" * 60)
    logger.info("全球波动率雷达 V1.0 实盘验证开始")
    logger.info("=" * 60)

    issues = []

    # Step 1: 获取最新交易日
    logger.info("\n--- Step 1: 获取最新交易日 ---")
    try:
        from volatility_radar.data_fetcher import get_latest_trade_date
        trade_date = get_latest_trade_date()
        if trade_date is None:
            issues.append({"step": "trade_cal", "severity": "CRITICAL", "desc": "无法获取最新交易日"})
            logger.error("无法获取最新交易日")
            return issues
        logger.info(f"最新交易日: {trade_date}")
    except Exception as e:
        issues.append({"step": "trade_cal", "severity": "CRITICAL", "desc": str(e)})
        logger.error(f"获取交易日失败: {e}")
        return issues

    # Step 2: 获取期权合约列表
    logger.info("\n--- Step 2: 获取期权合约列表 (opt_basic) ---")
    try:
        from volatility_radar.data_fetcher import fetch_opt_basic_raw, filter_contracts
        basic_df = fetch_opt_basic_raw(exchange='SSE')
        logger.info(f"  原始合约数: {len(basic_df)}")
        logger.info(f"  字段: {list(basic_df.columns)}")

        required_cols = ['ts_code', 'opt_code', 'exercise_price', 'call_put', 'maturity_date']
        missing_cols = [c for c in required_cols if c not in basic_df.columns]
        if missing_cols:
            issues.append({"step": "opt_basic", "severity": "CRITICAL", "desc": f"缺少字段: {missing_cols}"})

        filtered = filter_contracts(basic_df)
        logger.info(f"  过滤后目标ETF合约数: {len(filtered)}")
        if filtered.empty:
            issues.append({"step": "filter", "severity": "CRITICAL", "desc": "过滤后无目标ETF合约"})
        else:
            for code, group in filtered.groupby('opt_code'):
                logger.info(f"    {code}: {len(group)} 条")
                sample = group['maturity_date'].iloc[0]
                logger.info(f"      maturity_date样本: {sample} (type: {type(sample).__name__})")
    except Exception as e:
        issues.append({"step": "opt_basic", "severity": "CRITICAL", "desc": str(e)})
        logger.error(f"opt_basic失败: {e}")
        return issues

    # Step 3: 获取期权日线行情
    logger.info(f"\n--- Step 3: 获取期权日线行情 (opt_daily) trade_date={trade_date} ---")
    try:
        from volatility_radar.data_fetcher import fetch_opt_daily_raw
        daily_df = fetch_opt_daily_raw(trade_date, exchange='SSE')
        logger.info(f"  原始日线数: {len(daily_df)}")
        if daily_df.empty:
            logger.warning("  当日无数据（可能是非交易日），尝试前一个交易日...")
            # 尝试前5天
            for days_back in range(1, 6):
                check_dt = (pd.Timestamp(trade_date) - pd.Timedelta(days=days_back)).strftime('%Y%m%d')
                daily_df = fetch_opt_daily_raw(check_dt, exchange='SSE')
                if not daily_df.empty:
                    logger.info(f"  使用 {check_dt} 的数据: {len(daily_df)} 条")
                    trade_date = check_dt
                    break
        if not daily_df.empty:
            logger.info(f"  字段: {list(daily_df.columns)}")
            zero_vol = (daily_df['vol'] == 0).sum()
            zero_oi = (daily_df['oi'] == 0).sum()
            logger.info(f"  vol=0: {zero_vol}条, oi=0: {zero_oi}条")
            logger.info(f"  close样本: {daily_df['close'].head(3).tolist()}")
        else:
            issues.append({"step": "opt_daily", "severity": "CRITICAL", "desc": "连续5天无opt_daily数据"})
    except Exception as e:
        issues.append({"step": "opt_daily", "severity": "CRITICAL", "desc": str(e)})
        logger.error(f"opt_daily失败: {e}")

    # Step 4: Join
    logger.info("\n--- Step 4: Join basic + daily ---")
    try:
        from volatility_radar.data_fetcher import join_basic_daily
        merged = join_basic_daily(filtered, daily_df)
        logger.info(f"  合并后行数: {len(merged)}")
        if not merged.empty:
            for code, group in merged.groupby('opt_code'):
                put_count = len(group[group['call_put'] == 'P'])
                call_count = len(group[group['call_put'] == 'C'])
                active = len(group[(group['vol'] > 0) & (group['oi'] > 0)])
                logger.info(f"    {code}: total={len(group)}, P={put_count}, C={call_count}, active(vol>0&oi>0)={active}")
    except Exception as e:
        issues.append({"step": "join", "severity": "HIGH", "desc": str(e)})
        logger.error(f"join失败: {e}")

    # Step 5: 获取ETF现货价格
    logger.info(f"\n--- Step 5: 获取ETF现货价格 ---")
    try:
        from volatility_radar.data_fetcher import fetch_etf_daily_raw, TARGET_ETF
        spots = {}
        for opt_code, info in TARGET_ETF.items():
            etf_df = fetch_etf_daily_raw(info['ts_code'], trade_date)
            if not etf_df.empty:
                spot_price = float(etf_df['close'].iloc[0])
                spots[opt_code] = spot_price
                logger.info(f"  {info['name']}({info['ts_code']}): {spot_price}")
            else:
                issues.append({"step": "etf_spot", "severity": "HIGH", "desc": f"{info['name']}({info['ts_code']}) 无数据于{trade_date}"})
                logger.warning(f"  {info['name']}({info['ts_code']}): 无数据!")
    except Exception as e:
        issues.append({"step": "etf_spot", "severity": "HIGH", "desc": str(e)})
        logger.error(f"ETF现货失败: {e}")

    # Step 6: 获取Shibor
    logger.info(f"\n--- Step 6: 获取Shibor利率 ---")
    shibor_df = pd.DataFrame()
    try:
        from volatility_radar.data_fetcher import fetch_shibor_raw, get_risk_free_rate
        shibor_start = (pd.Timestamp(trade_date) - pd.Timedelta(days=7)).strftime('%Y%m%d')
        shibor_df = fetch_shibor_raw(shibor_start, trade_date)
        logger.info(f"  Shibor行数: {len(shibor_df)}")
        if not shibor_df.empty:
            logger.info(f"  字段: {list(shibor_df.columns)}")
            if '3m' in shibor_df.columns:
                rate = get_risk_free_rate(trade_date, shibor_df)
                logger.info(f"  3M Shibor利率: {rate:.6f} (年化)")
            else:
                issues.append({"step": "shibor", "severity": "HIGH", "desc": f"缺少'3m'字段, 实际: {list(shibor_df.columns)}"})
    except Exception as e:
        issues.append({"step": "shibor", "severity": "MEDIUM", "desc": str(e)})
        logger.error(f"Shibor失败: {e}")

    # Step 7: ATM筛选 + IV计算
    logger.info(f"\n--- Step 7: ATM筛选 + IV计算 ---")
    iv_dict = {}
    atm_data = []
    vix_result = {'data': None, 'source': 'none', 'staleness': True}

    if merged.empty or not spots:
        issues.append({"step": "iv_compute", "severity": "CRITICAL", "desc": "无合并数据或ETF现货价格，跳过IV计算"})
        logger.error("跳过IV计算（数据不足）")
    else:
        try:
            from volatility_radar.data_fetcher import select_atm_option
            from volatility_radar.vola_engine import solve_iv, compute_iv_ratio, bs_price, check_put_call_parity

            r = get_risk_free_rate(trade_date, shibor_df if not shibor_df.empty else None)

            for opt_code, info in TARGET_ETF.items():
                spot = spots.get(opt_code)
                if spot is None:
                    continue

                etf_merged = merged[merged['opt_code'] == opt_code]
                logger.info(f"\n  === {info['name']} (spot={spot}) ===")
                logger.info(f"  该ETF合约数: {len(etf_merged)}")

                if etf_merged.empty:
                    issues.append({"step": "iv_compute", "severity": "HIGH", "desc": f"{info['name']} 无合并数据"})
                    continue

                atm = select_atm_option(etf_merged, spot, trade_date)
                # 只取认沽(Put)合约，与VIX恐慌度量逻辑一致
                atm = atm[atm['call_put'] == 'P']
                if atm.empty:
                    issues.append({"step": "iv_compute", "severity": "HIGH", "desc": f"{info['name']} ATM筛选无结果"})
                    logger.warning(f"  {info['name']} ATM筛选无结果")
                    continue

                row = atm.iloc[0]
                logger.info(f"  ATM: ts_code={row['ts_code']}, K={row['exercise_price']}, "
                           f"close={row['close']}, vol={row['vol']}, oi={row['oi']}")
                logger.info(f"  maturity={row['maturity_date']}, call_put={row['call_put']}")

                maturity_date = str(row.get('maturity_date', ''))
                try:
                    T_days = (pd.to_datetime(maturity_date, format='%Y%m%d') -
                              pd.to_datetime(trade_date, format='%Y%m%d')).days
                except Exception as te:
                    logger.warning(f"  maturity_date解析失败: {maturity_date}, error={te}")
                    continue

                T = T_days / 365.0
                logger.info(f"  T_days={T_days}, T={T:.4f}")

                if T <= 0:
                    issues.append({"step": "iv_compute", "severity": "MEDIUM", "desc": f"{info['name']} T<=0, maturity={maturity_date}"})
                    continue

                close_price = float(row['close'])
                exercise_price = float(row['exercise_price'])
                q = info['dividend_yield']

                logger.info(f"  IV参数: S={spot}, K={exercise_price}, r={r:.6f}, q={q}, T={T:.4f}, price={close_price}")

                iv, converged = solve_iv(close_price, spot, exercise_price, r, q, T, 'put')
                logger.info(f"  IV={iv:.6f}, converged={converged}")

                if not converged:
                    issues.append({"step": "iv_compute", "severity": "MEDIUM", "desc": f"{info['name']} IV未收敛: iv={iv:.6f}"})

                # Roundtrip验证
                rt_price = bs_price(spot, exercise_price, r, q, T, iv, 'put')
                rt_error = abs(rt_price - close_price) / close_price * 100 if close_price > 0 else 999
                logger.info(f"  Roundtrip: BS({iv:.4f})={rt_price:.6f}, actual={close_price}, error={rt_error:.4f}%")
                if rt_error > 0.1:
                    issues.append({"step": "iv_compute", "severity": "HIGH", "desc": f"{info['name']} roundtrip误差{rt_error:.4f}%>0.1%"})

                # Put-Call Parity
                atm_calls = atm[atm['call_put'] == 'C']
                if not atm_calls.empty:
                    call_row = atm_calls.iloc[0]
                    call_price = float(call_row['close'])
                    parity_dev = check_put_call_parity(call_price, close_price, exercise_price, spot, r, q, T)
                    logger.info(f"  Put-Call Parity偏差: {parity_dev:.4f}%")
                    if parity_dev > 5:
                        issues.append({"step": "parity", "severity": "MEDIUM", "desc": f"{info['name']} parity偏差{parity_dev:.2f}%>5%"})

                ts_code_short = info['ts_code'].split('.')[0]
                iv_dict[ts_code_short] = iv
                atm_data.append({
                    'etf': info['name'],
                    'atm_put_iv': iv,
                    'contract_month': maturity_date[:6] if len(maturity_date) >= 6 else '',
                    't_days': T_days,
                    'spot': spot,
                    'strike': exercise_price,
                    'quality': 'Y' if converged else 'N',
                })

            # IV_Ratio
            if '588000' in iv_dict and '510300' in iv_dict:
                ratio_result = compute_iv_ratio(iv_dict, '588000', '510300')
                if ratio_result['ratio'] is not None:
                    logger.info(f"\n  >>> IV_Ratio(科创50/沪深300) = {ratio_result['ratio']:.4f} <<<")
                else:
                    issues.append({"step": "iv_ratio", "severity": "MEDIUM", "desc": "IV_Ratio分母过低"})
            else:
                missing = [k for k in ['588000', '510300'] if k not in iv_dict]
                issues.append({"step": "iv_ratio", "severity": "HIGH", "desc": f"无法计算IV_Ratio，缺少: {missing}"})

        except Exception as e:
            issues.append({"step": "iv_compute", "severity": "CRITICAL", "desc": str(e)})
            logger.error(f"IV计算失败: {e}", exc_info=True)

    # Step 8: VIX
    logger.info(f"\n--- Step 8: 获取VIX/VXN ---")
    try:
        from volatility_radar.data_fetcher import fetch_vix_with_fallback, fetch_vix_yfinance, fetch_vix_akshare
        vix_result = fetch_vix_with_fallback(
            primary_fn=fetch_vix_yfinance,
            fallback_fn=fetch_vix_akshare,
            max_failures=3,
        )
        logger.info(f"  VIX source={vix_result['source']}, staleness={vix_result['staleness']}")
        if vix_result['data'] is not None and not vix_result['data'].empty:
            logger.info(f"  VIX数据:\n{vix_result['data'].to_string()}")
        else:
            issues.append({"step": "vix", "severity": "MEDIUM", "desc": f"VIX获取失败 source={vix_result['source']}"})
    except Exception as e:
        issues.append({"step": "vix", "severity": "MEDIUM", "desc": str(e)})
        logger.error(f"VIX失败: {e}")

    # Step 9: 生成报告
    logger.info(f"\n--- Step 9: 生成报告 ---")
    try:
        from volatility_radar.market_insight import grade_signal
        from volatility_radar.radar_report import generate_signal_lights, generate_report

        iv_ratio_val = 1.0
        if iv_dict.get('588000') and iv_dict.get('510300'):
            rr = compute_iv_ratio(iv_dict, '588000', '510300')
            iv_ratio_val = rr['ratio'] or 1.0

        vix_val = 0.0
        vxn_val = 0.0
        if vix_result.get('data') is not None and not vix_result['data'].empty:
            vix_val = float(vix_result['data']['VIX'].iloc[0])
            vxn_val = float(vix_result['data']['VXN'].iloc[0]) if 'VXN' in vix_result['data'].columns else 0.0

        signal_level = grade_signal('iv_ratio', iv_ratio_val)

        signal_data = {
            'iv_ratio': iv_ratio_val,
            'vxn_vix': vxn_val / vix_val if (vix_val > 0 and vxn_val > 0) else float('nan'),
            'term_structure': 0.95,
            'cross_market': 'sync',
        }
        lights = generate_signal_lights(signal_data)
        logger.info(f"  信号灯: {lights}")

        report_data = {
            'trade_date': trade_date,
            'signal_lights': lights,
            'iv_matrix': atm_data,
            'iv_ratio': iv_ratio_val,
            'vix': vix_val,
            'vxn': vxn_val,
            'assessment': f'实盘验证报告 - IV_Ratio={iv_ratio_val:.2f} ({signal_level})',
            'divergence_signals': [],
            'lag_analysis': {'direction': 'insufficient_data', 'peak_corr': 0.0},
            'freshness': [],
        }
        report = generate_report(report_data)
        logger.info(f"\n{report}")

        report_dir = os.path.join(str(PROJECT_ROOT), 'output', 'reports')
        os.makedirs(report_dir, exist_ok=True)
        report_path = os.path.join(report_dir, f'volatility_radar_{trade_date}.md')
        with open(report_path, 'w', encoding='utf-8') as f:
            f.write(report)
        logger.info(f"\n  报告已保存: {report_path}")

    except Exception as e:
        issues.append({"step": "report", "severity": "MEDIUM", "desc": str(e)})
        logger.error(f"报告生成失败: {e}", exc_info=True)

    # 汇总
    logger.info("\n" + "=" * 60)
    if issues:
        logger.warning(f"发现 {len(issues)} 个问题:")
        for i, iss in enumerate(issues, 1):
            logger.warning(f"  [{i}] [{iss['severity']}] {iss['step']}: {iss['desc']}")
    else:
        logger.info("所有步骤通过，无问题发现!")
    logger.info("=" * 60)

    return issues


if __name__ == '__main__':
    issues = main()
    print(f"\n验证结果: {len(issues)} 个问题")

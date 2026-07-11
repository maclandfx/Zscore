#!/usr/bin/env python3
"""Harness 基线记录与验证工具

Usage:
    python scripts/harness.py baseline    # 记录当前基线
    python scripts/harness.py verify      # 验证当前状态是否优于基线
"""

import sys
from pathlib import Path
import json
import time
import subprocess
from datetime import datetime

project_root = Path(__file__).parent.parent.absolute()
sys.path.insert(0, str(project_root / 'src'))

from cache_manager import DataCacheManager
import sqlite3

HARNESS_FILE = project_root / '.harness_baseline.json'


def run_tests():
    """运行测试并返回通过数"""
    try:
        result = subprocess.run(
            [sys.executable, '-m', 'pytest', str(project_root / 'tests'), '-v', '--tb=no'],
            capture_output=True, text=True, timeout=120
        )
        # 解析 "X passed" 格式
        for line in result.stdout.split('\n'):
            if ' passed' in line:
                parts = line.split()
                for i, p in enumerate(parts):
                    if p == 'passed':
                        return int(parts[i-1])
        return 0
    except Exception as e:
        print(f"测试运行失败: {e}")
        return 0


def get_report_size():
    """获取最新报告文件大小"""
    report_dir = project_root / 'output' / 'reports'
    if not report_dir.exists():
        return 0
    files = sorted(report_dir.glob('*_morning_report.md'), key=lambda x: x.stat().st_mtime, reverse=True)
    return files[0].stat().st_size if files else 0


def get_zscore_rates():
    """从报告或 CSV 获取 Z-Score 可用率"""
    try:
        import pandas as pd
        csv_files = list((project_root / 'data' / 'processed').glob('zscore_data_*.csv'))
        if not csv_files:
            return {'z_flow': 0.0, 'z_turnover': 0.0}
        latest = max(csv_files, key=lambda x: x.stat().st_mtime)
        df = pd.read_csv(latest)
        z_flow = df['z_flow'].notna().mean() if 'z_flow' in df.columns else 0.0
        z_turnover = df['z_turnover'].notna().mean() if 'z_turnover' in df.columns else 0.0
        return {'z_flow': round(z_flow, 4), 'z_turnover': round(z_turnover, 4)}
    except Exception:
        return {'z_flow': 0.0, 'z_turnover': 0.0}


def get_db_counts():
    """获取各表行数"""
    try:
        cache = DataCacheManager()
        conn = sqlite3.connect(str(cache.db_path), timeout=10)
        tables = ['sw_daily', 'ths_daily', 'index_daily', 'moneyflow_daily', 'stock_daily', 'sector_flow_daily', 'sector_stocks', 'ffc_factors']
        counts = {}
        for t in tables:
            try:
                cnt = conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                counts[t] = cnt
            except:
                counts[t] = 0
        conn.close()
        return counts
    except Exception as e:
        print(f"数据库计数失败: {e}")
        return {}


def measure_baseline():
    """记录当前基线"""
    print("=" * 60)
    print("HARNESS: 记录基线...")
    print("=" * 60)
    baseline = {
        'timestamp': datetime.now().isoformat(),
        'tests_pass': run_tests(),
        'report_size': get_report_size(),
        'zscore_rates': get_zscore_rates(),
        'db_counts': get_db_counts(),
    }
    HARNESS_FILE.write_text(json.dumps(baseline, indent=2, ensure_ascii=False), encoding='utf-8')
    print(f"基线已记录到 {HARNESS_FILE}")
    print(f"  tests_pass: {baseline['tests_pass']}")
    print(f"  report_size: {baseline['report_size']}")
    print(f"  z_flow: {baseline['zscore_rates']['z_flow']:.2%}")
    print(f"  z_turnover: {baseline['zscore_rates']['z_turnover']:.2%}")
    print(f"  db_counts: {len(baseline['db_counts'])} tables")
    return baseline


def verify_against_baseline():
    """验证当前状态是否优于基线"""
    if not HARNESS_FILE.exists():
        print("警告: 无基线文件，跳过验证")
        return True
    baseline = json.loads(HARNESS_FILE.read_text(encoding='utf-8'))
    current = {
        'tests_pass': run_tests(),
        'report_size': get_report_size(),
        'zscore_rates': get_zscore_rates(),
        'db_counts': get_db_counts(),
    }
    print("=" * 60)
    print("HARNESS: 验证当前状态...")
    print("=" * 60)
    passed = True
    # tests_pass 必须不减少
    if current['tests_pass'] < baseline['tests_pass']:
        print(f"  FAIL: tests_pass 退化 {baseline['tests_pass']} -> {current['tests_pass']}")
        passed = False
    else:
        print(f"  OK: tests_pass {baseline['tests_pass']} -> {current['tests_pass']}")
    # report_size 必须不减少
    if current['report_size'] < baseline['report_size'] * 0.9:  # 允许 10% 波动
        print(f"  FAIL: report_size 退化 {baseline['report_size']} -> {current['report_size']}")
        passed = False
    else:
        print(f"  OK: report_size {baseline['report_size']} -> {current['report_size']}")
    # z_flow 可用率必须不减少
    if current['zscore_rates']['z_flow'] < baseline['zscore_rates']['z_flow'] * 0.95:
        print(f"  FAIL: z_flow 退化 {baseline['zscore_rates']['z_flow']:.2%} -> {current['zscore_rates']['z_flow']:.2%}")
        passed = False
    else:
        print(f"  OK: z_flow {baseline['zscore_rates']['z_flow']:.2%} -> {current['zscore_rates']['z_flow']:.2%}")
    # z_turnover 可用率必须不减少
    if current['zscore_rates']['z_turnover'] < baseline['zscore_rates']['z_turnover'] * 0.95:
        print(f"  FAIL: z_turnover 退化 {baseline['zscore_rates']['z_turnover']:.2%} -> {current['zscore_rates']['z_turnover']:.2%}")
        passed = False
    else:
        print(f"  OK: z_turnover {baseline['zscore_rates']['z_turnover']:.2%} -> {current['zscore_rates']['z_turnover']:.2%}")
    # db_counts 各表行数必须不减少（允许 5% 波动）
    for t, base_cnt in baseline['db_counts'].items():
        cur_cnt = current['db_counts'].get(t, 0)
        if cur_cnt < base_cnt * 0.95:
            print(f"  FAIL: {t} 行数退化 {base_cnt} -> {cur_cnt}")
            passed = False
        else:
            print(f"  OK: {t} {base_cnt} -> {cur_cnt}")
    if passed:
        print("\n✓ HARNESS 通过 — 当前状态优于基线")
    else:
        print("\n✗ HARNESS 失败 — 存在退化，请回滚: git revert HEAD")
    return passed


if __name__ == '__main__':
    cmd = sys.argv[1] if len(sys.argv) > 1 else 'baseline'
    if cmd == 'baseline':
        measure_baseline()
    elif cmd == 'verify':
        ok = verify_against_baseline()
        sys.exit(0 if ok else 1)
    else:
        print(f"Usage: python {sys.argv[0]} [baseline|verify]")

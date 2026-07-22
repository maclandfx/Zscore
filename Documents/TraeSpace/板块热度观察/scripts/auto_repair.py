#!/usr/bin/env python3
"""
数据自修复模块

在 daily_update 或报告生成前运行，自动检查数据健康状态，
对 red/yellow 状态的数据表触发对应的更新步骤修复。

Usage:
    python scripts/auto_repair.py [target_date]
"""

import sys
from pathlib import Path
from datetime import datetime

project_root = Path(__file__).parent.parent.absolute()
sys.path.insert(0, str(project_root / 'src'))

from loguru import logger
from utils import load_config, setup_logger

# 导入 daily_update 的各个步骤函数
sys.path.insert(0, str(project_root / 'scripts'))
from daily_update import (
    step1_update_sw_daily,
    step2_update_ths_daily,
    step3_update_index_daily,
    step3_5_update_moneyflow,
    step3_6_update_turnover,
    step3_7_update_margin,
    step4_update_sector_flow,
    step5_update_zscore,
    step6_update_ffc,
    step7_volatility_update,
)

import sys
from pathlib import Path
# 确保导入src下的包，避免与scripts下的同名脚本冲突
_sys_path_src = str(Path(__file__).parent.parent / 'src')
if _sys_path_src not in sys.path:
    sys.path.insert(0, _sys_path_src)

from morning_report.health_checker import HealthChecker
from zscore_calculator import ZScoreCalculator
from cache_manager import DataCacheManager
import pandas as pd


class DataAutoRepair:
    """数据自修复器"""

    # 数据表 → 修复步骤的映射
    TABLE_REPAIR_MAP = {
        'sw_daily': {
            'repair_func': step1_update_sw_daily,
            'name': '申万行业日线',
        },
        'ths_daily': {
            'repair_func': step2_update_ths_daily,
            'name': '同花顺概念日线',
        },
        'index_daily': {
            'repair_func': step3_update_index_daily,
            'name': '指数日线',
        },
        'moneyflow_daily': {
            'repair_func': step3_5_update_moneyflow,
            'name': '个股资金流向',
        },
        'stock_daily': {
            'repair_func': step3_6_update_turnover,
            'name': '换手率数据',
        },
        'sector_flow_daily': {
            'repair_func': step4_update_sector_flow,
            'name': '板块资金流向',
        },
        'ffc_daily': {
            'repair_func': step6_update_ffc,
            'name': 'FFC四因子',
        },
        # 波动率雷达相关表 → 统一由 step7_volatility_update 修复
        'opt_daily_cache': {
            'repair_func': step7_volatility_update,
            'name': '期权日线',
        },
        'shibor_cache': {
            'repair_func': step7_volatility_update,
            'name': 'Shibor利率',
        },
        'vix_daily_cache': {
            'repair_func': step7_volatility_update,
            'name': 'VIX数据',
        },
        'etf_daily_cache': {
            'repair_func': step7_volatility_update,
            'name': 'ETF现货',
        },
    }

    # Z-Score 维度 → 修复策略
    ZSCORE_REPAIR_MAP = {
        'z_flow': {
            'threshold': 0.50,
            'check_table': 'sector_flow_daily',
            'repair_func': step4_update_sector_flow,
            'name': '资金流维度',
        },
        'z_turnover': {
            'threshold': 0.50,
            'check_table': 'stock_daily',
            'repair_func': step3_6_update_turnover,
            'name': '换手率维度',
        },
        'z_price': {
            'threshold': 0.70,
            'check_table': 'sw_daily',
            'repair_func': step1_update_sw_daily,
            'name': '价格维度',
        },
        'z_vol': {
            'threshold': 0.70,
            'check_table': 'sw_daily',
            'repair_func': step1_update_sw_daily,
            'name': '成交量维度',
        },
        'z_margin': {
            'threshold': 0.50,
            'check_table': 'margin_daily',
            'repair_func': step3_7_update_margin,
            'name': '融资情绪维度',
        },
        'z_composite': {
            'threshold': 0.50,
            'check_table': 'sw_daily',  # 综合维度依赖所有基础数据，触发重算即可
            'repair_func': step5_update_zscore,
            'name': '综合维度',
        },
    }

    def __init__(self):
        self.config = load_config()
        setup_logger(self.config)
        self.health = HealthChecker(self.config)
        self.calculator = ZScoreCalculator(self.config)
        self.cache = DataCacheManager()

    def repair(self, target_date: str = None) -> dict:
        """
        执行自修复，返回修复结果摘要
        """
        if target_date is None:
            target_date = datetime.now().strftime('%Y%m%d')

        logger.info(f"=" * 60)
        logger.info(f"数据自修复开始: target_date={target_date}")
        logger.info(f"=" * 60)

        repair_log = []
        called_funcs = set()  # 避免同一修复函数被多次调用

        # ===== 阶段1: 修复数据新鲜度 =====
        logger.info("\n[阶段1] 检查并修复数据新鲜度...")
        health_result = self.health.check(target_date)

        for item in health_result.get('freshness', []):
            table = item['table']
            status = item['status']
            latest = item['latest_date']

            if status in ('red', 'yellow'):
                repair_info = self.TABLE_REPAIR_MAP.get(table)
                if repair_info:
                    func_id = id(repair_info['repair_func'])
                    if func_id in called_funcs:
                        continue  # 已调用过，跳过
                    called_funcs.add(func_id)
                    logger.warning(
                        f"  {repair_info['name']} 状态异常 ({status}), "
                        f"最新日期={latest}, 触发修复..."
                    )
                    try:
                        success = repair_info['repair_func'](target_date)
                        if success:
                            logger.info(f"  ✓ {repair_info['name']} 修复成功")
                            repair_log.append({
                                'stage': 'freshness',
                                'target': table,
                                'status': 'fixed',
                                'message': f"{repair_info['name']} 修复成功",
                            })
                        else:
                            logger.error(f"  ✗ {repair_info['name']} 修复失败")
                            repair_log.append({
                                'stage': 'freshness',
                                'target': table,
                                'status': 'failed',
                                'message': f"{repair_info['name']} 修复失败",
                            })
                    except Exception as e:
                        logger.error(f"  ✗ {repair_info['name']} 修复异常: {e}")
                        repair_log.append({
                            'stage': 'freshness',
                            'target': table,
                            'status': 'error',
                            'message': str(e),
                        })
                else:
                    logger.warning(f"  {table} 无自动修复方案，跳过")
            else:
                logger.info(f"  {item['table_cn']} 状态正常 ({status})")

        # ===== 阶段2: 修复 Z-Score 质量 =====
        logger.info("\n[阶段2] 检查并修复 Z-Score 质量...")
        zq = health_result.get('zscore_quality', {})

        for dim, strategy in self.ZSCORE_REPAIR_MAP.items():
            if dim not in zq:
                continue

            data = zq[dim]
            rate = data['available_rate']
            threshold = strategy['threshold']

            if rate < threshold:
                logger.warning(
                    f"  {strategy['name']} 可用率过低 ({rate * 100:.1f}% < {threshold * 100:.0f}%), "
                    f"触发修复..."
                )
                try:
                    success = strategy['repair_func'](target_date)
                    if success is True or (success is not None and strategy['repair_func'] is step3_6_update_turnover):
                        # step3_6 返回 DataFrame 或 None
                        logger.info(f"  ✓ {strategy['name']} 修复完成")
                        repair_log.append({
                            'stage': 'zscore',
                            'target': dim,
                            'status': 'fixed',
                            'message': f"{strategy['name']} 修复完成",
                        })
                    else:
                        logger.error(f"  ✗ {strategy['name']} 修复失败")
                        repair_log.append({
                            'stage': 'zscore',
                            'target': dim,
                            'status': 'failed',
                            'message': f"{strategy['name']} 修复失败",
                        })
                except Exception as e:
                    logger.error(f"  ✗ {strategy['name']} 修复异常: {e}")
                    repair_log.append({
                        'stage': 'zscore',
                        'target': dim,
                        'status': 'error',
                        'message': str(e),
                    })
            else:
                logger.info(f"  {strategy['name']} 可用率正常 ({rate * 100:.1f}%)")

        # ===== 阶段3: 重新计算 Z-Score =====
        logger.info("\n[阶段3] 重新计算 Z-Score...")
        try:
            from scheduler import ZScoreScheduler
            zs = ZScoreScheduler()
            zs.run_once()
            logger.info("  ✓ Z-Score 重新计算完成")
            repair_log.append({
                'stage': 'zscore_recalc',
                'target': 'all',
                'status': 'fixed',
                'message': 'Z-Score 重新计算完成',
            })
        except Exception as e:
            logger.error(f"  ✗ Z-Score 重新计算失败: {e}")
            repair_log.append({
                'stage': 'zscore_recalc',
                'target': 'all',
                'status': 'error',
                'message': str(e),
            })

        # ===== 阶段4: 验证修复结果 =====
        logger.info("\n[阶段4] 验证修复结果...")
        health_result2 = self.health.check(target_date)
        all_green = True

        for item in health_result2.get('freshness', []):
            if item['status'] != 'green':
                all_green = False
                logger.warning(
                    f"  {item['table_cn']} 仍为 {item['status']} 状态"
                )

        zq2 = health_result2.get('zscore_quality', {})
        for dim, strategy in self.ZSCORE_REPAIR_MAP.items():
            if dim in zq2:
                rate = zq2[dim]['available_rate']
                if rate < strategy['threshold']:
                    all_green = False
                    logger.warning(
                        f"  {strategy['name']} 仍不足 ({rate * 100:.1f}% < {strategy['threshold'] * 100:.0f}%)"
                    )

        if all_green:
            logger.info("  ✓ 所有数据状态已恢复正常")
        else:
            logger.warning("  ⚠️ 部分数据仍异常，请手动检查")

        # 汇总
        fixed_count = sum(1 for r in repair_log if r['status'] == 'fixed')
        failed_count = sum(1 for r in repair_log if r['status'] in ('failed', 'error'))

        logger.info(f"\n{'=' * 60}")
        logger.info(f"自修复完成: 修复 {fixed_count} 项, 失败 {failed_count} 项")
        logger.info(f"{'=' * 60}")

        # 推送告警通知（如有配置webhook）
        try:
            from alert_manager import AlertManager
            alert_cfg = self.config.get('alert', {})
            am = AlertManager(alert_cfg)
            am.send_auto_repair_alert(fixed_count, failed_count, all_green)
        except Exception:
            pass  # 告警失败不阻塞主流程

        return {
            'target_date': target_date,
            'repair_log': repair_log,
            'fixed_count': fixed_count,
            'failed_count': failed_count,
            'all_green': all_green,
        }


if __name__ == '__main__':
    target_date = sys.argv[1] if len(sys.argv) > 1 else None
    repairer = DataAutoRepair()
    result = repairer.repair(target_date)
    print(f"\n修复结果: {result['fixed_count']} 成功, {result['failed_count']} 失败, 全部正常={result['all_green']}")

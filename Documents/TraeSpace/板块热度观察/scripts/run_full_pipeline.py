#!/usr/bin/env python3
"""
完整数据流水线：daily_update → auto_repair → morning_report → short_signal_push

Usage:
    python scripts/run_full_pipeline.py [target_date]
"""

import sys
from pathlib import Path
from datetime import datetime

project_root = Path(__file__).parent.parent.absolute()
sys.path.insert(0, str(project_root / 'src'))
sys.path.insert(0, str(project_root / 'scripts'))

from loguru import logger
from utils import load_config, setup_logger


def run_pipeline(target_date: str = None):
    """执行完整数据流水线"""
    if target_date is None:
        target_date = datetime.now().strftime('%Y%m%d')

    config = load_config()
    setup_logger(config)

    logger.info("=" * 70)
    logger.info(f"【完整数据流水线】开始: target_date={target_date}")
    logger.info("=" * 70)

    # ===== 阶段1: 数据更新 =====
    logger.info("\n【阶段1/3】执行 daily_update...")
    try:
        from daily_update import (
            step1_update_sw_daily, step2_update_ths_daily,
            step3_update_index_daily, step3_5_update_moneyflow,
            step3_6_update_turnover, step4_update_sector_flow,
            step5_update_zscore, step6_update_ffc,
            step7_volatility_update,
        )

        steps = [
            ('申万行业日线', lambda: step1_update_sw_daily(target_date)),
            ('概念板块日线', lambda: step2_update_ths_daily(target_date)),
            ('市场指数日线', lambda: step3_update_index_daily(target_date)),
            ('个股资金流向', lambda: step3_5_update_moneyflow(target_date)),
            ('换手率数据', lambda: step3_6_update_turnover(target_date)),
            ('板块资金流向', lambda: step4_update_sector_flow(target_date)),
            ('Z-Score计算',  lambda: step5_update_zscore(target_date)),
            ('FFC四因子计算', lambda: step6_update_ffc(target_date)),
            ('波动率雷达',  lambda: step7_volatility_update(target_date)),
        ]

        for name, fn in steps:
            try:
                ok = fn()
                logger.info(f"  {'✓' if ok else '✗'} {name}")
            except Exception as e:
                logger.error(f"  ✗ {name} 异常: {e}")
    except Exception as e:
        logger.error(f"daily_update 执行失败: {e}")

    # ===== 阶段2: 自修复 =====
    logger.info("\n【阶段2/3】执行 auto_repair...")
    try:
        import importlib.util
        repair_script = Path(__file__).parent / 'auto_repair.py'
        spec = importlib.util.spec_from_file_location("auto_repair", repair_script)
        repair_module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(repair_module)
        repairer = repair_module.DataAutoRepair()
        result = repairer.repair(target_date)
        logger.info(f"自修复: {result['fixed_count']} 成功, {result['failed_count']} 失败")
    except Exception as e:
        logger.error(f"自修复执行失败: {e}")

    # ===== 阶段3: 生成报告 =====
    logger.info("\n【阶段3/3】生成 morning_report...")
    try:
        from morning_report import MorningReport
        mr = MorningReport()
        report_path = mr.run(target_date)
        logger.info(f"✓ 报告已生成: {report_path}")
    except Exception as e:
        logger.error(f"报告生成失败: {e}")

    # ===== 阶段4: 短线信号推送 =====
    logger.info("\n【阶段4/4】推送短线ETF信号...")
    try:
        from short_signal.signal_builder import ShortSignalBuilder
        from daily_digest.pusher import TelegramPusher

        ss_cfg = config.get('daily_digest', {}).get('short_signal', {})
        if ss_cfg.get('enabled', True):
            builder = ShortSignalBuilder(str(project_root))
            msg = builder.build()
            if msg:
                tg_cfg = config.get('daily_digest', {}).get('telegram', {})
                pusher = TelegramPusher(
                    bot_token=tg_cfg.get('bot_token', ''),
                    chat_id=tg_cfg.get('chat_id', ''),
                    max_length=config.get('daily_digest', {}).get('max_message_length', 4000),
                    retry_count=config.get('daily_digest', {}).get('retry_count', 3),
                    retry_interval=config.get('daily_digest', {}).get('retry_interval', 10),
                )
                pusher.send(msg)
                logger.info("✓ 短线信号推送成功")
            else:
                logger.info("✓ 无信号，跳过推送")
        else:
            logger.info("✓ 短线信号推送已禁用 (short_signal.enabled=false)")
    except Exception as e:
        logger.error(f"短线信号推送失败（不影响数据更新）: {e}")

    logger.info("\n" + "=" * 70)
    logger.info(f"【完整数据流水线】完成")
    logger.info("=" * 70)


if __name__ == '__main__':
    target_date = sys.argv[1] if len(sys.argv) > 1 else None
    run_pipeline(target_date)

"""
主更新脚本
用于手动执行或被Windows任务计划程序调用
"""

import sys
import os
from pathlib import Path
from datetime import datetime

# 确保工作目录正确
os.chdir(Path(__file__).parent.parent)

# 添加src目录到路径
sys.path.insert(0, str(Path(__file__).parent.parent / 'src'))

from utils import setup_logger, load_config
from scheduler import ZScoreScheduler


def main():
    """
    主更新流程
    """
    # 设置日志
    config = load_config()
    logger = setup_logger(config)
    
    logger.info("=" * 60)
    logger.info(f"板块Z-Score数据更新开始 - {datetime.now()}")
    logger.info("=" * 60)
    
    try:
        # 创建调度器实例
        scheduler = ZScoreScheduler()
        
        # 执行更新
        success = scheduler.run_once()
        
        if success:
            logger.info("✓ 数据更新成功!")
        else:
            logger.error("✗ 数据更新失败!")
            return 1
        
    except Exception as e:
        logger.error(f"执行异常: {e}")
        return 1
    
    logger.info("=" * 60)
    logger.info(f"板块Z-Score数据更新完成 - {datetime.now()}")
    logger.info("=" * 60)
    
    return 0


if __name__ == '__main__':
    exit_code = main()
    sys.exit(exit_code)
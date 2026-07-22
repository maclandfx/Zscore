#!/usr/bin/env python3
"""
每日早盘报告主脚本

Usage:
    python scripts/morning_report.py [TARGET_DATE]

Example:
    python scripts/morning_report.py          # 使用最近交易日
    python scripts/morning_report.py 20260708 # 指定日期
"""

import sys
from pathlib import Path
from datetime import datetime

# 添加src到路径
project_root = Path(__file__).parent.parent.absolute()
src_path = project_root / 'src'
if str(src_path) not in sys.path:
    sys.path.insert(0, str(src_path))

from morning_report import MorningReport
from utils import setup_logger, load_config


def main():
    config = load_config()
    setup_logger(config)

    target_date = sys.argv[1] if len(sys.argv) > 1 else None

    report = MorningReport(output_dir=project_root / 'output' / 'reports')
    path = report.run(target_date=target_date)

    print(f"\n✅ 报告生成完成: {path}")
    return 0


if __name__ == '__main__':
    sys.exit(main())

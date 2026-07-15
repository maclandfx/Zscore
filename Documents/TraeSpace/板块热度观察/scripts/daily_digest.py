"""每日波动率早报 Telegram 推送入口 — 由Windows任务计划08:00触发"""
import sys
import traceback
from pathlib import Path
from datetime import datetime

project_root = Path(__file__).parent.parent.absolute()
sys.path.insert(0, str(project_root))
sys.path.insert(0, str(project_root / 'src'))

# 在 logger 初始化之前捕获所有导入错误，写入文件确保可见
try:
    from loguru import logger
    from src.daily_digest.digest_builder import DigestBuilder
    from src.daily_digest.pusher import TelegramPusher
except Exception:
    _err_log = project_root / 'logs' / 'digest_import_error.log'
    _err_log.parent.mkdir(parents=True, exist_ok=True)
    with open(_err_log, 'a', encoding='utf-8') as f:
        f.write(f"[{datetime.now()}] IMPORT FAILED:\n")
        f.write(traceback.format_exc())
        f.write(f"\nsys.path[:3]={sys.path[:3]}\n")
        f.write(f"sys.executable={sys.executable}\n\n")
    sys.exit(2)

logger.remove()
logger.add(sys.stdout, level="INFO")
# 同时写入文件，确保任务计划环境也有日志
_log_file = project_root / 'logs' / 'scheduler.log'
logger.add(str(_log_file), level="INFO", encoding='utf-8')


def load_config():
    import yaml
    config_path = project_root / 'config' / 'config.yaml'
    with open(config_path, 'r', encoding='utf-8') as f:
        return yaml.safe_load(f)


def main():
    config = load_config()
    dc = config.get('daily_digest', {})

    if not dc.get('enabled', False):
        logger.info("每日早报推送已禁用 (daily_digest.enabled=false)")
        return 0

    # 1. 组装报告
    logger.info("开始组装每日波动率早报...")
    builder = DigestBuilder(project_root=str(project_root))
    if not builder.load_data():
        logger.error("数据加载失败，跳过推送")
        return 1

    digest_text = builder.build_full_digest()
    logger.info(f"报告组装完成，长度: {len(digest_text)} 字符")
    print("--- 报告预览 ---")
    print(digest_text)
    print("--- 预览结束 ---")

    # 2. 推送
    tg_config = dc.get('telegram', {})
    pusher = TelegramPusher(
        bot_token=tg_config.get('bot_token', ''),
        chat_id=tg_config.get('chat_id', ''),
        enabled=True,
        max_length=dc.get('max_message_length', 4000),
        retry_count=dc.get('retry_count', 3),
        retry_interval=dc.get('retry_interval', 10),
    )

    if pusher.send(digest_text):
        logger.info("Telegram推送成功")
        return 0
    else:
        logger.error("Telegram推送失败（请检查chat_id是否已配置）")
        return 1


if __name__ == '__main__':
    sys.exit(main())
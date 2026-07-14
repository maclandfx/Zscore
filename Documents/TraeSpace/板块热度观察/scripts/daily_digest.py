"""每日波动率早报 Telegram 推送入口 — 由Windows任务计划08:00触发"""
import sys
from pathlib import Path

project_root = Path(__file__).parent.parent.absolute()
sys.path.insert(0, str(project_root))
sys.path.insert(0, str(project_root / 'src'))

from loguru import logger
from src.daily_digest.digest_builder import DigestBuilder
from src.daily_digest.pusher import TelegramPusher

logger.remove()
logger.add(sys.stdout, level="INFO")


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

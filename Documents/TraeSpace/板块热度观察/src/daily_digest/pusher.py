"""Telegram Bot 推送模块 — 纯 requests HTTP API，无第三方依赖"""
import re
import time
from loguru import logger
import requests


def _escape_markdown_v1(text: str) -> str:
    """转义Telegram Markdown V1特殊字符: _ * [ ` """
    return re.sub(r'([_*\[`])', r'\\\1', text)


class TelegramPusher:
    def __init__(
        self,
        bot_token: str = "",
        chat_id: str = "",
        enabled: bool = True,
        max_length: int = 4000,
        retry_count: int = 3,
        retry_interval: int = 10,
    ):
        self.bot_token = bot_token
        self.chat_id = chat_id
        self.enabled = enabled
        self.max_length = max_length
        self.retry_count = retry_count
        self.retry_interval = retry_interval
        self._api_base = f"https://api.telegram.org/bot{bot_token}/sendMessage"

    def send(self, markdown_text: str) -> bool:
        if not self.enabled or not self.bot_token or not self.chat_id:
            logger.warning("Telegram推送未启用或缺少配置")
            return False

        chunks = self._split_message(markdown_text)
        for i, chunk in enumerate(chunks):
            success = self._send_with_retry(chunk)
            if not success:
                logger.error(f"Telegram推送失败 (chunk {i+1}/{len(chunks)})")
                return False
            if len(chunks) > 1:
                time.sleep(1)
        return True

    def _split_message(self, text: str) -> list:
        if len(text) <= self.max_length:
            return [text]
        chunks = []
        while text:
            cut = min(self.max_length, len(text))
            chunks.append(text[:cut])
            text = text[cut:]
        return chunks

    def _send_with_retry(self, text: str) -> bool:
        escaped = _escape_markdown_v1(text)
        for attempt in range(self.retry_count):
            try:
                resp = requests.post(
                    self._api_base,
                    json={"chat_id": self.chat_id, "text": escaped, "parse_mode": "Markdown"},
                    timeout=15,
                )
                if resp.status_code == 200 and resp.json().get("ok"):
                    return True
                logger.warning(f"Telegram API返回异常: status={resp.status_code}, body={resp.text[:200]}")
            except Exception as e:
                logger.warning(f"Telegram推送第{attempt+1}次失败: {e}")
            if attempt < self.retry_count - 1:
                time.sleep(self.retry_interval)
        return False

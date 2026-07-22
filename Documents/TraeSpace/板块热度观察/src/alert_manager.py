"""
告警推送模块

支持企业微信Webhook机器人推送。
使用方式:
    from alert_manager import AlertManager
    am = AlertManager(config)
    am.send_alert('标题', '内容', level='error')

Config 配置 (config.yaml):
    alert:
      webhook_key: "xxxx-xxxx-xxxx"  # 企业微信机器人key
      min_level: "warning"            # 最小推送级别: info/warning/error
"""

from datetime import datetime
from typing import Optional
from loguru import logger


class AlertManager:
    """告警管理器"""

    # 级别优先级
    LEVEL_PRIORITY = {
        'info': 0,
        'warning': 1,
        'error': 2,
        'critical': 3,
    }

    def __init__(self, config: dict = None):
        cfg = config or {}
        self.webhook_key = cfg.get('webhook_key', '')
        self.min_level = cfg.get('min_level', 'warning')
        self.enabled = bool(self.webhook_key)
        self._webhook_url = (
            f'https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key={self.webhook_key}'
            if self.webhook_key else None
        )

    def _should_send(self, level: str) -> bool:
        """根据级别过滤判断是否应发送"""
        return self.LEVEL_PRIORITY.get(level, 0) >= self.LEVEL_PRIORITY.get(self.min_level, 1)

    def send_alert(self, title: str, content: str, level: str = 'warning') -> bool:
        """发送通用告警

        Args:
            title: 告警标题
            content: 告警内容
            level: 告警级别 (info/warning/error/critical)

        Returns:
            True: 发送成功（或无需发送）
            False: 发送失败
        """
        if not self.enabled:
            return False
        if not self._should_send(level):
            return False

        # 构建企业微信markdown消息
        level_emoji = {
            'info': 'ℹ️',
            'warning': '⚠️',
            'error': '❌',
            'critical': '🚨',
        }.get(level, '⚠️')

        markdown = (
            f"## {level_emoji} {title}\n"
            f"> **级别**: {level.upper()}\n"
            f"> **时间**: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n\n"
            f"{content}"
        )

        return self._send_webhook(markdown)

    def _send_webhook(self, markdown_content: str) -> bool:
        """底层Webhook发送"""
        try:
            import requests
            payload = {
                'msgtype': 'markdown',
                'markdown': {'content': markdown_content},
            }
            resp = requests.post(
                self._webhook_url,
                json=payload,
                timeout=10,
            )
            resp.raise_for_status()
            data = resp.json()
            if data.get('errcode') == 0:
                logger.info(f"告警推送成功")
                return True
            else:
                logger.warning(f"企业微信返回错误: {data}")
                return False
        except Exception as e:
            logger.warning(f"告警推送失败: {e}")
            return False

    def send_auto_repair_alert(self, fixed_count: int, failed_count: int,
                                all_green: bool) -> bool:
        """发送自修复结果告警"""
        status = '✅ 全部正常' if all_green else '⚠️ 部分异常'
        content = (
            f"**修复成功**: {fixed_count} 项\n"
            f"**修复失败**: {failed_count} 项\n"
            f"**整体状态**: {status}"
        )
        level = 'info' if all_green and failed_count == 0 else 'error'
        return self.send_alert('数据自修复结果', content, level=level)

    def send_health_alert(self, health_result: dict) -> bool:
        """发送健康检查告警（只推送异常项）"""
        freshness = health_result.get('freshness', [])
        red_items = [i for i in freshness if i.get('status') == 'red']
        yellow_items = [i for i in freshness if i.get('status') == 'yellow']

        if not red_items and not yellow_items:
            return True  # 全部正常，不推送

        lines = []
        for item in red_items:
            lines.append(
                f"> 🔴 **{item['table']}**: 最新日期 {item.get('latest_date', 'N/A')}"
            )
        for item in yellow_items:
            lines.append(
                f"> 🟡 **{item['table']}**: 最新日期 {item.get('latest_date', 'N/A')}"
            )

        content = '\n'.join(lines)
        level = 'error' if red_items else 'warning'
        return self.send_alert('数据健康检查异常', content, level=level)

"""
告警推送模块测试
"""
import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

import pytest
from unittest.mock import patch, MagicMock


class TestAlertManager:
    """AlertManager 单元测试"""

    def _create(self, config=None):
        from alert_manager import AlertManager
        return AlertManager(config)

    def test_no_webhook_key_disabled(self):
        """无webhook_key时告警器为禁用状态"""
        am = self._create(config={})
        assert am.enabled is False
        # 发送不应报错，直接返回False
        assert am.send_alert('测试', '内容') is False

    def test_with_webhook_key_enabled(self):
        """有webhook_key时告警器为启用状态"""
        am = self._create(config={'webhook_key': 'test_key_123'})
        assert am.enabled is True

    def test_send_alert_success(self):
        """成功调用Webhook发送告警"""
        am = self._create(config={'webhook_key': 'test_key_123'})
        with patch('requests.post') as mock_post:
            mock_post.return_value.status_code = 200
            mock_post.return_value.json.return_value = {'errcode': 0}
            result = am.send_alert('数据异常', '申万日线更新失败', level='error')
        assert result is True
        mock_post.assert_called_once()
        args, kwargs = mock_post.call_args
        assert 'test_key_123' in args[0]
        assert kwargs['json']['msgtype'] == 'markdown'
        assert '数据异常' in kwargs['json']['markdown']['content']

    def test_send_alert_http_error(self):
        """HTTP请求失败时返回False"""
        am = self._create(config={'webhook_key': 'test_key_123'})
        with patch('requests.post') as mock_post:
            mock_post.side_effect = Exception('Connection timeout')
            result = am.send_alert('测试', '内容')
        assert result is False

    def test_send_alert_wechat_error_response(self):
        """企业微信返回错误码时返回False"""
        am = self._create(config={'webhook_key': 'test_key_123'})
        with patch('requests.post') as mock_post:
            mock_post.return_value.status_code = 200
            mock_post.return_value.json.return_value = {'errcode': 40001, 'errmsg': 'invalid credential'}
            result = am.send_alert('测试', '内容')
        assert result is False

    def test_level_filters(self):
        """根据告警级别过滤发送"""
        am = self._create(config={
            'webhook_key': 'test_key_123',
            'min_level': 'error',  # 只发送error及以上
        })
        with patch('requests.post') as mock_post:
            mock_post.return_value.status_code = 200
            mock_post.return_value.json.return_value = {'errcode': 0}
            # warning级别不应发送
            assert am.send_alert('测试', '内容', level='warning') is False
            mock_post.assert_not_called()
            # error级别应发送
            assert am.send_alert('测试', '内容', level='error') is True
            mock_post.assert_called_once()

    def test_auto_repair_alert_format(self):
        """auto_repair场景下的告警格式"""
        am = self._create(config={'webhook_key': 'test_key_123'})
        with patch('requests.post') as mock_post:
            mock_post.return_value.status_code = 200
            mock_post.return_value.json.return_value = {'errcode': 0}
            result = am.send_auto_repair_alert(
                fixed_count=3, failed_count=2, all_green=False
            )
        assert result is True
        args, kwargs = mock_post.call_args
        content = kwargs['json']['markdown']['content']
        assert '自修复结果' in content
        assert '3' in content  # fixed_count
        assert '2' in content  # failed_count

    def test_health_check_alert_format(self):
        """health_check场景下的告警格式"""
        am = self._create(config={'webhook_key': 'test_key_123'})
        with patch('requests.post') as mock_post:
            mock_post.return_value.status_code = 200
            mock_post.return_value.json.return_value = {'errcode': 0}
            health_result = {
                'freshness': [
                    {'table': 'sw_daily', 'status': 'red', 'latest_date': '20240101'},
                    {'table': 'index_daily', 'status': 'green', 'latest_date': '20240110'},
                ]
            }
            result = am.send_health_alert(health_result)
        assert result is True
        args, kwargs = mock_post.call_args
        content = kwargs['json']['markdown']['content']
        assert '数据健康检查' in content
        assert 'sw_daily' in content
        assert '🔴' in content  # red 状态用 🔴 表示

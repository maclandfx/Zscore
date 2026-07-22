"""
daily_update 步骤重试机制测试
"""
import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'scripts'))

import pytest
from unittest.mock import MagicMock, patch
from datetime import datetime, timedelta


class TestRetryMechanism:
    """测试 run_step_with_retry 通用重试函数"""

    def _get_func(self):
        from daily_update import run_step_with_retry
        return run_step_with_retry

    def test_success_on_first_attempt(self):
        """第一次执行成功，不触发重试"""
        fn = MagicMock(return_value=True)
        result = self._get_func()(fn, name='test_step', max_retries=3, retry_interval=0)
        assert result is True
        assert fn.call_count == 1

    def test_retry_on_failure_then_success(self):
        """失败2次后成功，触发2次重试"""
        fn = MagicMock(side_effect=[False, False, True])
        result = self._get_func()(fn, name='test_step', max_retries=3, retry_interval=0)
        assert result is True
        assert fn.call_count == 3

    def test_exhaust_retries_and_fail(self):
        """重试耗尽仍失败，返回False"""
        fn = MagicMock(return_value=False)
        result = self._get_func()(fn, name='test_step', max_retries=2, retry_interval=0)
        assert result is False
        assert fn.call_count == 3  # 初始1次 + 重试2次 = 3次

    def test_retry_on_exception_then_success(self):
        """异常2次后成功"""
        fn = MagicMock(side_effect=[ValueError('boom'), RuntimeError('ouch'), True])
        result = self._get_func()(fn, name='test_step', max_retries=3, retry_interval=0)
        assert result is True
        assert fn.call_count == 3

    def test_exhaust_retries_on_exception(self):
        """重试耗尽仍异常，返回False"""
        fn = MagicMock(side_effect=ValueError('always fail'))
        result = self._get_func()(fn, name='test_step', max_retries=2, retry_interval=0)
        assert result is False
        assert fn.call_count == 3  # 初始1次 + 重试2次 = 3次

    def test_zero_retries_no_retry(self):
        """max_retries=0 时不重试"""
        fn = MagicMock(return_value=False)
        result = self._get_func()(fn, name='test_step', max_retries=0, retry_interval=0)
        assert result is False
        assert fn.call_count == 1

    def test_retry_interval_wait(self):
        """重试间隔实际生效"""
        fn = MagicMock(side_effect=[False, True])
        start = datetime.now()
        result = self._get_func()(fn, name='test_step', max_retries=2, retry_interval=0.05)
        elapsed = (datetime.now() - start).total_seconds()
        assert result is True
        assert elapsed >= 0.04  # 至少等待了约50ms

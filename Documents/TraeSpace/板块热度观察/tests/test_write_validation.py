"""
写入数据完整性校验测试
"""
import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'scripts'))

import pytest
from unittest.mock import MagicMock


class TestWriteValidation:
    """测试 validate_write_result 校验函数"""

    def _get_func(self):
        from daily_update import validate_write_result
        return validate_write_result

    def test_match_returns_true(self):
        """写入行数与预期一致，返回True"""
        fn = self._get_func()
        assert fn(table='sw_daily', expected=100, actual=100) is True

    def test_mismatch_returns_false(self):
        """写入行数与预期不一致（超出容差），返回False"""
        fn = self._get_func()
        assert fn(table='sw_daily', expected=100, actual=90) is False

    def test_zero_expected_is_ok(self):
        """预期为0时（空DataFrame），实际也为0，返回True"""
        fn = self._get_func()
        assert fn(table='sw_daily', expected=0, actual=0) is True

    def test_tolerance_allows_small_diff(self):
        """允许5%容差范围内的小差异"""
        fn = self._get_func()
        # 100条预期，实际97条（3%差异，在5%容差内）
        assert fn(table='sw_daily', expected=100, actual=97) is True
        # 100条预期，实际94条（6%差异，超出容差）
        assert fn(table='sw_daily', expected=100, actual=94) is False

    def test_none_actual_treated_as_zero(self):
        """actual为None时视为0"""
        fn = self._get_func()
        assert fn(table='sw_daily', expected=0, actual=None) is True
        assert fn(table='sw_daily', expected=100, actual=None) is False

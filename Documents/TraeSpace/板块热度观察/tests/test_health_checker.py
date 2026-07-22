import pytest
from morning_report.health_checker import HealthChecker


class TestHealthChecker:
    def test_check_returns_dict(self):
        hc = HealthChecker()
        result = hc.check('20260708')
        assert isinstance(result, dict)
        assert 'freshness' in result
        assert 'zscore_quality' in result
        assert 'anomalies' in result

    def test_freshness_status_green(self):
        hc = HealthChecker()
        status = hc._judge_freshness('20260708', '20260708')
        assert status == 'green'

    def test_freshness_status_yellow(self):
        hc = HealthChecker()
        status = hc._judge_freshness('20260707', '20260708')
        assert status == 'yellow'

    def test_freshness_status_red(self):
        hc = HealthChecker()
        status = hc._judge_freshness('20260701', '20260708')
        assert status == 'red'

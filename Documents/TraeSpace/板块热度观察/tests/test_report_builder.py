import pytest
from pathlib import Path
from morning_report.report_builder import ReportBuilder


class TestReportBuilder:
    def test_build_returns_path(self):
        rb = ReportBuilder()
        path = rb.build(
            {'freshness': [], 'anomalies': [], 'overall_status': 'healthy', 'target_date': '20260708'},
            {'has_data': False},
            {'has_data': False},
            {'matrix': None},
            [],
            '20260708'
        )
        assert isinstance(path, (str, Path))

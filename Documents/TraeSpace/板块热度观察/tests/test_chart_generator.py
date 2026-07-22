import pytest
from pathlib import Path
from morning_report.chart_generator import ChartGenerator


class TestChartGenerator:
    def test_generate_returns_list(self):
        cg = ChartGenerator()
        paths = cg.generate({'has_data': False}, {'has_data': False}, '20260708')
        assert isinstance(paths, list)

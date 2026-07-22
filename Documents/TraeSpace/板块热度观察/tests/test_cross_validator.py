import pytest
from morning_report.cross_validator import CrossValidator


class TestCrossValidator:
    def test_validate_returns_dict(self):
        cv = CrossValidator()
        result = cv.validate()
        assert isinstance(result, dict)
        assert 'northbound' in result
        assert 'margin' in result
        assert 'limit_up' in result

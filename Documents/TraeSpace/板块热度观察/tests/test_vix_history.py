import pytest
from unittest.mock import patch
import pandas as pd
from src.volatility_radar.data_fetcher import fetch_vix_history_yfinance


def test_fetch_vix_history_returns_dataframe():
    mock_series = pd.Series(
        [15.0, 15.2, 14.8],
        index=pd.to_datetime(['2026-07-08', '2026-07-09', '2026-07-10'])
    )
    mock_df = pd.DataFrame({'Close': mock_series})
    with patch('yfinance.download', return_value=mock_df) as mock_dl:
        result = fetch_vix_history_yfinance('2026-07-08', '2026-07-10')
    assert isinstance(result, pd.DataFrame)
    assert list(result.columns) == ['trade_date', 'symbol', 'value']
    assert len(result) == 6


def test_fetch_vix_history_empty():
    with patch('yfinance.download', return_value=pd.DataFrame()) as mock_dl:
        result = fetch_vix_history_yfinance('2023-01-01', '2023-01-31')
    assert result.empty

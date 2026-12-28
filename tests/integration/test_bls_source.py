"""Opt-in, read-only check of the public BLS API for its primary series."""

from __future__ import annotations

import os
from datetime import UTC, datetime

import pytest

from marketresearch.sources.bls import BLS_FRED_SERIES, BlsSource


@pytest.mark.integration
def test_live_bls_returns_the_primary_cpi_employment_and_unemployment_series() -> None:
    if os.getenv("MARKETRESEARCH_RUN_BLS_INTEGRATION") != "1":
        pytest.skip("set MARKETRESEARCH_RUN_BLS_INTEGRATION=1 to query the public BLS API")

    current_year = datetime.now(UTC).year
    observations = BlsSource().fetch_series(
        start_year=current_year - 1,
        end_year=current_year,
    )
    assert {item.series_id for item in observations} == set(BLS_FRED_SERIES)
    assert all(any(item.value is not None for item in observations if item.series_id == series_id)
               for series_id in BLS_FRED_SERIES)

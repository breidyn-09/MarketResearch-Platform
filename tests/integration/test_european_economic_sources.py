"""Opt-in live ECB and Eurostat API checks; no database writes are performed."""

from __future__ import annotations

import os

import pytest

from marketresearch.sources.base import HttpClient
from marketresearch.sources.ecb import ECB_POLICY_RATES, EcbSource
from marketresearch.sources.eurostat import EurostatSource


@pytest.mark.integration
def test_live_ecb_and_eurostat_series_are_available() -> None:
    """Read real official series and validate current response contracts."""
    if os.getenv("MARKETRESEARCH_RUN_EUROPE_INTEGRATION") != "1":
        pytest.skip(
            "Set MARKETRESEARCH_RUN_EUROPE_INTEGRATION=1 for live ECB and Eurostat API checks."
        )

    http = HttpClient(min_interval_seconds=1.0)
    ecb_datasets = EcbSource(http=http).fetch_policy_rates()
    assert tuple(dataset.series_key.removeprefix("FM.") for dataset in ecb_datasets) == tuple(
        key for key, _indicator in ECB_POLICY_RATES
    )
    for dataset in ecb_datasets:
        assert dataset.observations
        assert any(item.value is not None for item in dataset.observations)

    eurostat_dataset = EurostatSource(http=http).fetch_hicp_annual_inflation()
    assert eurostat_dataset.dataset_code == "prc_hicp_minr"
    assert eurostat_dataset.observations
    assert any(item.value is not None for item in eurostat_dataset.observations)

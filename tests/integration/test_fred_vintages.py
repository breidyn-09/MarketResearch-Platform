"""Opt-in FRED + SQL Server check using real provider vintage rows; rows roll back."""

from __future__ import annotations

import os
from collections import defaultdict
from datetime import UTC, date, datetime, time
from decimal import Decimal

import pyodbc
import pytest

from marketresearch.config.settings import load_settings
from marketresearch.db.connection import open_connection
from marketresearch.db.migrate import migrate_database
from marketresearch.db.repositories.economic import EconomicRepository
from marketresearch.ingest.economic_fred import (
    FRED_SOURCE_NAME,
    EconomicFredIngestor,
    FredSeriesDataset,
)
from marketresearch.sources.fred import FredObservation, FredSource


def _end_of_utc_day(value: date) -> datetime:
    return datetime.combine(value, time(23, 59, 59, 999000), tzinfo=UTC)


def _find_changed_vintages(
    observations: tuple[FredObservation, ...],
) -> tuple[date, FredObservation, FredObservation] | None:
    by_period: dict[date, list[FredObservation]] = defaultdict(list)
    for observation in observations:
        if observation.value is not None:
            by_period[observation.reference_period].append(observation)
    for period, versions in sorted(by_period.items()):
        versions.sort(key=lambda item: item.realtime_start)
        for earlier_index, earlier in enumerate(versions):
            for later in versions[earlier_index + 1 :]:
                if earlier.value != later.value:
                    return period, earlier, later
    return None


@pytest.mark.integration
def test_real_fred_vintage_changes_with_sql_as_of_cutoff() -> None:
    """Show the repository returns each actual UNRATE vintage at its known time."""
    if os.getenv("MARKETRESEARCH_RUN_FRED_INTEGRATION") != "1":
        pytest.skip("Set MARKETRESEARCH_RUN_FRED_INTEGRATION=1 for FRED + SQL integration.")
    settings = load_settings()
    if settings.fred_api_key is None:
        pytest.skip("Configure FRED_API_KEY in .env before the real FRED integration test.")

    provider = FredSource(settings.fred_api_key)
    metadata = provider.fetch_series_metadata("UNRATE")
    observations = provider.fetch_observations("UNRATE")
    changed = _find_changed_vintages(observations)
    if changed is None:
        pytest.skip("FRED returned no changed UNRATE vintage to compare.")
    period, earlier, later = changed
    assert earlier.value is not None and later.value is not None
    assert earlier.value != later.value

    migrate_database(settings)
    connection: pyodbc.Connection = open_connection(settings)
    try:
        cursor = connection.cursor()
        try:
            cursor.execute("SELECT SourceId FROM dbo.Sources WHERE Name = ?", FRED_SOURCE_NAME)
            source_row = cursor.fetchone()
        finally:
            cursor.close()
        assert source_row is not None, "Run `marketresearch seed` before the FRED integration test."

        repository = EconomicRepository(connection)
        summary = EconomicFredIngestor(
            repository,
            source_id=int(str(source_row[0])),
        ).ingest([FredSeriesDataset(metadata, (earlier, later))])
        assert summary.series[0].observations_inserted + summary.series[0].duplicates == 2

        series_row = connection.cursor()
        try:
            series_row.execute(
                "SELECT SeriesId FROM dbo.EconomicSeries "
                "WHERE SourceId = ? AND ProviderSeriesCode = ?",
                source_row[0],
                "UNRATE",
            )
            series_id_row = series_row.fetchone()
        finally:
            series_row.close()
        assert series_id_row is not None
        series_id = int(str(series_id_row[0]))

        older_as_of = _end_of_utc_day(earlier.realtime_start)
        newer_as_of = _end_of_utc_day(later.realtime_start)
        older_rows = repository.list_observations(series_id, as_of=older_as_of)
        newer_rows = repository.list_observations(series_id, as_of=newer_as_of)
        older_value = next(
            row.value_numeric for row in older_rows if row.reference_period == period
        )
        newer_value = next(
            row.value_numeric for row in newer_rows if row.reference_period == period
        )

        assert older_value == Decimal(earlier.value)
        assert newer_value == Decimal(later.value)
    finally:
        connection.rollback()
        connection.close()

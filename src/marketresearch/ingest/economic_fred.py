"""Fetch and persist FRED economic observations with ALFRED vintage availability."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Protocol

from marketresearch.config.settings import Settings
from marketresearch.db.connection import transaction
from marketresearch.db.migrate import migrate_database
from marketresearch.db.repositories.economic import EconomicRepository
from marketresearch.db.repositories.records import EconomicObservationInput, EconomicSeriesInput
from marketresearch.sources.fred import FredObservation, FredSeriesMetadata, FredSource

FRED_SERIES_IDS: tuple[str, ...] = ("CPIAUCSL", "UNRATE", "PAYEMS", "FEDFUNDS", "GDPC1")
FRED_SOURCE_NAME = "FRED / ALFRED"
_UTC_DAY_END = time(hour=23, minute=59, second=59, microsecond=999_000)
_LAST_API_DATE = date.max


@dataclass(frozen=True, slots=True)
class FredSeriesDataset:
    """One provider series downloaded before opening the SQL transaction."""

    metadata: FredSeriesMetadata
    observations: tuple[FredObservation, ...]


@dataclass(frozen=True, slots=True)
class FredSeriesIngestSummary:
    """Insert and replay counts for one FRED series."""

    series_id: str
    observations_received: int
    observations_inserted: int
    duplicates: int
    missing_values_skipped: int


@dataclass(frozen=True, slots=True)
class FredIngestSummary:
    """Aggregate insert and replay counts for a FRED ingestion run."""

    series: tuple[FredSeriesIngestSummary, ...]

    @property
    def observations_inserted(self) -> int:
        return sum(item.observations_inserted for item in self.series)

    @property
    def duplicates(self) -> int:
        return sum(item.duplicates for item in self.series)

    @property
    def missing_values_skipped(self) -> int:
        return sum(item.missing_values_skipped for item in self.series)


class FredProvider(Protocol):
    """Read the FRED data required by the economic ingestion job."""

    def fetch_series_metadata(self, series_id: str) -> FredSeriesMetadata: ...

    def fetch_observations(self, series_id: str) -> tuple[FredObservation, ...]: ...


class EconomicObservationWriter(Protocol):
    """Persistence methods used by the FRED normalizer."""

    def ensure_series(self, series: EconomicSeriesInput) -> int: ...

    def add_observation(self, observation: EconomicObservationInput) -> int | None: ...


class EconomicFredIngestor:
    """Map provider vintages to the repository's availability-time contract."""

    def __init__(self, repository: EconomicObservationWriter, *, source_id: int) -> None:
        self.repository = repository
        self.source_id = source_id

    def ingest(self, datasets: Sequence[FredSeriesDataset]) -> FredIngestSummary:
        """Store real provider rows with a conservative, replay-safe UTC cutoff."""
        results: list[FredSeriesIngestSummary] = []
        for dataset in datasets:
            metadata = dataset.metadata
            series_id = self.repository.ensure_series(
                EconomicSeriesInput(
                    source_id=self.source_id,
                    provider_series_code=metadata.series_id,
                    indicator=metadata.title,
                    country="US",
                    unit=metadata.units,
                    frequency=metadata.frequency,
                )
            )
            inserted = duplicates = missing = 0
            for item in dataset.observations:
                if item.value is None:
                    missing += 1
                    continue
                known_time = _end_of_utc_day(item.realtime_start)
                superseded_time = _superseded_at(item.realtime_end)
                observation = EconomicObservationInput(
                    series_id=series_id,
                    reference_period=item.reference_period,
                    value_numeric=item.value,
                    known_time_utc=known_time,
                    superseded_time_utc=superseded_time,
                    raw_data_json=item.raw_data_json,
                )
                if self.repository.add_observation(observation) is None:
                    duplicates += 1
                else:
                    inserted += 1
            results.append(
                FredSeriesIngestSummary(
                    series_id=metadata.series_id,
                    observations_received=len(dataset.observations),
                    observations_inserted=inserted,
                    duplicates=duplicates,
                    missing_values_skipped=missing,
                )
            )
        return FredIngestSummary(series=tuple(results))


def _end_of_utc_day(value: date) -> datetime:
    """Place date-only FRED availability at UTC day end to avoid intraday lookahead."""
    return datetime.combine(value, _UTC_DAY_END, tzinfo=UTC)


def _superseded_at(realtime_end: date) -> datetime | None:
    """Convert FRED's inclusive real-time end date to a conservative next-day cutoff."""
    if realtime_end >= _LAST_API_DATE:
        return None
    try:
        first_day_after_vintage = realtime_end + timedelta(days=1)
    except OverflowError:
        return None
    return _end_of_utc_day(first_day_after_vintage)


def _download_series(provider: FredProvider) -> tuple[FredSeriesDataset, ...]:
    """Download the full vintage history for the configured macro series."""
    return tuple(
        FredSeriesDataset(
            metadata=provider.fetch_series_metadata(series_id),
            observations=provider.fetch_observations(series_id),
        )
        for series_id in FRED_SERIES_IDS
    )


def ingest_fred_database(settings: Settings) -> FredIngestSummary:
    """Fetch the five US macro series and store them in the configured SQL database."""
    if settings.fred_api_key is None:
        raise ValueError("FRED_API_KEY is required; configure the free key in the local .env file")
    if not settings.fred_api_key.get_secret_value().strip():
        raise ValueError("FRED_API_KEY is required; configure the free key in the local .env file")

    provider = FredSource(settings.fred_api_key)
    datasets = _download_series(provider)
    migrate_database(settings)
    with transaction(settings) as connection:
        cursor = connection.cursor()
        try:
            cursor.execute("SELECT SourceId FROM dbo.Sources WHERE Name = ?", FRED_SOURCE_NAME)
            source_row = cursor.fetchone()
        finally:
            cursor.close()
        if source_row is None:
            raise ValueError("FRED / ALFRED source is not seeded; run `marketresearch seed` first")
        summary = EconomicFredIngestor(
            EconomicRepository(connection),
            source_id=int(str(source_row[0])),
        ).ingest(datasets)
        cursor = connection.cursor()
        try:
            cursor.execute("UPDATE dbo.Sources SET IsActive = 1 WHERE SourceId = ?", source_row[0])
        finally:
            cursor.close()
    return summary

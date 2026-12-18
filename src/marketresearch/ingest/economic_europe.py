"""Fetch and persist ECB policy rates and Eurostat euro area HICP inflation."""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from decimal import Decimal
from typing import Literal, Protocol

from marketresearch.config.settings import Settings
from marketresearch.db.connection import transaction
from marketresearch.db.migrate import migrate_database
from marketresearch.db.repositories.economic import EconomicRepository
from marketresearch.db.repositories.records import (
    EconomicObservation,
    EconomicObservationInput,
    EconomicSeriesInput,
)
from marketresearch.sources.base import HttpClient
from marketresearch.sources.ecb import ECB_POLICY_RATES, EcbSource
from marketresearch.sources.eurostat import EurostatSource

ECB_SOURCE_NAME = "ECB Data Portal"
EUROSTAT_SOURCE_NAME = "Eurostat Statistics API"
_UTC_DAY_END = time(hour=23, minute=59, second=59, microsecond=999_000)


@dataclass(frozen=True, slots=True)
class EuropeanObservation:
    """A provider-neutral economic observation before database persistence."""

    reference_period: date
    value: Decimal | None
    raw_data_json: str


@dataclass(frozen=True, slots=True)
class EuropeanSeriesDataset:
    """Normalized metadata and provider observations for one series."""

    source_name: str
    provider_series_code: str
    indicator: str
    country: str
    unit: str
    frequency: str
    availability_rule: Literal["date_of_change_eod_utc", "retrieval_time_utc"]
    observations: tuple[EuropeanObservation, ...]


@dataclass(frozen=True, slots=True)
class EuropeanSeriesIngestSummary:
    """Insert, replay, and missing-value counts for one European series."""

    provider_series_code: str
    observations_received: int
    observations_inserted: int
    duplicates: int
    missing_values_skipped: int


@dataclass(frozen=True, slots=True)
class EuropeanIngestSummary:
    """Counts returned by one ECB and Eurostat ingestion run."""

    series: tuple[EuropeanSeriesIngestSummary, ...]

    @property
    def observations_inserted(self) -> int:
        return sum(item.observations_inserted for item in self.series)

    @property
    def duplicates(self) -> int:
        return sum(item.duplicates for item in self.series)

    @property
    def missing_values_skipped(self) -> int:
        return sum(item.missing_values_skipped for item in self.series)


class EuropeanEconomicWriter(Protocol):
    """Repository operations used to retain changed snapshots idempotently."""

    def ensure_series(self, series: EconomicSeriesInput) -> int: ...

    def list_observations(
        self, series_id: int, *, as_of: datetime
    ) -> tuple[EconomicObservation, ...]: ...

    def add_observation(self, observation: EconomicObservationInput) -> int | None: ...


class EuropeanEconomicIngestor:
    """Map provider availability to conservative UTC known-time values."""

    def __init__(self, repository: EuropeanEconomicWriter, *, source_ids: dict[str, int]) -> None:
        self.repository = repository
        self.source_ids = source_ids

    def ingest(
        self,
        datasets: Sequence[EuropeanSeriesDataset],
        *,
        retrieved_at_utc: datetime | None = None,
    ) -> EuropeanIngestSummary:
        """Persist each new value version without duplicating unchanged replays."""
        retrieved_at = _utc_millisecond(retrieved_at_utc or datetime.now(UTC))
        results: list[EuropeanSeriesIngestSummary] = []
        for dataset in datasets:
            try:
                source_id = self.source_ids[dataset.source_name]
            except KeyError as exc:
                raise ValueError(
                    f"Unknown European economic source: {dataset.source_name}"
                ) from exc
            series_id = self.repository.ensure_series(
                EconomicSeriesInput(
                    source_id=source_id,
                    provider_series_code=dataset.provider_series_code,
                    indicator=dataset.indicator,
                    country=dataset.country,
                    unit=dataset.unit,
                    frequency=dataset.frequency,
                )
            )
            existing = {
                row.reference_period: row.value_numeric
                for row in self.repository.list_observations(series_id, as_of=retrieved_at)
            }
            inserted = duplicates = missing = 0
            for item in dataset.observations:
                if item.value is None:
                    missing += 1
                    continue
                previous_value = existing.get(item.reference_period)
                if item.reference_period in existing and previous_value == item.value:
                    duplicates += 1
                    continue

                if dataset.availability_rule == "date_of_change_eod_utc":
                    known_time = _end_of_utc_day(item.reference_period)
                    if item.reference_period in existing:
                        # A changed value for an earlier ECB date is a correction discovered now.
                        known_time = max(known_time, retrieved_at)
                    known_rule = "observation_date_end_of_utc_day"
                else:
                    # The unvintaged Eurostat API exposes the latest snapshot only.
                    # Making its history known at retrieval time avoids historical lookahead.
                    known_time = retrieved_at
                    known_rule = "successful_retrieval_time_utc"
                raw_data_json = _with_availability_metadata(
                    item.raw_data_json,
                    known_time_precision="approximate",
                    known_time_rule=known_rule,
                    retrieved_at_utc=retrieved_at.isoformat(),
                )
                observation = EconomicObservationInput(
                    series_id=series_id,
                    reference_period=item.reference_period,
                    value_numeric=item.value,
                    known_time_utc=known_time,
                    raw_data_json=raw_data_json,
                )
                if self.repository.add_observation(observation) is None:
                    duplicates += 1
                else:
                    inserted += 1
                    existing[item.reference_period] = item.value
            results.append(
                EuropeanSeriesIngestSummary(
                    provider_series_code=dataset.provider_series_code,
                    observations_received=len(dataset.observations),
                    observations_inserted=inserted,
                    duplicates=duplicates,
                    missing_values_skipped=missing,
                )
            )
        return EuropeanIngestSummary(tuple(results))


def _end_of_utc_day(value: date) -> datetime:
    return datetime.combine(value, _UTC_DAY_END, tzinfo=UTC)


def _utc_millisecond(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("retrieved_at_utc must be timezone-aware")
    value = value.astimezone(UTC)
    return value.replace(microsecond=(value.microsecond // 1000) * 1000)


def _with_availability_metadata(
    raw_data_json: str,
    *,
    known_time_precision: str,
    known_time_rule: str,
    retrieved_at_utc: str,
) -> str:
    raw = json.loads(raw_data_json)
    if not isinstance(raw, dict):
        raise ValueError("Provider raw data must be a JSON object")
    raw.update(
        {
            "known_time_precision": known_time_precision,
            "known_time_rule": known_time_rule,
            "retrieved_at_utc": retrieved_at_utc,
        }
    )
    return json.dumps(raw, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _normalized_datasets() -> tuple[EuropeanSeriesDataset, ...]:
    http = HttpClient(min_interval_seconds=1.0)
    ecb_datasets = EcbSource(http=http).fetch_policy_rates()
    eurostat_dataset = EurostatSource(http=http).fetch_hicp_annual_inflation()

    normalized: list[EuropeanSeriesDataset] = []
    for (_series_key, _indicator), dataset in zip(
        ECB_POLICY_RATES, ecb_datasets, strict=True
    ):
        points = tuple(
            EuropeanObservation(row.reference_period, row.value, row.raw_data_json)
            for row in dataset.observations
        )
        normalized.append(
            EuropeanSeriesDataset(
                source_name=ECB_SOURCE_NAME,
                provider_series_code=dataset.series_key,
                indicator=dataset.indicator,
                country="EA21",
                unit="Percent per annum",
                frequency="Daily",
                availability_rule="date_of_change_eod_utc",
                observations=points,
            )
        )

    eurostat_points = tuple(
        EuropeanObservation(row.reference_period, row.value, row.raw_data_json)
        for row in eurostat_dataset.observations
    )
    normalized.append(
        EuropeanSeriesDataset(
            source_name=EUROSTAT_SOURCE_NAME,
            provider_series_code=eurostat_dataset.dataset_code,
            indicator=eurostat_dataset.indicator,
            country="EA21",
            unit="Percent, annual rate of change",
            frequency="Monthly",
            availability_rule="retrieval_time_utc",
            observations=eurostat_points,
        )
    )
    return tuple(normalized)


def ingest_europe_database(settings: Settings) -> EuropeanIngestSummary:
    """Fetch the ECB key rates and Eurostat HICP series into SQL Server."""
    datasets = _normalized_datasets()
    retrieved_at = datetime.now(UTC)
    migrate_database(settings)
    with transaction(settings) as connection:
        cursor = connection.cursor()
        source_ids: dict[str, int] = {}
        try:
            for source_name in (ECB_SOURCE_NAME, EUROSTAT_SOURCE_NAME):
                cursor.execute("SELECT SourceId FROM dbo.Sources WHERE Name = ?", source_name)
                source_row = cursor.fetchone()
                if source_row is None:
                    raise ValueError(
                        "ECB and Eurostat source rows are not seeded; "
                        "run `marketresearch seed` first"
                    )
                source_ids[source_name] = int(str(source_row[0]))
        finally:
            cursor.close()
        summary = EuropeanEconomicIngestor(
            EconomicRepository(connection), source_ids=source_ids
        ).ingest(datasets, retrieved_at_utc=retrieved_at)
        cursor = connection.cursor()
        try:
            cursor.execute(
                "UPDATE dbo.Sources SET IsActive = 1 WHERE Name IN (?, ?)",
                ECB_SOURCE_NAME,
                EUROSTAT_SOURCE_NAME,
            )
        finally:
            cursor.close()
    return summary

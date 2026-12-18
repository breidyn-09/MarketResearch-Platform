"""Synthetic-only FRED client and ingestion tests; never call the live API."""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import UTC, date, datetime, time
from decimal import Decimal
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request

import pytest
from pydantic import SecretStr

from marketresearch.config.settings import Settings
from marketresearch.db.repositories.records import EconomicObservationInput, EconomicSeriesInput
from marketresearch.ingest.economic_fred import (
    EconomicFredIngestor,
    FredSeriesDataset,
    ingest_fred_database,
)
from marketresearch.sources.base import HttpClient, HttpResponse
from marketresearch.sources.fred import FredObservation, FredSeriesMetadata, FredSource

SYNTHETIC_KEY = "a" * 32
SYNTHETIC_SERIES_URL = "https://api.stlouisfed.org/fred/series"


class SyntheticTransport:
    """Return marked synthetic FRED JSON and keep the generated requests inspectable."""

    def __init__(self, bodies: Sequence[object]) -> None:
        self.bodies = list(bodies)
        self.requests: list[Request] = []

    def send(self, request: Request, *, timeout: float) -> HttpResponse:
        del timeout
        self.requests.append(request)
        payload = self.bodies.pop(0)
        return HttpResponse(
            status_code=200,
            headers={"Content-Type": "application/json"},
            body=json.dumps(payload).encode("utf-8"),
        )


class SyntheticEconomicRepository:
    """Keep ingestor tests isolated from SQL Server with clearly synthetic rows."""

    def __init__(self) -> None:
        self.series: list[EconomicSeriesInput] = []
        self.observations: list[EconomicObservationInput] = []

    def ensure_series(self, series: EconomicSeriesInput) -> int:
        self.series.append(series)
        return 42

    def add_observation(self, observation: EconomicObservationInput) -> int | None:
        natural_key = (
            observation.series_id,
            observation.reference_period,
            observation.known_time_utc,
        )
        for existing in self.observations:
            existing_key = (
                existing.series_id,
                existing.reference_period,
                existing.known_time_utc,
            )
            if existing_key == natural_key:
                return None
        self.observations.append(observation)
        return len(self.observations)


def make_client(transport: SyntheticTransport) -> HttpClient:
    return HttpClient(transport=transport, min_interval_seconds=0)


def observation(
    reference_period: date,
    value: Decimal | None,
    realtime_start: date,
    realtime_end: date,
) -> FredObservation:
    raw = {
        "date": reference_period.isoformat(),
        "value": "." if value is None else str(value),
        "realtime_start": realtime_start.isoformat(),
        "realtime_end": realtime_end.isoformat(),
    }
    return FredObservation(
        reference_period=reference_period,
        value=value,
        realtime_start=realtime_start,
        realtime_end=realtime_end,
        raw_data_json=json.dumps(raw),
    )


def test_synthetic_metadata_uses_json_and_keeps_api_key_out_of_logs(
    caplog: pytest.LogCaptureFixture,
) -> None:
    transport = SyntheticTransport(
        [
            {
                "seriess": [
                    {
                        "id": "UNRATE",
                        "title": "Synthetic unemployment rate",
                        "units": "Percent",
                        "frequency": "Monthly",
                    }
                ]
            }
        ]
    )
    source = FredSource(SecretStr(SYNTHETIC_KEY), http=make_client(transport))

    result = source.fetch_series_metadata("UNRATE")

    assert result == FredSeriesMetadata(
        series_id="UNRATE",
        title="Synthetic unemployment rate",
        units="Percent",
        frequency="Monthly",
    )
    query = parse_qs(urlsplit(transport.requests[0].full_url).query)
    assert query["series_id"] == ["UNRATE"]
    assert query["api_key"] == [SYNTHETIC_KEY]
    assert query["file_type"] == ["json"]
    assert query["file_type"] == ["json"]
    assert SYNTHETIC_KEY not in caplog.text


def test_synthetic_observations_parse_decimal_and_paginate() -> None:
    transport = SyntheticTransport(
        [
            {
                "observations": [
                    {
                        "date": "2024-01-01",
                        "value": "1.2345",
                        "realtime_start": "2024-02-01",
                        "realtime_end": "2024-03-01",
                    },
                    {
                        "date": "2024-02-01",
                        "value": ".",
                        "realtime_start": "2024-03-01",
                        "realtime_end": "9999-12-31",
                    },
                ]
            },
            {
                "observations": [
                    {
                        "date": "2024-01-01",
                        "value": "1.25",
                        "realtime_start": "2024-03-02",
                        "realtime_end": "9999-12-31",
                    }
                ]
            },
        ]
    )
    source = FredSource(SecretStr(SYNTHETIC_KEY), http=make_client(transport))

    results = source.fetch_observations(
        "CPIAUCSL",
        observation_start=date(2024, 1, 1),
        observation_end=date(2024, 12, 31),
        page_size=2,
    )

    assert [item.value for item in results] == [Decimal("1.2345"), None, Decimal("1.25")]
    offsets = [
        parse_qs(urlsplit(request.full_url).query)["offset"]
        for request in transport.requests
    ]
    assert offsets == [["0"], ["2"]]
    first_query = parse_qs(urlsplit(transport.requests[0].full_url).query)
    assert first_query["output_type"] == ["1"]
    assert first_query["realtime_start"] == ["1776-07-04"]
    assert first_query["realtime_end"] == ["9999-12-31"]
    assert first_query["observation_start"] == ["2024-01-01"]
    assert first_query["observation_end"] == ["2024-12-31"]


@pytest.mark.parametrize("api_key", ["short", "A" * 32, "!" * 32])
def test_synthetic_invalid_api_key_is_rejected(api_key: str) -> None:
    with pytest.raises(ValueError, match="FRED_API_KEY"):
        FredSource(SecretStr(api_key))


def test_synthetic_series_and_observation_ranges_are_validated() -> None:
    source = FredSource(SecretStr(SYNTHETIC_KEY), http=make_client(SyntheticTransport([])))

    with pytest.raises(ValueError, match="series_id"):
        source.fetch_series_metadata("UNRATE/other")
    with pytest.raises(ValueError, match="on or before"):
        source.fetch_observations(
            "UNRATE",
            observation_start=date(2025, 1, 2),
            observation_end=date(2025, 1, 1),
        )
    with pytest.raises(ValueError, match="page_size"):
        source.fetch_observations("UNRATE", page_size=0)


def test_synthetic_invalid_fred_response_is_rejected() -> None:
    source = FredSource(
        SecretStr(SYNTHETIC_KEY),
        http=make_client(SyntheticTransport([{"seriess": []}])),
    )

    with pytest.raises(ValueError, match="invalid metadata"):
        source.fetch_series_metadata("UNRATE")


def test_synthetic_ingestion_preserves_vintages_and_replays_idempotently() -> None:
    repository = SyntheticEconomicRepository()
    ingestor = EconomicFredIngestor(repository, source_id=7)
    metadata = FredSeriesMetadata("UNRATE", "Synthetic unemployment rate", "Percent", "Monthly")
    old = observation(
        date(2025, 1, 1), Decimal("4.0"), date(2025, 2, 5), date(2025, 3, 5)
    )
    revised = observation(
        date(2025, 1, 1), Decimal("4.1"), date(2025, 3, 6), date(9999, 12, 31)
    )
    missing = observation(
        date(2025, 2, 1), None, date(2025, 3, 6), date(9999, 12, 31)
    )
    dataset = FredSeriesDataset(metadata, (old, revised, missing))

    first = ingestor.ingest([dataset])
    replay = ingestor.ingest([dataset])

    assert repository.series[0] == EconomicSeriesInput(
        source_id=7,
        provider_series_code="UNRATE",
        indicator="Synthetic unemployment rate",
        country="US",
        unit="Percent",
        frequency="Monthly",
    )
    assert len(repository.observations) == 2
    assert repository.observations[0].known_time_utc == datetime(
        2025, 2, 5, 23, 59, 59, 999000, tzinfo=UTC
    )
    assert repository.observations[0].superseded_time_utc == datetime(
        2025, 3, 6, 23, 59, 59, 999000, tzinfo=UTC
    )
    assert (
        repository.observations[1].known_time_utc
        == repository.observations[0].superseded_time_utc
    )
    assert first.observations_inserted == 2
    assert first.missing_values_skipped == 1
    assert replay.observations_inserted == 0
    assert replay.duplicates == 2
    assert replay.missing_values_skipped == 1


def test_synthetic_utc_end_of_day_has_millisecond_precision() -> None:
    synthetic = observation(
        date(2025, 1, 1), Decimal("1"), date(2025, 1, 2), date(9999, 12, 31)
    )
    repository = SyntheticEconomicRepository()
    EconomicFredIngestor(repository, source_id=1).ingest(
        [
            FredSeriesDataset(
                FredSeriesMetadata("GDP", "Synthetic GDP", "Billions", "Quarterly"),
                (synthetic,),
            )
        ]
    )

    stored = repository.observations[0]
    assert stored.known_time_utc.time() == time(23, 59, 59, 999000)


def test_fred_database_ingestion_requires_key_before_database_access(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "marketresearch.ingest.economic_fred.migrate_database",
        lambda _settings: pytest.fail("database migration must not run without the FRED key"),
    )
    settings = Settings(_env_file=None, sql_server="localhost")

    with pytest.raises(ValueError, match="FRED_API_KEY is required"):
        ingest_fred_database(settings)

"""Synthetic-only ECB, Eurostat, and European economic ingestor tests."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request

from marketresearch.db.repositories.records import (
    EconomicObservation,
    EconomicObservationInput,
    EconomicSeriesInput,
)
from marketresearch.ingest.economic_europe import (
    ECB_SOURCE_NAME,
    EuropeanEconomicIngestor,
    EuropeanObservation,
    EuropeanSeriesDataset,
)
from marketresearch.sources.base import HttpClient, HttpResponse
from marketresearch.sources.ecb import EcbSource
from marketresearch.sources.eurostat import EurostatSource


class SyntheticTransport:
    """Return marked synthetic response bodies and retain generated requests."""

    def __init__(self, bodies: list[bytes]) -> None:
        self.bodies = list(bodies)
        self.requests: list[Request] = []

    def send(self, request: Request, *, timeout: float) -> HttpResponse:
        del timeout
        self.requests.append(request)
        return HttpResponse(200, {"Content-Type": "application/json"}, self.bodies.pop(0))


class SyntheticEconomicRepository:
    """A replay-aware in-memory repository for marked synthetic observations."""

    def __init__(self) -> None:
        self.series: dict[tuple[int, str], int] = {}
        self.observations: list[EconomicObservationInput] = []

    def ensure_series(self, series: EconomicSeriesInput) -> int:
        return self.series.setdefault(
            (series.source_id, series.provider_series_code), len(self.series) + 1
        )

    def list_observations(
        self, series_id: int, *, as_of: datetime
    ) -> tuple[EconomicObservation, ...]:
        latest: dict[date, EconomicObservationInput] = {}
        for item in self.observations:
            if item.series_id != series_id or item.known_time_utc > as_of:
                continue
            current = latest.get(item.reference_period)
            if current is None or item.known_time_utc > current.known_time_utc:
                latest[item.reference_period] = item
        return tuple(
            EconomicObservation(**item.model_dump(), observation_id=index)
            for index, item in enumerate(latest.values(), start=1)
        )

    def add_observation(self, observation: EconomicObservationInput) -> int | None:
        key = (
            observation.series_id,
            observation.reference_period,
            observation.known_time_utc,
        )
        if any(
            (item.series_id, item.reference_period, item.known_time_utc) == key
            for item in self.observations
        ):
            return None
        self.observations.append(observation)
        return len(self.observations)


def _client(transport: SyntheticTransport) -> HttpClient:
    return HttpClient(transport=transport, min_interval_seconds=0)


def _json_stat_fixture() -> dict[str, object]:
    return {
        "id": ["freq", "unit", "coicop18", "geo", "time"],
        "size": [1, 1, 1, 1, 3],
        "dimension": {
            "freq": {"category": {"index": {"M": 0}}},
            "unit": {"category": {"index": {"RCH_A": 0}}},
            "coicop18": {"category": {"index": {"TOTAL": 0}}},
            "geo": {"category": {"index": {"EA21": 0}}},
            "time": {
                "category": {
                    "index": {"2026-01": 0, "2026-02": 1, "2026-03": 2}
                }
            },
        },
        "value": {"0": 2.1, "2": 2.3},
        "status": {"2": "p"},
    }


def test_synthetic_ecb_csv_parses_rate_and_keeps_original_fields() -> None:
    transport = SyntheticTransport(
        [
            b"KEY,TIME_PERIOD,OBS_VALUE,OBS_STATUS\n"
            b"D.U2.EUR.4F.KR.DFR.LEV,2026-01-01,2.1500000,\n"
            b"D.U2.EUR.4F.KR.DFR.LEV,2026-01-02,2.1500000,\n"
        ]
    )
    source = EcbSource(http=_client(transport))

    dataset = source.fetch_series(
        "D.U2.EUR.4F.KR.DFR.LEV", "ECB deposit facility rate"
    )

    assert dataset.series_key == "FM.D.U2.EUR.4F.KR.DFR.LEV"
    assert [item.value for item in dataset.observations] == [
        Decimal("2.1500000"),
        Decimal("2.1500000"),
    ]
    query = parse_qs(urlsplit(transport.requests[0].full_url).query)
    assert query["format"] == ["csvdata"]
    assert query["startPeriod"] == ["1999-01-01"]
    assert json.loads(dataset.observations[0].raw_data_json)["OBS_STATUS"] == ""


def test_synthetic_eurostat_json_stat_decodes_sparse_cells_and_flags() -> None:
    transport = SyntheticTransport([json.dumps(_json_stat_fixture()).encode("utf-8")])
    source = EurostatSource(http=_client(transport))

    dataset = source.fetch_hicp_annual_inflation()

    assert [item.reference_period for item in dataset.observations] == [
        date(2026, 1, 1),
        date(2026, 3, 1),
    ]
    assert [item.value for item in dataset.observations] == [Decimal("2.1"), Decimal("2.3")]
    assert dataset.observations[1].status == "p"
    query = parse_qs(urlsplit(transport.requests[0].full_url).query)
    assert query["geo"] == ["EA21"]
    assert query["coicop18"] == ["TOTAL"]


def test_synthetic_european_ingestor_replays_and_versions_changed_values() -> None:
    repository = SyntheticEconomicRepository()
    ingestor = EuropeanEconomicIngestor(repository, source_ids={ECB_SOURCE_NAME: 8})
    first_time = datetime(2026, 12, 18, 12, tzinfo=UTC)
    dataset = EuropeanSeriesDataset(
        source_name=ECB_SOURCE_NAME,
        provider_series_code="FM.D.U2.EUR.4F.KR.DFR.LEV",
        indicator="Synthetic ECB policy rate",
        country="EA21",
        unit="Percent per annum",
        frequency="Daily",
        availability_rule="date_of_change_eod_utc",
        observations=(
            EuropeanObservation(
                date(2026, 12, 17),
                Decimal("2.1"),
                '{"TIME_PERIOD":"2026-12-17","OBS_VALUE":"2.1"}',
            ),
        ),
    )

    first = ingestor.ingest([dataset], retrieved_at_utc=first_time)
    replay = ingestor.ingest([dataset], retrieved_at_utc=datetime(2026, 12, 19, tzinfo=UTC))
    changed_dataset = replace(
        dataset,
        observations=(
            EuropeanObservation(
                date(2026, 12, 17),
                Decimal("2.2"),
                '{"TIME_PERIOD":"2026-12-17","OBS_VALUE":"2.2"}',
            ),
        ),
    )
    changed = ingestor.ingest(
        [changed_dataset], retrieved_at_utc=datetime(2026, 12, 20, tzinfo=UTC)
    )

    assert first.observations_inserted == 1
    assert replay.observations_inserted == 0
    assert replay.duplicates == 1
    assert changed.observations_inserted == 1
    assert len(repository.observations) == 2
    assert '"known_time_precision":"approximate"' in repository.observations[-1].raw_data_json

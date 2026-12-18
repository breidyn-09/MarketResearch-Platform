"""Eurostat Statistics API client for euro area annual HICP inflation."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import cast

from marketresearch.sources.base import HttpClient

EUROSTAT_DATA_API = (
    "https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data"
)
EUROSTAT_HICP_DATASET = "prc_hicp_minr"
EUROSTAT_HICP_FILTERS = {
    "lang": "en",
    "freq": "M",
    "unit": "RCH_A",
    "coicop18": "TOTAL",
    "geo": "EA21",
}


@dataclass(frozen=True, slots=True)
class EurostatObservation:
    """One monthly HICP annual rate, including the Eurostat status flag."""

    reference_period: date
    value: Decimal | None
    status: str | None
    raw_data_json: str


@dataclass(frozen=True, slots=True)
class EurostatSeriesDataset:
    """Provider metadata and observations for the selected HICP series."""

    dataset_code: str
    indicator: str
    observations: tuple[EurostatObservation, ...]


class EurostatSource:
    """Fetch Eurostat JSON-stat data and normalize its sparse cell indexing."""

    def __init__(self, *, http: HttpClient | None = None) -> None:
        self.http = http if http is not None else HttpClient(min_interval_seconds=1.0)

    def fetch_hicp_annual_inflation(self) -> EurostatSeriesDataset:
        """Fetch monthly all-items HICP annual inflation for euro area EA21."""
        response = self.http.get(
            f"{EUROSTAT_DATA_API}/{EUROSTAT_HICP_DATASET}",
            params=EUROSTAT_HICP_FILTERS,
            headers={"Accept": "application/json"},
        )
        try:
            payload = response.json()
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("Eurostat returned a response that is not valid JSON") from exc
        if not isinstance(payload, dict):
            raise ValueError("Eurostat returned an invalid JSON-stat dataset")
        observations = self._parse_json_stat(cast(dict[str, object], payload))
        if not observations:
            raise ValueError("Eurostat returned no HICP observations")
        return EurostatSeriesDataset(
            dataset_code=EUROSTAT_HICP_DATASET,
            indicator="HICP annual rate of change (all items)",
            observations=observations,
        )

    @classmethod
    def _parse_json_stat(
        cls, payload: dict[str, object]
    ) -> tuple[EurostatObservation, ...]:
        ids = payload.get("id")
        sizes = payload.get("size")
        dimensions = payload.get("dimension")
        if (
            not isinstance(ids, list)
            or not all(isinstance(item, str) for item in ids)
            or not isinstance(sizes, list)
            or not all(isinstance(item, int) and item > 0 for item in sizes)
            or len(ids) != len(sizes)
            or not isinstance(dimensions, dict)
        ):
            raise ValueError("Eurostat returned invalid JSON-stat dimensions")
        ids = cast(list[str], ids)
        sizes = cast(list[int], sizes)
        dims = cast(dict[str, object], dimensions)
        if "time" not in ids:
            raise ValueError("Eurostat JSON-stat response has no time dimension")

        expected_dimensions = {
            "freq": "M",
            "unit": "RCH_A",
            "coicop18": "TOTAL",
            "geo": "EA21",
        }
        positions: dict[str, int] = {}
        for name, expected_code in expected_dimensions.items():
            if name not in ids:
                raise ValueError(f"Eurostat response is missing the {name} dimension")
            dim = dims.get(name)
            if not isinstance(dim, dict):
                raise ValueError(f"Eurostat returned invalid {name} dimension metadata")
            category = dim.get("category")
            if not isinstance(category, dict):
                raise ValueError(f"Eurostat returned invalid {name} categories")
            index = cls._category_index(category.get("index"))
            if set(index) != {expected_code}:
                raise ValueError(
                    f"Eurostat returned unexpected {name} values for the filtered request"
                )
            positions[name] = index[expected_code]

        time_dim = dims.get("time")
        if not isinstance(time_dim, dict) or not isinstance(time_dim.get("category"), dict):
            raise ValueError("Eurostat returned invalid time dimension metadata")
        category = cast(dict[str, object], time_dim["category"])
        time_indexes = cls._category_index(category.get("index"))
        time_position = ids.index("time")
        time_stride = 1
        for size in sizes[time_position + 1 :]:
            time_stride *= size

        raw_values = payload.get("value")
        if isinstance(raw_values, dict):
            values: dict[str, object] | list[object] = cast(
                dict[str, object], raw_values
            )
        elif isinstance(raw_values, list):
            values = cast(list[object], raw_values)
        else:
            raise ValueError("Eurostat returned no JSON-stat values")
        raw_status = payload.get("status")
        statuses: dict[str, object] | list[object]
        if isinstance(raw_status, dict):
            statuses = cast(dict[str, object], raw_status)
        elif isinstance(raw_status, list):
            statuses = cast(list[object], raw_status)
        else:
            statuses = {}

        base_index = 0
        for name, position in positions.items():
            dimension_position = ids.index(name)
            stride = 1
            for size in sizes[dimension_position + 1 :]:
                stride *= size
            base_index += position * stride

        observations: list[EurostatObservation] = []
        for period, time_index in time_indexes.items():
            cell_index = base_index + time_index * time_stride
            raw_value = cls._cell(values, cell_index)
            if raw_value is None:
                continue
            try:
                value = Decimal(str(raw_value))
            except InvalidOperation as exc:
                raise ValueError("Eurostat returned a non-numeric HICP value") from exc
            if not value.is_finite():
                raise ValueError("Eurostat returned a non-finite HICP value")
            try:
                year_text, month_text = period.split("-", maxsplit=1)
                reference_period = date(int(year_text), int(month_text), 1)
            except (ValueError, TypeError) as exc:
                raise ValueError("Eurostat returned an invalid monthly time period") from exc
            status = cls._cell(statuses, cell_index)
            status_text = str(status) if status is not None else None
            raw_data_json = json.dumps(
                {
                    "dataset": EUROSTAT_HICP_DATASET,
                    "freq": "M",
                    "unit": "RCH_A",
                    "coicop18": "TOTAL",
                    "geo": "EA21",
                    "time": period,
                    "value": str(value),
                    "status": status_text,
                },
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            )
            observations.append(
                EurostatObservation(reference_period, value, status_text, raw_data_json)
            )

        observations.sort(key=lambda item: item.reference_period)
        return tuple(observations)

    @staticmethod
    def _category_index(raw: object) -> dict[str, int]:
        if isinstance(raw, dict):
            result: dict[str, int] = {}
            for code, index in raw.items():
                if not isinstance(code, str) or not isinstance(index, int):
                    raise ValueError("Eurostat returned an invalid category index")
                result[code] = index
            return result
        if isinstance(raw, list) and all(isinstance(item, str) for item in raw):
            return {code: position for position, code in enumerate(raw)}
        raise ValueError("Eurostat returned a missing category index")

    @staticmethod
    def _cell(values: dict[str, object] | list[object], index: int) -> object | None:
        if isinstance(values, dict):
            return values.get(str(index))
        if index >= len(values):
            return None
        return values[index]

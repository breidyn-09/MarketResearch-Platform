"""FRED and ALFRED API v1 client for economic series and historical vintages."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import cast

from pydantic import SecretStr

from marketresearch.sources.base import HttpClient

FRED_API_BASE = "https://api.stlouisfed.org/fred"
_MAX_PAGE_SIZE = 100_000
_SERIES_ID_PATTERN = re.compile(r"[A-Za-z0-9._-]{1,100}\Z")
_API_KEY_PATTERN = re.compile(r"[a-z0-9]{32}\Z")


@dataclass(frozen=True, slots=True)
class FredSeriesMetadata:
    """Provider metadata required to identify a stored economic series."""

    series_id: str
    title: str
    units: str
    frequency: str


@dataclass(frozen=True, slots=True)
class FredObservation:
    """A series value and the date interval for which that vintage was current."""

    reference_period: date
    value: Decimal | None
    realtime_start: date
    realtime_end: date
    raw_data_json: str


class FredSource:
    """Read FRED series metadata and complete ALFRED real-time observation history."""

    def __init__(self, api_key: SecretStr, *, http: HttpClient | None = None) -> None:
        key = api_key.get_secret_value()
        if _API_KEY_PATTERN.fullmatch(key) is None:
            raise ValueError("FRED_API_KEY must be a 32-character lowercase alphanumeric key")
        self._api_key = key
        self.http = http if http is not None else HttpClient(min_interval_seconds=1.0)

    def fetch_series_metadata(self, series_id: str) -> FredSeriesMetadata:
        """Fetch the official title, units, and native frequency for a series."""
        series_id = self._validate_series_id(series_id)
        payload = self._get_json(
            "/series",
            {"series_id": series_id, "file_type": "json"},
        )
        rows = payload.get("seriess")
        if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
            raise ValueError(f"FRED returned invalid metadata for series {series_id}")
        row = cast(dict[str, object], rows[0])
        returned_id = self._required_text(row, "id", series_id)
        if returned_id != series_id:
            raise ValueError(f"FRED returned metadata for a different series than {series_id}")
        return FredSeriesMetadata(
            series_id=returned_id,
            title=self._required_text(row, "title", series_id),
            units=self._required_text(row, "units", series_id),
            frequency=self._required_text(row, "frequency", series_id),
        )

    def fetch_observations(
        self,
        series_id: str,
        *,
        observation_start: date | None = None,
        observation_end: date | None = None,
        page_size: int = _MAX_PAGE_SIZE,
    ) -> tuple[FredObservation, ...]:
        """Fetch all observation vintages in the requested observation-date range.

        The API's real-time periods are date-based rather than intraday timestamps.
        ``realtime_start`` and ``realtime_end`` therefore preserve the dates on which
        a value was current; ingestion applies a conservative UTC end-of-day rule.
        """
        series_id = self._validate_series_id(series_id)
        if not 1 <= page_size <= _MAX_PAGE_SIZE:
            raise ValueError(f"page_size must be between 1 and {_MAX_PAGE_SIZE}")
        if observation_start is not None and observation_end is not None:
            if observation_start > observation_end:
                raise ValueError("observation_start must be on or before observation_end")

        params: dict[str, str | int] = {
            "series_id": series_id,
            "realtime_start": "1776-07-04",
            "realtime_end": "9999-12-31",
            "file_type": "json",
            "output_type": 1,
            "limit": page_size,
        }
        if observation_start is not None:
            params["observation_start"] = observation_start.isoformat()
        if observation_end is not None:
            params["observation_end"] = observation_end.isoformat()

        observations: list[FredObservation] = []
        offset = 0
        while True:
            payload = self._get_json(
                "/series/observations",
                {**params, "offset": offset},
            )
            rows = payload.get("observations")
            if not isinstance(rows, list):
                raise ValueError(f"FRED returned invalid observations for series {series_id}")
            for raw_row in rows:
                if not isinstance(raw_row, dict):
                    raise ValueError(f"FRED returned an invalid observation for series {series_id}")
                observations.append(self._parse_observation(cast(dict[str, object], raw_row)))
            offset += len(rows)
            if len(rows) < page_size:
                break
        return tuple(observations)

    def _get_json(self, path: str, params: Mapping[str, str | int]) -> dict[str, object]:
        response = self.http.get(
            f"{FRED_API_BASE}{path}",
            params={**params, "api_key": self._api_key},
        )
        try:
            payload = response.json()
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("FRED returned a response that is not valid JSON") from exc
        if not isinstance(payload, dict):
            raise ValueError("FRED returned an invalid JSON object")
        return cast(dict[str, object], payload)

    @classmethod
    def _parse_observation(cls, row: dict[str, object]) -> FredObservation:
        reference_period = cls._parse_date(row, "date")
        realtime_start = cls._parse_date(row, "realtime_start")
        realtime_end = cls._parse_date(row, "realtime_end")
        raw_value = row.get("value")
        if not isinstance(raw_value, str):
            raise ValueError("FRED returned an observation without a text value")
        try:
            value = None if raw_value in {"", "."} else Decimal(raw_value)
        except InvalidOperation as exc:
            raise ValueError("FRED returned a non-numeric observation value") from exc
        if value is not None and not value.is_finite():
            raise ValueError("FRED returned a non-finite observation value")
        raw_data_json = json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return FredObservation(
            reference_period=reference_period,
            value=value,
            realtime_start=realtime_start,
            realtime_end=realtime_end,
            raw_data_json=raw_data_json,
        )

    @staticmethod
    def _parse_date(row: dict[str, object], field: str) -> date:
        value = row.get(field)
        if not isinstance(value, str):
            raise ValueError(f"FRED observation is missing {field}")
        try:
            return date.fromisoformat(value)
        except ValueError as exc:
            raise ValueError(f"FRED observation has an invalid {field}") from exc

    @staticmethod
    def _required_text(row: dict[str, object], field: str, series_id: str) -> str:
        value = row.get(field)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"FRED metadata is missing {field} for series {series_id}")
        return value.strip()

    @staticmethod
    def _validate_series_id(series_id: str) -> str:
        normalized = series_id.strip()
        if _SERIES_ID_PATTERN.fullmatch(normalized) is None:
            raise ValueError(
                "series_id must contain only letters, digits, dots, underscores, or dashes"
            )
        return normalized

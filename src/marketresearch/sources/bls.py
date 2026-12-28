"""Public BLS API v1 client for primary-source checks of FRED series."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import cast

from marketresearch.sources.base import HttpClient
from marketresearch.sources.fred import FredObservation

BLS_API_URL = "https://api.bls.gov/publicAPI/v1/timeseries/data/"
BLS_FRED_SERIES: Mapping[str, str] = {
    "CUSR0000SA0": "CPIAUCSL",
    "LNS14000000": "UNRATE",
    "CES0000000001": "PAYEMS",
}
MAX_BLS_RESPONSE_BYTES = 5_000_000
MAX_UNREGISTERED_YEARS = 10


@dataclass(frozen=True, slots=True)
class BlsObservation:
    """One published observation with the original BLS period code."""

    series_id: str
    year: int
    period: str
    period_name: str
    value: Decimal | None
    footnotes: tuple[str, ...]
    raw_data_json: str


@dataclass(frozen=True, slots=True)
class BlsFredComparison:
    """A current BLS observation compared with the latest FRED vintage."""

    bls_series_id: str
    fred_series_id: str
    reference_period: date
    bls_value: Decimal | None
    fred_value: Decimal | None
    difference: Decimal | None
    matches_within_tolerance: bool | None


class BlsSource:
    """Fetch selected BLS source series without requiring an API registration key."""

    def __init__(self, *, http: HttpClient | None = None) -> None:
        self.http = http if http is not None else HttpClient(min_interval_seconds=1.0)

    def fetch_series(
        self,
        *,
        start_year: int,
        end_year: int,
        series_ids: tuple[str, ...] = tuple(BLS_FRED_SERIES),
    ) -> tuple[BlsObservation, ...]:
        """Fetch up to ten years of known BLS series in one public API v1 request."""
        if not 1 <= start_year <= 9998 or not 1 <= end_year <= 9999:
            raise ValueError("BLS years must be valid four-digit years")
        if start_year > end_year:
            raise ValueError("start_year must be on or before end_year")
        if end_year - start_year + 1 > MAX_UNREGISTERED_YEARS:
            raise ValueError("BLS API v1 supports at most ten calendar years per request")
        if not series_ids or len(series_ids) > 25:
            raise ValueError("BLS API v1 accepts between one and 25 series per request")
        if len(set(series_ids)) != len(series_ids):
            raise ValueError("BLS series IDs must be unique")
        unknown = set(series_ids).difference(BLS_FRED_SERIES)
        if unknown:
            raise ValueError(f"Unsupported BLS series ID: {sorted(unknown)[0]}")

        request_body = json.dumps(
            {
                "seriesid": list(series_ids),
                "startyear": str(start_year),
                "endyear": str(end_year),
            },
            separators=(",", ":"),
        ).encode()
        response = self.http.request(
            "POST",
            BLS_API_URL,
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            body=request_body,
        )
        if len(response.body) > MAX_BLS_RESPONSE_BYTES:
            raise ValueError("BLS response exceeded the 5 MB safety limit")
        try:
            payload = response.json()
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("BLS returned a response that is not valid JSON") from exc
        if not isinstance(payload, dict):
            raise ValueError("BLS returned an invalid JSON object")
        root = cast(dict[str, object], payload)
        if root.get("status") != "REQUEST_SUCCEEDED":
            messages = root.get("message")
            detail = "; ".join(item for item in messages if isinstance(item, str)) \
                if isinstance(messages, list) else ""
            raise ValueError(f"BLS request failed{': ' + detail if detail else ''}")
        results = root.get("Results")
        if isinstance(results, dict):
            result_rows: list[object] = [results]
        elif isinstance(results, list):
            result_rows = cast(list[object], results)
        else:
            raise ValueError("BLS response did not contain a results object or list")
        series_rows: list[object] = []
        for result in result_rows:
            if not isinstance(result, dict):
                raise ValueError("BLS returned an invalid results record")
            rows = cast(dict[str, object], result).get("series")
            if not isinstance(rows, list):
                raise ValueError("BLS response did not contain a series list")
            series_rows.extend(cast(list[object], rows))
        parsed: list[BlsObservation] = []
        seen_series: set[str] = set()
        for raw_series in series_rows:
            if not isinstance(raw_series, dict):
                raise ValueError("BLS returned an invalid series record")
            series = cast(dict[str, object], raw_series)
            series_id = self._required_text(series, "seriesID")
            if series_id not in series_ids or series_id in seen_series:
                raise ValueError("BLS returned an unexpected or duplicate series ID")
            seen_series.add(series_id)
            data_rows = series.get("data")
            if not isinstance(data_rows, list):
                raise ValueError(f"BLS returned invalid data for {series_id}")
            for raw_observation in cast(list[object], data_rows):
                if not isinstance(raw_observation, dict):
                    raise ValueError(f"BLS returned an invalid observation for {series_id}")
                parsed.append(
                    self._parse_observation(series_id, cast(dict[str, object], raw_observation))
                )
        if seen_series != set(series_ids):
            missing = sorted(set(series_ids).difference(seen_series))
            raise ValueError(f"BLS response omitted requested series: {', '.join(missing)}")
        return tuple(parsed)

    @staticmethod
    def _required_text(row: Mapping[str, object], field: str) -> str:
        value = row.get(field)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"BLS response is missing {field}")
        return value.strip()

    @classmethod
    def _parse_observation(cls, series_id: str, row: dict[str, object]) -> BlsObservation:
        year_text = cls._required_text(row, "year")
        try:
            year = int(year_text)
        except ValueError as exc:
            raise ValueError("BLS returned an invalid observation year") from exc
        if not 1 <= year <= 9999:
            raise ValueError("BLS returned an invalid observation year")
        period = cls._required_text(row, "period")
        if period == "A01":
            pass
        elif period.startswith("M") and period[1:].isdigit():
            month = int(period[1:])
            if not 1 <= month <= 13:
                raise ValueError("BLS returned an unsupported period code")
        else:
            raise ValueError("BLS returned an unsupported period code")
        period_name = cls._required_text(row, "periodName")
        raw_value = row.get("value")
        if not isinstance(raw_value, str):
            raise ValueError("BLS observation is missing its value")
        try:
            value = None if raw_value.strip() in {"", "-"} else Decimal(raw_value)
        except InvalidOperation as exc:
            raise ValueError("BLS returned a non-numeric observation value") from exc
        if value is not None and not value.is_finite():
            raise ValueError("BLS returned a non-finite observation value")
        raw_footnotes = row.get("footnotes", [])
        footnotes: list[str] = []
        if isinstance(raw_footnotes, list):
            for item in raw_footnotes:
                if not isinstance(item, dict):
                    continue
                note = cast(dict[str, object], item)
                code = note.get("code")
                text = note.get("text")
                parts = [
                    part.strip()
                    for part in (code, text)
                    if isinstance(part, str) and part.strip()
                ]
                if parts:
                    footnotes.append(": ".join(parts))
        return BlsObservation(
            series_id=series_id,
            year=year,
            period=period,
            period_name=period_name,
            value=value,
            footnotes=tuple(footnotes),
            raw_data_json=json.dumps(
                row, ensure_ascii=False, sort_keys=True, separators=(",", ":")
            ),
        )


def compare_with_fred(
    bls_observations: Sequence[BlsObservation],
    fred_observations: Mapping[str, Sequence[FredObservation]],
    *,
    tolerance: Decimal = Decimal("0.001"),
) -> tuple[BlsFredComparison, ...]:
    """Compare monthly BLS values with the latest FRED vintage for matching periods.

    This compares only overlapping BLS/FRED series and current values. The BLS API v1
    does not expose historical vintages, so it cannot establish what BLS showed at an
    earlier historical cutoff.
    """
    if not tolerance.is_finite() or tolerance < 0:
        raise ValueError("comparison tolerance must be finite and non-negative")
    result: list[BlsFredComparison] = []
    for observation in bls_observations:
        fred_series_id = BLS_FRED_SERIES.get(observation.series_id)
        month_number = observation.period[1:] if observation.period.startswith("M") else ""
        if fred_series_id is None or not month_number.isdigit():
            continue
        month = int(month_number)
        if not 1 <= month <= 12:
            continue
        period = date(observation.year, month, 1)
        # When several versions exist, compare against the one currently in force.
        versions: dict[date, FredObservation] = {}
        for item in fred_observations.get(fred_series_id, ()):
            current = versions.get(item.reference_period)
            if current is None or item.realtime_start > current.realtime_start:
                versions[item.reference_period] = item
        fred = versions.get(period)
        fred_value = fred.value if fred is not None else None
        difference = (
            observation.value - fred_value
            if observation.value is not None and fred_value is not None
            else None
        )
        result.append(
            BlsFredComparison(
                bls_series_id=observation.series_id,
                fred_series_id=fred_series_id,
                reference_period=period,
                bls_value=observation.value,
                fred_value=fred_value,
                difference=difference,
                matches_within_tolerance=(
                    abs(difference) <= tolerance if difference is not None else None
                ),
            )
        )
    return tuple(result)

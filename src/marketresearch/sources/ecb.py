"""ECB Data Portal SDMX CSV client for euro area policy interest rates."""

from __future__ import annotations

import csv
import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from io import StringIO

from marketresearch.sources.base import HttpClient

ECB_DATA_API = "https://data-api.ecb.europa.eu/service/data"
ECB_POLICY_RATES: tuple[tuple[str, str], ...] = (
    ("D.U2.EUR.4F.KR.DFR.LEV", "ECB deposit facility rate"),
    ("D.U2.EUR.4F.KR.MRR_FR.LEV", "ECB main refinancing operations rate"),
    ("D.U2.EUR.4F.KR.MLFR.LEV", "ECB marginal lending facility rate"),
)


@dataclass(frozen=True, slots=True)
class EcbObservation:
    """One daily ECB observation, with the original CSV fields retained."""

    reference_period: date
    value: Decimal | None
    raw_data_json: str


@dataclass(frozen=True, slots=True)
class EcbSeriesDataset:
    """Provider metadata and observations for one ECB key rate."""

    series_key: str
    indicator: str
    observations: tuple[EcbObservation, ...]


class EcbSource:
    """Fetch the ECB's date-of-change series via its SDMX 2.1 REST API."""

    def __init__(self, *, http: HttpClient | None = None) -> None:
        self.http = http if http is not None else HttpClient(min_interval_seconds=1.0)

    def fetch_policy_rates(self) -> tuple[EcbSeriesDataset, ...]:
        """Download all three official daily key interest rate series."""
        return tuple(self.fetch_series(key, indicator) for key, indicator in ECB_POLICY_RATES)

    def fetch_series(self, series_key: str, indicator: str) -> EcbSeriesDataset:
        """Download and validate one known ECB series key."""
        if (series_key, indicator) not in ECB_POLICY_RATES:
            raise ValueError("ECB series key is not one of the configured policy rates")
        response = self.http.get(
            f"{ECB_DATA_API}/FM/{series_key}",
            params={"format": "csvdata", "startPeriod": "1999-01-01"},
            headers={"Accept": "text/csv"},
        )
        try:
            text = response.body.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise ValueError("ECB returned CSV that is not valid UTF-8") from exc
        reader = csv.DictReader(StringIO(text))
        required = {"TIME_PERIOD", "OBS_VALUE"}
        if reader.fieldnames is None or not required.issubset(reader.fieldnames):
            raise ValueError("ECB returned CSV without TIME_PERIOD and OBS_VALUE fields")

        observations: list[EcbObservation] = []
        for row in reader:
            observations.append(self._parse_row(row))
        if not observations:
            raise ValueError(f"ECB returned no observations for {series_key}")
        observations.sort(key=lambda item: item.reference_period)
        return EcbSeriesDataset(
            series_key=f"FM.{series_key}",
            indicator=indicator,
            observations=tuple(observations),
        )

    @staticmethod
    def _parse_row(row: Mapping[str, str | None]) -> EcbObservation:
        period_text = row.get("TIME_PERIOD")
        if period_text is None:
            raise ValueError("ECB returned a row without TIME_PERIOD")
        try:
            reference_period = date.fromisoformat(period_text)
        except ValueError as exc:
            raise ValueError("ECB returned an invalid daily TIME_PERIOD") from exc

        raw_value = row.get("OBS_VALUE")
        if raw_value is None:
            raise ValueError("ECB returned a row without OBS_VALUE")
        try:
            value = None if raw_value.strip() in {"", "NA", "nan"} else Decimal(raw_value)
        except InvalidOperation as exc:
            raise ValueError("ECB returned a non-numeric OBS_VALUE") from exc
        if value is not None and not value.is_finite():
            raise ValueError("ECB returned a non-finite OBS_VALUE")
        raw_data_json = json.dumps(
            {key: value for key, value in row.items()},
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        return EcbObservation(reference_period, value, raw_data_json)

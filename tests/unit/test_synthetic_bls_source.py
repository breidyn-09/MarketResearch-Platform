"""Synthetic BLS primary-source checks; no key, network, or SQL required."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from urllib.parse import urlsplit
from urllib.request import Request

import pytest

from marketresearch.sources.base import HttpClient, HttpResponse
from marketresearch.sources.bls import (
    BLS_API_URL,
    BLS_FRED_SERIES,
    BlsObservation,
    BlsSource,
    compare_with_fred,
)
from marketresearch.sources.fred import FredObservation


class SyntheticTransport:
    """Return a marked synthetic BLS response and retain the HTTP request."""

    def __init__(self, payload: object) -> None:
        self.payload = payload
        self.requests: list[Request] = []

    def send(self, request: Request, *, timeout: float) -> HttpResponse:
        del timeout
        self.requests.append(request)
        return HttpResponse(
            200,
            {"Content-Type": "application/json"},
            json.dumps(self.payload).encode(),
        )


def _client(transport: SyntheticTransport) -> HttpClient:
    return HttpClient(transport=transport, min_interval_seconds=0)


def test_synthetic_bls_api_maps_primary_series_and_preserves_periods() -> None:
    fixture = {
        "status": "REQUEST_SUCCEEDED",
        "message": [],
        "Results": [
            {
                "series": [
                {
                    "seriesID": "CUSR0000SA0",
                    "data": [
                        {
                            "year": "2026",
                            "period": "M01",
                            "periodName": "January",
                            "value": "326.588",
                            "footnotes": [{"code": "P", "text": "Preliminary."}],
                        }
                    ],
                },
                {
                    "seriesID": "LNS14000000",
                    "data": [
                        {
                            "year": "2026",
                            "period": "M01",
                            "periodName": "January",
                            "value": "4.3",
                            "footnotes": [{"code": "", "text": ""}],
                        }
                    ],
                },
                {
                    "seriesID": "CES0000000001",
                    "data": [
                        {
                            "year": "2026",
                            "period": "M01",
                            "periodName": "January",
                            "value": "159027",
                            "footnotes": [],
                        }
                    ],
                },
                ]
            }
        ],
    }
    transport = SyntheticTransport(fixture)
    source = BlsSource(http=_client(transport))

    observations = source.fetch_series(start_year=2025, end_year=2026)

    assert len(observations) == 3
    assert observations[0].value == Decimal("326.588")
    assert observations[0].footnotes == ("P: Preliminary.",)
    assert observations[1].series_id == "LNS14000000"
    assert observations[2].value == Decimal("159027")
    request = transport.requests[0]
    assert request.get_method() == "POST"
    assert urlsplit(request.full_url).scheme == "https"
    assert request.full_url == BLS_API_URL
    assert request.get_header("Content-type") == "application/json"
    assert json.loads(request.data or b"{}") == {
        "seriesid": list(BLS_FRED_SERIES),
        "startyear": "2025",
        "endyear": "2026",
    }


def test_synthetic_bls_rejects_unknown_series_and_more_than_ten_years() -> None:
    source = BlsSource(http=_client(SyntheticTransport({})))

    with pytest.raises(ValueError, match="at most ten"):
        source.fetch_series(start_year=2016, end_year=2026)
    with pytest.raises(ValueError, match="Unsupported BLS series ID"):
        source.fetch_series(start_year=2025, end_year=2026, series_ids=("UNKNOWN",))


def test_synthetic_bls_rejects_failed_and_incomplete_provider_responses() -> None:
    failed = BlsSource(
        http=_client(
            SyntheticTransport(
                {"status": "REQUEST_FAILED", "message": ["invalid request"], "Results": {}}
            )
        )
    )
    with pytest.raises(ValueError, match="invalid request"):
        failed.fetch_series(start_year=2025, end_year=2026)

    incomplete = BlsSource(
        http=_client(
            SyntheticTransport(
                {
                    "status": "REQUEST_SUCCEEDED",
                    "message": [],
                    "Results": [{"series": []}],
                }
            )
        )
    )
    with pytest.raises(ValueError, match="omitted requested series"):
        incomplete.fetch_series(start_year=2025, end_year=2026)


def test_synthetic_bls_to_fred_comparison_uses_latest_vintage() -> None:
    bls = (
        BlsObservation(
            series_id="CUSR0000SA0",
            year=2026,
            period="M01",
            period_name="January",
            value=Decimal("326.588"),
            footnotes=(),
            raw_data_json="{}",
        ),
        BlsObservation(
            series_id="LNS14000000",
            year=2026,
            period="M13",
            period_name="Annual",
            value=Decimal("4.2"),
            footnotes=(),
            raw_data_json="{}",
        ),
    )
    fred = {
        "CPIAUCSL": (
            FredObservation(
                date(2026, 1, 1),
                Decimal("326.500"),
                date(2026, 1, 15),
                date(2026, 2, 1),
                "{}",
            ),
            FredObservation(
                date(2026, 1, 1),
                Decimal("326.589"),
                date(2026, 2, 2),
                date(9999, 12, 31),
                "{}",
            ),
        )
    }

    comparisons = compare_with_fred(bls, fred, tolerance=Decimal("0.001"))

    assert len(comparisons) == 1
    assert comparisons[0].reference_period == date(2026, 1, 1)
    assert comparisons[0].fred_value == Decimal("326.589")
    assert comparisons[0].difference == Decimal("-0.001")
    assert comparisons[0].matches_within_tolerance is True

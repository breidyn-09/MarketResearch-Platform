"""Synthetic-only HTTP source tests. No test opens a network connection."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from email.message import Message
from io import BytesIO
from urllib.error import HTTPError, URLError
from urllib.request import Request

import pytest

from marketresearch.sources import (
    HttpClient,
    HttpRequestError,
    HttpResponse,
    HttpStatusError,
)
from marketresearch.sources.base import UrllibTransport

SIMULATED_URL = "https://data.example.invalid/observations"
SIMULATED_JSON = b'{"observations": [{"value": "1.25"}]}'


class SyntheticClock:
    """A deterministic monotonic clock whose sleeps are recorded."""

    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


class SyntheticTransport:
    """Return canned synthetic responses or raise canned network errors."""

    def __init__(self, outcomes: Sequence[HttpResponse | Exception]) -> None:
        self.outcomes = list(outcomes)
        self.calls: list[tuple[Request, float]] = []

    def send(self, request: Request, *, timeout: float) -> HttpResponse:
        self.calls.append((request, timeout))
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


class SyntheticUrlopenResponse:
    """A context-managed in-memory stand-in for urllib's response object."""

    status = 200
    headers = {"Content-Type": "application/json"}

    def __enter__(self) -> SyntheticUrlopenResponse:
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def read(self) -> bytes:
        return SIMULATED_JSON


def response(
    status: int,
    *,
    headers: dict[str, str] | None = None,
    body: bytes = b"",
) -> HttpResponse:
    return HttpResponse(status_code=status, headers=headers or {}, body=body)


def client_for(
    transport: SyntheticTransport,
    clock: SyntheticClock,
    **options: object,
) -> HttpClient:
    return HttpClient(
        transport=transport,
        sleeper=clock.sleep,
        monotonic=clock.monotonic,
        **options,
    )


def test_synthetic_get_adds_query_uses_timeout_and_decodes_json() -> None:
    clock = SyntheticClock()
    transport = SyntheticTransport([response(200, body=SIMULATED_JSON)])
    client = client_for(transport, clock, timeout=4.5, min_interval_seconds=0)

    result = client.get(SIMULATED_URL, params={"series": "GDP", "limit": 2})

    request, timeout = transport.calls[0]
    assert request.full_url == f"{SIMULATED_URL}?series=GDP&limit=2"
    assert request.get_method() == "GET"
    assert request.get_header("User-agent") == "MarketResearch/0.1"
    assert timeout == 4.5
    assert result.json() == {"observations": [{"value": "1.25"}]}
    assert clock.sleeps == []


def test_synthetic_urllib_transport_buffers_a_mocked_success(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[Request, float]] = []

    def simulated_urlopen(request: Request, *, timeout: float) -> SyntheticUrlopenResponse:
        calls.append((request, timeout))
        return SyntheticUrlopenResponse()

    monkeypatch.setattr("marketresearch.sources.base.urlopen", simulated_urlopen)
    result = UrllibTransport().send(Request(SIMULATED_URL), timeout=3.0)

    assert result == HttpResponse(
        status_code=200,
        headers={"Content-Type": "application/json"},
        body=SIMULATED_JSON,
    )
    assert calls[0][1] == 3.0


def test_synthetic_urllib_transport_buffers_mocked_http_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    headers = Message()
    headers["Retry-After"] = "5"
    simulated_error = HTTPError(
        SIMULATED_URL,
        429,
        "simulated rate limit",
        headers,
        BytesIO(b"simulated response"),
    )

    def simulated_urlopen(_request: Request, *, timeout: float) -> object:
        raise simulated_error

    monkeypatch.setattr("marketresearch.sources.base.urlopen", simulated_urlopen)
    result = UrllibTransport().send(Request(SIMULATED_URL), timeout=3.0)

    assert result.status_code == 429
    assert result.headers["Retry-After"] == "5"
    assert result.body == b"simulated response"


def test_synthetic_retry_after_is_honored_before_success(caplog: pytest.LogCaptureFixture) -> None:
    clock = SyntheticClock()
    transport = SyntheticTransport(
        [
            response(429, headers={"Retry-After": "2"}),
            response(200, body=SIMULATED_JSON),
        ]
    )
    client = client_for(transport, clock, min_interval_seconds=0)

    with caplog.at_level(logging.INFO, logger="marketresearch.sources.base"):
        result = client.get(SIMULATED_URL)

    assert result.status_code == 200
    assert len(transport.calls) == 2
    assert clock.sleeps == [2.0]
    assert "HTTP status retry" in caplog.text
    assert "HTTP request succeeded" in caplog.text


def test_synthetic_network_retries_use_bounded_exponential_backoff() -> None:
    clock = SyntheticClock()
    transport = SyntheticTransport(
        [
            URLError("simulated network failure"),
            URLError("simulated network failure"),
            response(200),
        ]
    )
    client = client_for(
        transport,
        clock,
        max_attempts=3,
        backoff_initial_seconds=0.25,
        backoff_max_seconds=1,
        min_interval_seconds=0,
    )

    assert client.get(SIMULATED_URL).status_code == 200
    assert clock.sleeps == [0.25, 0.5]
    assert len(transport.calls) == 3


def test_synthetic_client_paces_requests_per_host() -> None:
    clock = SyntheticClock()
    transport = SyntheticTransport([response(200), response(200), response(200)])
    client = client_for(transport, clock, min_interval_seconds=2)

    client.get(SIMULATED_URL)
    client.get("https://data.example.invalid/series")
    client.get("https://other.example.invalid/series")

    assert clock.sleeps == [2]


def test_synthetic_non_retryable_status_raises_with_response() -> None:
    clock = SyntheticClock()
    transport = SyntheticTransport([response(404), response(200)])
    client = client_for(transport, clock, max_attempts=3, min_interval_seconds=0)

    with pytest.raises(HttpStatusError, match="HTTP 404") as error:
        client.get(SIMULATED_URL)

    assert error.value.status_code == 404
    assert error.value.attempts == 1
    assert len(transport.calls) == 1


def test_synthetic_non_idempotent_request_is_not_retried() -> None:
    clock = SyntheticClock()
    transport = SyntheticTransport([response(503), response(200)])
    client = client_for(transport, clock, max_attempts=4, min_interval_seconds=0)

    with pytest.raises(HttpStatusError) as error:
        client.request("POST", SIMULATED_URL, body=b"simulated payload")

    assert error.value.attempts == 1
    assert len(transport.calls) == 1


def test_synthetic_error_logs_hide_query_credentials(caplog: pytest.LogCaptureFixture) -> None:
    clock = SyntheticClock()
    transport = SyntheticTransport([URLError("simulated secret-bearing URL")])
    client = client_for(transport, clock, max_attempts=1, min_interval_seconds=0)
    secret_url = f"{SIMULATED_URL}?api_key=SIMULATED_SECRET"

    with caplog.at_level(logging.ERROR, logger="marketresearch.sources.base"):
        with pytest.raises(HttpRequestError, match="failed after 1 attempt"):
            client.get(secret_url)

    assert "SIMULATED_SECRET" not in caplog.text
    assert "api_key" not in caplog.text
    assert "data.example.invalid" in caplog.text


@pytest.mark.parametrize(
    "options",
    [
        {"timeout": 0},
        {"timeout": float("nan")},
        {"max_attempts": 0},
        {"backoff_initial_seconds": -1},
        {"backoff_initial_seconds": 2, "backoff_max_seconds": 1},
        {"min_interval_seconds": -1},
        {"min_interval_seconds": float("inf")},
    ],
)
def test_synthetic_invalid_client_settings_are_rejected(options: dict[str, float]) -> None:
    with pytest.raises(ValueError):
        HttpClient(**options)

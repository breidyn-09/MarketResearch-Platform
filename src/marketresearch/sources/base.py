"""A rate-limited HTTP client for external market-data sources."""

from __future__ import annotations

import json
import logging
import math
import socket
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit, urlunsplit
from urllib.request import Request, urlopen

logger = logging.getLogger(__name__)

QueryValue = str | int | float | bool | Sequence[str | int | float | bool]
RetryableErrors = (URLError, TimeoutError, socket.timeout, OSError)
DEFAULT_RETRY_STATUSES = frozenset({408, 425, 429, 500, 502, 503, 504})
RETRYABLE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


@dataclass(frozen=True, slots=True)
class HttpResponse:
    """A buffered response from an HTTP data source."""

    status_code: int
    headers: Mapping[str, str]
    body: bytes

    def json(self) -> object:
        """Decode a JSON response body."""
        return json.loads(self.body)


class HttpTransport(Protocol):
    """Transport interface kept replaceable for deterministic tests."""

    def send(self, request: Request, *, timeout: float) -> HttpResponse:
        """Send one prepared request and buffer its response."""


class UrllibTransport:
    """Standard-library HTTP transport."""

    def send(self, request: Request, *, timeout: float) -> HttpResponse:
        try:
            with urlopen(request, timeout=timeout) as response:
                return HttpResponse(
                    status_code=response.status,
                    headers=dict(response.headers.items()),
                    body=response.read(),
                )
        except HTTPError as error:
            try:
                return HttpResponse(
                    status_code=error.code,
                    headers=dict(error.headers.items()) if error.headers is not None else {},
                    body=error.read(),
                )
            finally:
                error.close()


class HttpRequestError(RuntimeError):
    """A request failed at the transport layer after configured attempts."""


class HttpStatusError(HttpRequestError):
    """The server returned a non-success status that was not retried further."""

    def __init__(self, method: str, host: str, response: HttpResponse, attempts: int) -> None:
        self.response = response
        self.status_code = response.status_code
        self.attempts = attempts
        super().__init__(
            f"{method} request to {host} returned HTTP {response.status_code} "
            f"after {attempts} attempt(s)"
        )


class HttpClient:
    """Make bounded HTTP requests with per-host pacing, retries, and safe logs.

    Only idempotent read methods are retried. The per-host default is one
    request per second; a source can choose a longer interval when its terms
    require it. Request URLs, query values, headers, and bodies are never logged.
    """

    def __init__(
        self,
        *,
        timeout: float = 15.0,
        max_attempts: int = 3,
        backoff_initial_seconds: float = 0.5,
        backoff_max_seconds: float = 8.0,
        min_interval_seconds: float = 1.0,
        retry_statuses: frozenset[int] = DEFAULT_RETRY_STATUSES,
        transport: HttpTransport | None = None,
        sleeper: Callable[[float], None] = time.sleep,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("timeout must be greater than zero")
        if max_attempts < 1:
            raise ValueError("max_attempts must be at least one")
        if (
            not math.isfinite(backoff_initial_seconds)
            or not math.isfinite(backoff_max_seconds)
            or backoff_initial_seconds < 0
            or backoff_max_seconds < 0
        ):
            raise ValueError("backoff durations must not be negative")
        if not math.isfinite(min_interval_seconds) or min_interval_seconds < 0:
            raise ValueError("min_interval_seconds must not be negative")
        if backoff_initial_seconds > backoff_max_seconds:
            raise ValueError("initial backoff must not exceed maximum backoff")
        self.timeout = timeout
        self.max_attempts = max_attempts
        self.backoff_initial_seconds = backoff_initial_seconds
        self.backoff_max_seconds = backoff_max_seconds
        self.min_interval_seconds = min_interval_seconds
        self.retry_statuses = retry_statuses
        self.transport = transport if transport is not None else UrllibTransport()
        self._sleep = sleeper
        self._monotonic = monotonic
        self._next_request_at: dict[str, float] = {}
        self._rate_lock = threading.Lock()

    def get(
        self,
        url: str,
        *,
        params: Mapping[str, QueryValue] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> HttpResponse:
        """Perform a rate-limited GET request, retrying transient failures."""
        return self.request("GET", url, params=params, headers=headers)

    def request(
        self,
        method: str,
        url: str,
        *,
        params: Mapping[str, QueryValue] | None = None,
        headers: Mapping[str, str] | None = None,
        body: bytes | None = None,
    ) -> HttpResponse:
        """Send a request and return its response or a sanitized error."""
        method = method.upper()
        parsed = urlsplit(url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError("URL must include an http or https scheme and host")
        if parsed.username is not None or parsed.password is not None:
            raise ValueError("credentials must not be embedded in the URL")
        host = parsed.netloc.lower()
        request_url = self._with_params(url, params)
        request_headers = {"User-Agent": "MarketResearch/0.1", **(headers or {})}
        request = Request(request_url, data=body, headers=request_headers, method=method)
        started_at = self._monotonic()
        attempts_allowed = self.max_attempts if method in RETRYABLE_METHODS else 1

        for attempt in range(1, attempts_allowed + 1):
            self._wait_for_host(host)
            try:
                response = self.transport.send(request, timeout=self.timeout)
            except RetryableErrors as error:
                if attempt == attempts_allowed:
                    logger.error(
                        "HTTP transport failed method=%s host=%s attempt=%s error_type=%s",
                        method,
                        host,
                        attempt,
                        type(error).__name__,
                    )
                    raise HttpRequestError(
                        f"{method} request to {host} failed after {attempt} attempt(s)"
                    ) from None
                delay = self._backoff(attempt)
                logger.warning(
                    "HTTP transport retry method=%s host=%s attempt=%s "
                    "error_type=%s delay_seconds=%.3f",
                    method,
                    host,
                    attempt,
                    type(error).__name__,
                    delay,
                )
                self._sleep(delay)
                continue

            elapsed = self._monotonic() - started_at
            if 200 <= response.status_code < 300:
                logger.info(
                    "HTTP request succeeded method=%s host=%s status=%s "
                    "attempt=%s elapsed_seconds=%.3f",
                    method,
                    host,
                    response.status_code,
                    attempt,
                    elapsed,
                )
                return response

            if response.status_code in self.retry_statuses and attempt < attempts_allowed:
                status_delay = self._retry_after(response)
                if status_delay is None:
                    status_delay = self._backoff(attempt)
                logger.warning(
                    "HTTP status retry method=%s host=%s status=%s "
                    "attempt=%s delay_seconds=%.3f",
                    method,
                    host,
                    response.status_code,
                    attempt,
                    status_delay,
                )
                self._sleep(status_delay)
                continue

            logger.warning(
                "HTTP request failed method=%s host=%s status=%s "
                "attempt=%s elapsed_seconds=%.3f",
                method,
                host,
                response.status_code,
                attempt,
                elapsed,
            )
            raise HttpStatusError(method, host, response, attempt)

        raise AssertionError("unreachable retry loop exit")

    def _wait_for_host(self, host: str) -> None:
        with self._rate_lock:
            now = self._monotonic()
            scheduled_at = max(now, self._next_request_at.get(host, now))
            self._next_request_at[host] = scheduled_at + self.min_interval_seconds
        delay = scheduled_at - now
        if delay > 0:
            self._sleep(delay)

    def _backoff(self, attempt: int) -> float:
        return min(
            self.backoff_initial_seconds * 2 ** (attempt - 1), self.backoff_max_seconds
        )

    def _retry_after(self, response: HttpResponse) -> float | None:
        value = next(
            (item for key, item in response.headers.items() if key.casefold() == "retry-after"),
            None,
        )
        if value is None:
            return None
        try:
            delay = float(value)
            return max(0.0, delay) if math.isfinite(delay) else None
        except ValueError:
            try:
                retry_at = parsedate_to_datetime(value)
            except (TypeError, ValueError, OverflowError):
                return None
            if retry_at.tzinfo is None:
                retry_at = retry_at.replace(tzinfo=UTC)
            return max(0.0, (retry_at - datetime.now(UTC)).total_seconds())

    @staticmethod
    def _with_params(url: str, params: Mapping[str, QueryValue] | None) -> str:
        if not params:
            return url
        parsed = urlsplit(url)
        encoded = urlencode(params, doseq=True)
        query = f"{parsed.query}&{encoded}" if parsed.query else encoded
        return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, query, ""))

"""GDELT DOC 2.0 article discovery client."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import cast

from marketresearch.sources.base import HttpClient

GDELT_DOC_API = "https://api.gdeltproject.org/api/v2/doc/doc"
GDELT_SOURCE_NAME = "GDELT DOC 2.0"
GDELT_DEFAULT_QUERY = (
    '(ECB OR "European Central Bank" OR FOMC OR "Federal Reserve" OR '
    'inflation OR CPI OR "nonfarm payrolls")'
)


@dataclass(frozen=True, slots=True)
class GdeltArticle:
    """An article discovered through GDELT, with provider metadata retained."""

    url: str
    title: str
    domain: str | None
    language: str | None
    source_country: str | None
    seen_time_utc: datetime | None
    raw_data_json: str


class GdeltSource:
    """Fetch a bounded, recent article list from the public GDELT DOC API."""

    def __init__(self, *, http: HttpClient | None = None) -> None:
        self.http = http if http is not None else HttpClient(min_interval_seconds=1.0)

    def fetch_articles(
        self,
        *,
        query: str = GDELT_DEFAULT_QUERY,
        timespan: str = "1d",
        max_records: int = 75,
    ) -> tuple[GdeltArticle, ...]:
        """Return recent article URLs for discovery, never as fact verification."""
        normalized_query = query.strip()
        if not normalized_query or len(normalized_query) > 500:
            raise ValueError("GDELT query must contain 1 to 500 characters")
        if not timespan.strip() or len(timespan) > 10:
            raise ValueError("GDELT timespan is invalid")
        if not 1 <= max_records <= 250:
            raise ValueError("GDELT max_records must be between 1 and 250")

        response = self.http.get(
            GDELT_DOC_API,
            params={
                "query": normalized_query,
                "mode": "artlist",
                "format": "json",
                "maxrecords": max_records,
                "timespan": timespan,
                "sort": "datedesc",
            },
            headers={"Accept": "application/json"},
        )
        if len(response.body) > 5_000_000:
            raise ValueError("GDELT response exceeded the 5 MB safety limit")
        try:
            payload = response.json()
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("GDELT returned a response that is not valid JSON") from exc
        if not isinstance(payload, dict) or not isinstance(payload.get("articles"), list):
            raise ValueError("GDELT returned an invalid article-list response")

        articles: list[GdeltArticle] = []
        for raw in cast(list[object], payload["articles"]):
            if not isinstance(raw, dict):
                raise ValueError("GDELT returned an invalid article record")
            row = cast(dict[str, object], raw)
            url = self._required_text(row, "url")
            title = self._required_text(row, "title")
            domain = self._optional_text(row, "domain")
            language = self._optional_text(row, "language")
            source_country = self._optional_text(row, "sourcecountry")
            seen_time = self._parse_seen_time(row.get("seendate"))
            articles.append(
                GdeltArticle(
                    url=url,
                    title=title,
                    domain=domain,
                    language=language,
                    source_country=source_country,
                    seen_time_utc=seen_time,
                    raw_data_json=json.dumps(
                        row, ensure_ascii=False, sort_keys=True, separators=(",", ":")
                    ),
                )
            )
        return tuple(articles)

    @staticmethod
    def _required_text(row: Mapping[str, object], name: str) -> str:
        value = row.get(name)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"GDELT article is missing {name}")
        return value.strip()

    @staticmethod
    def _optional_text(row: Mapping[str, object], name: str) -> str | None:
        value = row.get(name)
        return value.strip() if isinstance(value, str) and value.strip() else None

    @staticmethod
    def _parse_seen_time(value: object) -> datetime | None:
        if not isinstance(value, str) or not value.strip():
            return None
        try:
            parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            try:
                parsed = datetime.strptime(value.strip(), "%Y%m%d%H%M%S").replace(tzinfo=UTC)
            except ValueError:
                return None
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            return None
        return parsed.astimezone(UTC)

"""Discover recent news from GDELT and official RSS feeds."""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal, Protocol
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from marketresearch.config.settings import Settings
from marketresearch.db.connection import transaction
from marketresearch.db.migrate import migrate_database
from marketresearch.db.repositories.events import EventsRepository
from marketresearch.db.repositories.records import (
    EntityInput,
    Event,
    EventClaimInput,
    EventEntityLink,
    EventInput,
    EventSource,
    EventSourceInput,
)
from marketresearch.ingest.claims import extract_claim_candidates
from marketresearch.sources.gdelt import GDELT_DEFAULT_QUERY, GDELT_SOURCE_NAME, GdeltSource
from marketresearch.sources.rss import RSS_FEEDS, RSSSource

_TRACKING_QUERY_KEYS = frozenset({"fbclid", "gclid", "mc_cid", "mc_eid"})
_ORIGIN_METHODS = Literal[
    "UNRESOLVED",
    "EXPLICIT_ORIGINAL_URL",
    "EXPLICIT_CANONICAL_URL",
    "OFFICIAL_FEED_ITEM",
]
_SPACE_PATTERN = re.compile(r"\s+")
_PUNCTUATION_PATTERN = re.compile(r"[^\w\s]", flags=re.UNICODE)
_ENTITY_TERMS: tuple[
    tuple[str, Literal["COUNTRY", "ORGANIZATION", "INSTITUTION"], tuple[str, ...]], ...
] = (
    ("European Central Bank", "INSTITUTION", ("ecb", "european central bank")),
    ("Federal Reserve", "INSTITUTION", ("federal reserve", "fomc", "fed")),
    ("Bureau of Labor Statistics", "INSTITUTION", ("bureau of labor statistics", "bls")),
    ("Eurostat", "INSTITUTION", ("eurostat",)),
    ("United States", "COUNTRY", ("united states", "u.s.", "us economy")),
    ("Euro area", "COUNTRY", ("euro area", "eurozone")),
    ("China", "COUNTRY", ("china",)),
    ("Russia", "COUNTRY", ("russia",)),
    ("Ukraine", "COUNTRY", ("ukraine",)),
    ("Iran", "COUNTRY", ("iran",)),
    ("Israel", "COUNTRY", ("israel",)),
    ("Palestine", "COUNTRY", ("palestine",)),
    ("Taiwan", "COUNTRY", ("taiwan",)),
    ("North Korea", "COUNTRY", ("north korea",)),
    ("South Korea", "COUNTRY", ("south korea",)),
    ("Japan", "COUNTRY", ("japan",)),
    ("United Kingdom", "COUNTRY", ("united kingdom", "britain", "uk")),
    ("France", "COUNTRY", ("france",)),
    ("Germany", "COUNTRY", ("germany",)),
    ("NATO", "ORGANIZATION", ("nato",)),
    ("United Nations", "ORGANIZATION", ("united nations", "u.n.")),
    ("European Union", "ORGANIZATION", ("european union", "eu")),
)

_GEOPOLITICAL_RELATIONSHIP_TERMS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "ARMED_CONFLICT",
        (
            "armed conflict",
            "military strike",
            "missile attack",
            "airstrike",
            "invasion",
            "ceasefire violation",
        ),
    ),
    ("SANCTION", ("sanction", "sanctions", "embargo", "embargoes", "asset freeze")),
    (
        "TRADE_RESTRICTION",
        ("trade restriction", "tariff", "tariffs", "export control", "blockade"),
    ),
    ("AGREEMENT", ("treaty", "ceasefire", "peace agreement", "cooperation pact")),
    (
        "DIPLOMATIC_TENSION",
        ("expelled ambassador", "diplomatic tension", "diplomatic protest"),
    ),
)


@dataclass(frozen=True, slots=True)
class ExternalEventArticle:
    """Provider-neutral article fields ready for normalization and persistence."""

    source_name: str
    headline: str
    url: str
    summary: str | None
    published_time_utc: datetime | None
    discovered_at_utc: datetime
    language: str | None
    raw_data_json: str


@dataclass(frozen=True, slots=True)
class EventStreamResult:
    """Fetch outcome for one GDELT or RSS stream."""

    source_name: str
    articles_received: int
    error: str | None = None
    truncated: bool = False


@dataclass(frozen=True, slots=True)
class EventSourceCount:
    """Persistence counts attributed to one discovery stream."""

    source_name: str
    articles_received: int
    events_inserted: int
    duplicate_events: int
    sources_inserted: int
    duplicate_sources: int


@dataclass(frozen=True, slots=True)
class EventIngestSummary:
    """Counts and stream errors for one news ingestion run."""

    events_inserted: int
    duplicate_events: int
    sources_inserted: int
    duplicate_sources: int
    entity_links_inserted: int
    streams: tuple[EventStreamResult, ...]
    per_source: tuple[EventSourceCount, ...]
    claims_inserted: int = 0
    duplicate_claims: int = 0

    @property
    def failed_streams(self) -> int:
        return sum(item.error is not None for item in self.streams)


class EventWriter(Protocol):
    """The event repository operations used by the ingestor."""

    def add_event(self, event: EventInput) -> int | None: ...

    def get_event_by_hash(self, content_hash: str, *, as_of: datetime) -> Event | None: ...

    def add_source(self, source: EventSourceInput) -> int | None: ...

    def get_source_by_url_hash(
        self, event_id: int, url_hash: str, *, as_of: datetime
    ) -> EventSource | None: ...

    def add_claim(self, claim: EventClaimInput) -> int | None: ...

    def ensure_entity(self, entity: EntityInput) -> int: ...

    def link_entity(self, link: EventEntityLink) -> bool: ...


class EventIngestor:
    """Normalize article availability and persist idempotent event evidence."""

    def __init__(self, repository: EventWriter, *, source_ids: dict[str, int]) -> None:
        self.repository = repository
        self.source_ids = source_ids

    def ingest(
        self,
        articles: Sequence[ExternalEventArticle],
        *,
        stream_results: Sequence[EventStreamResult] = (),
    ) -> EventIngestSummary:
        """Persist articles and preserve separate event, publication, and known times."""
        event_inserted = duplicate_events = source_inserted = duplicate_sources = 0
        claims_inserted = duplicate_claims = 0
        entity_links_inserted = 0
        counts: dict[str, list[int]] = {}

        for article in articles:
            source_id = self.source_ids.get(article.source_name)
            if source_id is None:
                raise ValueError(f"Unknown event source: {article.source_name}")
            discovered = _utc_millisecond(article.discovered_at_utc)
            published = _valid_published_time(article.published_time_utc, discovered)
            known = max(discovered, published) if published is not None else discovered
            headline = _headline(article.headline)
            url = normalize_article_url(article.url)
            event_kind, relationship_type = _classify_event(headline)
            content_hash = _content_hash(headline)
            url_hash = hashlib.sha256(url.encode("utf-8")).hexdigest()
            raw_data_json = _with_ingest_metadata(article.raw_data_json, article.source_name)

            event_id = self.repository.add_event(
                EventInput(
                    event_kind=event_kind,
                    event_time_utc=None,
                    published_time_utc=published,
                    known_time_utc=known,
                    discovered_at_utc=max(discovered, known),
                    headline=headline,
                    summary=article.summary,
                    language=_language(article.language),
                    event_type=relationship_type,
                    relationship_type=relationship_type,
                    claim_status="REPORT",
                    content_hash=content_hash,
                    raw_data_json=raw_data_json,
                )
            )
            is_new_event = event_id is not None
            if event_id is None:
                existing = self.repository.get_event_by_hash(content_hash, as_of=known)
                event_id = existing.event_id if existing is not None else None
                if not isinstance(event_id, int):
                    raise RuntimeError("duplicate event was not available at its known time")
                duplicate_events += 1
            else:
                event_inserted += 1

            origin_url, origin_method = _source_origin(article, url)
            origin_group = (
                "origin:" + hashlib.sha256(origin_url.encode("utf-8")).hexdigest()
                if origin_url is not None and origin_method.startswith("EXPLICIT_")
                else None
            )
            event_source_id = self.repository.add_source(
                EventSourceInput(
                    event_id=event_id,
                    source_id=source_id,
                    url=url,
                    url_hash=url_hash,
                    published_time_utc=published,
                    is_original_source=origin_method == "OFFICIAL_FEED_ITEM"
                    or (origin_method == "EXPLICIT_ORIGINAL_URL" and origin_url == url),
                    independence_group=origin_group,
                    origin_url=origin_url,
                    origin_method=origin_method,
                    known_time_utc=known,
                )
            )
            claim_available_time = known
            claim_published_time = published
            source_counts = counts.setdefault(article.source_name, [0, 0, 0, 0, 0])
            source_counts[0] += 1
            if event_source_id is None:
                duplicate_sources += 1
                source_counts[4] += 1
                stored_source = self.repository.get_source_by_url_hash(
                    event_id, url_hash, as_of=known
                )
                if stored_source is None:
                    raise RuntimeError("duplicate event source was not available at its known time")
                event_source_id = stored_source.event_source_id
                if not isinstance(event_source_id, int) or event_source_id <= 0:
                    raise RuntimeError("event source lookup returned an invalid ID")
                claim_available_time = stored_source.known_time_utc
                claim_published_time = stored_source.published_time_utc
            else:
                source_inserted += 1
                source_counts[3] += 1

            for candidate in extract_claim_candidates(article.headline, article.summary):
                claim_id = self.repository.add_claim(
                    EventClaimInput(
                        event_source_id=event_source_id,
                        claim_text=candidate.text,
                        claim_hash=candidate.text_hash,
                        attribution_role=candidate.attribution_role,
                        attributed_actor_text=candidate.attributed_actor_text,
                        attributed_actor_role=candidate.attributed_actor_role,
                        structured_subject=candidate.structured_subject,
                        structured_period=candidate.structured_period,
                        structured_value=candidate.structured_value,
                        structured_actor=candidate.structured_actor,
                        structured_action=candidate.structured_action,
                        structured_target=candidate.structured_target,
                        structured_place=candidate.structured_place,
                        quantity_text=candidate.quantity_text,
                        unit_text=candidate.unit_text,
                        period_text=candidate.period_text,
                        extraction_confidence=candidate.extraction_confidence,
                        extraction_method=candidate.extraction_method,
                        extractor_version="1.1.0",
                        published_time_utc=claim_published_time,
                        available_time_utc=claim_available_time,
                        observed_time_utc=discovered,
                        extracted_time_utc=discovered,
                        known_time_utc=max(claim_available_time, discovered),
                    )
                )
                if claim_id is None:
                    duplicate_claims += 1
                else:
                    claims_inserted += 1

            for entity_name, entity_type in _mentioned_entities(headline):
                entity_id = self.repository.ensure_entity(
                    EntityInput(name=entity_name, entity_type=entity_type)
                )
                if self.repository.link_entity(
                    EventEntityLink(
                        event_id=event_id,
                        entity_id=entity_id,
                        role="MENTIONS",
                        known_time_utc=known,
                    )
                ):
                    entity_links_inserted += 1

            if is_new_event:
                source_counts[1] += 1
            else:
                source_counts[2] += 1

        # Counts per source are derived from this run, not historical database state.
        per_source = tuple(
            EventSourceCount(
                source_name=name,
                articles_received=value[0],
                events_inserted=value[1],
                duplicate_events=value[2],
                sources_inserted=value[3],
                duplicate_sources=value[4],
            )
            for name, value in sorted(counts.items())
        )
        return EventIngestSummary(
            events_inserted=event_inserted,
            duplicate_events=duplicate_events,
            sources_inserted=source_inserted,
            duplicate_sources=duplicate_sources,
            entity_links_inserted=entity_links_inserted,
            streams=tuple(stream_results),
            per_source=per_source,
            claims_inserted=claims_inserted,
            duplicate_claims=duplicate_claims,
        )


def fetch_event_articles(
    *,
    gdelt_source: GdeltSource | None = None,
    rss_source: RSSSource | None = None,
    gdelt_query: str = GDELT_DEFAULT_QUERY,
) -> tuple[tuple[ExternalEventArticle, ...], tuple[EventStreamResult, ...]]:
    """Fetch GDELT and all official feeds independently, retaining partial success."""
    gdelt = gdelt_source or GdeltSource()
    rss = rss_source or RSSSource()
    articles: list[ExternalEventArticle] = []
    results: list[EventStreamResult] = []

    try:
        received = gdelt.fetch_articles(query=gdelt_query)
        discovered = _utc_millisecond(datetime.now(UTC))
        for gdelt_item in received:
            articles.append(
                ExternalEventArticle(
                    source_name=GDELT_SOURCE_NAME,
                    headline=gdelt_item.title,
                    url=gdelt_item.url,
                    summary=None,
                    published_time_utc=None,
                    discovered_at_utc=discovered,
                    language=gdelt_item.language,
                    raw_data_json=gdelt_item.raw_data_json,
                )
            )
        results.append(EventStreamResult(GDELT_SOURCE_NAME, len(received)))
    except (RuntimeError, ValueError, OSError) as exc:
        results.append(EventStreamResult(GDELT_SOURCE_NAME, 0, _safe_error(exc)))

    for feed in RSS_FEEDS:
        try:
            dataset = rss.fetch_feed(feed)
            discovered = _utc_millisecond(datetime.now(UTC))
            for rss_item in dataset.items:
                articles.append(
                    ExternalEventArticle(
                        source_name=feed.source_name,
                        headline=rss_item.title,
                        url=rss_item.url,
                        summary=rss_item.summary,
                        published_time_utc=rss_item.published_time_utc,
                        discovered_at_utc=discovered,
                        language=rss_item.language,
                        raw_data_json=rss_item.raw_data_json,
                    )
                )
            results.append(
                EventStreamResult(
                    feed.source_name,
                    len(dataset.items),
                    truncated=dataset.truncated,
                )
            )
        except (RuntimeError, ValueError, OSError) as exc:
            results.append(EventStreamResult(feed.source_name, 0, _safe_error(exc)))

    if not articles:
        failures = sum(item.error is not None for item in results)
        if failures:
            raise RuntimeError(
                f"all event feeds failed or returned no articles ({failures} errors)"
            )
    return tuple(articles), tuple(results)


def ingest_events_database(settings: Settings) -> EventIngestSummary:
    """Fetch public sources and save their events in one SQL Server transaction."""
    articles, stream_results = fetch_event_articles()
    successful_sources = {item.source_name for item in stream_results if item.error is None}
    if not articles:
        return EventIngestSummary(0, 0, 0, 0, 0, stream_results, ())

    migrate_database(settings)
    with transaction(settings) as connection:
        cursor = connection.cursor()
        source_ids: dict[str, int] = {}
        try:
            for source_name in sorted(successful_sources):
                cursor.execute("SELECT SourceId FROM dbo.Sources WHERE Name = ?", source_name)
                row = cursor.fetchone()
                if row is None:
                    raise RuntimeError(f"Database is missing seeded source: {source_name}")
                source_id = int(str(row[0]))
                source_ids[source_name] = source_id
                cursor.execute("UPDATE dbo.Sources SET IsActive = 1 WHERE SourceId = ?", source_id)
        finally:
            cursor.close()
        summary = EventIngestor(EventsRepository(connection), source_ids=source_ids).ingest(
            articles, stream_results=stream_results
        )
    return summary


def normalize_article_url(value: str) -> str:
    """Canonicalize a public HTTP(S) article URL without fetching it."""
    parsed = urlsplit(value.strip())
    if parsed.scheme.casefold() not in {"http", "https"} or not parsed.hostname:
        raise ValueError("article URL must use http or https and include a host")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("article URL must not contain credentials")
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("article URL contains an invalid port") from exc
    hostname = parsed.hostname.encode("idna").decode("ascii").casefold()
    if len(hostname) > 140:
        raise ValueError("article URL host is too long")
    scheme = parsed.scheme.casefold()
    url_host = f"[{hostname}]" if ":" in hostname else hostname
    netloc = url_host if port is None or (scheme == "https" and port == 443) or (
        scheme == "http" and port == 80
    ) else f"{url_host}:{port}"
    query = [
        (key, item)
        for key, item in parse_qsl(parsed.query, keep_blank_values=True)
        if not key.casefold().startswith("utm_") and key.casefold() not in _TRACKING_QUERY_KEYS
    ]
    path = parsed.path or "/"
    normalized = urlunsplit((scheme, netloc, path, urlencode(sorted(query)), ""))
    if len(normalized) > 1_000:
        raise ValueError("article URL exceeds the 1,000 character database limit")
    return normalized


def _headline(value: str) -> str:
    result = _SPACE_PATTERN.sub(" ", value).strip()
    if not result:
        raise ValueError("article headline cannot be empty")
    return result[:500]


def _content_hash(headline: str) -> str:
    normalized = unicodedata.normalize("NFKC", headline).casefold()
    normalized = _PUNCTUATION_PATTERN.sub(" ", normalized)
    normalized = _SPACE_PATTERN.sub(" ", normalized).strip()
    return hashlib.sha256(f"NEWS\0{normalized}".encode()).hexdigest()


def _utc_millisecond(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("event time must include a timezone")
    normalized = value.astimezone(UTC)
    return normalized.replace(microsecond=normalized.microsecond // 1_000 * 1_000)


def _valid_published_time(value: datetime | None, discovered: datetime) -> datetime | None:
    if value is None:
        return None
    published = _utc_millisecond(value)
    return published if published <= discovered else None


def _language(value: str | None) -> str | None:
    normalized = value.strip().replace("_", "-") if value else ""
    return normalized[:10] or None


def _mentioned_entities(
    headline: str,
) -> tuple[tuple[str, Literal["COUNTRY", "ORGANIZATION", "INSTITUTION"]], ...]:
    folded = unicodedata.normalize("NFKC", headline).casefold()
    found: list[tuple[str, Literal["COUNTRY", "ORGANIZATION", "INSTITUTION"]]] = []
    for name, entity_type, terms in _ENTITY_TERMS:
        for term in terms:
            if re.search(rf"(?<!\w){re.escape(term)}(?!\w)", folded):
                found.append((name, entity_type))
                break
    return tuple(found)


def _classify_event(headline: str) -> tuple[Literal["NEWS", "GEOPOLITICAL"], str | None]:
    """Route only explicit geopolitical event language with a named actor mention.

    This is a conservative ingestion rule, not event extraction or fact verification.
    A country mention by itself never changes the event kind.
    """
    folded = unicodedata.normalize("NFKC", headline).casefold()
    has_named_political_entity = any(
        entity_type in {"COUNTRY", "ORGANIZATION"}
        for _, entity_type in _mentioned_entities(headline)
    )
    if not has_named_political_entity:
        return "NEWS", None
    for relationship, terms in _GEOPOLITICAL_RELATIONSHIP_TERMS:
        if any(re.search(rf"(?<!\w){re.escape(term)}(?!\w)", folded) for term in terms):
            return "GEOPOLITICAL", relationship
    return "NEWS", None


def _with_ingest_metadata(raw_data_json: str, source_name: str) -> str:
    try:
        raw = json.loads(raw_data_json)
    except (TypeError, ValueError) as exc:
        raise ValueError("provider article data must be valid JSON") from exc
    return json.dumps(
        {"provider_data": raw, "discovery_source": source_name},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def _source_origin(
    article: ExternalEventArticle, article_url: str
) -> tuple[str | None, _ORIGIN_METHODS]:
    """Resolve lineage only from explicit provider fields or a known official feed."""
    try:
        raw = json.loads(article.raw_data_json)
    except (TypeError, ValueError):
        raw = {}
    if isinstance(raw, dict):
        values = {str(key).casefold(): value for key, value in raw.items()}
        origin_fields: tuple[tuple[str, _ORIGIN_METHODS], ...] = (
            ("original_source_url", "EXPLICIT_ORIGINAL_URL"),
            ("originalurl", "EXPLICIT_ORIGINAL_URL"),
            ("original_url", "EXPLICIT_ORIGINAL_URL"),
            ("canonical_url", "EXPLICIT_CANONICAL_URL"),
            ("canonicalurl", "EXPLICIT_CANONICAL_URL"),
        )
        for key, method in origin_fields:
            value = values.get(key)
            if not isinstance(value, str) or not value.strip():
                continue
            try:
                return normalize_article_url(value), method
            except ValueError:
                continue

    feed = next((item for item in RSS_FEEDS if item.source_name == article.source_name), None)
    if feed is not None:
        feed_host = urlsplit(feed.url).hostname
        article_host = urlsplit(article_url).hostname
        if feed_host and article_host and feed_host.casefold() == article_host.casefold():
            return article_url, "OFFICIAL_FEED_ITEM"
    return None, "UNRESOLVED"


def _safe_error(exc: Exception) -> str:
    return f"{type(exc).__name__}: {str(exc)[:250]}"

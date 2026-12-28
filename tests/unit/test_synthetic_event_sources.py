"""Synthetic GDELT, RSS, and event normalization tests; no network or SQL required."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request

import pytest

from marketresearch.db.repositories.records import (
    EntityInput,
    Event,
    EventClaimInput,
    EventEntityLink,
    EventInput,
    EventSource,
    EventSourceInput,
)
from marketresearch.ingest.events import (
    EventIngestor,
    ExternalEventArticle,
    normalize_article_url,
)
from marketresearch.sources.base import HttpClient, HttpResponse
from marketresearch.sources.gdelt import GDELT_DOC_API, GDELT_SOURCE_NAME, GdeltSource
from marketresearch.sources.rss import RSS_FEEDS, RSSSource


class SyntheticTransport:
    """Return marked fixture bodies and retain generated HTTP requests."""

    def __init__(self, bodies: list[bytes]) -> None:
        self.bodies = list(bodies)
        self.requests: list[Request] = []

    def send(self, request: Request, *, timeout: float) -> HttpResponse:
        del timeout
        self.requests.append(request)
        return HttpResponse(200, {"Content-Type": "application/json"}, self.bodies.pop(0))


class SyntheticEventRepository:
    """Replay-aware in-memory event repository using marked synthetic records."""

    def __init__(self) -> None:
        self.events: dict[str, tuple[int, EventInput]] = {}
        self.sources: dict[tuple[int, str], EventSourceInput] = {}
        self.claims: dict[tuple[int, str], EventClaimInput] = {}
        self.entities: dict[tuple[str, str], int] = {}
        self.entity_links: set[tuple[int, int, str]] = set()

    def add_event(self, event: EventInput) -> int | None:
        if event.content_hash in self.events:
            return None
        event_id = len(self.events) + 1
        self.events[event.content_hash] = (event_id, event)
        return event_id

    def get_event_by_hash(self, content_hash: str, *, as_of: datetime) -> Event | None:
        stored = self.events.get(content_hash)
        if stored is None or stored[1].known_time_utc > as_of:
            return None
        return Event(event_id=stored[0], **stored[1].model_dump())

    def add_source(self, source: EventSourceInput) -> int | None:
        key = (source.event_id, source.url_hash)
        if key in self.sources:
            return None
        self.sources[key] = source
        return len(self.sources)

    def get_source_by_url_hash(
        self, event_id: int, url_hash: str, *, as_of: datetime
    ) -> EventSource | None:
        stored = self.sources.get((event_id, url_hash))
        if stored is None or stored.known_time_utc > as_of:
            return None
        source_id = tuple(self.sources).index((event_id, url_hash)) + 1
        return EventSource(event_source_id=source_id, **stored.model_dump())

    def add_claim(self, claim: EventClaimInput) -> int | None:
        key = (claim.event_source_id, claim.claim_hash)
        if key in self.claims:
            return None
        self.claims[key] = claim
        return len(self.claims)

    def ensure_entity(self, entity: EntityInput) -> int:
        key = (entity.name, entity.entity_type)
        if key not in self.entities:
            self.entities[key] = len(self.entities) + 1
        return self.entities[key]

    def link_entity(self, link: EventEntityLink) -> bool:
        key = (link.event_id, link.entity_id, link.role)
        if key in self.entity_links:
            return False
        self.entity_links.add(key)
        return True


def _client(transport: SyntheticTransport) -> HttpClient:
    return HttpClient(transport=transport, min_interval_seconds=0)


def test_synthetic_gdelt_response_and_bounded_api_parameters() -> None:
    transport = SyntheticTransport(
        [
            json.dumps(
                {
                    "articles": [
                        {
                            "url": "https://www.example.test/story",
                            "title": "ECB changes policy",
                            "domain": "example.test",
                            "language": "English",
                            "sourcecountry": "United States",
                            "seendate": "20261217140000",
                        }
                    ]
                }
            ).encode()
        ]
    )
    source = GdeltSource(http=_client(transport))

    articles = source.fetch_articles(query="ECB", timespan="1d", max_records=15)

    assert len(articles) == 1
    assert articles[0].title == "ECB changes policy"
    assert articles[0].seen_time_utc == datetime(2026, 12, 17, 14, tzinfo=UTC)
    assert json.loads(articles[0].raw_data_json)["sourcecountry"] == "United States"
    request = transport.requests[0]
    assert urlsplit(request.full_url).scheme == "https"
    assert urlsplit(request.full_url).netloc == urlsplit(GDELT_DOC_API).netloc
    assert parse_qs(urlsplit(request.full_url).query) == {
        "query": ["ECB"],
        "mode": ["artlist"],
        "format": ["json"],
        "maxrecords": ["15"],
        "timespan": ["1d"],
        "sort": ["datedesc"],
    }


def test_synthetic_rss_and_atom_dates_and_dtd_rejection() -> None:
    rss_transport = SyntheticTransport(
        [
            b"<rss version='2.0'><channel><language>en</language><item>"
            b"<title>ECB raises rates</title><link>https://www.ecb.test/rate?utm_source=x</link>"
            b"<pubDate>Thu, 17 Dec 2026 10:00:00 +0000</pubDate>"
            b"<source url='https://institution.test/release/42'>Institution</source>"
            b"<description><![CDATA[Policy <b>update</b>]]></description>"
            b"</item></channel></rss>"
        ]
    )
    rss_item = RSSSource(http=_client(rss_transport)).fetch_feed(RSS_FEEDS[0]).items[0]
    assert rss_item.title == "ECB raises rates"
    assert rss_item.summary == "Policy update"
    assert rss_item.language == "en"
    assert rss_item.published_time_utc == datetime(2026, 12, 17, 10, tzinfo=UTC)
    assert json.loads(rss_item.raw_data_json)["original_source_url"] == (
        "https://institution.test/release/42"
    )
    assert json.loads(rss_item.raw_data_json)["original_source_name"] == "Institution"

    atom_transport = SyntheticTransport(
        [
            b"<feed xmlns='http://www.w3.org/2005/Atom'><entry><title>Fed holds rate</title>"
            b"<link href='https://fed.test/story' rel='alternate'/><updated>"
            b"2026-12-17T07:30:00-05:00</updated></entry></feed>"
        ]
    )
    atom_item = RSSSource(http=_client(atom_transport)).fetch_feed(RSS_FEEDS[1]).items[0]
    assert atom_item.published_time_utc == datetime(2026, 12, 17, 12, 30, tzinfo=UTC)

    dtd_transport = SyntheticTransport([b"<!DOCTYPE rss [<!ENTITY x 'bad'>]><rss/>"])
    with pytest.raises(ValueError, match="DTD or entity"):
        RSSSource(http=_client(dtd_transport)).fetch_feed(RSS_FEEDS[0])


def test_synthetic_rss_caps_large_feed_and_marks_truncation() -> None:
    entries = "".join(
        f"<item><title>Story {index}</title><link>https://news.test/{index}</link></item>"
        for index in range(1_001)
    )
    body = f"<rss><channel>{entries}</channel></rss>".encode()
    dataset = RSSSource(http=_client(SyntheticTransport([body]))).fetch_feed(RSS_FEEDS[0])

    assert len(dataset.items) == 1_000
    assert dataset.truncated


def test_event_ingestor_deduplicates_titles_and_links_provenance_idempotently() -> None:
    repository = SyntheticEventRepository()
    ingestor = EventIngestor(
        repository,
        source_ids={GDELT_SOURCE_NAME: 1, "ECB Press Releases RSS": 2},
    )
    discovered = datetime(2026, 12, 18, 12, tzinfo=UTC)
    older_publication = datetime(2026, 12, 17, 9, tzinfo=UTC)
    articles = (
        ExternalEventArticle(
            GDELT_SOURCE_NAME,
            "ECB raises rates.",
            "https://www.example.test/story?utm_campaign=x#top",
            None,
            None,
            discovered,
            "English",
            '{"provider":"gdelt"}',
        ),
        ExternalEventArticle(
            "ECB Press Releases RSS",
            "ECB raises rates!",
            "https://www.ecb.test/press/1?fbclid=abc",
            "Policy statement",
            older_publication,
            discovered,
            "en",
            '{"provider":"rss"}',
        ),
    )

    first = ingestor.ingest(articles)
    replay = ingestor.ingest(articles)

    assert first.events_inserted == 1
    assert first.duplicate_events == 1
    assert first.sources_inserted == 2
    assert first.duplicate_sources == 0
    assert first.entity_links_inserted == 1
    assert replay.events_inserted == 0
    assert replay.duplicate_events == 2
    assert replay.sources_inserted == 0
    assert replay.duplicate_sources == 2
    assert replay.entity_links_inserted == 0
    assert first.claims_inserted == 3
    assert replay.duplicate_claims == 3
    assert all(claim.extraction_status == "EXTRACTED" for claim in repository.claims.values())
    assert all(claim.known_time_utc == discovered for claim in repository.claims.values())
    stored_event = next(iter(repository.events.values()))[1]
    assert stored_event.known_time_utc == discovered
    assert stored_event.discovered_at_utc == discovered
    assert stored_event.published_time_utc is None
    assert len(repository.entity_links) == 1
    assert {link.independence_group for link in repository.sources.values()} == {None}
    assert {link.origin_method for link in repository.sources.values()} == {"UNRESOLVED"}
    assert all(not link.is_original_source for link in repository.sources.values())


def test_event_ingestor_retains_explicit_original_source_lineage() -> None:
    repository = SyntheticEventRepository()
    ingestor = EventIngestor(repository, source_ids={GDELT_SOURCE_NAME: 1})
    discovered = datetime(2026, 12, 18, 12, tzinfo=UTC)
    article = ExternalEventArticle(
        GDELT_SOURCE_NAME,
        "Policy rates changed.",
        "https://aggregator.example/report/9",
        None,
        None,
        discovered,
        "English",
        '{"original_url":"https://institution.example/releases/9?utm_source=wire"}',
    )

    ingestor.ingest((article,))

    source = next(iter(repository.sources.values()))
    assert source.origin_url == "https://institution.example/releases/9"
    assert source.origin_method == "EXPLICIT_ORIGINAL_URL"
    assert source.independence_group is not None
    assert source.is_original_source is False
    assert normalize_article_url("HTTPS://WWW.Example.test/a?utm_source=x&b=2#part") == (
        "https://www.example.test/a?b=2"
    )


def test_event_ingestor_uses_publication_time_when_not_future_and_ignores_future_time() -> None:
    repository = SyntheticEventRepository()
    ingestor = EventIngestor(repository, source_ids={GDELT_SOURCE_NAME: 1})
    discovered = datetime(2026, 12, 18, 12, tzinfo=UTC)
    publication = datetime(2026, 12, 18, 11, tzinfo=UTC)
    ingestor.ingest(
        (
            ExternalEventArticle(
                GDELT_SOURCE_NAME,
                "Routine market headline",
                "https://news.test/first",
                None,
                publication,
                discovered,
                None,
                "{}",
            ),
        )
    )
    event = next(iter(repository.events.values()))[1]
    assert event.published_time_utc == publication
    assert event.known_time_utc == discovered

    future = ExternalEventArticle(
        GDELT_SOURCE_NAME,
        "Another market headline",
        "https://news.test/second",
        None,
        datetime(2026, 12, 18, 13, tzinfo=UTC),
        discovered,
        None,
        "{}",
    )
    ingestor.ingest((future,))
    future_event = list(repository.events.values())[1][1]
    assert future_event.published_time_utc is None
    assert future_event.known_time_utc == discovered


def test_claim_added_after_migration_uses_extraction_time_not_old_source_availability() -> None:
    repository = SyntheticEventRepository()
    ingestor = EventIngestor(repository, source_ids={GDELT_SOURCE_NAME: 1})
    first_seen = datetime(2026, 12, 18, 12, tzinfo=UTC)
    reprocessed = first_seen + timedelta(days=2)
    article = ExternalEventArticle(
        GDELT_SOURCE_NAME,
        "Federal funds rate for 2026-11 was 5.25.",
        "https://news.test/fed-rate",
        None,
        None,
        first_seen,
        "en",
        "{}",
    )
    ingestor.ingest((article,))
    repository.claims.clear()  # Represents a pre-001f source link without a claim row.

    replay = ingestor.ingest((replace(article, discovered_at_utc=reprocessed),))

    assert replay.claims_inserted == 1
    claim = next(iter(repository.claims.values()))
    assert claim.available_time_utc == first_seen
    assert claim.observed_time_utc == reprocessed
    assert claim.extracted_time_utc == reprocessed
    assert claim.known_time_utc == reprocessed


def test_event_ingestor_routes_explicit_geopolitical_events_without_promoting_mentions() -> None:
    repository = SyntheticEventRepository()
    ingestor = EventIngestor(repository, source_ids={GDELT_SOURCE_NAME: 1})
    discovered = datetime(2026, 12, 18, 12, tzinfo=UTC)
    ingestor.ingest(
        (
            ExternalEventArticle(
                GDELT_SOURCE_NAME,
                "United States imposes sanctions on Russia",
                "https://news.test/sanctions",
                None,
                None,
                discovered,
                "en",
                "{}",
            ),
            ExternalEventArticle(
                GDELT_SOURCE_NAME,
                "United States inflation data surprises markets",
                "https://news.test/inflation",
                None,
                None,
                discovered,
                "en",
                "{}",
            ),
        )
    )

    events = {row.headline: row for _, row in repository.events.values()}
    geopolitical = events["United States imposes sanctions on Russia"]
    ordinary_news = events["United States inflation data surprises markets"]
    assert geopolitical.event_kind == "GEOPOLITICAL"
    assert geopolitical.relationship_type == "SANCTION"
    assert geopolitical.claim_status == "REPORT"
    assert ordinary_news.event_kind == "NEWS"
    assert ordinary_news.relationship_type is None


def test_article_url_rejects_credentials_and_non_http_schemes() -> None:
    with pytest.raises(ValueError, match="credentials"):
        normalize_article_url("https://user:pass@example.test/story")
    with pytest.raises(ValueError, match="http or https"):
        normalize_article_url("file:///private/story")

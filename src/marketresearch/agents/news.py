"""Transparent thematic news classification with provenance-aware importance."""

from __future__ import annotations

from collections.abc import Sequence
from math import exp
from typing import cast

from pydantic import AnyHttpUrl, Field, JsonValue

from marketresearch.agents.base import AgentContext
from marketresearch.db.repositories.records import Event, EventSource
from marketresearch.schemas.agents import AgentResult
from marketresearch.schemas.common import (
    AgentStatus,
    ContractModel,
    EvidenceRef,
    Probability,
    UtcDatetime,
)
from marketresearch.schemas.events import EntityView, EventSourceView, NewsEvent

NEWS_VERSION = "1.0.0"
_TOPIC_TERMS: dict[str, tuple[str, ...]] = {
    "EUR": ("eur", "euro", "eurozone", "euro area", "european central bank", "ecb"),
    "USD": ("usd", "dollar", "united states", "federal reserve", "fed", "fomc"),
    "ECB": ("ecb", "european central bank", "deposit facility", "eurozone"),
    "FED": ("federal reserve", "fomc", "fed funds", "fed rate"),
    "INFLATION": ("inflation", "cpi", "hicp", "consumer prices", "price growth"),
    "EMPLOYMENT": ("employment", "payroll", "jobs", "unemployment", "wages"),
    "RATES": ("interest rate", "policy rate", "yield", "bond", "basis points"),
    "GEOPOLITICS": ("war", "conflict", "sanction", "tariff", "election", "geopolitical"),
}


class NewsEntitySnapshot(ContractModel):
    """An entity link with the time it became available to the system."""

    entity: EntityView
    known_time_utc: UtcDatetime


class NewsEventSnapshot(ContractModel):
    """One stored event plus the linked records visible at the same cutoff."""

    event: Event
    sources: tuple[EventSource, ...] = ()
    entities: tuple[NewsEntitySnapshot, ...] = ()
    source_reliability: dict[int, Probability] = Field(default_factory=dict)


class NewsAgent:
    """Assign topics and an evidence-based importance score without sentiment."""

    name = "News"
    version = NEWS_VERSION
    stage = 10

    def analyze(self, context: AgentContext) -> AgentResult:
        raw_snapshots = context.data.get("news_events", ())
        if not isinstance(raw_snapshots, (list, tuple)) or any(
            not isinstance(item, NewsEventSnapshot) for item in raw_snapshots
        ):
            raise ValueError("news_events must contain NewsEventSnapshot records")
        snapshots = tuple(
            item
            for item in raw_snapshots
            if isinstance(item, NewsEventSnapshot)
            and item.event.known_time_utc <= context.as_of_utc
            and item.event.discovered_at_utc <= context.as_of_utc
        )
        by_hash: dict[str, list[NewsEventSnapshot]] = {}
        for snapshot in snapshots:
            by_hash.setdefault(snapshot.event.content_hash, []).append(snapshot)

        events: list[NewsEvent] = []
        event_details: list[dict[str, JsonValue]] = []
        evidence: list[EvidenceRef] = []
        for content_hash, duplicates in sorted(
            by_hash.items(),
            key=lambda item: min((row.event.known_time_utc, row.event.event_id) for row in item[1]),
        ):
            duplicates.sort(key=lambda item: (item.event.known_time_utc, item.event.event_id))
            representative = duplicates[0].event
            source_rows = _visible_sources(duplicates, context)
            entities_by_id = {
                link.entity.entity_id: link.entity
                for snapshot in duplicates
                for link in snapshot.entities
                if link.known_time_utc <= context.as_of_utc
            }
            entities = tuple(sorted(entities_by_id.values(), key=lambda item: item.entity_id))
            text = " ".join(
                part for part in (representative.headline, representative.summary or "") if part
            ).casefold()
            topics = _classify_topics(text)
            groups: dict[str, list[tuple[EventSource, float]]] = {}
            reliability_missing = 0
            reliability_lookup = {
                source_id: score
                for snapshot in duplicates
                for source_id, score in snapshot.source_reliability.items()
            }
            for source in source_rows:
                group = source.independence_group or f"source:{source.source_id}"
                if source.copy_of_event_source_id is not None:
                    continue
                score = reliability_lookup.get(source.source_id)
                if score is None:
                    reliability_missing += 1
                    score = 0.5
                groups.setdefault(group, []).append((source, score))
            group_scores = [max(score for _, score in rows) for rows in groups.values()]
            reliability = sum(group_scores) / len(group_scores) if group_scores else 0.35
            reference_time = (
                representative.published_time_utc
                or representative.event_time_utc
                or representative.known_time_utc
            )
            age_hours = max(0.0, (context.as_of_utc - reference_time).total_seconds() / 3600)
            recency = exp(-age_hours / 72)
            entity_match = _entity_relevance(text, entities, topics)
            importance = min(
                1.0,
                max(0.0, 0.45 * reliability + 0.30 * recency + 0.25 * entity_match),
            )
            source_views = tuple(
                EventSourceView(
                    source_id=source.source_id,
                    url=cast(AnyHttpUrl, source.url),
                    published_time_utc=source.published_time_utc,
                    is_original_source=source.is_original_source,
                    independence_group=source.independence_group,
                    origin_url=cast(AnyHttpUrl | None, source.origin_url),
                    origin_method=source.origin_method,
                    copy_of_event_source_id=source.copy_of_event_source_id,
                )
                for source in source_rows
            )
            event = NewsEvent(
                event_id=representative.event_id,
                headline=representative.headline,
                summary=representative.summary,
                claim_status=representative.claim_status,
                sources=source_views,
                entities=entities,
                topics=topics,
                importance=importance,
                sentiment=None,
                event_time_utc=representative.event_time_utc,
                published_time_utc=representative.published_time_utc,
                known_time_utc=representative.known_time_utc,
                discovered_at_utc=representative.discovered_at_utc,
            )
            events.append(event)
            event_details.append(
                {
                    "event_id": representative.event_id,
                    "content_hash": content_hash,
                    "independent_source_count": 0,
                    "publisher_group_count": len(groups),
                    "source_independence_unresolved": True,
                    "independence_groups": cast(list[JsonValue], sorted(groups)),
                    "reliability_score": reliability,
                    "reliability_missing_source_count": reliability_missing,
                    "recency_score": recency,
                    "entity_relevance_score": entity_match,
                }
            )
            evidence.append(
                EvidenceRef(
                    kind="event",
                    id=representative.event_id,
                    known_time_utc=representative.known_time_utc,
                    role="thematic news report",
                )
            )

        status: AgentStatus = "OK" if events else "PARTIAL"
        return AgentResult(
            agent_name=self.name,
            agent_version=self.version,
            status=status,
            as_of_utc=context.as_of_utc,
            observation=f"{len(events)} deduplicated cutoff-safe events classified by topic.",
            interpretation=(
                "Importance combines registered-source reliability, recency, and entity relevance. "
                "Topic classification does not establish whether a report is true."
            ),
            confidence=0.75 if events else 0.0,
            data={
                "events": cast(
                    list[JsonValue], [event.model_dump(mode="json") for event in events]
                ),
                "event_details": cast(list[JsonValue], event_details),
                "deduplication_key": "ContentHash",
                "sentiment_enabled": False,
            },
            evidence=tuple(evidence),
            errors=() if events else ("no news event was known by the cutoff",),
        )


def _visible_sources(
    snapshots: Sequence[NewsEventSnapshot], context: AgentContext
) -> tuple[EventSource, ...]:
    unique: dict[int, EventSource] = {}
    for snapshot in snapshots:
        for source in snapshot.sources:
            if (
                source.known_time_utc <= context.as_of_utc
                and (
                    source.published_time_utc is None
                    or source.published_time_utc <= context.as_of_utc
                )
            ):
                unique[source.event_source_id] = source
    return tuple(sorted(unique.values(), key=lambda item: item.event_source_id))


def _classify_topics(text: str) -> tuple[str, ...]:
    return tuple(
        topic
        for topic, terms in _TOPIC_TERMS.items()
        if any(term in text for term in terms)
    )


def _entity_relevance(
    text: str, entities: tuple[EntityView, ...], topics: tuple[str, ...]
) -> float:
    if any(entity.name.casefold() in text for entity in entities):
        return 1.0
    if entities and any(
        entity.iso_code and entity.iso_code.casefold() in text for entity in entities
    ):
        return 0.85
    if "EUR" in topics or "USD" in topics:
        return 0.65
    return 0.35

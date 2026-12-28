"""Events and time-qualified source, entity, and asset links."""

from __future__ import annotations

from datetime import datetime

from marketresearch.db.repositories.base import (
    Repository,
    RepositoryIntegrityError,
    columns_for,
    sql_cutoff,
)
from marketresearch.db.repositories.records import (
    EntityInput,
    Event,
    EventAssetLink,
    EventClaim,
    EventClaimInput,
    EventClaimMetadata,
    EventEntityDetail,
    EventEntityLink,
    EventInput,
    EventKind,
    EventSource,
    EventSourceInput,
    EventSourceMetadata,
)
from marketresearch.schemas.common import ContractModel, PositiveId


class _EntityId(ContractModel):
    entity_id: PositiveId


class EventsRepository(Repository):
    def add_event(self, event: EventInput) -> int | None:
        return self._insert("Events", event, "event_id", ("content_hash",))

    def get_event_by_hash(self, content_hash: str, *, as_of: datetime) -> Event | None:
        """Find an idempotently stored event only if it was known by the cutoff."""
        return self._one(
            Event,
            f"""SELECT {columns_for(Event, "e")} FROM dbo.Events AS e
                WHERE e.ContentHash = ? AND e.KnownTimeUtc <= ?""",
            content_hash,
            sql_cutoff(as_of),
        )

    def get_event(self, event_id: int, *, as_of: datetime) -> Event | None:
        return self._one(
            Event,
            f"""SELECT {columns_for(Event, "e")} FROM dbo.Events AS e
                WHERE e.EventId = ? AND e.KnownTimeUtc <= ?""",
            event_id,
            sql_cutoff(as_of),
        )

    def list_events(
        self,
        *,
        as_of: datetime,
        kind: EventKind,
        asset_id: int | None = None,
    ) -> tuple[Event, ...]:
        cutoff = sql_cutoff(as_of)
        asset_filter = (
            ""
            if asset_id is None
            else """
            AND EXISTS (SELECT 1 FROM dbo.EventAssets AS ea
                        WHERE ea.EventId = e.EventId AND ea.AssetId = ? AND ea.KnownTimeUtc <= ?)
        """
        )
        params: list[object] = [kind, cutoff]
        if asset_id is not None:
            params.extend((asset_id, cutoff))
        return self._all(
            Event,
            f"""SELECT {columns_for(Event, "e")} FROM dbo.Events AS e
                WHERE e.EventKind = ? AND e.KnownTimeUtc <= ? {asset_filter}
                ORDER BY e.KnownTimeUtc, e.EventId""",
            *params,
        )

    def ensure_entity(self, entity: EntityInput) -> int:
        inserted = self._insert("Entities", entity, "entity_id", ("name", "entity_type"))
        if inserted is not None:
            return inserted
        row = self._one(
            _EntityId,
            """SELECT EntityId AS entity_id FROM dbo.Entities WHERE Name = ? AND EntityType = ?""",
            entity.name,
            entity.entity_type,
        )
        if row is None:
            raise RepositoryIntegrityError("entity disappeared after insert")
        return row.entity_id

    def _require_event(self, event_id: int, known_time: datetime) -> None:
        if self.get_event(event_id, as_of=known_time) is None:
            raise RepositoryIntegrityError("event was not known at the link's known time")

    def add_source(self, source: EventSourceInput) -> int | None:
        self._require_event(source.event_id, source.known_time_utc)
        if source.copy_of_event_source_id is not None:
            original = self.get_source(source.copy_of_event_source_id, as_of=source.known_time_utc)
            if original is None or original.event_id != source.event_id:
                raise RepositoryIntegrityError("original source must be known for the same event")
        return self._insert("EventSources", source, "event_source_id", ("event_id", "url_hash"))

    def get_source(self, event_source_id: int, *, as_of: datetime) -> EventSource | None:
        cutoff = sql_cutoff(as_of)
        return self._one(
            EventSource,
            f"""SELECT {columns_for(EventSource, "s")} FROM dbo.EventSources AS s
                JOIN dbo.Events AS e ON e.EventId = s.EventId
                WHERE s.EventSourceId = ? AND s.KnownTimeUtc <= ? AND e.KnownTimeUtc <= ?""",
            event_source_id,
            cutoff,
            cutoff,
        )

    def get_source_by_url_hash(
        self, event_id: int, url_hash: str, *, as_of: datetime
    ) -> EventSource | None:
        """Resolve an idempotent source link only when it was known by the cutoff."""
        cutoff = sql_cutoff(as_of)
        return self._one(
            EventSource,
            f"""SELECT {columns_for(EventSource, "s")} FROM dbo.EventSources AS s
                JOIN dbo.Events AS e ON e.EventId = s.EventId
                WHERE s.EventId = ? AND s.UrlHash = ?
                  AND s.KnownTimeUtc <= ? AND e.KnownTimeUtc <= ?""",
            event_id,
            url_hash,
            cutoff,
            cutoff,
        )

    def add_claim(self, claim: EventClaimInput) -> int | None:
        """Store one claim excerpt once for its original publication source."""
        source = self.get_source(claim.event_source_id, as_of=claim.known_time_utc)
        if source is None:
            raise RepositoryIntegrityError("claim source was not known at the claim cutoff")
        if source.known_time_utc != claim.available_time_utc:
            raise RepositoryIntegrityError("claim availability must match its source link")
        if source.published_time_utc != claim.published_time_utc:
            raise RepositoryIntegrityError("claim publication time must match its source link")
        return self._insert(
            "EventClaims",
            claim,
            "claim_id",
            ("event_source_id", "claim_hash", "extractor_version"),
        )

    def list_claims(self, event_id: int, *, as_of: datetime) -> tuple[EventClaimMetadata, ...]:
        """List exact claim excerpts with source provenance visible at the cutoff."""
        return self._list_claims(as_of=as_of, event_id=event_id)

    def list_all_claims(self, *, as_of: datetime) -> tuple[EventClaimMetadata, ...]:
        """Load all cutoff-visible claims in one query for agent data preparation."""
        return self._list_claims(as_of=as_of)

    def _list_claims(
        self, *, as_of: datetime, event_id: int | None = None
    ) -> tuple[EventClaimMetadata, ...]:
        cutoff = sql_cutoff(as_of)
        event_filter = "" if event_id is None else "es.EventId = ? AND "
        cutoff_params = (cutoff, cutoff, cutoff, cutoff, cutoff, cutoff, cutoff)
        params: tuple[object, ...] = (
            cutoff_params if event_id is None else (event_id, *cutoff_params)
        )
        return self._all(
            EventClaimMetadata,
            f"""SELECT {columns_for(EventClaim, "c")},
                      es.EventId AS event_id, es.SourceId AS source_id,
                      es.IndependenceGroup AS independence_group,
                      src.Name AS source_name,
                      es.Url AS source_url, es.OriginUrl AS original_source_url,
                      es.OriginMethod AS origin_method,
                      es.CopyOfEventSourceId AS copy_of_event_source_id
                FROM dbo.EventClaims AS c
                JOIN dbo.EventSources AS es ON es.EventSourceId = c.EventSourceId
                JOIN dbo.Events AS e ON e.EventId = es.EventId
                JOIN dbo.Sources AS src ON src.SourceId = es.SourceId
                WHERE {event_filter}c.KnownTimeUtc <= ? AND c.AvailableTimeUtc <= ?
                  AND c.ObservedTimeUtc <= ? AND c.ExtractedTimeUtc <= ?
                  AND es.KnownTimeUtc <= ? AND e.KnownTimeUtc <= ?
                  AND src.CreatedAtUtc <= ?
                ORDER BY c.KnownTimeUtc, c.ClaimId""",
            *params,
        )

    def list_sources(self, event_id: int, *, as_of: datetime) -> tuple[EventSource, ...]:
        cutoff = sql_cutoff(as_of)
        return self._all(
            EventSource,
            f"""SELECT {columns_for(EventSource, "s")} FROM dbo.EventSources AS s
                JOIN dbo.Events AS e ON e.EventId = s.EventId
                WHERE s.EventId = ? AND s.KnownTimeUtc <= ? AND e.KnownTimeUtc <= ?
                ORDER BY s.KnownTimeUtc, s.EventSourceId""",
            event_id,
            cutoff,
            cutoff,
        )

    def list_source_metadata(
        self, event_id: int, *, as_of: datetime
    ) -> tuple[EventSourceMetadata, ...]:
        """Return event sources with source properties known by the cutoff."""
        cutoff = sql_cutoff(as_of)
        return self._all(
            EventSourceMetadata,
            f"""SELECT {columns_for(EventSource, "es")},
                       src.SourceType AS source_type,
                       src.ReliabilityScore AS reliability_score,
                       src.IsPrimary AS is_primary,
                       src.CreatedAtUtc AS source_metadata_known_time_utc
                FROM dbo.EventSources AS es
                JOIN dbo.Events AS e ON e.EventId = es.EventId
                JOIN dbo.Sources AS src ON src.SourceId = es.SourceId
                WHERE es.EventId = ? AND es.KnownTimeUtc <= ?
                  AND e.KnownTimeUtc <= ? AND src.CreatedAtUtc <= ?
                ORDER BY es.KnownTimeUtc, es.EventSourceId""",
            event_id,
            cutoff,
            cutoff,
            cutoff,
        )

    def link_entity(self, link: EventEntityLink) -> bool:
        self._require_event(link.event_id, link.known_time_utc)
        return (
            self._insert("EventEntities", link, "event_id", ("event_id", "entity_id", "role"))
            is not None
        )

    def list_entities(self, event_id: int, *, as_of: datetime) -> tuple[EventEntityLink, ...]:
        cutoff = sql_cutoff(as_of)
        return self._all(
            EventEntityLink,
            f"""SELECT {columns_for(EventEntityLink, "l")} FROM dbo.EventEntities AS l
                JOIN dbo.Events AS e ON e.EventId = l.EventId
                WHERE l.EventId = ? AND l.KnownTimeUtc <= ? AND e.KnownTimeUtc <= ?
                ORDER BY l.EntityId, l.Role""",
            event_id,
            cutoff,
            cutoff,
        )

    def list_entity_details(
        self, event_id: int, *, as_of: datetime
    ) -> tuple[EventEntityDetail, ...]:
        """Return linked entity labels and roles with their link availability time."""
        cutoff = sql_cutoff(as_of)
        return self._all(
            EventEntityDetail,
            """SELECT l.EventId AS event_id, l.EntityId AS entity_id,
                      n.Name AS name, n.EntityType AS entity_type, n.IsoCode AS iso_code,
                      l.Role AS role, l.KnownTimeUtc AS known_time_utc
               FROM dbo.EventEntities AS l
               JOIN dbo.Events AS e ON e.EventId = l.EventId
               JOIN dbo.Entities AS n ON n.EntityId = l.EntityId
               WHERE l.EventId = ? AND l.KnownTimeUtc <= ? AND e.KnownTimeUtc <= ?
               ORDER BY l.EntityId, l.Role""",
            event_id,
            cutoff,
            cutoff,
        )

    def link_asset(self, link: EventAssetLink) -> bool:
        self._require_event(link.event_id, link.known_time_utc)
        return self._insert("EventAssets", link, "event_id", ("event_id", "asset_id")) is not None

    def list_assets(self, event_id: int, *, as_of: datetime) -> tuple[EventAssetLink, ...]:
        cutoff = sql_cutoff(as_of)
        return self._all(
            EventAssetLink,
            f"""SELECT {columns_for(EventAssetLink, "l")} FROM dbo.EventAssets AS l
                JOIN dbo.Events AS e ON e.EventId = l.EventId
                WHERE l.EventId = ? AND l.KnownTimeUtc <= ? AND e.KnownTimeUtc <= ?
                ORDER BY l.AssetId""",
            event_id,
            cutoff,
            cutoff,
        )

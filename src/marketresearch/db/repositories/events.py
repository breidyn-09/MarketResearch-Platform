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
    EventEntityLink,
    EventInput,
    EventKind,
    EventSource,
    EventSourceInput,
)
from marketresearch.schemas.common import ContractModel, PositiveId


class _EntityId(ContractModel):
    entity_id: PositiveId


class EventsRepository(Repository):
    def add_event(self, event: EventInput) -> int | None:
        return self._insert("Events", event, "event_id", ("content_hash",))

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

"""Geopolitical event descriptions with explicit, non-directional hypotheses."""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import cast

from pydantic import AnyHttpUrl, JsonValue

from marketresearch.agents.base import AgentContext
from marketresearch.db.repositories.records import Event, EventSource
from marketresearch.schemas.agents import AgentResult
from marketresearch.schemas.common import (
    AgentStatus,
    ContractModel,
    EvidenceRef,
    UtcDatetime,
)
from marketresearch.schemas.events import (
    EntityView,
    EventSourceView,
    GeopoliticalEvent,
    TransmissionHypothesis,
)

GEOPOLITICAL_VERSION = "1.0.0"
_ACTOR_ROLES = frozenset({"ACTOR", "PARTY", "PARTICIPANT", "ACTOR_1", "ACTOR_2"})
_SPACE_PATTERN = re.compile(r"\s+")


class GeopoliticalEntitySnapshot(ContractModel):
    """An event entity with its stored role and link availability time."""

    entity: EntityView
    role: str
    known_time_utc: UtcDatetime


class GeopoliticalEventSnapshot(ContractModel):
    """An event and its source and actor links, already read from persisted data."""

    event: Event
    sources: tuple[EventSource, ...] = ()
    entities: tuple[GeopoliticalEntitySnapshot, ...] = ()


class GeopoliticalAgent:
    """Describe reported geopolitical events without asserting effects or direction."""

    name = "Geopolitical"
    version = GEOPOLITICAL_VERSION
    stage = 10

    def analyze(self, context: AgentContext) -> AgentResult:
        raw_snapshots = context.data.get("geopolitical_events", ())
        if not isinstance(raw_snapshots, (list, tuple)) or any(
            not isinstance(item, GeopoliticalEventSnapshot) for item in raw_snapshots
        ):
            raise ValueError(
                "geopolitical_events must contain GeopoliticalEventSnapshot records"
            )
        snapshots = tuple(
            item
            for item in raw_snapshots
            if isinstance(item, GeopoliticalEventSnapshot)
            and item.event.event_kind == "GEOPOLITICAL"
            and item.event.known_time_utc <= context.as_of_utc
            and item.event.discovered_at_utc <= context.as_of_utc
        )
        by_hash: dict[str, list[GeopoliticalEventSnapshot]] = {}
        for snapshot in snapshots:
            by_hash.setdefault(snapshot.event.content_hash, []).append(snapshot)

        events: list[GeopoliticalEvent] = []
        details: list[dict[str, JsonValue]] = []
        evidence: list[EvidenceRef] = []
        actor_missing = False
        severity_unclassified = False
        for content_hash, duplicates in sorted(
            by_hash.items(),
            key=lambda item: min(
                (row.event.known_time_utc, row.event.event_id) for row in item[1]
            ),
        ):
            duplicates.sort(key=lambda item: (item.event.known_time_utc, item.event.event_id))
            representative = duplicates[0].event
            text = " ".join(
                part for part in (representative.headline, representative.summary or "") if part
            ).casefold()
            relationship, relationship_basis = _relationship(
                representative.relationship_type, text
            )
            event_type = (
                representative.event_type.strip()
                if representative.event_type and representative.event_type.strip()
                else relationship
            )
            entity_links = tuple(
                link
                for snapshot in duplicates
                for link in snapshot.entities
                if link.known_time_utc <= context.as_of_utc
            )
            actor_links = tuple(
                link for link in entity_links if _is_actor_role(link.role)
            )
            actors_by_id = {link.entity.entity_id: link.entity for link in actor_links}
            actors = tuple(sorted(actors_by_id.values(), key=lambda entity: entity.entity_id))
            if not actors:
                actor_missing = True

            if representative.severity_score is not None:
                severity = float(representative.severity_score)
                severity_basis = "stored event severity score"
            else:
                severity, severity_basis = _severity(text)
                severity_unclassified = severity_unclassified or severity_basis.startswith(
                    "low default"
                )
            hypothesis = _transmission_hypothesis(relationship)
            source_rows = _visible_sources(duplicates, context)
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
            importance = (
                float(representative.importance_score)
                if representative.importance_score is not None
                else 0.5
            )
            event = GeopoliticalEvent(
                event_id=representative.event_id,
                headline=representative.headline,
                summary=representative.summary,
                claim_status=representative.claim_status,
                sources=source_views,
                entities=tuple(
                    sorted(
                        {
                            link.entity.entity_id: link.entity for link in entity_links
                        }.values(),
                        key=lambda item: item.entity_id,
                    )
                ),
                topics=("GEOPOLITICS",),
                importance=importance,
                sentiment=None,
                event_time_utc=representative.event_time_utc,
                published_time_utc=representative.published_time_utc,
                known_time_utc=representative.known_time_utc,
                discovered_at_utc=representative.discovered_at_utc,
                event_type=event_type,
                actors=actors,
                relationship_type=relationship,
                severity=severity,
                transmission_hypothesis=TransmissionHypothesis(text=hypothesis),
            )
            events.append(event)
            details.append(
                {
                    "event_id": representative.event_id,
                    "content_hash": content_hash,
                    "actor_roles": cast(
                        list[JsonValue], sorted({link.role for link in actor_links})
                    ),
                    "actors_missing": not bool(actors),
                    "relationship_basis": relationship_basis,
                    "severity_basis": severity_basis,
                    "importance_basis": (
                        "stored event score"
                        if representative.importance_score is not None
                        else "neutral default: no stored score"
                    ),
                    "hypothesis_version": self.version,
                }
            )
            evidence.append(
                EvidenceRef(
                    kind="event",
                    id=representative.event_id,
                    known_time_utc=representative.known_time_utc,
                    role="reported geopolitical event",
                )
            )

        status: AgentStatus = (
            "PARTIAL" if not events or actor_missing or severity_unclassified else "OK"
        )
        errors: tuple[str, ...] = ()
        if not events:
            errors = ("no geopolitical event was known by the cutoff",)
        else:
            missing: list[str] = []
            if actor_missing:
                missing.append("one or more events have no explicitly identified actor links")
            if severity_unclassified:
                missing.append("one or more severities use the low fallback score")
            errors = tuple(missing)
        return AgentResult(
            agent_name=self.name,
            agent_version=self.version,
            status=status,
            as_of_utc=context.as_of_utc,
            observation=(
                f"{len(events)} cutoff-safe geopolitical event(s) described; "
                f"actor links missing={actor_missing}."
            ),
            interpretation=(
                "Stored claim status is preserved. Transmission channels are labeled "
                "hypotheses; no causal effect, direction, or political judgment is asserted."
            ),
            confidence=0.7 if status == "OK" else 0.3,
            data={
                "events": cast(
                    list[JsonValue], [event.model_dump(mode="json") for event in events]
                ),
                "event_details": cast(list[JsonValue], details),
                "deduplication_key": "ContentHash",
            },
            evidence=tuple(evidence),
            errors=errors,
        )


def _is_actor_role(role: str) -> bool:
    normalized = _SPACE_PATTERN.sub("_", role.strip().upper().replace("-", " "))
    return normalized in _ACTOR_ROLES or normalized.startswith(("ACTOR_", "PARTY_"))


def _relationship(stored: str | None, text: str) -> tuple[str, str]:
    if stored is not None and stored.strip():
        return stored.strip(), "stored event relationship"
    rules = (
        (
            "ARMED_CONFLICT",
            ("invasion", "military strike", "armed conflict", "missile attack", "war"),
        ),
        ("SANCTION", ("sanction", "embargo", "asset freeze")),
        ("TRADE_RESTRICTION", ("trade restriction", "tariff", "export control", "blockade")),
        ("AGREEMENT", ("agreement", "treaty", "ceasefire", "cooperation pact")),
        ("DIPLOMATIC_TENSION", ("diplomatic tension", "expelled ambassador", "protest", "tension")),
    )
    for label, terms in rules:
        if any(term in text for term in terms):
            return label, "fixed keyword rule"
    return "REPORTED_INTERACTION", "no relationship keyword matched"


def _severity(text: str) -> tuple[float, str]:
    rules = (
        (
            0.9,
            "high-impact conflict keyword heuristic",
            ("invasion", "military strike", "armed conflict", "missile attack", "war"),
        ),
        (
            0.7,
            "sanction or restriction keyword heuristic",
            ("sanction", "embargo", "asset freeze", "tariff", "trade restriction", "blockade"),
        ),
        (
            0.45,
            "diplomatic tension keyword heuristic",
            ("diplomatic tension", "expelled ambassador", "protest", "tension"),
        ),
    )
    for score, basis, terms in rules:
        if any(term in text for term in terms):
            return score, basis
    return 0.25, "low default: no severity keyword matched"


def _transmission_hypothesis(relationship: str) -> str:
    normalized = relationship.casefold()
    if any(term in normalized for term in ("sanction", "restriction", "trade")):
        channel = "trade, payment access, supply costs, or risk appetite"
    elif any(term in normalized for term in ("conflict", "military", "tension")):
        channel = "energy or supply disruption, capital flows, or risk appetite"
    elif any(term in normalized for term in ("agreement", "ceasefire")):
        channel = "changed trade expectations or reduced perceived supply risk"
    else:
        channel = "trade, capital flows, or risk appetite"
    return (
        f"Hypothesis only: the reported event could affect EUR/USD through {channel}; "
        "the actual effect and direction are unverified."
    )


def _visible_sources(
    snapshots: Sequence[GeopoliticalEventSnapshot], context: AgentContext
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

"""Synthetic actor, hypothesis, event-kind, and cutoff checks for T21."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from hashlib import sha256

from marketresearch.agents.base import AgentContext
from marketresearch.agents.geopolitical import (
    GeopoliticalAgent,
    GeopoliticalEntitySnapshot,
    GeopoliticalEventSnapshot,
)
from marketresearch.db.repositories.records import Event, EventSource
from marketresearch.schemas.events import EntityView, GeopoliticalEvent


def _event(
    event_id: int,
    cutoff: datetime,
    *,
    kind: str = "GEOPOLITICAL",
    headline: str = "The EU announces sanctions against the Russian government",
) -> Event:
    return Event(
        event_id=event_id,
        event_kind=kind,
        headline=headline,
        summary="The announced restrictions apply to selected financial institutions.",
        claim_status="CLAIM",
        content_hash=sha256(f"event-{event_id}".encode()).hexdigest(),
        event_time_utc=cutoff - timedelta(minutes=30),
        published_time_utc=cutoff - timedelta(minutes=10),
        known_time_utc=cutoff - timedelta(minutes=5),
        discovered_at_utc=cutoff - timedelta(minutes=5),
    )


def _context(cutoff: datetime, snapshots: tuple[GeopoliticalEventSnapshot, ...]) -> AgentContext:
    return AgentContext(
        asset="EURUSD",
        asset_id=1,
        as_of_utc=cutoff,
        mode="BACKTEST",
        data={"geopolitical_events": snapshots},
    )


def test_geopolitical_agent_labels_relationship_and_transmission_as_hypothesis() -> None:
    cutoff = datetime(2026, 12, 1, tzinfo=UTC)
    entity = EntityView(
        entity_id=1,
        name="European Union",
        entity_type="ORGANIZATION",
        iso_code="EU",
    )
    actor = GeopoliticalEntitySnapshot(
        entity=entity,
        role="ACTOR_1",
        known_time_utc=cutoff - timedelta(minutes=5),
    )
    source = EventSource(
        event_source_id=1,
        event_id=1,
        source_id=1,
        url="https://official.example/statement",
        url_hash=sha256(b"official statement").hexdigest(),
        is_original_source=True,
        independence_group="official.example",
        known_time_utc=cutoff - timedelta(minutes=5),
    )

    snapshot = GeopoliticalEventSnapshot(
        event=_event(1, cutoff),
        sources=(source,),
        entities=(actor,),
    )
    result = GeopoliticalAgent().analyze(_context(cutoff, (snapshot,)))

    assert result.status == "OK"
    event = GeopoliticalEvent.model_validate(result.data["events"][0])
    assert event.event_type == "SANCTION"
    assert event.relationship_type == "SANCTION"
    assert event.claim_status == "CLAIM"
    assert event.actors == (entity,)
    assert event.severity == 0.7
    assert event.transmission_hypothesis.kind == "HYPOTHESIS"
    assert "direction are unverified" in event.transmission_hypothesis.text
    assert all(reference.known_time_utc <= cutoff for reference in result.evidence)


def test_geopolitical_agent_filters_future_actor_link_and_non_geopolitical_event() -> None:
    cutoff = datetime(2026, 12, 1, tzinfo=UTC)
    late_actor = GeopoliticalEntitySnapshot(
        entity=EntityView(
            entity_id=2,
            name="Russian Federation",
            entity_type="COUNTRY",
            iso_code="RU",
        ),
        role="ACTOR_2",
        known_time_utc=cutoff + timedelta(seconds=1),
    )
    snapshots = (
        GeopoliticalEventSnapshot(event=_event(2, cutoff), entities=(late_actor,)),
        GeopoliticalEventSnapshot(event=_event(3, cutoff, kind="NEWS")),
    )

    result = GeopoliticalAgent().analyze(_context(cutoff, snapshots))

    assert result.status == "PARTIAL"
    assert len(result.data["events"]) == 1
    event = GeopoliticalEvent.model_validate(result.data["events"][0])
    assert event.actors == ()
    assert result.data["event_details"][0]["actors_missing"] is True
    assert "actor links" in result.errors[0]

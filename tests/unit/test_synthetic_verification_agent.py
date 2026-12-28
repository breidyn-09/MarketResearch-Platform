"""Synthetic source-copy, conflict, primary-source, and staleness checks for T22."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from marketresearch.agents.base import AgentContext
from marketresearch.agents.verification import (
    VerificationAgent,
    VerificationSourceSnapshot,
)
from marketresearch.config.settings import VerificationConfig
from marketresearch.schemas.agents import AgentResult
from marketresearch.schemas.common import EvidenceRef
from marketresearch.schemas.events import (
    EventSourceView,
    NewsEvent,
    VerificationResult,
)


def _event(cutoff: datetime, sources: tuple[EventSourceView, ...]) -> NewsEvent:
    published = cutoff - timedelta(hours=2)
    return NewsEvent(
        event_id=41,
        headline="Central bank announces a policy decision",
        claim_status="REPORT",
        sources=sources,
        topics=("ECB",),
        importance=0.8,
        known_time_utc=cutoff - timedelta(hours=1),
        discovered_at_utc=cutoff - timedelta(hours=1),
        published_time_utc=published,
    )


def _source_view(
    source_id: int,
    group: str,
    *,
    copy_of: int | None = None,
) -> EventSourceView:
    return EventSourceView(
        source_id=source_id,
        url=f"https://source{source_id}.example/report",
        published_time_utc=datetime(2026, 11, 30, 22, tzinfo=UTC),
        is_original_source=copy_of is None,
        independence_group=group,
        copy_of_event_source_id=copy_of,
    )


def _agent_result(
    name: str,
    cutoff: datetime,
    events: tuple[NewsEvent, ...] = (),
    *,
    evidence: tuple[EvidenceRef, ...] = (),
) -> AgentResult:
    return AgentResult(
        agent_name=name,
        agent_version="1.0.0",
        status="OK" if events else "PARTIAL",
        as_of_utc=cutoff,
        data={"events": [event.model_dump(mode="json") for event in events]},
        evidence=evidence,
    )


def _context(
    cutoff: datetime,
    event: NewsEvent,
    source_records: tuple[VerificationSourceSnapshot, ...],
    *,
    economic: AgentResult | None = None,
) -> AgentContext:
    previous = {
        "News": _agent_result(
            "News",
            cutoff,
            (event,),
            evidence=(
                EvidenceRef(
                    kind="event",
                    id=event.event_id,
                    known_time_utc=event.known_time_utc,
                ),
            ),
        ),
        "Geopolitical": _agent_result("Geopolitical", cutoff),
    }
    if economic is not None:
        previous["Economic"] = economic
    return AgentContext(
        asset="EURUSD",
        asset_id=1,
        as_of_utc=cutoff,
        mode="BACKTEST",
        data={"verification_sources": source_records},
        previous_results=previous,
    )


def _source_record(
    cutoff: datetime,
    source_id: int,
    group: str,
    *,
    is_primary: bool = False,
    source_type: str = "AGGREGATOR",
    metadata_time: datetime | None = None,
    copy_of: int | None = None,
    claims: dict[str, str] | None = None,
) -> VerificationSourceSnapshot:
    return VerificationSourceSnapshot(
        event_id=41,
        source_id=source_id,
        known_time_utc=cutoff - timedelta(hours=1),
        metadata_known_time_utc=metadata_time,
        source_type=source_type,
        is_primary=is_primary,
        independence_group=group,
        copy_of_event_source_id=copy_of,
        claims=claims or {},
    )


def test_verification_does_not_infer_independence_from_publisher_groups() -> None:
    cutoff = datetime(2026, 12, 1, tzinfo=UTC)
    event = _event(
        cutoff,
        (
            _source_view(1, "publisher-a"),
            _source_view(2, "publisher-a", copy_of=1),
            _source_view(3, "publisher-b"),
        ),
    )
    sources = (
        _source_record(cutoff, 1, "publisher-a"),
        _source_record(cutoff, 2, "publisher-a", copy_of=1),
        _source_record(cutoff, 3, "publisher-b"),
    )

    result = VerificationAgent().analyze(_context(cutoff, event, sources))

    verification = VerificationResult.model_validate(result.data["verification"])
    item = verification.items[0]
    assert item.status == "UNVERIFIED"
    assert item.independent_source_count == 0
    assert item.primary_source_present is False


def test_verification_preserves_conflicts_even_when_a_primary_source_exists() -> None:
    cutoff = datetime(2026, 12, 1, tzinfo=UTC)
    event = _event(cutoff, (_source_view(1, "publisher-a"), _source_view(2, "publisher-b")))
    sources = (
        _source_record(
            cutoff,
            1,
            "publisher-a",
            is_primary=True,
            source_type="OFFICIAL",
            metadata_time=cutoff - timedelta(days=10),
            claims={"date": "2026-11-30"},
        ),
        _source_record(
            cutoff,
            2,
            "publisher-b",
            claims={"date": "2026-12-01"},
        ),
    )

    result = VerificationAgent().analyze(_context(cutoff, event, sources))

    item = VerificationResult.model_validate(result.data["verification"]).items[0]
    assert item.status == "CONFLICTING"
    assert item.primary_source_present is True
    assert any("date" in contradiction for contradiction in item.contradictions)


def test_verification_compares_explicit_economic_claims_with_cutoff_safe_data() -> None:
    cutoff = datetime(2026, 12, 1, tzinfo=UTC)
    event = _event(cutoff, (_source_view(1, "publisher-a"),))
    sources = (
        _source_record(
            cutoff,
            1,
            "publisher-a",
            claims={"economic:us:fedfunds:2026-10-01": "5.00"},
        ),
    )
    economic = _agent_result("Economic", cutoff)
    economic = economic.model_copy(
        update={
            "data": {
                "series": {
                    "US:FEDFUNDS": {
                        "indicator": "Federal Funds Rate",
                        "latest_reference_period": "2026-10-01",
                        "latest_value": "5.25",
                    }
                }
            },
            "evidence": (
                EvidenceRef(
                    kind="economic_observation",
                    id=90,
                    known_time_utc=cutoff - timedelta(days=5),
                ),
            ),
        }
    )

    result = VerificationAgent().analyze(
        _context(cutoff, event, sources, economic=economic)
    )

    item = VerificationResult.model_validate(result.data["verification"]).items[0]
    assert item.status == "CONFLICTING"
    assert any("economic value known at cutoff" in item_text for item_text in item.contradictions)
    assert any(reference.kind == "economic_observation" for reference in result.evidence)


def test_verification_labels_stale_events_outdated_even_with_official_source() -> None:
    cutoff = datetime(2026, 12, 1, tzinfo=UTC)
    event = _event(cutoff, (_source_view(1, "official"),)).model_copy(
        update={
            "published_time_utc": cutoff - timedelta(days=2),
            "event_time_utc": cutoff - timedelta(days=2),
        }
    )
    sources = (
        _source_record(
            cutoff,
            1,
            "official",
            is_primary=True,
            source_type="OFFICIAL",
            metadata_time=cutoff - timedelta(days=30),
        ),
    )

    result = VerificationAgent(VerificationConfig(news_max_age_hours=24)).analyze(
        _context(cutoff, event, sources)
    )

    item = VerificationResult.model_validate(result.data["verification"]).items[0]
    assert item.status == "OUTDATED"
    assert item.primary_source_present is True


def test_verification_excludes_a_source_link_known_after_the_cutoff() -> None:
    cutoff = datetime(2026, 12, 1, tzinfo=UTC)
    event = _event(cutoff, (_source_view(1, "publisher-a"),))
    future_source = _source_record(
        cutoff,
        1,
        "publisher-a",
        is_primary=True,
        source_type="OFFICIAL",
        metadata_time=cutoff - timedelta(days=1),
    ).model_copy(update={"known_time_utc": cutoff + timedelta(seconds=1)})

    result = VerificationAgent().analyze(
        _context(cutoff, event, (future_source,))
    )

    item = VerificationResult.model_validate(result.data["verification"]).items[0]
    assert item.status == "UNVERIFIED"
    assert item.independent_source_count == 0
    assert item.primary_source_present is False


def test_copy_of_an_official_source_does_not_count_as_primary() -> None:
    cutoff = datetime(2026, 12, 1, tzinfo=UTC)
    event = _event(
        cutoff,
        (
            _source_view(1, "official-publisher"),
            _source_view(2, "official-publisher", copy_of=1),
        ),
    )
    sources = (
        _source_record(cutoff, 1, "official-publisher"),
        _source_record(
            cutoff,
            2,
            "official-publisher",
            is_primary=True,
            source_type="OFFICIAL",
            metadata_time=cutoff - timedelta(days=10),
            copy_of=1,
        ),
    )

    result = VerificationAgent().analyze(
        _context(cutoff, event, sources)
    )

    item = VerificationResult.model_validate(result.data["verification"]).items[0]
    assert item.status == "UNVERIFIED"
    assert item.independent_source_count == 0
    assert item.primary_source_present is False

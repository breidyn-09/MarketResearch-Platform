"""Load cutoff-qualified SQL snapshots for one analysis cycle."""

from __future__ import annotations

from datetime import datetime

import pyodbc

from marketresearch.agents.economic import EconomicSeriesSnapshot
from marketresearch.agents.geopolitical import (
    GeopoliticalEntitySnapshot,
    GeopoliticalEventSnapshot,
)
from marketresearch.agents.news import NewsEntitySnapshot, NewsEventSnapshot
from marketresearch.agents.verification import (
    VerificationClaimSnapshot,
    VerificationSourceSnapshot,
)
from marketresearch.db.repositories.economic import EconomicRepository
from marketresearch.db.repositories.events import EventsRepository
from marketresearch.db.repositories.market import MarketDataRepository
from marketresearch.db.repositories.records import EventClaimMetadata
from marketresearch.schemas.common import Timeframe
from marketresearch.schemas.events import EntityView

_TIMEFRAMES: tuple[Timeframe, ...] = ("M5", "M15", "H1", "H4", "D1")
_MARKET_BAR_LIMIT = 500


def load_agent_data(
    connection: pyodbc.Connection,
    asset_id: int,
    *,
    as_of: datetime,
) -> dict[str, object]:
    """Load every agent input using repositories that require the cycle cutoff."""
    market_repository = MarketDataRepository(connection)
    market_bars = tuple(
        bar
        for timeframe in _TIMEFRAMES
        for bar in market_repository.list_bars(
            asset_id,
            timeframe,
            as_of=as_of,
            limit=_MARKET_BAR_LIMIT,
        )
    )

    economic_repository = EconomicRepository(connection)
    economic_series = tuple(
        EconomicSeriesSnapshot(
            series_id=series.series_id,
            source_id=series.source_id,
            provider_series_code=series.provider_series_code,
            indicator=series.indicator,
            country=series.country,
            unit=series.unit,
            observations=economic_repository.list_observation_vintages(
                series.series_id, as_of=as_of
            ),
            releases=economic_repository.list_releases(series.series_id, as_of=as_of),
        )
        for series in economic_repository.list_series(as_of=as_of)
    )

    events_repository = EventsRepository(connection)
    claims_by_event: dict[int, list[EventClaimMetadata]] = {}
    for claim in events_repository.list_all_claims(as_of=as_of):
        claims_by_event.setdefault(claim.event_id, []).append(claim)
    news_events = []
    geopolitical_events = []
    verification_sources: list[VerificationSourceSnapshot] = []
    verification_claims: list[VerificationClaimSnapshot] = []
    for kind in ("NEWS", "GEOPOLITICAL"):
        for event in events_repository.list_events(as_of=as_of, kind=kind):
            sources = events_repository.list_source_metadata(event.event_id, as_of=as_of)
            claims = claims_by_event.get(event.event_id, [])
            entities = events_repository.list_entity_details(event.event_id, as_of=as_of)
            for source in sources:
                verification_sources.append(
                    VerificationSourceSnapshot(
                        event_id=event.event_id,
                        source_id=source.source_id,
                        known_time_utc=source.known_time_utc,
                        metadata_known_time_utc=source.source_metadata_known_time_utc,
                        source_type=source.source_type,
                        is_primary=source.is_primary,
                        independence_group=source.independence_group,
                        origin_url=source.origin_url,
                        origin_method=source.origin_method,
                        copy_of_event_source_id=source.copy_of_event_source_id,
                    )
                )
            verification_claims.extend(
                VerificationClaimSnapshot(
                    claim_id=claim.claim_id,
                    event_id=claim.event_id,
                    event_source_id=claim.event_source_id,
                    source_id=claim.source_id,
                    source_name=claim.source_name,
                    source_url=claim.source_url,
                    original_source_url=claim.original_source_url,
                    origin_method=claim.origin_method,
                    claim_text=claim.claim_text,
                    known_time_utc=claim.known_time_utc,
                    published_time_utc=claim.published_time_utc,
                    available_time_utc=claim.available_time_utc,
                    observed_time_utc=claim.observed_time_utc,
                    extracted_time_utc=claim.extracted_time_utc,
                    attribution_role=claim.attribution_role,
                    attributed_actor_text=claim.attributed_actor_text,
                    attributed_actor_role=claim.attributed_actor_role,
                    structured_subject=claim.structured_subject,
                    structured_period=claim.structured_period,
                    structured_value=claim.structured_value,
                    structured_actor=claim.structured_actor,
                    structured_action=claim.structured_action,
                    structured_target=claim.structured_target,
                    structured_place=claim.structured_place,
                    quantity_text=claim.quantity_text,
                    unit_text=claim.unit_text,
                    period_text=claim.period_text,
                    extraction_confidence=(
                        float(claim.extraction_confidence)
                        if claim.extraction_confidence is not None
                        else None
                    ),
                    independence_group=claim.independence_group,
                    copy_of_event_source_id=claim.copy_of_event_source_id,
                )
                for claim in claims
            )

            entity_views = tuple(
                (
                    EntityView(
                        entity_id=entity.entity_id,
                        name=entity.name,
                        entity_type=entity.entity_type,
                        iso_code=entity.iso_code,
                    ),
                    entity.role,
                    entity.known_time_utc,
                )
                for entity in entities
            )
            source_reliability = {
                source.source_id: float(source.reliability_score)
                for source in sources
                if source.reliability_score is not None
            }
            if kind == "NEWS":
                news_events.append(
                    NewsEventSnapshot(
                        event=event,
                        sources=sources,
                        entities=tuple(
                            NewsEntitySnapshot(entity=view, known_time_utc=known_time)
                            for view, _role, known_time in entity_views
                        ),
                        source_reliability=source_reliability,
                    )
                )
            else:
                geopolitical_events.append(
                    GeopoliticalEventSnapshot(
                        event=event,
                        sources=sources,
                        entities=tuple(
                            GeopoliticalEntitySnapshot(
                                entity=view,
                                role=role,
                                known_time_utc=known_time,
                            )
                            for view, role, known_time in entity_views
                        ),
                    )
                )

    return {
        "market_bars": market_bars,
        "economic_series": economic_series,
        "news_events": tuple(news_events),
        "geopolitical_events": tuple(geopolitical_events),
        "verification_sources": tuple(verification_sources),
        "verification_claims": tuple(verification_claims),
    }

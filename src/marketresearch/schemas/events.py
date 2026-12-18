"""News, geopolitical events, and verification contracts."""

from __future__ import annotations

from collections import Counter
from typing import Literal

from pydantic import AnyHttpUrl, model_validator

from marketresearch.schemas.common import (
    Bias,
    ContractModel,
    NonNegativeInt,
    PositiveId,
    Probability,
    Text,
    UtcDatetime,
    VersionedContract,
)

ClaimStatus = Literal["REPORT", "CLAIM", "CONFIRMED_FACT"]
VerificationStatus = Literal["VERIFIED", "CONFLICTING", "UNVERIFIED", "OUTDATED"]


class EntityView(ContractModel):
    """An entity linked to an event."""

    entity_id: PositiveId
    name: Text
    entity_type: Literal["COUNTRY", "ORGANIZATION", "PERSON", "INSTITUTION", "OTHER"]
    iso_code: Text | None = None


class EventSourceView(ContractModel):
    """Source attribution and independence for an event."""

    source_id: PositiveId
    url: AnyHttpUrl
    published_time_utc: UtcDatetime | None = None
    is_original_source: bool
    independence_group: Text | None = None
    copy_of_event_source_id: PositiveId | None = None


class NewsEvent(VersionedContract):
    """A report or claim, with provenance and distinct timestamps."""

    event_id: PositiveId
    headline: Text
    summary: str | None = None
    claim_status: ClaimStatus
    sources: tuple[EventSourceView, ...] = ()
    entities: tuple[EntityView, ...] = ()
    topics: tuple[Text, ...] = ()
    importance: Probability
    sentiment: Bias | None = None
    event_time_utc: UtcDatetime | None = None
    published_time_utc: UtcDatetime | None = None
    known_time_utc: UtcDatetime
    discovered_at_utc: UtcDatetime


class TransmissionHypothesis(ContractModel):
    """A proposed transmission channel explicitly labeled as a hypothesis."""

    kind: Literal["HYPOTHESIS"] = "HYPOTHESIS"
    text: Text


class GeopoliticalEvent(NewsEvent):
    """An event with actors and a hypothesized transmission channel."""

    event_type: Text
    actors: tuple[EntityView, ...]
    relationship_type: Text
    severity: Probability
    transmission_hypothesis: TransmissionHypothesis


class VerificationItem(ContractModel):
    """Verification of one event, retaining conflicts and reasons."""

    event_id: PositiveId
    status: VerificationStatus
    independent_source_count: NonNegativeInt
    primary_source_present: bool
    contradictions: tuple[Text, ...] = ()
    reasons: tuple[Text, ...] = ()


class VerificationResult(VersionedContract):
    """Event-level verification and counts by status."""

    items: tuple[VerificationItem, ...]
    counts: dict[VerificationStatus, NonNegativeInt]

    @model_validator(mode="after")
    def check_counts(self) -> VerificationResult:
        ids = [item.event_id for item in self.items]
        if len(ids) != len(set(ids)):
            raise ValueError("each event may appear only once")
        actual = Counter(item.status for item in self.items)
        if any(self.counts.get(status, 0) != count for status, count in actual.items()):
            raise ValueError("counts must match item statuses")
        if any(actual.get(status, 0) != count for status, count in self.counts.items()):
            raise ValueError("counts must match item statuses")
        return self

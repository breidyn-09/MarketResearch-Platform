"""News, geopolitical events, and verification contracts."""

from __future__ import annotations

from collections import Counter
from typing import Literal

from pydantic import AnyHttpUrl, Field, model_validator

from marketresearch.schemas.common import (
    Bias,
    ContractModel,
    EvidenceRef,
    NonNegativeInt,
    PositiveId,
    Probability,
    Text,
    UtcDatetime,
    VersionedContract,
)

ClaimStatus = Literal["REPORT", "CLAIM", "CONFIRMED_FACT"]
VerificationStatus = Literal["VERIFIED", "CONFLICTING", "UNVERIFIED", "OUTDATED"]
ClaimVerificationStatus = Literal[
    "MATCH", "COMPATIBLE", "CONTRADICTED", "UNVERIFIED", "INSUFFICIENT_EVIDENCE",
    "CORROBORATED",
]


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
    origin_url: AnyHttpUrl | None = None
    origin_method: Literal[
        "UNRESOLVED",
        "EXPLICIT_ORIGINAL_URL",
        "EXPLICIT_CANONICAL_URL",
        "OFFICIAL_FEED_ITEM",
    ] = "UNRESOLVED"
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


class ClaimVerificationItem(ContractModel):
    """Evidence assessment for an extracted claim, not a declaration of truth."""

    claim_id: PositiveId
    event_id: PositiveId
    event_source_id: PositiveId
    source_id: PositiveId
    source_name: Text | None = None
    source_url: AnyHttpUrl | None = None
    original_source_url: AnyHttpUrl | None = None
    origin_method: Literal[
        "UNRESOLVED",
        "EXPLICIT_ORIGINAL_URL",
        "EXPLICIT_CANONICAL_URL",
        "OFFICIAL_FEED_ITEM",
    ] = "UNRESOLVED"
    claim_text: Text
    extraction_status: Literal["EXTRACTED"] = "EXTRACTED"
    attribution_role: Text
    attributed_actor_text: str | None = None
    attributed_actor_role: str | None = None
    structured_actor: str | None = None
    structured_action: str | None = None
    structured_target: str | None = None
    structured_place: str | None = None
    quantity_text: str | None = None
    unit_text: str | None = None
    period_text: str | None = None
    extraction_confidence: Probability | None = None
    independence_group: str | None = None
    copy_of_event_source_id: PositiveId | None = None
    published_time_utc: UtcDatetime | None = None
    known_time_utc: UtcDatetime
    available_time_utc: UtcDatetime
    observed_time_utc: UtcDatetime
    extracted_time_utc: UtcDatetime
    analysis_time_utc: UtcDatetime
    status: ClaimVerificationStatus
    independent_source_count: NonNegativeInt
    comparison_basis: tuple[Text, ...] = ()
    compared_claim_ids: tuple[PositiveId, ...] = ()
    reasons: tuple[Text, ...] = ()
    evidence: tuple[EvidenceRef, ...] = ()

    @model_validator(mode="after")
    def check_claim_times(self) -> ClaimVerificationItem:
        times = (
            self.published_time_utc,
            self.known_time_utc,
            self.available_time_utc,
            self.observed_time_utc,
            self.extracted_time_utc,
            *(reference.known_time_utc for reference in self.evidence),
        )
        if any(value is not None and value > self.analysis_time_utc for value in times):
            raise ValueError("claim assessment cannot cite evidence known after analysis time")
        return self


class VerificationResult(VersionedContract):
    """Event-level verification and counts by status."""

    items: tuple[VerificationItem, ...]
    counts: dict[VerificationStatus, NonNegativeInt]
    claims: tuple[ClaimVerificationItem, ...] = ()
    claim_counts: dict[ClaimVerificationStatus, NonNegativeInt] = Field(default_factory=dict)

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
        claim_ids = [item.claim_id for item in self.claims]
        if len(claim_ids) != len(set(claim_ids)):
            raise ValueError("each claim may appear only once")
        claim_actual = Counter(item.status for item in self.claims)
        if any(
            self.claim_counts.get(status, 0) != count
            for status, count in claim_actual.items()
        ) or any(
            claim_actual.get(status, 0) != count for status, count in self.claim_counts.items()
        ):
            raise ValueError("claim counts must match claim assessment statuses")
        return self

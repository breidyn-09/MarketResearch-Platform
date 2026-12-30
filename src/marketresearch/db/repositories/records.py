"""Typed SQL records and inputs for the repository layer."""

from __future__ import annotations

import json
from datetime import date, timedelta
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import AfterValidator, Field, model_validator

from marketresearch.schemas.common import (
    AgentStatus,
    ContractModel,
    NonNegativeInt,
    PositiveId,
    Text,
    Timeframe,
    UtcDatetime,
)

PositiveDecimal = Annotated[Decimal, Field(gt=0)]
Score = Annotated[Decimal, Field(ge=0, le=1)]
SignedScore = Annotated[Decimal, Field(ge=-1, le=1)]
Hash = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
EventKind = Literal["NEWS", "GEOPOLITICAL"]
RunStatus = Literal["RUNNING", "COMPLETED", "PARTIAL", "FAILED"]


def _validate_json_text(value: str) -> str:
    try:
        parsed = json.loads(value)
    except (ValueError, TypeError) as exc:
        raise ValueError("must contain valid JSON") from exc
    if not isinstance(parsed, (dict, list)):
        raise ValueError("must contain a JSON object or array")
    return value


JsonText = Annotated[str, AfterValidator(_validate_json_text)]


class MarketBarInput(ContractModel):
    asset_id: PositiveId
    timeframe: Timeframe
    bar_open_time_utc: UtcDatetime
    open_price: PositiveDecimal
    high_price: PositiveDecimal
    low_price: PositiveDecimal
    close_price: PositiveDecimal
    tick_volume: NonNegativeInt | None = None
    real_volume: NonNegativeInt | None = None
    spread_points: NonNegativeInt | None = None
    point_size: PositiveDecimal | None = None
    broker_time_zone: Text | None = None
    broker_utc_offset_minutes: Annotated[int, Field(ge=-840, le=840)] | None = None
    is_closed_bar: bool = True
    known_time_utc: UtcDatetime
    source_id: PositiveId

    @model_validator(mode="after")
    def check_bar(self) -> MarketBarInput:
        if (self.broker_time_zone is None) != (self.broker_utc_offset_minutes is None):
            raise ValueError("broker time zone and UTC offset must both be set or both be empty")
        if (
            not self.low_price
            <= min(self.open_price, self.close_price)
            <= max(self.open_price, self.close_price)
            <= self.high_price
        ):
            raise ValueError("OHLC prices must lie within the low and high")
        if self.known_time_utc < self.bar_open_time_utc:
            raise ValueError("a bar cannot be known before it opens")
        duration_minutes = {"M5": 5, "M15": 15, "H1": 60, "H4": 240}.get(self.timeframe)
        if (
            self.is_closed_bar
            and duration_minutes is not None
            and self.known_time_utc < self.bar_open_time_utc + timedelta(minutes=duration_minutes)
        ):
            raise ValueError("a closed bar cannot be known before its timeframe has ended")
        if self.bar_open_time_utc.microsecond:
            raise ValueError("bar open time must have whole-second precision")
        return self


class MarketBar(MarketBarInput):
    market_data_id: PositiveId


class EconomicSeriesInput(ContractModel):
    source_id: PositiveId
    provider_series_code: Text
    indicator: Text
    country: Text
    unit: str | None = None
    frequency: str | None = None


class EconomicSeries(EconomicSeriesInput):
    series_id: PositiveId


class EconomicObservationInput(ContractModel):
    series_id: PositiveId
    reference_period: date
    value_numeric: Decimal | None = None
    known_time_utc: UtcDatetime
    superseded_time_utc: UtcDatetime | None = None
    raw_data_json: JsonText | None = None

    @model_validator(mode="after")
    def check_superseded_time(self) -> EconomicObservationInput:
        if self.superseded_time_utc is not None and self.superseded_time_utc <= self.known_time_utc:
            raise ValueError("superseded time must follow known time")
        return self


class EconomicObservation(EconomicObservationInput):
    observation_id: PositiveId


class EconomicReleaseInput(ContractModel):
    series_id: PositiveId
    reference_period: date
    release_time_utc: UtcDatetime
    actual_value: Decimal | None = None
    forecast_value: Decimal | None = None
    previous_value: Decimal | None = None
    importance: Annotated[int, Field(ge=1, le=3)] | None = None
    known_time_utc: UtcDatetime
    source_id: PositiveId
    raw_data_json: JsonText | None = None

    @model_validator(mode="after")
    def check_release_time(self) -> EconomicReleaseInput:
        if self.actual_value is not None and self.known_time_utc < self.release_time_utc:
            raise ValueError("a published actual cannot be known before release time")
        return self


class EconomicRelease(EconomicReleaseInput):
    release_id: PositiveId


class EventInput(ContractModel):
    event_kind: EventKind
    event_time_utc: UtcDatetime | None = None
    published_time_utc: UtcDatetime | None = None
    known_time_utc: UtcDatetime
    discovered_at_utc: UtcDatetime
    headline: Text
    summary: str | None = None
    language: str | None = None
    event_type: str | None = None
    relationship_type: str | None = None
    claim_status: Literal["REPORT", "CLAIM", "CONFIRMED_FACT"] = "REPORT"
    importance_score: Score | None = None
    sentiment_score: SignedScore | None = None
    severity_score: Score | None = None
    content_hash: Hash
    raw_data_json: JsonText | None = None

    @model_validator(mode="after")
    def check_event_availability(self) -> EventInput:
        if self.published_time_utc is not None and self.published_time_utc > self.known_time_utc:
            raise ValueError("an event cannot be known before publication")
        if self.discovered_at_utc < self.known_time_utc:
            raise ValueError("an event cannot be discovered before it is known")
        return self


class Event(EventInput):
    event_id: PositiveId


class EventSourceInput(ContractModel):
    event_id: PositiveId
    source_id: PositiveId
    url: Text
    url_hash: Hash
    published_time_utc: UtcDatetime | None = None
    is_original_source: bool = False
    independence_group: str | None = None
    origin_url: str | None = None
    origin_method: Literal[
        "UNRESOLVED",
        "EXPLICIT_ORIGINAL_URL",
        "EXPLICIT_CANONICAL_URL",
        "OFFICIAL_FEED_ITEM",
    ] = "UNRESOLVED"
    copy_of_event_source_id: PositiveId | None = None
    known_time_utc: UtcDatetime

    @model_validator(mode="after")
    def check_publication_time(self) -> EventSourceInput:
        if self.published_time_utc is not None and self.published_time_utc > self.known_time_utc:
            raise ValueError("a source cannot be known before publication")
        if self.origin_method != "UNRESOLVED" and self.origin_url is None:
            raise ValueError("resolved source origin requires its literal URL")
        return self


class EventSource(EventSourceInput):
    event_source_id: PositiveId


class EventClaimInput(ContractModel):
    """A verbatim claim excerpt tied to one publication and its availability times."""

    event_source_id: PositiveId
    claim_text: Text
    claim_hash: Hash
    extraction_status: Literal["EXTRACTED"] = "EXTRACTED"
    attribution_role: Literal[
        "PUBLISHER_REPORT", "EXPLICIT_SPEAKER", "EXPLICIT_SOURCE", "UNSPECIFIED"
    ]
    attributed_actor_text: str | None = None
    attributed_actor_role: str | None = None
    structured_subject: str | None = None
    structured_period: str | None = None
    structured_value: str | None = None
    structured_actor: str | None = None
    structured_action: str | None = None
    structured_target: str | None = None
    structured_place: str | None = None
    quantity_text: str | None = None
    unit_text: str | None = None
    period_text: str | None = None
    extraction_confidence: Score | None = Decimal("0.5000")
    extraction_method: Literal["VERBATIM_HEADLINE", "VERBATIM_SUMMARY_SENTENCE"]
    extractor_version: Text
    published_time_utc: UtcDatetime | None = None
    available_time_utc: UtcDatetime
    observed_time_utc: UtcDatetime
    extracted_time_utc: UtcDatetime
    known_time_utc: UtcDatetime

    @model_validator(mode="after")
    def check_claim_times(self) -> EventClaimInput:
        if self.published_time_utc is not None and self.published_time_utc > self.known_time_utc:
            raise ValueError("a claim cannot be known before publication")
        if self.known_time_utc < max(
            self.available_time_utc, self.observed_time_utc, self.extracted_time_utc
        ):
            raise ValueError(
                "a claim cannot be known before availability, observation, and extraction"
            )
        if (self.attributed_actor_text is None) != (self.attributed_actor_role is None):
            raise ValueError("claim actor text and role must both be set or both be empty")
        if (self.structured_subject is None) != (self.structured_period is None) or (
            self.structured_subject is None
        ) != (self.structured_value is None):
            raise ValueError("structured claim subject, period, and value must be complete")
        return self


class EventClaim(EventClaimInput):
    claim_id: PositiveId


class EventClaimMetadata(EventClaim):
    """Claim with its event and cutoff-visible source independence metadata."""

    event_id: PositiveId
    source_id: PositiveId
    independence_group: str | None = None
    source_name: Text
    source_url: Text
    original_source_url: str | None = None
    origin_method: Literal[
        "UNRESOLVED",
        "EXPLICIT_ORIGINAL_URL",
        "EXPLICIT_CANONICAL_URL",
        "OFFICIAL_FEED_ITEM",
    ] = "UNRESOLVED"
    copy_of_event_source_id: PositiveId | None = None


class EventSourceMetadata(EventSource):
    source_type: Text
    reliability_score: Score | None = None
    is_primary: bool
    source_metadata_known_time_utc: UtcDatetime


class EntityInput(ContractModel):
    name: Text
    entity_type: Literal["COUNTRY", "ORGANIZATION", "PERSON", "INSTITUTION", "OTHER"]
    iso_code: str | None = None


class EventEntityLink(ContractModel):
    event_id: PositiveId
    entity_id: PositiveId
    role: Text
    known_time_utc: UtcDatetime


class EventEntityDetail(ContractModel):
    event_id: PositiveId
    entity_id: PositiveId
    name: Text
    entity_type: Literal["COUNTRY", "ORGANIZATION", "PERSON", "INSTITUTION", "OTHER"]
    iso_code: str | None = None
    role: Text
    known_time_utc: UtcDatetime


class EventAssetLink(ContractModel):
    event_id: PositiveId
    asset_id: PositiveId
    relevance_score: Score | None = None
    transmission_channel: str | None = None
    known_time_utc: UtcDatetime


class RunInput(ContractModel):
    asset_id: PositiveId
    as_of_utc: UtcDatetime
    mode: Literal["LIVE", "BACKTEST"]
    status: RunStatus = "RUNNING"
    config_id: PositiveId
    code_version: str | None = None
    schema_version: Text


class AnalysisRun(RunInput):
    run_id: PositiveId
    asset: Text
    started_at_utc: UtcDatetime
    finished_at_utc: UtcDatetime | None = None
    config_hash: Hash
    config_json: JsonText


class AgentOutputInput(ContractModel):
    run_id: PositiveId
    agent_name: Text
    agent_version: Text
    model_name: str | None = None
    status: AgentStatus
    asset_id: PositiveId
    analysis_time_utc: UtcDatetime
    observation: str | None = None
    interpretation: str | None = None
    confidence_score: Score | None = None
    bias_score: SignedScore | None = None
    data_json: JsonText | None = None
    error_message: str | None = None
    result_json: JsonText | None = None


class AgentOutput(AgentOutputInput):
    agent_output_id: PositiveId


class EvidenceLink(ContractModel):
    market_data_id: PositiveId | None = None
    observation_id: PositiveId | None = None
    release_id: PositiveId | None = None
    event_id: PositiveId | None = None
    claim_id: PositiveId | None = None
    upstream_agent_output_id: PositiveId | None = None
    role: str | None = Field(default=None, max_length=200)

    @model_validator(mode="after")
    def check_one_reference(self) -> EvidenceLink:
        references = (
            self.market_data_id,
            self.observation_id,
            self.release_id,
            self.event_id,
            self.claim_id,
            self.upstream_agent_output_id,
        )
        if sum(value is not None for value in references) != 1:
            raise ValueError("an evidence link must reference exactly one record")
        return self


class SignalDefinitionInput(ContractModel):
    name: Text
    version: Text
    definition_json: JsonText
    frozen_at_utc: UtcDatetime


class SignalDefinition(SignalDefinitionInput):
    signal_def_id: PositiveId


class SignalInput(ContractModel):
    run_id: PositiveId
    signal_def_id: PositiveId
    direction: Literal["LONG", "SHORT"]
    signal_time_utc: UtcDatetime
    reference_price: PositiveDecimal
    details_json: JsonText | None = None


class Signal(SignalInput):
    signal_id: PositiveId


class OutcomeInput(ContractModel):
    market_context_id: PositiveId
    signal_id: PositiveId | None = None
    horizon_minutes: Annotated[int, Field(gt=0)]
    evaluation_time_utc: UtcDatetime
    future_price: PositiveDecimal
    return_value: Decimal
    max_adverse_excursion: Decimal | None = None
    max_favorable_excursion: Decimal | None = None
    outcome_state: Literal["CONFIRMED", "FALSE_SIGNAL", "INCONCLUSIVE"]
    outcome_json: JsonText | None = None


class Outcome(OutcomeInput):
    outcome_id: PositiveId

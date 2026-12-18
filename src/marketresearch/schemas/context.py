"""Integrated market context and evidence-linked final analysis."""

from __future__ import annotations

from datetime import datetime

from pydantic import Field, ValidationInfo, model_validator

from marketresearch.schemas.agents import RegimeAnalysis
from marketresearch.schemas.common import (
    AgentStatus,
    Bias,
    ContractModel,
    EvidenceRef,
    MarketState,
    PositiveId,
    Probability,
    Text,
    UtcDatetime,
    VersionedContract,
    validate_known_times,
)


class AgentSummary(ContractModel):
    """A persisted agent output included in a market context."""

    agent_name: Text
    agent_output_id: PositiveId
    status: AgentStatus
    as_of_utc: UtcDatetime
    confidence: Probability | None = None
    bias: Bias | None = None
    evidence: tuple[EvidenceRef, ...] = ()

    @model_validator(mode="after")
    def check_evidence_time(self) -> AgentSummary:
        validate_known_times(self.evidence, self.as_of_utc)
        return self


class ContextFactor(ContractModel):
    """A factor and the evidence supporting it."""

    text: Text
    evidence_refs: tuple[EvidenceRef, ...] = Field(min_length=1)


class MarketContext(VersionedContract):
    """Integrated state, including disagreements and traceable inputs."""

    market_context_id: PositiveId | None = None
    asset: Text
    as_of_utc: UtcDatetime
    overall_state: MarketState
    overall_confidence: Probability | None = None
    uncertainty: Probability | None = None
    regime: RegimeAnalysis | None = None
    agreements: tuple[Text, ...] = ()
    contradictions: tuple[Text, ...] = ()
    insufficient_information: tuple[Text, ...] = ()
    agent_summaries: tuple[AgentSummary, ...] = ()
    key_factors: tuple[ContextFactor, ...] = ()

    def evidence_catalog(self) -> dict[tuple[str, int], datetime]:
        """Return the evidence identities and cutoffs available to an analyst."""
        catalog: dict[tuple[str, int], datetime] = {}

        def add(identity: tuple[str, int], known_time: datetime) -> None:
            existing = catalog.get(identity)
            if existing is not None and existing != known_time:
                raise ValueError(f"inconsistent known time for {identity}")
            if known_time > self.as_of_utc:
                raise ValueError(f"{identity} is known after as_of_utc")
            catalog[identity] = known_time

        for summary in self.agent_summaries:
            add(("agent_output", summary.agent_output_id), summary.as_of_utc)
            for reference in summary.evidence:
                add(reference.identity, reference.known_time_utc)
        for factor in self.key_factors:
            for reference in factor.evidence_refs:
                add(reference.identity, reference.known_time_utc)
        return catalog

    @model_validator(mode="after")
    def check_context(self) -> MarketContext:
        names = [summary.agent_name.casefold() for summary in self.agent_summaries]
        ids = [summary.agent_output_id for summary in self.agent_summaries]
        if len(names) != len(set(names)) or len(ids) != len(set(ids)):
            raise ValueError("agent names and output IDs must be unique")
        if self.overall_state != "INSUFFICIENT_DATA" and not any(
            summary.agent_name.casefold() == "technical" and summary.status == "OK"
            for summary in self.agent_summaries
        ):
            raise ValueError(
                "a state other than INSUFFICIENT_DATA requires Technical with OK status"
            )
        self.evidence_catalog()
        return self


class AnalysisClaim(ContractModel):
    """A statement that must cite evidence from the market context."""

    text: Text
    evidence_refs: tuple[EvidenceRef, ...] = Field(min_length=1)


class FinalAnalysis(VersionedContract):
    """An explanation validated against its persisted market context."""

    market_context_id: PositiveId
    text: Text
    state: MarketState
    confidence: Probability | None = None
    claims: tuple[AnalysisClaim, ...] = Field(min_length=1)
    model_name: Text
    prompt_version: Text

    @model_validator(mode="after")
    def check_context_references(self, info: ValidationInfo) -> FinalAnalysis:
        context = info.context
        market_context = context.get("market_context") if isinstance(context, dict) else None
        if not isinstance(market_context, MarketContext):
            raise ValueError("validation requires a market_context in context")
        if market_context.market_context_id != self.market_context_id:
            raise ValueError("market_context_id does not match the supplied market context")
        catalog = market_context.evidence_catalog()
        for claim in self.claims:
            for reference in claim.evidence_refs:
                if catalog.get(reference.identity) != reference.known_time_utc:
                    raise ValueError(
                        f"unknown or mismatched evidence reference {reference.identity}"
                    )
        return self

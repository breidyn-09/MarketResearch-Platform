"""Agent output, statistical, and regime contracts."""

from __future__ import annotations

from typing import Literal

from pydantic import Field, JsonValue, model_validator

from marketresearch.schemas.common import (
    AgentStatus,
    Bias,
    ContractModel,
    EvidenceRef,
    NonNegativeInt,
    Probability,
    Text,
    UtcDatetime,
    VersionedContract,
    validate_known_times,
)
from marketresearch.schemas.market import VolatilityState


class AgentResult(VersionedContract):
    """A persisted agent result with a JSON-serializable, typed-at-source payload."""

    agent_name: Text
    agent_version: Text
    status: AgentStatus
    as_of_utc: UtcDatetime
    observation: str | None = None
    interpretation: str | None = None
    confidence: Probability | None = None
    bias: Bias | None = None
    data: dict[str, JsonValue]
    evidence: tuple[EvidenceRef, ...] = ()
    errors: tuple[Text, ...] = ()

    @model_validator(mode="after")
    def check_evidence_time(self) -> AgentResult:
        validate_known_times(self.evidence, self.as_of_utc)
        return self


class OutcomeDistribution(ContractModel):
    """Return distribution and uncertainty for comparable observations."""

    mean: float
    median: float
    quantiles: dict[float, float]
    proportion_up: Probability
    proportion_up_interval: tuple[Probability, Probability]

    @model_validator(mode="after")
    def check_quantiles_and_interval(self) -> OutcomeDistribution:
        if any(not 0 <= q <= 1 for q in self.quantiles):
            raise ValueError("quantile keys must be between 0 and 1")
        if self.proportion_up_interval[0] > self.proportion_up_interval[1]:
            raise ValueError("proportion_up_interval must be ordered")
        return self


class StatisticalAnalysis(VersionedContract):
    """Comparable historical observations and their sample limitations."""

    method: Text
    feature_vector: tuple[float, ...]
    n_comparable: NonNegativeInt
    effective_n: float = Field(ge=0)
    horizon_minutes: int = Field(gt=0)
    outcome_distribution: OutcomeDistribution | None = None
    base_rate_unconditional: Probability | None = None
    sample_limitations: tuple[Text, ...] = ()
    sample_sufficient: bool

    @model_validator(mode="after")
    def check_sample_size(self) -> StatisticalAnalysis:
        if self.effective_n > self.n_comparable:
            raise ValueError("effective_n must not exceed n_comparable")
        if self.n_comparable == 0 and self.outcome_distribution is not None:
            raise ValueError("an empty sample cannot have an outcome distribution")
        if self.sample_sufficient and self.effective_n == 0:
            raise ValueError("a sufficient sample must have observations")
        return self


class ReliabilityBasis(ContractModel):
    """Method and sample behind a regime reliability estimate."""

    method: Text
    sample_size: NonNegativeInt
    interval: tuple[Probability, Probability] | None = None

    @model_validator(mode="after")
    def check_interval(self) -> ReliabilityBasis:
        if self.interval is not None and self.interval[0] > self.interval[1]:
            raise ValueError("reliability interval must be ordered")
        return self


class RegimeAnalysis(VersionedContract):
    """Market regime and explicitly qualified signal reliability."""

    volatility_regime: VolatilityState
    trend_regime: Literal["TRENDING", "RANGING", "TRANSITION"]
    regime_probabilities: dict[str, Probability]
    signal_reliability: Probability | None = None
    false_signal_risk: Probability | None = None
    reliability_basis: ReliabilityBasis
    model_version: Text

    @model_validator(mode="after")
    def check_probabilities(self) -> RegimeAnalysis:
        if self.regime_probabilities and abs(sum(self.regime_probabilities.values()) - 1) > 1e-6:
            raise ValueError("regime probabilities must sum to 1")
        return self

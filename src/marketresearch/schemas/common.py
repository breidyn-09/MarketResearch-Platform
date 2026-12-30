"""Shared types and validation for research contracts."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)


def _to_utc(value: datetime) -> datetime:
    """Normalize an aware timestamp to UTC."""
    return value.astimezone(UTC)


UtcDatetime = Annotated[AwareDatetime, AfterValidator(_to_utc)]
PositiveId = Annotated[int, Field(gt=0)]
NonNegativeInt = Annotated[int, Field(ge=0)]
Probability = Annotated[float, Field(ge=0, le=1)]
Bias = Annotated[float, Field(ge=-1, le=1)]
Percent = Annotated[float, Field(ge=0, le=100)]
Price = Annotated[float, Field(gt=0)]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]

Timeframe = Literal["M5", "M15", "H1", "H4", "D1"]
AgentStatus = Literal["OK", "PARTIAL", "FAILED"]
MarketState = Literal["BULLISH", "BEARISH", "NEUTRAL", "CONFLICTING", "WAIT", "INSUFFICIENT_DATA"]


class ContractModel(BaseModel):
    """Reject unknown fields and prevent reassignment after validation."""

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


class VersionedContract(ContractModel):
    """Base for contracts whose JSON may be persisted."""

    contract_version: Literal["1.0"] = "1.0"


class EvidenceRef(ContractModel):
    """A reference with the time at which its underlying evidence became known."""

    kind: Literal[
        "market_data",
        "economic_observation",
        "economic_release",
        "event",
        "claim",
        "agent_output",
    ]
    id: PositiveId
    known_time_utc: UtcDatetime
    role: Annotated[Text, Field(max_length=200)] | None = None

    @property
    def identity(self) -> tuple[str, int]:
        """Identify the referenced record independently of its role."""
        return self.kind, self.id


def validate_known_times(references: Iterable[EvidenceRef], as_of: datetime) -> None:
    """Reject evidence that was not known at the analysis cutoff."""
    for reference in references:
        if reference.known_time_utc > as_of:
            raise ValueError(f"{reference.kind} {reference.id} is known after as_of_utc")


class ProbabilityInterval(ContractModel):
    """An ordered interval on the probability scale."""

    lower: Probability
    upper: Probability

    @model_validator(mode="after")
    def check_order(self) -> ProbabilityInterval:
        if self.lower > self.upper:
            raise ValueError("interval lower must not exceed upper")
        return self

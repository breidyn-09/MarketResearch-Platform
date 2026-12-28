"""Shared contracts for staged, failure-isolated analysis agents."""

from __future__ import annotations

from typing import Literal, Protocol

from pydantic import Field

from marketresearch.schemas.agents import AgentResult
from marketresearch.schemas.common import ContractModel, PositiveId, Text, UtcDatetime


class AgentContext(ContractModel):
    """Immutable identity, cutoff, source snapshots, and earlier stage results."""

    asset: Text
    asset_id: PositiveId
    as_of_utc: UtcDatetime
    mode: Literal["LIVE", "BACKTEST"]
    data: dict[str, object] = Field(default_factory=dict)
    previous_results: dict[str, AgentResult] = Field(default_factory=dict)
    previous_output_ids: dict[str, PositiveId] = Field(default_factory=dict)

    def result_for(self, agent_name: str) -> AgentResult | None:
        """Find an earlier result without case-sensitive name matching."""
        normalized = agent_name.casefold()
        return next(
            (
                result
                for name, result in self.previous_results.items()
                if name.casefold() == normalized
            ),
            None,
        )


class AnalysisAgent(Protocol):
    """A deterministic analysis step executed at one stage of the pipeline."""

    name: str
    version: str
    stage: int

    def analyze(self, context: AgentContext) -> AgentResult:
        """Produce one result at the context's exact historical cutoff."""


class AgentResultRecorder(Protocol):
    """Persist one typed result and return its database or test ID."""

    def save(self, result: AgentResult) -> int: ...


class AgentExecution(ContractModel):
    """A result plus any output ID or persistence error from the runner."""

    result: AgentResult
    output_id: PositiveId | None = None
    persistence_error: Text | None = None


class AgentCycleResult(ContractModel):
    """All stage outputs and the overall runner status."""

    status: Literal["COMPLETED", "PARTIAL", "FAILED"]
    outputs: tuple[AgentExecution, ...]

    @property
    def results(self) -> tuple[AgentResult, ...]:
        return tuple(output.result for output in self.outputs)

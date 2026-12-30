"""Staged orchestration with per-agent failure isolation."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import Literal, Protocol

from marketresearch.agents.base import (
    AgentContext,
    AgentCycleResult,
    AgentExecution,
    AgentResultRecorder,
    AnalysisAgent,
)
from marketresearch.schemas.agents import AgentResult

logger = logging.getLogger(__name__)


class RunResultMemory(Protocol):
    """T08 memory operations needed to save an agent result."""

    def save_agent_result(
        self, run_id: int, result: AgentResult, *, model_name: str | None = None
    ) -> int: ...


class MemoryManagerRecorder:
    """Adapt the T08 memory manager to the runner's single-result recorder."""

    def __init__(self, memory_manager: RunResultMemory, *, run_id: int) -> None:
        if run_id <= 0:
            raise ValueError("run_id must be positive")
        self.memory_manager = memory_manager
        self.run_id = run_id

    def save(self, result: AgentResult) -> int:
        output_id = self.memory_manager.save_agent_result(self.run_id, result)
        if not isinstance(output_id, int) or output_id <= 0:
            raise ValueError("memory manager returned an invalid output ID")
        return output_id


class AgentRunner:
    """Run agents by stage, preserve each failure, and continue the cycle."""

    def __init__(
        self,
        agents: Sequence[AnalysisAgent],
        *,
        recorder: AgentResultRecorder | None = None,
    ) -> None:
        if not agents:
            raise ValueError("at least one analysis agent is required")
        names = [agent.name.casefold() for agent in agents]
        if len(names) != len(set(names)):
            raise ValueError("analysis agent names must be unique")
        if any(agent.stage < 0 for agent in agents):
            raise ValueError("analysis agent stages must be non-negative")
        self.agents = tuple(sorted(agents, key=lambda agent: (agent.stage, agent.name.casefold())))
        self.recorder = recorder

    def run(self, context: AgentContext) -> AgentCycleResult:
        """Execute ordered agents, turning exceptions into stored FAILED results."""
        completed: list[AgentExecution] = []
        previous_results = dict(context.previous_results)
        previous_output_ids = dict(context.previous_output_ids)
        for agent in self.agents:
            agent_context = context.model_copy(
                update={
                    "previous_results": dict(previous_results),
                    "previous_output_ids": dict(previous_output_ids),
                }
            )
            try:
                result = agent.analyze(agent_context)
                if result.agent_name.casefold() != agent.name.casefold():
                    raise ValueError("agent result name differs from its registered name")
                if result.agent_version != agent.version:
                    raise ValueError("agent result version differs from its registered version")
                if result.as_of_utc != context.as_of_utc:
                    raise ValueError("agent result cutoff differs from the cycle cutoff")
            except Exception as exc:
                message = str(exc).strip() or type(exc).__name__
                result = AgentResult(
                    agent_name=agent.name,
                    agent_version=agent.version,
                    status="FAILED",
                    as_of_utc=context.as_of_utc,
                    data={},
                    errors=(f"{type(exc).__name__}: {message[:400]}",),
                )
                logger.exception(
                    "analysis agent failed agent=%s stage=%s error_type=%s",
                    agent.name,
                    agent.stage,
                    type(exc).__name__,
                )

            output_id: int | None = None
            persistence_error: str | None = None
            if self.recorder is not None:
                try:
                    output_id = self.recorder.save(result)
                except Exception as exc:
                    persistence_error = f"{type(exc).__name__}: {str(exc)[:400]}"
                    logger.exception(
                        "agent result persistence failed agent=%s error_type=%s",
                        agent.name,
                        type(exc).__name__,
                    )
            completed.append(
                AgentExecution(
                    result=result,
                    output_id=output_id,
                    persistence_error=persistence_error,
                )
            )
            previous_results[agent.name] = result
            previous_output_ids.pop(agent.name, None)
            if output_id is not None:
                previous_output_ids[agent.name] = output_id

        statuses = [output.result.status for output in completed]
        has_persistence_error = any(output.persistence_error is not None for output in completed)
        if all(status == "FAILED" for status in statuses) and not has_persistence_error:
            cycle_status: Literal["COMPLETED", "PARTIAL", "FAILED"] = "FAILED"
        elif any(status != "OK" for status in statuses) or has_persistence_error:
            cycle_status = "PARTIAL"
        else:
            cycle_status = "COMPLETED"
        return AgentCycleResult(status=cycle_status, outputs=tuple(completed))

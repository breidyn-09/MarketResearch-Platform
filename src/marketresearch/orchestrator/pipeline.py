"""Persist and reconstruct a complete agent-analysis cycle."""

from __future__ import annotations

from datetime import datetime
from typing import Literal, Protocol

from pydantic import SkipValidation

from marketresearch.agents.analyst import analyst_from_settings
from marketresearch.agents.base import AgentContext, AgentCycleResult, AgentExecution
from marketresearch.agents.economic import EconomicAgent
from marketresearch.agents.geopolitical import GeopoliticalAgent
from marketresearch.agents.integration import IntegrationAgent
from marketresearch.agents.news import NewsAgent
from marketresearch.agents.regime import RegimeAgent
from marketresearch.agents.statistical import StatisticalAgent
from marketresearch.agents.technical import TechnicalAgent
from marketresearch.agents.verification import VerificationAgent
from marketresearch.config.settings import AppConfig, Settings, load_app_config
from marketresearch.orchestrator.runner import AgentRunner, MemoryManagerRecorder
from marketresearch.schemas.agents import AgentResult
from marketresearch.schemas.common import ContractModel
from marketresearch.schemas.context import FinalAnalysis, MarketContext


class CycleMemory(Protocol):
    """Persistence operations used by one staged run."""

    def save_agent_result(
        self, run_id: int, result: AgentResult, *, model_name: str | None = None
    ) -> int: ...

    def save_market_context(self, run_id: int, context: MarketContext) -> int: ...

    def save_final_analysis(
        self, market_context_id: int, analysis: FinalAnalysis, *, as_of: datetime
    ) -> int: ...


class PipelineResult(ContractModel):
    run_status: Literal["COMPLETED", "PARTIAL", "FAILED"]
    agent_cycle: AgentCycleResult
    analyst_execution: AgentExecution
    market_context: MarketContext | None
    final_analysis: SkipValidation[FinalAnalysis] | None


def run_analysis_pipeline(
    context: AgentContext,
    *,
    run_id: int,
    memory: CycleMemory,
    settings: Settings,
    config: AppConfig | None = None,
) -> PipelineResult:
    """Run stages through Integration, persist its context, then run Analyst."""
    app_config = config if config is not None else load_app_config()
    recorder = MemoryManagerRecorder(memory, run_id=run_id)
    stage_agents = (
        EconomicAgent(),
        GeopoliticalAgent(),
        NewsAgent(),
        TechnicalAgent(app_config.technical),
        StatisticalAgent(app_config.statistical),
        VerificationAgent(app_config.verification),
        RegimeAgent(),
        IntegrationAgent(app_config.integration),
    )
    cycle = AgentRunner(stage_agents, recorder=recorder).run(context)
    integration_result = next(
        (result for result in cycle.results if result.agent_name.casefold() == "integration"),
        None,
    )
    market_context = _read_integrated_context(integration_result)
    if market_context is not None:
        context_id = memory.save_market_context(run_id, market_context)
        market_context = market_context.model_copy(update={"market_context_id": context_id})

    previous_results = dict(context.previous_results)
    previous_results.update({result.agent_name: result for result in cycle.results})
    previous_output_ids = dict(context.previous_output_ids)
    previous_output_ids.update(
        {
            output.result.agent_name: output.output_id
            for output in cycle.outputs
            if output.output_id is not None
        }
    )
    analyst_context = context.model_copy(
        update={
            "data": {**context.data, "market_context": market_context},
            "previous_results": previous_results,
            "previous_output_ids": previous_output_ids,
        }
    )
    analyst = analyst_from_settings(settings)
    analyst_cycle = AgentRunner((analyst,), recorder=recorder).run(analyst_context)
    analyst_execution = analyst_cycle.outputs[0]
    final_analysis = _read_final_analysis(analyst_execution.result, market_context)
    if (
        final_analysis is not None
        and market_context is not None
        and market_context.market_context_id is not None
    ):
        memory.save_final_analysis(
            market_context.market_context_id,
            final_analysis,
            as_of=context.as_of_utc,
        )

    all_outputs = (*cycle.outputs, analyst_execution)
    failed_count = sum(item.result.status == "FAILED" for item in all_outputs)
    incomplete = any(
        item.result.status != "OK" or item.persistence_error is not None for item in all_outputs
    )
    if failed_count == len(all_outputs):
        run_status: Literal["COMPLETED", "PARTIAL", "FAILED"] = "FAILED"
    elif incomplete or final_analysis is None:
        run_status = "PARTIAL"
    else:
        run_status = "COMPLETED"
    return PipelineResult(
        run_status=run_status,
        agent_cycle=cycle,
        analyst_execution=analyst_execution,
        market_context=market_context,
        final_analysis=final_analysis,
    )


def _read_integrated_context(result: AgentResult | None) -> MarketContext | None:
    raw = result.data.get("market_context") if result is not None else None
    return MarketContext.model_validate(raw) if isinstance(raw, dict) else None


def _read_final_analysis(
    result: AgentResult, market_context: MarketContext | None
) -> FinalAnalysis | None:
    raw = result.data.get("analysis")
    if not isinstance(raw, dict) or market_context is None:
        return None
    return FinalAnalysis.model_validate(raw, context={"market_context": market_context})

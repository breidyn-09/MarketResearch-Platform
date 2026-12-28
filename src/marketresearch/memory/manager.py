"""Save analysis runs and rebuild their typed results and context."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

import pyodbc
from pydantic import SkipValidation, model_validator

from marketresearch.config.settings import AppConfig, load_app_config
from marketresearch.db.migrate import CURRENT_SCHEMA_VERSION
from marketresearch.db.repositories import (
    AgentOutputsRepository,
    ContextsRepository,
    FinalAnalysesRepository,
    RunsRepository,
)
from marketresearch.db.repositories.records import AnalysisRun, RunInput
from marketresearch.schemas.agents import AgentResult
from marketresearch.schemas.common import ContractModel, PositiveId
from marketresearch.schemas.context import FinalAnalysis, MarketContext


class AgentOutputSnapshot(ContractModel):
    """An output's persistent ID paired with its exact validated contract."""

    agent_output_id: PositiveId
    result: AgentResult


class AnalysisCycle(ContractModel):
    """The run, all visible agent results, and its integrated market context."""

    run: AnalysisRun
    agent_outputs: tuple[AgentOutputSnapshot, ...]
    market_context: MarketContext | None
    final_analysis: SkipValidation[FinalAnalysis] | None = None

    @model_validator(mode="after")
    def check_cycle(self) -> AnalysisCycle:
        ids = [item.agent_output_id for item in self.agent_outputs]
        names = [item.result.agent_name.casefold() for item in self.agent_outputs]
        if len(ids) != len(set(ids)) or len(names) != len(set(names)):
            raise ValueError("cycle output IDs and agent names must be unique")
        for item in self.agent_outputs:
            if item.result.as_of_utc != self.run.as_of_utc:
                raise ValueError("agent result cutoff differs from its run")
        context = self.market_context
        if context is None:
            if self.final_analysis is not None:
                raise ValueError("final analysis requires a market context")
            return self
        if context.asset != self.run.asset or context.as_of_utc != self.run.as_of_utc:
            raise ValueError("market context asset or cutoff differs from its run")
        outputs = {item.agent_output_id: item.result for item in self.agent_outputs}
        for summary in context.agent_summaries:
            result = outputs.get(summary.agent_output_id)
            if (
                result is None
                or result.agent_name != summary.agent_name
                or result.status != summary.status
                or result.as_of_utc != summary.as_of_utc
                or result.confidence != summary.confidence
                or result.bias != summary.bias
                or result.evidence != summary.evidence
            ):
                raise ValueError("market context summary does not match its saved output")
        if (
            self.final_analysis is not None
            and self.final_analysis.market_context_id != context.market_context_id
        ):
            raise ValueError("final analysis does not match the saved market context")
        return self


class MemoryManager:
    """Coordinate run, agent-result, and context persistence on one SQL connection.

    The caller owns the connection, commits or rolls back the transaction, and
    applies database migrations before constructing the manager.
    """

    def __init__(
        self,
        connection: pyodbc.Connection,
        *,
        config: AppConfig | None = None,
        schema_version: str = CURRENT_SCHEMA_VERSION,
        code_version: str | None = None,
    ) -> None:
        self.connection = connection
        self.config = config if config is not None else load_app_config()
        self.schema_version = schema_version
        self.code_version = code_version
        self.runs = RunsRepository(connection)
        self.outputs = AgentOutputsRepository(connection)
        self.contexts = ContextsRepository(connection)
        self.final_analyses = FinalAnalysesRepository(connection)

    def create_run(
        self,
        asset: str,
        as_of: datetime,
        mode: Literal["LIVE", "BACKTEST"],
    ) -> int:
        """Create a RUNNING analysis run and snapshot its app configuration."""
        asset_id = self.runs.get_asset_id(asset)
        if asset_id is None:
            raise ValueError(f"unknown asset symbol {asset!r}")
        config_id = self.runs.ensure_config(self.config)
        return self.runs.add_run(
            RunInput(
                asset_id=asset_id,
                as_of_utc=as_of,
                mode=mode,
                config_id=config_id,
                code_version=self.code_version,
                schema_version=self.schema_version,
            )
        )

    def save_agent_result(
        self,
        run_id: int,
        result: AgentResult,
        *,
        model_name: str | None = None,
    ) -> int:
        """Persist an output together with evidence links and its exact JSON."""
        return self.outputs.add_output(run_id, result, model_name=model_name)

    def save_market_context(self, run_id: int, context: MarketContext) -> int:
        """Persist a context and its referenced agent-output inputs."""
        return self.contexts.add_context(run_id, context)

    def save_final_analysis(
        self, market_context_id: int, analysis: FinalAnalysis, *, as_of: datetime
    ) -> int:
        """Save the display-ready summary for a persisted market context."""
        return self.final_analyses.add_analysis(
            market_context_id, analysis, as_of=as_of
        )

    def finish_run(
        self,
        run_id: int,
        status: Literal["COMPLETED", "PARTIAL", "FAILED"],
        *,
        as_of: datetime,
        finished_at: datetime,
    ) -> None:
        """Mark the run's processing outcome within the caller's transaction."""
        self.runs.finish_run(run_id, status, as_of=as_of, finished_at=finished_at)

    def reconstruct(self, run_id: int, *, as_of: datetime) -> AnalysisCycle | None:
        """Rebuild the full typed cycle that was knowable at ``as_of``."""
        run = self.runs.get_run(run_id, as_of=as_of)
        if run is None:
            return None
        outputs = tuple(
            AgentOutputSnapshot(agent_output_id=output_id, result=result)
            for output_id, result in self.outputs.list_results_for_run(run_id, as_of=as_of)
        )
        context = self.contexts.get_context_for_run(run_id, as_of=as_of)
        final_analysis: FinalAnalysis | None = None
        analyst_output = next(
            (
                item.result
                for item in outputs
                if item.result.agent_name.casefold() == "analyst"
            ),
            None,
        )
        raw_analysis = analyst_output.data.get("analysis") if analyst_output else None
        if isinstance(raw_analysis, dict) and context is not None:
            final_analysis = FinalAnalysis.model_validate(
                raw_analysis, context={"market_context": context}
            )
            if context.market_context_id is None:
                raise ValueError("reconstructed market context has no database ID")
            saved = self.final_analyses.get_for_context(
                context.market_context_id, as_of=as_of
            )
            if (
                saved is None
                or saved.analysis_text != final_analysis.text
                or saved.state != final_analysis.state
                or saved.model_name != final_analysis.model_name
                or saved.prompt_version != final_analysis.prompt_version
            ):
                raise ValueError("persisted final-analysis summary differs from its output")
        return AnalysisCycle(
            run=run,
            agent_outputs=outputs,
            market_context=context,
            final_analysis=final_analysis,
        )

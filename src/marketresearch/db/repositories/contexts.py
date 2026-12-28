"""Market contexts and their agent-output inputs."""

from __future__ import annotations

from datetime import datetime

from marketresearch.db.repositories.agent_outputs import AgentOutputsRepository, _score
from marketresearch.db.repositories.base import (
    Repository,
    RepositoryIntegrityError,
    columns_for,
    require_inserted,
    sql_cutoff,
)
from marketresearch.db.repositories.records import Score
from marketresearch.db.repositories.runs import RunsRepository
from marketresearch.schemas.common import ContractModel, MarketState, PositiveId, Text, UtcDatetime
from marketresearch.schemas.context import MarketContext


class _ContextInput(ContractModel):
    run_id: PositiveId
    asset_id: PositiveId
    context_time_utc: UtcDatetime
    regime: str | None
    overall_state: MarketState
    overall_confidence: Score | None
    uncertainty_score: Score | None
    context_json: str
    contract_version: Text


class ContextRecord(_ContextInput):
    market_context_id: PositiveId
    created_at_utc: UtcDatetime


class _OutputId(ContractModel):
    agent_output_id: PositiveId


class _ContextId(ContractModel):
    context_id: PositiveId


class ContextsRepository(Repository):
    def get_context_id_for_run(self, run_id: int, *, as_of: datetime) -> int | None:
        """Return the persisted context identity visible for a run at the cutoff."""
        row = self._one(
            _ContextId,
            """SELECT c.MarketContextId AS context_id FROM dbo.MarketContexts AS c
               JOIN dbo.AnalysisRuns AS r ON r.RunId = c.RunId
               WHERE c.RunId = ? AND c.ContextTimeUtc <= ? AND r.AsOfUtc <= ?""",
            run_id,
            sql_cutoff(as_of),
            sql_cutoff(as_of),
        )
        return None if row is None else row.context_id

    def get_context_for_run(self, run_id: int, *, as_of: datetime) -> MarketContext | None:
        """Load the saved context for a run if it was available by the cutoff."""
        row = self._one(
            _ContextId,
            """SELECT c.MarketContextId AS context_id FROM dbo.MarketContexts AS c
               JOIN dbo.AnalysisRuns AS r ON r.RunId = c.RunId
               WHERE c.RunId = ? AND c.ContextTimeUtc <= ? AND r.AsOfUtc <= ?""",
            run_id,
            sql_cutoff(as_of),
            sql_cutoff(as_of),
        )
        return None if row is None else self.get_context(row.context_id, as_of=as_of)

    def get_record(self, context_id: int, *, as_of: datetime) -> ContextRecord | None:
        cutoff = sql_cutoff(as_of)
        return self._one(
            ContextRecord,
            f"""SELECT {columns_for(ContextRecord, "c")} FROM dbo.MarketContexts AS c
                JOIN dbo.AnalysisRuns AS r ON r.RunId = c.RunId
                WHERE c.MarketContextId = ? AND c.ContextTimeUtc <= ? AND r.AsOfUtc <= ?""",
            context_id,
            cutoff,
            cutoff,
        )

    def list_inputs(self, context_id: int, *, as_of: datetime) -> tuple[int, ...]:
        record = self.get_record(context_id, as_of=as_of)
        if record is None:
            return ()
        rows = self._all(
            _OutputId,
            """SELECT i.AgentOutputId AS agent_output_id FROM dbo.ContextInputs AS i
               JOIN dbo.AgentOutputs AS o ON o.AgentOutputId = i.AgentOutputId
               WHERE i.MarketContextId = ? AND o.RunId = ? AND o.AnalysisTimeUtc <= ?
               ORDER BY i.AgentOutputId""",
            context_id,
            record.run_id,
            sql_cutoff(record.context_time_utc),
        )
        return tuple(row.agent_output_id for row in rows)

    def get_context(self, context_id: int, *, as_of: datetime) -> MarketContext | None:
        record = self.get_record(context_id, as_of=as_of)
        if record is None:
            return None
        context = MarketContext.model_validate_json(record.context_json)
        if context.as_of_utc != record.context_time_utc:
            raise RepositoryIntegrityError("context JSON cutoff differs from the stored cutoff")
        if context.market_context_id not in (None, context_id):
            raise RepositoryIntegrityError("context JSON has a different ID")
        expected = {summary.agent_output_id for summary in context.agent_summaries}
        if set(self.list_inputs(context_id, as_of=as_of)) != expected:
            raise RepositoryIntegrityError("context inputs differ from the stored JSON")
        return context.model_copy(update={"market_context_id": context_id})

    def add_context(self, run_id: int, context: MarketContext) -> int:
        if context.market_context_id is not None:
            raise ValueError("a new context must not already have an ID")
        run = RunsRepository(self.connection).get_run(run_id, as_of=context.as_of_utc)
        if run is None or run.as_of_utc != context.as_of_utc or run.asset != context.asset:
            raise RepositoryIntegrityError("context must match the run's asset and cutoff")
        outputs = AgentOutputsRepository(self.connection)
        for summary in context.agent_summaries:
            output = outputs.get_output(summary.agent_output_id, as_of=context.as_of_utc)
            if (
                output is None
                or output.run_id != run_id
                or output.agent_name != summary.agent_name
                or output.status != summary.status
                or output.analysis_time_utc != summary.as_of_utc
                or output.confidence_score != _score(summary.confidence)
                or output.bias_score != _score(summary.bias)
            ):
                raise RepositoryIntegrityError("context summary does not match its run output")
            result = outputs.get_result(summary.agent_output_id, as_of=context.as_of_utc)
            if result is None or result.evidence != summary.evidence:
                raise RepositoryIntegrityError("context summary evidence differs from its output")
        for (kind, record_id), known_time in context.evidence_catalog().items():
            ref = outputs.get_reference(kind, record_id, as_of=context.as_of_utc)
            if ref is None or ref.known_time_utc != known_time:
                raise RepositoryIntegrityError(
                    "context references unavailable or mismatched evidence"
                )
        regime = None
        if context.regime is not None:
            regime = f"{context.regime.volatility_regime}/{context.regime.trend_regime}"
        record = _ContextInput(
            run_id=run_id,
            asset_id=run.asset_id,
            context_time_utc=context.as_of_utc,
            regime=regime,
            overall_state=context.overall_state,
            overall_confidence=_score(context.overall_confidence),
            uncertainty_score=_score(context.uncertainty),
            context_json=context.model_dump_json(),
            contract_version=context.contract_version,
        )
        context_id = require_inserted(self._insert("MarketContexts", record, "market_context_id"))
        for summary in context.agent_summaries:
            self._execute(
                """INSERT INTO dbo.ContextInputs (MarketContextId, AgentOutputId) VALUES (?, ?)""",
                context_id,
                summary.agent_output_id,
            )
        return context_id

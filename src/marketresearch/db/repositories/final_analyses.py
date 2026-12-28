"""Persist and retrieve concise final-analysis records."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from pydantic import Field

from marketresearch.db.repositories.agent_outputs import _score
from marketresearch.db.repositories.base import (
    Repository,
    RepositoryIntegrityError,
    columns_for,
    require_inserted,
    sql_cutoff,
)
from marketresearch.db.repositories.contexts import ContextsRepository
from marketresearch.schemas.common import ContractModel, MarketState, PositiveId, Text, UtcDatetime
from marketresearch.schemas.context import FinalAnalysis


class _FinalAnalysisInput(ContractModel):
    market_context_id: PositiveId
    analysis_time_utc: UtcDatetime
    analysis_text: Text
    state: MarketState
    confidence_score: Decimal | None = None
    model_name: str = Field(max_length=100)
    prompt_version: str = Field(max_length=20)


class FinalAnalysisRecord(_FinalAnalysisInput):
    final_analysis_id: PositiveId
    created_at_utc: UtcDatetime


class _FinalAnalysisId(ContractModel):
    final_analysis_id: PositiveId


class FinalAnalysesRepository(Repository):
    def add_analysis(
        self,
        market_context_id: int,
        analysis: FinalAnalysis,
        *,
        as_of: datetime,
    ) -> int:
        """Save a final text record only when its context is visible at the cutoff."""
        context = ContextsRepository(self.connection).get_context(
            market_context_id, as_of=as_of
        )
        if (
            context is None
            or context.market_context_id != analysis.market_context_id
            or context.as_of_utc != as_of
            or context.overall_state != analysis.state
            or _score(context.overall_confidence) != _score(analysis.confidence)
        ):
            raise RepositoryIntegrityError("final analysis does not match its saved context")
        record = _FinalAnalysisInput(
            market_context_id=market_context_id,
            analysis_time_utc=as_of,
            analysis_text=analysis.text,
            state=analysis.state,
            confidence_score=_score(analysis.confidence),
            model_name=analysis.model_name,
            prompt_version=analysis.prompt_version,
        )
        return require_inserted(self._insert("FinalAnalyses", record, "final_analysis_id"))

    def get_for_context(
        self, market_context_id: int, *, as_of: datetime
    ) -> FinalAnalysisRecord | None:
        """Return the latest saved summary for a context by its analysis cutoff."""
        row = self._one(
            _FinalAnalysisId,
            """SELECT TOP (1) f.FinalAnalysisId AS final_analysis_id
               FROM dbo.FinalAnalyses AS f
               JOIN dbo.MarketContexts AS c ON c.MarketContextId = f.MarketContextId
               WHERE f.MarketContextId = ? AND f.AnalysisTimeUtc <= ?
                 AND c.ContextTimeUtc <= ?
               ORDER BY f.AnalysisTimeUtc DESC, f.FinalAnalysisId DESC""",
            market_context_id,
            sql_cutoff(as_of),
            sql_cutoff(as_of),
        )
        return (
            None
            if row is None
            else self._one(
                FinalAnalysisRecord,
                f"SELECT {columns_for(FinalAnalysisRecord, 'f')} FROM dbo.FinalAnalyses AS f\n"
                "WHERE f.FinalAnalysisId = ?",
                row.final_analysis_id,
            )
        )

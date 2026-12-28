"""Synthetic end-to-end orchestration checks for T25."""

from __future__ import annotations

from datetime import UTC, datetime

from marketresearch.agents.base import AgentContext, AgentResult
from marketresearch.config.settings import Settings
from marketresearch.orchestrator.pipeline import run_analysis_pipeline
from marketresearch.schemas.context import FinalAnalysis, MarketContext


class _Memory:
    def __init__(self) -> None:
        self.next_output_id = 1
        self.saved_context: MarketContext | None = None
        self.saved_final: FinalAnalysis | None = None

    def save_agent_result(
        self, run_id: int, result: AgentResult, *, model_name: str | None = None
    ) -> int:
        assert run_id == 7
        output_id = self.next_output_id
        self.next_output_id += 1
        return output_id

    def save_market_context(self, run_id: int, context: MarketContext) -> int:
        assert run_id == 7
        assert context.market_context_id is None
        self.saved_context = context
        return 101

    def save_final_analysis(
        self, market_context_id: int, analysis: FinalAnalysis, *, as_of: datetime
    ) -> int:
        assert market_context_id == 101
        assert analysis.market_context_id == market_context_id
        assert as_of == analysis.claims[0].evidence_refs[0].known_time_utc
        self.saved_final = analysis
        return 201


def test_pipeline_persists_context_and_reaches_analyst_with_synthetic_snapshots() -> None:
    cutoff = datetime(2026, 12, 18, 12, tzinfo=UTC)
    context = AgentContext(
        asset="EURUSD",
        asset_id=1,
        as_of_utc=cutoff,
        mode="BACKTEST",
        data={
            "market_bars": (),
            "economic_series": (),
            "news_events": (),
            "geopolitical_events": (),
            "verification_sources": (),
        },
    )
    memory = _Memory()
    settings = Settings(_env_file=None, sql_server="test-server")

    result = run_analysis_pipeline(context, run_id=7, memory=memory, settings=settings)

    assert result.run_status == "PARTIAL"
    assert result.market_context is not None
    assert result.market_context.market_context_id == 101
    assert result.market_context.overall_state == "INSUFFICIENT_DATA"
    assert result.final_analysis is not None
    assert result.final_analysis.model_name == "deterministic-template-v1"
    assert len(result.agent_cycle.outputs) == 8
    assert result.analyst_execution.result.agent_name == "Analyst"
    assert memory.saved_context is not None
    assert memory.saved_final == result.final_analysis

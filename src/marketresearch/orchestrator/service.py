"""Database-backed run service used by the ``run`` CLI command."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from marketresearch import __version__
from marketresearch.agents.base import AgentContext
from marketresearch.config.settings import Settings, load_app_config
from marketresearch.db.connection import transaction
from marketresearch.db.migrate import migrate_database
from marketresearch.db.repositories.base import utc_milliseconds
from marketresearch.memory.manager import AnalysisCycle, MemoryManager
from marketresearch.orchestrator.data_loader import load_agent_data
from marketresearch.orchestrator.pipeline import run_analysis_pipeline


class DatabaseRunReport(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    run_id: int = Field(gt=0)
    mode: Literal["LIVE", "BACKTEST"]
    cycle: AnalysisCycle


def run_database_cycle(
    settings: Settings,
    *,
    asset: str,
    as_of: datetime,
    mode: Literal["LIVE", "BACKTEST"],
) -> DatabaseRunReport:
    """Load, execute, persist, and reconstruct one database-only analysis cycle."""
    cutoff = utc_milliseconds(as_of)
    config = load_app_config()
    migrate_database(settings)
    with transaction(settings) as connection:
        memory = MemoryManager(connection, config=config, code_version=__version__)
        run_id = memory.create_run(asset, cutoff, mode)
        asset_id = memory.runs.get_asset_id(asset)
        if asset_id is None:
            raise ValueError(f"unknown asset symbol {asset!r}")
        data = load_agent_data(connection, asset_id, as_of=cutoff)
        context = AgentContext(
            asset=asset,
            asset_id=asset_id,
            as_of_utc=cutoff,
            mode=mode,
            data=data,
        )
        pipeline = run_analysis_pipeline(
            context,
            run_id=run_id,
            memory=memory,
            settings=settings,
            config=config,
        )
        memory.finish_run(
            run_id,
            pipeline.run_status,
            as_of=cutoff,
            finished_at=utc_milliseconds(datetime.now(UTC)),
        )
        reconstructed = memory.reconstruct(run_id, as_of=cutoff)
        if reconstructed is None:
            raise RuntimeError("saved analysis run could not be reconstructed")
        if reconstructed.final_analysis != pipeline.final_analysis:
            raise RuntimeError("reconstructed final analysis differs from the saved result")
        return DatabaseRunReport(run_id=run_id, mode=mode, cycle=reconstructed)

"""Analysis runs and immutable configuration snapshots."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from marketresearch.config.settings import AppConfig
from marketresearch.db.repositories.base import (
    Repository,
    RepositoryIntegrityError,
    columns_for,
    require_inserted,
    sql_cutoff,
    utc_milliseconds,
)
from marketresearch.db.repositories.records import AnalysisRun, RunInput
from marketresearch.schemas.common import ContractModel, PositiveId


class _ConfigInput(ContractModel):
    config_hash: str
    config_json: str


class _Id(ContractModel):
    id: PositiveId


class _AssetId(ContractModel):
    asset_id: PositiveId


class RunsRepository(Repository):
    def get_asset_id(self, symbol: str) -> int | None:
        """Resolve an asset's current master record by its unique symbol."""
        row = self._one(
            _AssetId,
            "SELECT AssetId AS asset_id FROM dbo.Assets WHERE Symbol = ?",
            symbol,
        )
        return None if row is None else row.asset_id

    def ensure_config(self, config: AppConfig) -> int:
        record = _ConfigInput(config_hash=config.config_hash, config_json=config.canonical_json)
        inserted = self._insert("ConfigSnapshots", record, "config_id", ("config_hash",))
        if inserted is not None:
            return inserted
        row = self._one(
            _Id,
            "SELECT ConfigId AS id FROM dbo.ConfigSnapshots WHERE ConfigHash = ?",
            config.config_hash,
        )
        if row is None:
            raise RepositoryIntegrityError("configuration disappeared after insert")
        return row.id

    def add_run(self, run: RunInput) -> int:
        if run.status != "RUNNING":
            raise ValueError("a new run must start as RUNNING")
        return require_inserted(self._insert("AnalysisRuns", run, "run_id"))

    def get_run(self, run_id: int, *, as_of: datetime) -> AnalysisRun | None:
        return self._one(
            AnalysisRun,
            f"""SELECT {columns_for(RunInput, "r")}, r.RunId AS run_id,
                       r.StartedAtUtc AS started_at_utc, r.FinishedAtUtc AS finished_at_utc,
                       a.Symbol AS asset, c.ConfigHash AS config_hash, c.ConfigJson AS config_json
                FROM dbo.AnalysisRuns AS r
                JOIN dbo.Assets AS a ON a.AssetId = r.AssetId
                JOIN dbo.ConfigSnapshots AS c ON c.ConfigId = r.ConfigId
                WHERE r.RunId = ? AND r.AsOfUtc <= ?""",
            run_id,
            sql_cutoff(as_of),
        )

    def finish_run(
        self,
        run_id: int,
        status: Literal["COMPLETED", "PARTIAL", "FAILED"],
        *,
        as_of: datetime,
        finished_at: datetime,
    ) -> None:
        run = self.get_run(run_id, as_of=as_of)
        if run is None or run.status != "RUNNING":
            raise RepositoryIntegrityError("run is missing or no longer running")
        finished = utc_milliseconds(finished_at)
        if finished != finished_at.astimezone(finished.tzinfo):
            raise ValueError("stored timestamps must have millisecond precision")
        if finished < run.started_at_utc:
            raise ValueError("finish time cannot precede the start time")
        changed = self._one(
            _Id,
            """UPDATE dbo.AnalysisRuns SET Status = ?, FinishedAtUtc = ?
               OUTPUT INSERTED.RunId AS id WHERE RunId = ? AND Status = 'RUNNING'""",
            status,
            sql_cutoff(finished),
            run_id,
        )
        if changed is None:
            raise RepositoryIntegrityError("run was already finished")

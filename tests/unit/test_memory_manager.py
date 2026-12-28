"""Memory manager metadata checks that do not connect to SQL Server."""

from __future__ import annotations

from datetime import UTC, datetime

from marketresearch.config.settings import load_app_config
from marketresearch.db.migrate import CURRENT_SCHEMA_VERSION
from marketresearch.db.repositories.records import RunInput
from marketresearch.memory.manager import MemoryManager


def test_new_analysis_run_records_latest_schema_version(monkeypatch) -> None:
    manager = MemoryManager(object(), config=load_app_config())  # type: ignore[arg-type]
    captured: list[RunInput] = []
    monkeypatch.setattr(manager.runs, "get_asset_id", lambda _asset: 1)
    monkeypatch.setattr(manager.runs, "ensure_config", lambda _config: 2)
    monkeypatch.setattr(manager.runs, "add_run", lambda run: captured.append(run) or 3)

    run_id = manager.create_run("EURUSD", datetime(2026, 12, 18, tzinfo=UTC), "LIVE")

    assert run_id == 3
    assert captured[0].schema_version == CURRENT_SCHEMA_VERSION == "001g"

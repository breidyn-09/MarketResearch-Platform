"""Seed tests using only synthetic SQL connection doubles."""

from __future__ import annotations

from typing import Any

import pyodbc

from marketresearch.config.settings import Settings
from marketresearch.db.seed import ASSET, SOURCES, seed_database

FAKE_ODBC_DRIVERS = ("ODBC Driver 17 for SQL Server",)


class SyntheticRecordingCursor:
    """Record SQL and parameters without connecting to a database."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[object, ...]]] = []

    def execute(self, sql: str, *parameters: object) -> SyntheticRecordingCursor:
        self.calls.append((sql, parameters))
        return self


class SyntheticRecordingConnection:
    """Synthetic transaction-capable connection for seed unit tests."""

    def __init__(self) -> None:
        self.recording_cursor = SyntheticRecordingCursor()
        self.commits = 0
        self.rollbacks = 0
        self.closes = 0

    def cursor(self) -> SyntheticRecordingCursor:
        return self.recording_cursor

    def commit(self) -> None:
        self.commits += 1

    def rollback(self) -> None:
        self.rollbacks += 1

    def close(self) -> None:
        self.closes += 1


def test_seed_uses_locked_natural_keys_and_commits_once() -> None:
    synthetic_connection = SyntheticRecordingConnection()

    def synthetic_connect(*_: Any, **__: Any) -> pyodbc.Connection:
        return synthetic_connection  # type: ignore[return-value]

    synthetic_settings = Settings(
        _env_file=None,
        sql_server=r"synthetic-host\TESTINSTANCE",
        sql_database="MarketResearch",
        sql_auth="windows",
    )

    seed_database(
        synthetic_settings,
        installed_drivers=FAKE_ODBC_DRIVERS,
        connect_fn=synthetic_connect,
    )

    calls = synthetic_connection.recording_cursor.calls
    assert len(calls) == len(SOURCES) + 1
    assert all("IF NOT EXISTS" in sql for sql, _ in calls)
    assert all("UPDLOCK, HOLDLOCK" in sql for sql, _ in calls)
    assert calls[0][1] == (ASSET[0], *ASSET)
    assert [parameters[0] for _, parameters in calls[1:]] == [
        source.name for source in SOURCES
    ]
    assert synthetic_connection.commits == 1
    assert synthetic_connection.rollbacks == 0
    assert synthetic_connection.closes == 1


def test_seed_sources_fit_database_contract_without_guessed_reliability() -> None:
    names = [source.name for source in SOURCES]

    assert len(names) == len(set(names))
    assert all(len(source.name) <= 200 for source in SOURCES)
    assert all(len(source.url) <= 500 for source in SOURCES)
    assert all(source.source_type in {"MARKET", "ECONOMIC", "OFFICIAL", "AGGREGATOR"}
               for source in SOURCES)
    assert all(source.is_active is False for source in SOURCES if source.name.startswith(
        ("MetaTrader", "FRED")
    ))

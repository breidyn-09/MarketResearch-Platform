"""Opt-in migration checks against the real configured SQL Server."""

from __future__ import annotations

import os

import pytest

from marketresearch.config.settings import load_settings
from marketresearch.db.connection import transaction
from marketresearch.db.migrate import migrate_database

EXPECTED_TABLES = {
    "SchemaMigrations",
    "Sources",
    "Assets",
    "ConfigSnapshots",
    "AnalysisRuns",
    "MarketData",
    "EconomicSeries",
    "EconomicObservations",
    "EconomicReleases",
    "Entities",
    "Events",
    "EventSources",
    "EventEntities",
    "EventAssets",
    "AgentOutputs",
    "AgentOutputEvidence",
    "MarketContexts",
    "ContextInputs",
    "FinalAnalyses",
    "SignalDefinitions",
    "Signals",
    "Outcomes",
}


@pytest.mark.integration
def test_core_migration_is_repeatable_and_has_constraints() -> None:
    """Apply migration twice and verify its tables and relational constraints."""
    if os.getenv("MARKETRESEARCH_RUN_MIGRATION_INTEGRATION") != "1":
        pytest.skip(
            "Set MARKETRESEARCH_RUN_MIGRATION_INTEGRATION=1 to apply the SQL migration."
        )

    settings = load_settings()
    migrate_database(settings)
    migrate_database(settings)

    with transaction(settings) as connection:
        cursor = connection.cursor()
        cursor.execute("SELECT name FROM sys.tables WHERE schema_id = SCHEMA_ID('dbo')")
        tables = {row[0] for row in cursor.fetchall()}
        cursor.execute("SELECT COUNT(*) FROM sys.foreign_keys")
        foreign_key_count = cursor.fetchone()[0]
        cursor.execute("SELECT COUNT(*) FROM sys.check_constraints")
        check_constraint_count = cursor.fetchone()[0]
        cursor.execute("SELECT COUNT(*) FROM dbo.SchemaMigrations WHERE Version = '001'")
        migration_record_count = cursor.fetchone()[0]

    assert EXPECTED_TABLES <= tables
    assert foreign_key_count > 0
    assert check_constraint_count > 0
    assert migration_record_count == 1

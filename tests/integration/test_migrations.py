"""Opt-in migration checks against the real configured SQL Server."""

from __future__ import annotations

import os
from collections import Counter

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
    "EventClaims",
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

# Counts from the definitions in 001_core.sql and follow-up migrations.
EXPECTED_CONSTRAINT_COUNTS = {
    "SchemaMigrations": (0, 0),
    "Sources": (0, 2),
    "Assets": (0, 0),
    "ConfigSnapshots": (0, 1),
    "AnalysisRuns": (2, 2),
    "MarketData": (2, 4),
    "EconomicSeries": (1, 0),
    "EconomicObservations": (1, 1),
    "EconomicReleases": (2, 2),
    "Entities": (0, 1),
    "Events": (0, 6),
    "EventSources": (3, 1),
    "EventEntities": (2, 0),
    "EventAssets": (2, 1),
    "AgentOutputs": (2, 5),
    "EventClaims": (1, 6),
    "AgentOutputEvidence": (7, 1),
    "MarketContexts": (2, 4),
    "ContextInputs": (2, 0),
    "FinalAnalyses": (1, 1),
    "SignalDefinitions": (0, 1),
    "Signals": (2, 2),
    "Outcomes": (2, 3),
}


@pytest.mark.integration
def test_core_migration_is_repeatable_and_has_constraints() -> None:
    """Apply migration twice and verify its tables and relational constraints."""
    if os.getenv("MARKETRESEARCH_RUN_MIGRATION_INTEGRATION") != "1":
        pytest.skip("Set MARKETRESEARCH_RUN_MIGRATION_INTEGRATION=1 to apply the SQL migration.")

    settings = load_settings()
    migrate_database(settings)
    migrate_database(settings)

    with transaction(settings) as connection:
        cursor = connection.cursor()
        cursor.execute(
            """
            SELECT TABLE_NAME FROM INFORMATION_SCHEMA.TABLES
            WHERE TABLE_SCHEMA = 'dbo' AND TABLE_TYPE = 'BASE TABLE'
            """
        )
        tables = {row[0] for row in cursor.fetchall()}
        cursor.execute(
            """
            SELECT TABLE_NAME, CONSTRAINT_TYPE FROM INFORMATION_SCHEMA.TABLE_CONSTRAINTS
            WHERE TABLE_SCHEMA = 'dbo' AND CONSTRAINT_TYPE IN ('FOREIGN KEY', 'CHECK')
            """
        )
        constraints = Counter((row[0], row[1]) for row in cursor.fetchall())
        cursor.execute("SELECT COUNT(*) FROM dbo.SchemaMigrations WHERE Version = '001'")
        migration_record_count = cursor.fetchone()[0]
        cursor.execute("SELECT COUNT(*) FROM dbo.SchemaMigrations WHERE Version = '001a'")
        provenance_migration_count = cursor.fetchone()[0]
        cursor.execute("SELECT COUNT(*) FROM dbo.SchemaMigrations WHERE Version = '001b'")
        result_json_migration_count = cursor.fetchone()[0]
        cursor.execute("SELECT COUNT(*) FROM dbo.SchemaMigrations WHERE Version = '001c'")
        market_clock_migration_count = cursor.fetchone()[0]
        cursor.execute("SELECT COUNT(*) FROM dbo.SchemaMigrations WHERE Version = '001d'")
        evidence_role_migration_count = cursor.fetchone()[0]
        cursor.execute("SELECT COUNT(*) FROM dbo.SchemaMigrations WHERE Version = '001e'")
        point_size_migration_count = cursor.fetchone()[0]
        cursor.execute("SELECT COUNT(*) FROM dbo.SchemaMigrations WHERE Version = '001f'")
        event_claims_migration_count = cursor.fetchone()[0]
        cursor.execute("SELECT COUNT(*) FROM dbo.SchemaMigrations WHERE Version = '001g'")
        structured_claim_migration_count = cursor.fetchone()[0]
        cursor.execute(
            """
            SELECT TABLE_NAME, COLUMN_NAME
            FROM INFORMATION_SCHEMA.COLUMNS
            WHERE TABLE_SCHEMA = 'dbo' AND TABLE_NAME IN
                ('EventSources', 'EventEntities', 'EventAssets')
              AND COLUMN_NAME = 'KnownTimeUtc'
            """
        )
        provenance_columns = {(row[0], row[1]) for row in cursor.fetchall()}
        cursor.execute(
            """
            SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS
            WHERE TABLE_SCHEMA = 'dbo' AND TABLE_NAME = 'AgentOutputs'
              AND COLUMN_NAME = 'ResultJson'
            """
        )
        result_json_column = {row[0] for row in cursor.fetchall()}
        cursor.execute(
            """SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS
               WHERE TABLE_SCHEMA = 'dbo' AND TABLE_NAME = 'MarketData'
                 AND COLUMN_NAME IN ('BrokerTimeZone', 'BrokerUtcOffsetMinutes')"""
        )
        market_clock_columns = {row[0] for row in cursor.fetchall()}
        cursor.execute(
            """SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS
               WHERE TABLE_SCHEMA = 'dbo' AND TABLE_NAME = 'MarketData'
                 AND COLUMN_NAME = 'PointSize'"""
        )
        point_size_columns = {row[0] for row in cursor.fetchall()}
        cursor.execute(
            """SELECT DATA_TYPE, CHARACTER_MAXIMUM_LENGTH
               FROM INFORMATION_SCHEMA.COLUMNS
               WHERE TABLE_SCHEMA = 'dbo' AND TABLE_NAME = 'AgentOutputEvidence'
                 AND COLUMN_NAME = 'Role'"""
        )
        evidence_role_row = cursor.fetchone()
        evidence_role_column = (
            None if evidence_role_row is None else (evidence_role_row[0], evidence_role_row[1])
        )
        cursor.execute(
            """SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS
               WHERE TABLE_SCHEMA = 'dbo' AND TABLE_NAME = 'EventClaims'"""
        )
        claim_columns = {row[0] for row in cursor.fetchall()}
        cursor.execute(
            """SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS
               WHERE TABLE_SCHEMA = 'dbo' AND TABLE_NAME = 'EventSources'
                 AND COLUMN_NAME IN ('OriginUrl', 'OriginMethod')"""
        )
        origin_columns = {row[0] for row in cursor.fetchall()}
        cursor.execute(
            """SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS
               WHERE TABLE_SCHEMA = 'dbo' AND TABLE_NAME = 'AgentOutputEvidence'
                 AND COLUMN_NAME = 'ClaimId'"""
        )
        claim_evidence_column = {row[0] for row in cursor.fetchall()}
        cursor.execute(
            """SELECT c.name
               FROM sys.key_constraints AS kc
               JOIN sys.index_columns AS ic
                 ON ic.object_id = kc.parent_object_id AND ic.index_id = kc.unique_index_id
               JOIN sys.columns AS c
                 ON c.object_id = ic.object_id AND c.column_id = ic.column_id
               WHERE kc.parent_object_id = OBJECT_ID('dbo.EventClaims')
                 AND kc.name = 'UQ_EventClaims_Source_Hash_Version'
                 AND ic.key_ordinal > 0
               ORDER BY ic.key_ordinal"""
        )
        claim_version_key = [row[0] for row in cursor.fetchall()]

    assert EXPECTED_TABLES <= tables
    assert EXPECTED_TABLES == set(EXPECTED_CONSTRAINT_COUNTS)
    for table, (foreign_keys, checks) in EXPECTED_CONSTRAINT_COUNTS.items():
        assert constraints[table, "FOREIGN KEY"] == foreign_keys, table
        assert constraints[table, "CHECK"] == checks, table
    assert migration_record_count == 1
    assert provenance_migration_count == 1
    assert result_json_migration_count == 1
    assert market_clock_migration_count == 1
    assert evidence_role_migration_count == 1
    assert point_size_migration_count == 1
    assert event_claims_migration_count == 1
    assert structured_claim_migration_count == 1
    assert provenance_columns == {
        ("EventSources", "KnownTimeUtc"),
        ("EventEntities", "KnownTimeUtc"),
        ("EventAssets", "KnownTimeUtc"),
    }
    assert result_json_column == {"ResultJson"}
    assert market_clock_columns == {"BrokerTimeZone", "BrokerUtcOffsetMinutes"}
    assert point_size_columns == {"PointSize"}
    assert evidence_role_column == ("nvarchar", 200)
    assert {
        "ClaimId",
        "EventSourceId",
        "ClaimText",
        "ClaimHash",
        "ExtractionStatus",
        "AttributionRole",
        "AttributedActorText",
        "AttributedActorRole",
        "StructuredSubject",
        "StructuredPeriod",
        "StructuredValue",
        "StructuredActor",
        "StructuredAction",
        "StructuredTarget",
        "StructuredPlace",
        "QuantityText",
        "UnitText",
        "PeriodText",
        "ExtractionConfidence",
        "ExtractionMethod",
        "ExtractorVersion",
        "PublishedTimeUtc",
        "AvailableTimeUtc",
        "ObservedTimeUtc",
        "ExtractedTimeUtc",
        "KnownTimeUtc",
    } <= claim_columns
    assert origin_columns == {"OriginUrl", "OriginMethod"}
    assert claim_evidence_column == {"ClaimId"}
    assert claim_version_key == ["EventSourceId", "ClaimHash", "ExtractorVersion"]

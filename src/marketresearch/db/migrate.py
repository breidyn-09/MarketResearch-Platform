"""Create the configured database and apply schema migrations."""

from __future__ import annotations

from pathlib import Path

from marketresearch.config.settings import Settings
from marketresearch.db.connection import open_connection, transaction

CURRENT_SCHEMA_VERSION = "001g"


def _sql_directory() -> Path:
    """Return the repository SQL directory for an editable development install."""
    return Path(__file__).resolve().parents[3] / "sql"


def _read_script(name: str) -> str:
    """Read one SQL script from the project directory."""
    path = _sql_directory() / name
    try:
        return path.read_text(encoding="utf-8")
    except OSError as exc:
        raise RuntimeError(f"Could not read SQL migration script: {path}") from exc


def migrate_database(settings: Settings) -> None:
    """Create MarketResearch if needed and apply the schema migrations atomically.

    Migration 001 verifies that the legacy schema contains only the nine known,
    empty tables before replacing them. Any unexpected table or row aborts it.
    """
    if settings.sql_database.casefold() != "marketresearch":
        raise ValueError("The current schema migration targets SQL_DATABASE=MarketResearch.")

    master = open_connection(settings, database="master", autocommit=True)
    try:
        master.cursor().execute(_read_script("000_create_database.sql"))
    finally:
        master.close()

    with transaction(settings) as connection:
        cursor = connection.cursor()
        cursor.execute(_read_script("001_core.sql"))
        cursor.execute(_read_script("001a_event_provenance.sql"))
        cursor.execute(_read_script("001b_agent_result_json.sql"))
        cursor.execute(_read_script("001c_market_broker_clock.sql"))
        cursor.execute(_read_script("001d_agent_evidence_role.sql"))
        cursor.execute(_read_script("001e_market_point_size.sql"))
        cursor.execute(_read_script("001f_event_claims.sql"))
        cursor.execute(_read_script("001g_claim_structure_and_origin.sql"))

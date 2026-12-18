"""Opt-in seed idempotency check against the real SQL Server."""

from __future__ import annotations

import os

import pytest

from marketresearch.config.settings import load_settings
from marketresearch.db.connection import transaction
from marketresearch.db.seed import ASSET, SOURCES, seed_database


@pytest.mark.integration
def test_real_database_seed_is_idempotent() -> None:
    """Insert the seed twice and verify EURUSD and every source are present."""
    if os.getenv("MARKETRESEARCH_RUN_SEED_INTEGRATION") != "1":
        pytest.skip("Set MARKETRESEARCH_RUN_SEED_INTEGRATION=1 to seed the real database.")

    settings = load_settings()
    seed_database(settings)
    seed_database(settings)

    expected_names = {source.name for source in SOURCES}
    with transaction(settings) as connection:
        cursor = connection.cursor()
        cursor.execute(
            """
            SELECT AssetClass, BaseCurrency, QuoteCurrency, PipSize
            FROM dbo.Assets
            WHERE Symbol = ?
            """,
            ASSET[0],
        )
        asset = cursor.fetchone()

        placeholders = ", ".join("?" for _ in expected_names)
        cursor.execute(
            f"SELECT Name FROM dbo.Sources WHERE Name IN ({placeholders})",
            *sorted(expected_names),
        )
        source_names = {row[0] for row in cursor.fetchall()}

    assert asset is not None
    assert tuple(str(value) for value in asset[:3]) == ("FX", "EUR", "USD")
    assert str(asset[3]) in {"0.000100", "0.0001"}
    assert source_names == expected_names

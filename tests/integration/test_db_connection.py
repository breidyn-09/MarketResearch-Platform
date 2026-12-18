"""Opt-in connectivity check using the real configured SQL Server."""

from __future__ import annotations

import os

import pytest

from marketresearch.config.settings import load_settings
from marketresearch.db.connection import transaction


@pytest.mark.integration
def test_real_sql_server_select_one() -> None:
    """Run only when explicitly enabled; the query reads no application data."""
    if os.getenv("MARKETRESEARCH_RUN_INTEGRATION") != "1":
        pytest.skip("Set MARKETRESEARCH_RUN_INTEGRATION=1 to test the real local SQL Server.")

    settings = load_settings()
    with transaction(settings) as connection:
        cursor = connection.cursor()
        cursor.execute("SELECT 1")
        result = cursor.fetchone()

    assert result is not None
    assert result[0] == 1

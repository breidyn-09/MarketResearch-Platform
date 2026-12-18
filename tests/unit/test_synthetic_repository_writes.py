"""Synthetic checks of repository parameter binding and timestamp precision."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError

from marketresearch.db.repositories import MarketDataRepository, utc_milliseconds
from marketresearch.db.repositories.records import MarketBarInput


class SyntheticCursor:
    def __init__(self) -> None:
        self.sql = ""
        self.params: tuple[object, ...] = ()
        self.closed = False

    def execute(self, sql: str, *params: object) -> SyntheticCursor:
        self.sql, self.params = sql, params
        return self

    def fetchone(self) -> tuple[int]:
        return (42,)

    def close(self) -> None:
        self.closed = True


class SyntheticConnection:
    def __init__(self) -> None:
        self.last_cursor = SyntheticCursor()

    def cursor(self) -> SyntheticCursor:
        return self.last_cursor


def synthetic_bar(**changes: Any) -> MarketBarInput:
    time = datetime(2025, 1, 2, 12, tzinfo=UTC)
    values = {
        "asset_id": 1,
        "timeframe": "H1",
        "bar_open_time_utc": time.replace(hour=11),
        "open_price": Decimal("1.1"),
        "high_price": Decimal("1.2"),
        "low_price": Decimal("1.0"),
        "close_price": Decimal("1.15"),
        "known_time_utc": time,
        "source_id": 2,
    }
    return MarketBarInput.model_validate({**values, **changes})


def test_synthetic_insert_binds_values_and_deduplicates() -> None:
    connection = SyntheticConnection()
    repo = MarketDataRepository(connection)  # type: ignore[arg-type]
    assert repo.add_bar(synthetic_bar()) == 42
    cursor = connection.last_cursor
    assert "WHERE NOT EXISTS" in cursor.sql
    assert "[BarOpenTimeUtc] = ?" in cursor.sql
    assert "1.15" not in cursor.sql
    assert datetime(2025, 1, 2, 12) in cursor.params
    assert cursor.closed


def test_synthetic_storage_rejects_submillisecond_timestamps() -> None:
    connection = SyntheticConnection()
    repo = MarketDataRepository(connection)  # type: ignore[arg-type]
    time = datetime(2025, 1, 2, 12, microsecond=123456, tzinfo=UTC)
    with pytest.raises(ValueError, match="millisecond precision"):
        repo.add_bar(synthetic_bar(known_time_utc=time))
    assert utc_milliseconds(time).microsecond == 123000


def test_synthetic_closed_bar_cannot_be_known_before_it_closes() -> None:
    time = datetime(2025, 1, 2, 12, tzinfo=UTC)
    with pytest.raises(ValidationError, match="timeframe has ended"):
        synthetic_bar(known_time_utc=time - timedelta(seconds=1))
    open_bar = synthetic_bar(is_closed_bar=False, known_time_utc=time)
    assert open_bar.is_closed_bar is False

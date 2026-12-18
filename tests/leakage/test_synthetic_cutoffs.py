"""Synthetic SQL recording tests for mandatory knowledge cutoffs."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import pytest

from marketresearch.db.repositories import (
    AgentOutputsRepository,
    ContextsRepository,
    EconomicRepository,
    EventsRepository,
    MarketDataRepository,
    OutcomesRepository,
    RunsRepository,
    SignalsRepository,
)

SYNTHETIC_CUTOFF = datetime(2025, 1, 2, 12, tzinfo=UTC)


class SyntheticCursor:
    description: tuple[tuple[object, ...], ...] = ()

    def __init__(self, calls: list[tuple[str, tuple[object, ...]]]) -> None:
        self.calls = calls

    def execute(self, sql: str, *params: object) -> SyntheticCursor:
        self.calls.append((sql, params))
        return self

    def fetchone(self) -> None:
        return None

    def fetchall(self) -> list[object]:
        return []

    def close(self) -> None:
        return None


class SyntheticConnection:
    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[object, ...]]] = []

    def cursor(self) -> SyntheticCursor:
        return SyntheticCursor(self.calls)


@pytest.mark.parametrize(
    ("repository", "method", "args", "kwargs"),
    [
        (MarketDataRepository, "list_bars", (1, "H1"), {}),
        (EconomicRepository, "list_observations", (1,), {}),
        (EconomicRepository, "list_releases", (1,), {}),
        (EventsRepository, "get_event", (1,), {}),
        (EventsRepository, "list_events", (), {"kind": "NEWS", "asset_id": 1}),
        (EventsRepository, "get_source", (1,), {}),
        (EventsRepository, "list_sources", (1,), {}),
        (EventsRepository, "list_entities", (1,), {}),
        (EventsRepository, "list_assets", (1,), {}),
        (RunsRepository, "get_run", (1,), {}),
        (AgentOutputsRepository, "get_output", (1,), {}),
        (AgentOutputsRepository, "get_reference", ("market_data", 1), {}),
        (AgentOutputsRepository, "get_reference", ("agent_output", 1), {}),
        (AgentOutputsRepository, "get_result", (1,), {}),
        (ContextsRepository, "get_record", (1,), {}),
        (ContextsRepository, "get_context", (1,), {}),
        (ContextsRepository, "list_inputs", (1,), {}),
        (SignalsRepository, "get_definition", (1,), {}),
        (SignalsRepository, "get_signal", (1,), {}),
        (SignalsRepository, "list_signals", (1,), {}),
        (OutcomesRepository, "list_outcomes", (1,), {}),
    ],
)
def test_synthetic_reads_bind_utc_cutoff(
    repository: Any,
    method: str,
    args: tuple[object, ...],
    kwargs: dict[str, object],
) -> None:
    connection = SyntheticConnection()
    repo = repository(connection)
    local_cutoff = SYNTHETIC_CUTOFF.astimezone(timezone(timedelta(hours=-4)))
    getattr(repo, method)(*args, as_of=local_cutoff, **kwargs)
    assert connection.calls
    for sql, params in connection.calls:
        assert "<= ?" in sql
        assert SYNTHETIC_CUTOFF.replace(tzinfo=None) in params


def test_synthetic_naive_cutoff_is_rejected_before_query() -> None:
    connection = SyntheticConnection()
    repo = MarketDataRepository(connection)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="timezone-aware"):
        repo.list_bars(1, "H1", as_of=datetime(2025, 1, 2))
    assert not connection.calls


def test_synthetic_vintage_query_ranks_only_available_observations() -> None:
    connection = SyntheticConnection()
    repo = EconomicRepository(connection)  # type: ignore[arg-type]
    repo.list_observations(1, as_of=SYNTHETIC_CUTOFF)
    sql, params = connection.calls[0]
    assert "ROW_NUMBER()" in sql
    assert "o.KnownTimeUtc <= ?" in sql
    assert "o.SupersededTimeUtc > ?" in sql
    assert params == (
        1,
        SYNTHETIC_CUTOFF.replace(tzinfo=None),
        SYNTHETIC_CUTOFF.replace(tzinfo=None),
    )

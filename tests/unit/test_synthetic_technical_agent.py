"""Synthetic cutoff and indicator checks for the technical agent."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from marketresearch.agents.base import AgentContext
from marketresearch.agents.technical import TechnicalAgent
from marketresearch.db.repositories.records import MarketBar


def _bars(count: int, *, start: datetime | None = None) -> list[MarketBar]:
    first = start or datetime(2026, 1, 1, tzinfo=UTC)
    result: list[MarketBar] = []
    for index in range(count):
        open_time = first + timedelta(hours=index)
        price = Decimal("1.10000") + Decimal(index) * Decimal("0.00010")
        result.append(
            MarketBar(
                market_data_id=index + 1,
                asset_id=1,
                timeframe="H1",
                bar_open_time_utc=open_time,
                open_price=price,
                high_price=price + Decimal("0.00020"),
                low_price=price - Decimal("0.00020"),
                close_price=price + Decimal("0.00005"),
                spread_points=12,
                is_closed_bar=True,
                known_time_utc=open_time + timedelta(hours=1),
                source_id=1,
            )
        )
    return result


def test_technical_agent_uses_closed_bars_known_by_cutoff_only() -> None:
    bars = _bars(120)
    cutoff = bars[109].known_time_utc
    bars.append(
        bars[-1].model_copy(
            update={
                "market_data_id": 121,
                "bar_open_time_utc": cutoff,
                "known_time_utc": cutoff + timedelta(hours=1),
            }
        )
    )
    open_bar = bars[-1].model_copy(
        update={
            "market_data_id": 122,
            "bar_open_time_utc": cutoff - timedelta(minutes=30),
            "known_time_utc": cutoff,
            "is_closed_bar": False,
        }
    )
    bars.append(open_bar)

    result = TechnicalAgent().analyze(
        AgentContext(
            asset="EURUSD",
            asset_id=1,
            as_of_utc=cutoff,
            mode="BACKTEST",
            data={"market_bars": bars},
        )
    )

    assert result.status == "PARTIAL"
    assert result.data["available_bar_count"] == 110
    assert result.data["excluded_open_or_future_known_bars"] == 12
    assert result.data["analysis"]["timeframes"]["H1"]["trend"] == "UP"
    assert all(reference.known_time_utc <= cutoff for reference in result.evidence)


def test_technical_agent_reports_insufficient_history_without_failing_cycle() -> None:
    cutoff = datetime(2026, 1, 3, tzinfo=UTC)
    result = TechnicalAgent().analyze(
        AgentContext(
            asset="EURUSD",
            asset_id=1,
            as_of_utc=cutoff,
            mode="BACKTEST",
            data={"market_bars": _bars(20)},
        )
    )

    assert result.status == "PARTIAL"
    assert result.data["analysis"] is None
    assert len(result.errors) == 6


def test_technical_agent_marks_an_in_session_bar_gap_as_partial() -> None:
    bars = _bars(120)
    bars.remove(bars[60])
    cutoff = bars[-1].known_time_utc

    result = TechnicalAgent().analyze(
        AgentContext(
            asset="EURUSD",
            asset_id=1,
            as_of_utc=cutoff,
            mode="BACKTEST",
            data={"market_bars": bars},
        )
    )

    assert result.status == "PARTIAL"
    assert result.data["timeframe_gap_counts"]["H1"] == 1
    assert any("H1: 1 missing bar intervals" == error for error in result.errors)


def test_technical_agent_keeps_daily_market_closure_gaps_as_quality_notes() -> None:
    cutoff = datetime(2026, 12, 1, tzinfo=UTC)
    minutes_by_timeframe = {"M5": 5, "M15": 15, "H1": 60, "H4": 240, "D1": 1_440}
    bars: list[MarketBar] = []
    identifier = 1
    for timeframe, minutes in minutes_by_timeframe.items():
        interval = timedelta(minutes=minutes)
        first_open = cutoff - interval * 120
        for index in range(120):
            if timeframe == "D1" and index == 60:
                continue
            open_time = first_open + interval * index
            close_price = Decimal("1.10000") + Decimal(index) * Decimal("0.00001")
            bars.append(
                MarketBar(
                    market_data_id=identifier,
                    asset_id=1,
                    timeframe=timeframe,
                    bar_open_time_utc=open_time,
                    open_price=close_price,
                    high_price=close_price + Decimal("0.00010"),
                    low_price=close_price - Decimal("0.00010"),
                    close_price=close_price,
                    spread_points=10,
                    is_closed_bar=True,
                    known_time_utc=open_time + interval,
                    source_id=1,
                )
            )
            identifier += 1

    result = TechnicalAgent().analyze(
        AgentContext(
            asset="EURUSD",
            asset_id=1,
            as_of_utc=cutoff,
            mode="BACKTEST",
            data={"market_bars": bars},
        )
    )

    assert result.status == "OK"
    assert result.data["timeframe_gap_counts"]["D1"] == 1
    assert result.data["quality_warnings"] == ["D1: 1 missing bar intervals"]
    assert result.errors == ()

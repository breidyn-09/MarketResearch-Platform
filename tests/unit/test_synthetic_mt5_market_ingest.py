"""Synthetic-only MT5 tests; no terminal, account, database, or network is used."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest

from marketresearch.db.repositories.records import MarketBarInput
from marketresearch.ingest.market import MarketIngestor
from marketresearch.schemas.common import Timeframe
from marketresearch.sources.mt5 import (
    MetaTrader5RatesSource,
    Mt5Bar,
    Mt5SourceError,
)

SIMULATED_START = datetime(2025, 1, 2, 12, tzinfo=UTC)
SIMULATED_END = SIMULATED_START + timedelta(days=3)
SIMULATED_RATES = [
    {
        "time": int(SIMULATED_START.timestamp()),
        "open": 1.10,
        "high": 1.12,
        "low": 1.09,
        "close": 1.11,
        "tick_volume": 100,
        "real_volume": 0,
        "spread": 8,
    }
]


class SyntheticMt5Api:
    """Small offline stand-in for the official MetaTrader5 package API."""

    ACCOUNT_TRADE_MODE_DEMO = 0
    TIMEFRAME_M5 = 5
    TIMEFRAME_M15 = 15
    TIMEFRAME_H1 = 60
    TIMEFRAME_H4 = 240
    TIMEFRAME_D1 = 1440

    def __init__(
        self,
        rates: list[dict[str, object]] | None = None,
        *,
        trade_mode: int = ACCOUNT_TRADE_MODE_DEMO,
        initialize_result: bool = True,
    ) -> None:
        self.rates = rates
        self.trade_mode = trade_mode
        self.initialize_result = initialize_result
        self.initialized = False
        self.shutdown_called = False
        self.selected_symbol: str | None = None
        self.copy_call: tuple[str, int, datetime, datetime] | None = None
        self.initialize_path: str | None = None

    def initialize(self, path: str | None = None) -> bool:
        self.initialize_path = path
        self.initialized = self.initialize_result
        return self.initialize_result

    def shutdown(self) -> None:
        self.shutdown_called = True

    def last_error(self) -> tuple[int, str]:
        return (-1, "simulated MT5 error")

    def account_info(self) -> SimpleNamespace | None:
        if not self.initialized:
            return None
        return SimpleNamespace(trade_mode=self.trade_mode)

    def symbol_select(self, symbol: str, enable: bool = True) -> bool:
        if not enable:
            return False
        self.selected_symbol = symbol
        return True

    def symbol_info(self, symbol: str) -> SimpleNamespace:
        assert symbol == self.selected_symbol
        return SimpleNamespace(point=0.00001)

    def copy_rates_range(
        self,
        symbol: str,
        timeframe: int,
        date_from: datetime,
        date_to: datetime,
    ) -> list[dict[str, object]] | None:
        self.copy_call = (symbol, timeframe, date_from, date_to)
        return self.rates


class SyntheticRateProvider:
    def __init__(self, bars: dict[Timeframe, tuple[Mt5Bar, ...]]) -> None:
        self.bars = bars
        self.calls: list[Timeframe] = []

    def rates_range(
        self,
        symbol: str,
        timeframe: Timeframe,
        start_utc: datetime,
        end_utc: datetime,
    ) -> tuple[Mt5Bar, ...]:
        assert symbol == "EURUSD"
        assert start_utc.tzinfo is UTC and end_utc.tzinfo is UTC
        self.calls.append(timeframe)
        return self.bars.get(timeframe, ())


class SyntheticBarWriter:
    def __init__(self) -> None:
        self.rows: dict[tuple[int, Timeframe, datetime, int], MarketBarInput] = {}

    def add_bar(self, bar: MarketBarInput) -> int | None:
        key = (bar.asset_id, bar.timeframe, bar.bar_open_time_utc, bar.source_id)
        if key in self.rows:
            return None
        self.rows[key] = bar
        return len(self.rows)


def synthetic_bar(open_time: datetime) -> Mt5Bar:
    return Mt5Bar(
        bar_open_time_utc=open_time,
        open_price=Decimal("1.10"),
        high_price=Decimal("1.12"),
        low_price=Decimal("1.09"),
        close_price=Decimal("1.11"),
        tick_volume=100,
        real_volume=0,
        spread_points=8,
        point_size=Decimal("0.00001"),
    )


def test_synthetic_mt5_source_reads_utc_bars_from_demo_and_shuts_down() -> None:
    api = SyntheticMt5Api(
        [SIMULATED_RATES[0], {**SIMULATED_RATES[0], "time": int(SIMULATED_END.timestamp())}]
    )
    source = MetaTrader5RatesSource(terminal_path="C:\\Synthetic\\terminal64.exe", api=api)

    bars = source.rates_range("EURUSD", "M5", SIMULATED_START, SIMULATED_END)

    assert [bar.bar_open_time_utc for bar in bars] == [SIMULATED_START, SIMULATED_END]
    assert bars[0].open_price == Decimal("1.1")
    assert api.initialize_path == "C:\\Synthetic\\terminal64.exe"
    assert api.selected_symbol == "EURUSD"
    assert api.copy_call == ("EURUSD", api.TIMEFRAME_M5, SIMULATED_START, SIMULATED_END)
    assert api.shutdown_called


def test_synthetic_mt5_source_rejects_naive_datetimes_before_connecting() -> None:
    api = SyntheticMt5Api(SIMULATED_RATES)
    source = MetaTrader5RatesSource(api=api)

    with pytest.raises(ValueError, match="timezone-aware"):
        source.rates_range("EURUSD", "H1", datetime(2025, 1, 2), SIMULATED_END)

    assert not api.initialized
    assert not api.shutdown_called


def test_synthetic_mt5_source_rejects_non_demo_account_and_shuts_down() -> None:
    api = SyntheticMt5Api(SIMULATED_RATES, trade_mode=2)
    source = MetaTrader5RatesSource(api=api)

    with pytest.raises(Mt5SourceError, match="demo account"):
        source.rates_range("EURUSD", "M5", SIMULATED_START, SIMULATED_END)

    assert api.shutdown_called
    assert api.copy_call is None


def test_synthetic_mt5_source_propagates_initialization_failure() -> None:
    api = SyntheticMt5Api(SIMULATED_RATES, initialize_result=False)
    source = MetaTrader5RatesSource(api=api)

    with pytest.raises(Mt5SourceError, match="initialize failed"):
        source.rates_range("EURUSD", "M5", SIMULATED_START, SIMULATED_END)

    assert not api.shutdown_called


def test_synthetic_mt5_source_reports_missing_rates() -> None:
    api = SyntheticMt5Api(None)
    source = MetaTrader5RatesSource(api=api)

    with pytest.raises(Mt5SourceError, match="copy_rates_range failed"):
        source.rates_range("EURUSD", "M5", SIMULATED_START, SIMULATED_END)

    assert api.shutdown_called


def test_synthetic_ingestion_skips_open_bars_and_duplicate_replays() -> None:
    open_time = SIMULATED_START
    bars = (synthetic_bar(open_time), synthetic_bar(open_time + timedelta(minutes=5)))
    provider = SyntheticRateProvider({"M5": bars})
    writer = SyntheticBarWriter()
    ingestor = MarketIngestor(
        writer,
        provider,
        asset_id=1,
        source_id=2,
        broker_time_zone="Europe/Helsinki",
    )
    cutoff = open_time + timedelta(minutes=6)
    progress: list[str] = []

    first = ingestor.ingest_range(
        "EURUSD",
        SIMULATED_START,
        cutoff,
        as_of=cutoff,
        timeframes=("M5",),
        progress=progress.append,
    )
    replay = ingestor.ingest_range(
        "EURUSD", SIMULATED_START, cutoff, as_of=cutoff, timeframes=("M5",)
    )

    assert first.bars_inserted == 1
    assert first.open_bars_skipped == 1
    assert replay.bars_inserted == 0
    assert replay.duplicates == 1
    saved = next(iter(writer.rows.values()))
    assert saved.known_time_utc == open_time + timedelta(minutes=5)
    assert saved.broker_time_zone == "Europe/Helsinki"
    assert saved.broker_utc_offset_minutes == 120
    assert saved.is_closed_bar
    assert any("M5: processed 2/2 bars" in message for message in progress)


@pytest.mark.parametrize(
    ("open_time", "expected_duration", "expected_offset"),
    [
        (
            datetime(2025, 3, 29, 22, tzinfo=UTC),
            timedelta(hours=23),
            120,
        ),
        (
            datetime(2025, 10, 25, 21, tzinfo=UTC),
            timedelta(hours=25),
            180,
        ),
    ],
)
def test_synthetic_daily_known_time_accounts_for_dst(
    open_time: datetime,
    expected_duration: timedelta,
    expected_offset: int,
) -> None:
    provider = SyntheticRateProvider({"D1": (synthetic_bar(open_time),)})
    writer = SyntheticBarWriter()
    ingestor = MarketIngestor(
        writer,
        provider,
        asset_id=1,
        source_id=2,
        broker_time_zone="Europe/Helsinki",
    )
    cutoff = open_time + expected_duration

    summary = ingestor.ingest_range(
        "EURUSD",
        open_time,
        cutoff,
        as_of=cutoff,
        timeframes=("D1",),
    )

    assert summary.bars_inserted == 1
    saved = next(iter(writer.rows.values()))
    assert saved.known_time_utc == cutoff
    assert saved.broker_utc_offset_minutes == expected_offset


def test_synthetic_ingestor_requests_all_five_timeframes() -> None:
    provider = SyntheticRateProvider({})
    ingestor = MarketIngestor(
        SyntheticBarWriter(),
        provider,
        asset_id=1,
        source_id=2,
        broker_time_zone="UTC",
    )

    result = ingestor.ingest_range("EURUSD", SIMULATED_START, SIMULATED_END, as_of=SIMULATED_END)

    assert provider.calls == ["M5", "M15", "H1", "H4", "D1"]
    assert len(result.timeframes) == 5


def test_synthetic_ingestor_rejects_unknown_broker_timezone() -> None:
    with pytest.raises(ValueError, match="IANA timezone"):
        MarketIngestor(
            SyntheticBarWriter(),
            SyntheticRateProvider({}),
            asset_id=1,
            source_id=2,
            broker_time_zone="Not/ARealZone",
        )

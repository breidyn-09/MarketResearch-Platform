"""Normalize MT5 bars, exclude incomplete candles, and store them idempotently."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Protocol
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from marketresearch.config.settings import Settings
from marketresearch.db.connection import transaction
from marketresearch.db.migrate import migrate_database
from marketresearch.db.repositories.market import MarketDataRepository
from marketresearch.db.repositories.records import MarketBarInput
from marketresearch.schemas.common import Timeframe
from marketresearch.sources.mt5 import (
    MetaTrader5RatesSource,
    Mt5Bar,
)

MARKET_TIMEFRAMES: tuple[Timeframe, ...] = ("M5", "M15", "H1", "H4", "D1")
_DURATION_MINUTES: dict[Timeframe, int] = {
    "M5": 5,
    "M15": 15,
    "H1": 60,
    "H4": 240,
}


class MarketRateProvider(Protocol):
    """Provide normalized bars for a requested MT5 timeframe and range."""

    def rates_range(
        self,
        symbol: str,
        timeframe: Timeframe,
        start_utc: datetime,
        end_utc: datetime,
    ) -> tuple[Mt5Bar, ...]: ...


class MarketBarWriter(Protocol):
    """Persist bars once per asset, timeframe, opening time, and source."""

    def add_bar(self, bar: MarketBarInput) -> int | None: ...


@dataclass(frozen=True, slots=True)
class TimeframeIngestSummary:
    """Insert, duplicate, and open-bar counts for one timeframe."""

    timeframe: Timeframe
    bars_received: int
    bars_inserted: int
    duplicates: int
    open_bars_skipped: int
    outside_range_skipped: int


@dataclass(frozen=True, slots=True)
class MarketIngestSummary:
    """Aggregate results for an ingestion range."""

    timeframes: tuple[TimeframeIngestSummary, ...]

    @property
    def bars_received(self) -> int:
        return sum(result.bars_received for result in self.timeframes)

    @property
    def bars_inserted(self) -> int:
        return sum(result.bars_inserted for result in self.timeframes)

    @property
    def duplicates(self) -> int:
        return sum(result.duplicates for result in self.timeframes)

    @property
    def open_bars_skipped(self) -> int:
        return sum(result.open_bars_skipped for result in self.timeframes)


class MarketIngestor:
    """Persist closed MT5 bars with a per-bar broker clock offset audit trail."""

    def __init__(
        self,
        repository: MarketBarWriter,
        source: MarketRateProvider,
        *,
        asset_id: int,
        source_id: int,
        broker_time_zone: str,
    ) -> None:
        try:
            self._broker_zone = ZoneInfo(broker_time_zone)
        except (ValueError, ZoneInfoNotFoundError) as exc:
            raise ValueError("broker_time_zone must be a valid IANA timezone") from exc
        self._broker_time_zone = broker_time_zone
        self.repository = repository
        self.source = source
        self.asset_id = asset_id
        self.source_id = source_id

    def ingest_range(
        self,
        symbol: str,
        start_utc: datetime,
        end_utc: datetime,
        *,
        as_of: datetime,
        timeframes: Sequence[Timeframe] = MARKET_TIMEFRAMES,
        progress: Callable[[str], None] | None = None,
    ) -> MarketIngestSummary:
        """Fetch the requested bar sets and persist only those closed by ``as_of``."""
        start = self._as_utc(start_utc, "start_utc")
        end = self._as_utc(end_utc, "end_utc")
        cutoff = self._as_utc(as_of, "as_of")
        if start >= end:
            raise ValueError("start_utc must be before end_utc")
        if end > cutoff:
            raise ValueError("end_utc cannot be after as_of")
        if not symbol.strip():
            raise ValueError("symbol must not be blank")
        if not timeframes or len(timeframes) != len(set(timeframes)):
            raise ValueError("timeframes must be a nonempty sequence without duplicates")

        results: list[TimeframeIngestSummary] = []
        for timeframe in timeframes:
            if progress is not None:
                progress(f"{timeframe}: requesting bars from MT5")
            results.append(
                self._ingest_timeframe(
                    symbol,
                    timeframe,
                    start,
                    end,
                    cutoff,
                    progress=progress,
                )
            )
        return MarketIngestSummary(timeframes=tuple(results))

    def _ingest_timeframe(
        self,
        symbol: str,
        timeframe: Timeframe,
        start: datetime,
        end: datetime,
        cutoff: datetime,
        *,
        progress: Callable[[str], None] | None = None,
    ) -> TimeframeIngestSummary:
        bars = self.source.rates_range(symbol, timeframe, start, end)
        if progress is not None:
            progress(f"{timeframe}: MT5 returned {len(bars)} bars; saving to SQL Server")
        inserted = 0
        duplicates = 0
        open_skipped = 0
        outside_range = 0

        def report_progress(processed: int) -> None:
            if progress is not None and (processed % 1_000 == 0 or processed == len(bars)):
                progress(
                    f"{timeframe}: processed {processed}/{len(bars)} bars "
                    f"(inserted={inserted}, duplicates={duplicates})"
                )

        for processed, bar in enumerate(bars, start=1):
            if bar.bar_open_time_utc < start or bar.bar_open_time_utc > end:
                outside_range += 1
                report_progress(processed)
                continue
            known_time = self._bar_close_time(bar.bar_open_time_utc, timeframe)
            if known_time > cutoff:
                open_skipped += 1
                report_progress(processed)
                continue
            local_open = bar.bar_open_time_utc.astimezone(self._broker_zone)
            offset = local_open.utcoffset()
            if offset is None:
                raise ValueError("broker timezone must provide a UTC offset for the bar time")
            offset_minutes = int(offset.total_seconds() / 60)
            market_bar = MarketBarInput(
                asset_id=self.asset_id,
                timeframe=timeframe,
                bar_open_time_utc=bar.bar_open_time_utc,
                open_price=bar.open_price,
                high_price=bar.high_price,
                low_price=bar.low_price,
                close_price=bar.close_price,
                tick_volume=bar.tick_volume,
                real_volume=bar.real_volume,
                spread_points=bar.spread_points,
                point_size=bar.point_size,
                broker_time_zone=self._broker_zone.key,
                broker_utc_offset_minutes=offset_minutes,
                is_closed_bar=True,
                known_time_utc=known_time,
                source_id=self.source_id,
            )
            if self.repository.add_bar(market_bar) is None:
                duplicates += 1
            else:
                inserted += 1
            report_progress(processed)
        return TimeframeIngestSummary(
            timeframe=timeframe,
            bars_received=len(bars),
            bars_inserted=inserted,
            duplicates=duplicates,
            open_bars_skipped=open_skipped,
            outside_range_skipped=outside_range,
        )

    def _bar_close_time(self, open_time: datetime, timeframe: Timeframe) -> datetime:
        if timeframe == "D1":
            # Calendar-day math in the broker zone handles 23- and 25-hour DST days.
            next_local_open = open_time.astimezone(self._broker_zone) + timedelta(days=1)
            return next_local_open.astimezone(UTC)
        return open_time + timedelta(minutes=_DURATION_MINUTES[timeframe])

    @staticmethod
    def _as_utc(value: datetime, name: str) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError(f"{name} must be timezone-aware")
        return value.astimezone(UTC)


def ingest_market_database(
    settings: Settings,
    start_utc: datetime,
    end_utc: datetime,
    *,
    timeframes: Sequence[Timeframe] = MARKET_TIMEFRAMES,
    progress: Callable[[str], None] | None = None,
) -> MarketIngestSummary:
    """Fetch and persist seeded EURUSD data using the terminal's current demo session."""
    if settings.mt5_broker_time_zone is None:
        raise ValueError("Set MT5_BROKER_TIME_ZONE in .env to the verified IANA timezone")
    migrate_database(settings)
    with transaction(settings) as connection:
        cursor = connection.cursor()
        try:
            cursor.execute("SELECT AssetId FROM dbo.Assets WHERE Symbol = ?", "EURUSD")
            asset_row = cursor.fetchone()
            cursor.execute(
                "SELECT SourceId FROM dbo.Sources WHERE Name = ?",
                "MetaTrader 5 terminal (broker feed)",
            )
            source_row = cursor.fetchone()
        finally:
            cursor.close()
        if asset_row is None:
            raise ValueError("EURUSD is not seeded; run `marketresearch seed` first")
        if source_row is None:
            raise ValueError("MT5 source is not seeded; run `marketresearch seed` first")
        repository = MarketDataRepository(connection)
        provider = MetaTrader5RatesSource(terminal_path=settings.mt5_path)
        ingestor = MarketIngestor(
            repository,
            provider,
            asset_id=int(str(asset_row[0])),
            source_id=int(str(source_row[0])),
            broker_time_zone=settings.mt5_broker_time_zone,
        )
        return ingestor.ingest_range(
            "EURUSD",
            start_utc,
            end_utc,
            as_of=datetime.now(UTC),
            timeframes=timeframes,
            progress=progress,
        )

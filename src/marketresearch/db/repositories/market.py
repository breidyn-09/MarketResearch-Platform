"""Closed market bars, queried at an explicit knowledge cutoff."""

from __future__ import annotations

from datetime import datetime

from marketresearch.db.repositories.base import Repository, columns_for, sql_cutoff
from marketresearch.db.repositories.records import MarketBar, MarketBarInput
from marketresearch.schemas.common import Timeframe


class MarketDataRepository(Repository):
    def add_bar(self, bar: MarketBarInput) -> int | None:
        """Insert a bar once per asset, timeframe, open time, and source."""
        inserted = self._insert(
            "MarketData",
            bar,
            "market_data_id",
            ("asset_id", "timeframe", "bar_open_time_utc", "source_id"),
        )
        if inserted is None and bar.point_size is not None:
            # Backfill only new broker metadata on replay; historical prices stay immutable.
            self._execute(
                """UPDATE dbo.MarketData SET PointSize = ?
                   WHERE AssetId = ? AND Timeframe = ? AND BarOpenTimeUtc = ?
                     AND SourceId = ? AND PointSize IS NULL""",
                bar.point_size,
                bar.asset_id,
                bar.timeframe,
                bar.bar_open_time_utc,
                bar.source_id,
            )
        return inserted

    def list_bars(
        self,
        asset_id: int,
        timeframe: Timeframe,
        *,
        as_of: datetime,
        start: datetime | None = None,
        limit: int = 1000,
    ) -> tuple[MarketBar, ...]:
        """Return closed bars known by the cutoff, oldest first."""
        if limit < 1:
            raise ValueError("limit must be positive")
        start_clause = " AND m.BarOpenTimeUtc >= ?" if start is not None else ""
        params: list[object] = [limit, asset_id, timeframe, sql_cutoff(as_of)]
        if start is not None:
            params.append(sql_cutoff(start))
        rows = self._all(
            MarketBar,
            f"""
            SELECT TOP (?) {columns_for(MarketBar, "m")}
            FROM dbo.MarketData AS m
            WHERE m.AssetId = ? AND m.Timeframe = ? AND m.IsClosedBar = 1
              AND m.KnownTimeUtc <= ? {start_clause}
            ORDER BY m.BarOpenTimeUtc DESC, m.MarketDataId DESC
            """,
            *params,
        )
        return tuple(reversed(rows))

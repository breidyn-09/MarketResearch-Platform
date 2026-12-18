"""Idempotent initial reference data for the MarketResearch database."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Final

import pyodbc

from marketresearch.config.settings import Settings
from marketresearch.db.connection import transaction


@dataclass(frozen=True, slots=True)
class SourceSeed:
    """An officially documented source record; reliability is left uncalibrated."""

    name: str
    url: str
    source_type: str
    is_primary: bool
    is_active: bool = True


SOURCES: Final[tuple[SourceSeed, ...]] = (
    SourceSeed(
        name="MetaTrader 5 terminal (broker feed)",
        url="https://www.mql5.com/en/docs/python_metatrader5",
        source_type="MARKET",
        is_primary=False,
        is_active=False,
    ),
    SourceSeed(
        name="FRED / ALFRED",
        url="https://fred.stlouisfed.org/docs/api/fred/",
        source_type="ECONOMIC",
        is_primary=False,
        is_active=False,
    ),
    SourceSeed(
        name="ECB Data Portal",
        url="https://data-api.ecb.europa.eu/service/",
        source_type="ECONOMIC",
        is_primary=True,
    ),
    SourceSeed(
        name="Eurostat Statistics API",
        url="https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data/",
        source_type="ECONOMIC",
        is_primary=True,
    ),
    SourceSeed(
        name="GDELT DOC 2.0",
        url="https://api.gdeltproject.org/api/v2/doc/doc",
        source_type="AGGREGATOR",
        is_primary=False,
    ),
    SourceSeed(
        name="ECB Press Releases RSS",
        url="https://www.ecb.europa.eu/rss/press.html",
        source_type="OFFICIAL",
        is_primary=True,
    ),
    SourceSeed(
        name="Federal Reserve Monetary Policy RSS",
        url="https://www.federalreserve.gov/feeds/press_monetary.xml",
        source_type="OFFICIAL",
        is_primary=True,
    ),
    SourceSeed(
        name="BLS Employment Situation RSS",
        url="https://www.bls.gov/feed/empsit.rss",
        source_type="OFFICIAL",
        is_primary=True,
    ),
    SourceSeed(
        name="BLS Consumer Price Index RSS",
        url="https://www.bls.gov/feed/cpi.rss",
        source_type="OFFICIAL",
        is_primary=True,
    ),
    SourceSeed(
        name="Eurostat Statistics Updates RSS",
        url="https://ec.europa.eu/eurostat/api/dissemination/catalogue/rss/en/statistics-update.rss",
        source_type="OFFICIAL",
        is_primary=True,
    ),
)

ASSET: Final[tuple[str, str, str, str, Decimal]] = (
    "EURUSD",
    "FX",
    "EUR",
    "USD",
    Decimal("0.0001"),
)

_INSERT_ASSET_IF_MISSING = """
IF NOT EXISTS
(
    SELECT 1 FROM dbo.Assets WITH (UPDLOCK, HOLDLOCK)
    WHERE Symbol = ?
)
BEGIN
    INSERT INTO dbo.Assets (Symbol, AssetClass, BaseCurrency, QuoteCurrency, PipSize)
    VALUES (?, ?, ?, ?, ?);
END;
"""

_INSERT_SOURCE_IF_MISSING = """
IF NOT EXISTS
(
    SELECT 1 FROM dbo.Sources WITH (UPDLOCK, HOLDLOCK)
    WHERE Name = ?
)
BEGIN
    INSERT INTO dbo.Sources
        (Name, Url, SourceType, ReliabilityScore, IsPrimary, IsActive)
    VALUES (?, ?, ?, NULL, ?, ?);
END;
"""


def seed_database(
    settings: Settings,
    *,
    installed_drivers: Sequence[str] | None = None,
    connect_fn: Callable[..., pyodbc.Connection] | None = None,
) -> None:
    """Insert EURUSD and the initial official sources, preserving existing rows.

    Every insert checks its unique natural key while holding a serializable key-range
    lock. Existing records are left untouched, including operator-set active flags.
    """
    with transaction(
        settings,
        installed_drivers=installed_drivers,
        connect_fn=connect_fn,
    ) as connection:
        cursor = connection.cursor()
        symbol, asset_class, base_currency, quote_currency, pip_size = ASSET
        cursor.execute(
            _INSERT_ASSET_IF_MISSING,
            symbol,
            symbol,
            asset_class,
            base_currency,
            quote_currency,
            pip_size,
        )

        for source in SOURCES:
            cursor.execute(
                _INSERT_SOURCE_IF_MISSING,
                source.name,
                source.name,
                source.url,
                source.source_type,
                source.is_primary,
                source.is_active,
            )

"""Read-only access to market bars from a MetaTrader 5 terminal."""

from __future__ import annotations

import importlib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Protocol, cast

from marketresearch.schemas.common import Timeframe

_TIMEFRAME_CONSTANTS = {
    "M5": "TIMEFRAME_M5",
    "M15": "TIMEFRAME_M15",
    "H1": "TIMEFRAME_H1",
    "H4": "TIMEFRAME_H4",
    "D1": "TIMEFRAME_D1",
}


class Mt5SourceError(RuntimeError):
    """The MT5 terminal could not provide valid demo-account market data."""


class MetaTrader5Api(Protocol):
    """Subset of the MetaTrader5 package used for read-only history access."""

    ACCOUNT_TRADE_MODE_DEMO: int
    TIMEFRAME_M5: int
    TIMEFRAME_M15: int
    TIMEFRAME_H1: int
    TIMEFRAME_H4: int
    TIMEFRAME_D1: int

    def initialize(self, path: str | None = None) -> bool: ...

    def shutdown(self) -> None: ...

    def last_error(self) -> object: ...

    def account_info(self) -> object | None: ...

    def symbol_select(self, symbol: str, enable: bool = True) -> bool: ...

    def symbol_info(self, symbol: str) -> object | None: ...

    def copy_rates_range(
        self,
        symbol: str,
        timeframe: int,
        date_from: datetime,
        date_to: datetime,
    ) -> Iterable[object] | None: ...


@dataclass(frozen=True, slots=True)
class Mt5Bar:
    """One MT5 rate with its open time interpreted as a UTC Unix timestamp."""

    bar_open_time_utc: datetime
    open_price: Decimal
    high_price: Decimal
    low_price: Decimal
    close_price: Decimal
    tick_volume: int
    real_volume: int
    spread_points: int
    point_size: Decimal


class MetaTrader5RatesSource:
    """Fetch bars through a terminal already logged into a demo account.

    The adapter does not log into accounts or submit trading operations. MT5's
    Python API documents returned bar times as UTC; the source clock's broker
    display offset is recorded separately by the ingestion layer.
    """

    def __init__(
        self,
        *,
        terminal_path: str | None = None,
        api: MetaTrader5Api | None = None,
    ) -> None:
        self.terminal_path = terminal_path
        self._api = api

    def rates_range(
        self,
        symbol: str,
        timeframe: Timeframe,
        start_utc: datetime,
        end_utc: datetime,
    ) -> tuple[Mt5Bar, ...]:
        """Return sorted rates in the inclusive MT5 date range."""
        start = self._require_utc(start_utc, "start_utc")
        end = self._require_utc(end_utc, "end_utc")
        if start >= end:
            raise ValueError("start_utc must be before end_utc")
        if not symbol.strip():
            raise ValueError("symbol must not be blank")

        api = self._load_api()
        timeframe_constant = _TIMEFRAME_CONSTANTS[timeframe]
        timeframe_value = getattr(api, timeframe_constant, None)
        if timeframe_value is None:
            raise Mt5SourceError(f"MT5 API does not provide {timeframe_constant}")
        initialized = (
            api.initialize(self.terminal_path)
            if self.terminal_path is not None
            else api.initialize()
        )
        if not initialized:
            raise Mt5SourceError(f"MT5 initialize failed: {api.last_error()!r}")

        try:
            account = api.account_info()
            if account is None:
                raise Mt5SourceError(f"MT5 account_info failed: {api.last_error()!r}")
            if getattr(account, "trade_mode", None) != api.ACCOUNT_TRADE_MODE_DEMO:
                raise Mt5SourceError("MT5 terminal must be logged into a demo account")
            broker_symbol = self._select_symbol(api, symbol)
            symbol_info = api.symbol_info(broker_symbol)
            if symbol_info is None:
                raise Mt5SourceError(f"MT5 symbol_info failed: {api.last_error()!r}")
            point_size = self._positive_decimal(symbol_info, "point")
            raw_rates = api.copy_rates_range(broker_symbol, timeframe_value, start, end)
            if raw_rates is None:
                raise Mt5SourceError(f"MT5 copy_rates_range failed: {api.last_error()!r}")
            bars = tuple(self._parse_rate(rate, point_size=point_size) for rate in raw_rates)
            return tuple(sorted(bars, key=lambda bar: bar.bar_open_time_utc))
        finally:
            api.shutdown()

    @classmethod
    def _select_symbol(cls, api: MetaTrader5Api, symbol: str) -> str:
        """Select the exact symbol or its sole broker-suffixed match."""
        if api.symbol_select(symbol, True):
            return symbol
        original_error = api.last_error()
        symbols_get = getattr(api, "symbols_get", None)
        if symbols_get is None:
            raise Mt5SourceError(f"MT5 could not select symbol {symbol!r}: {original_error!r}")
        candidates = symbols_get(f"{symbol}*")
        matches: list[str] = []
        for candidate in candidates or ():
            try:
                name = str(cls._field(candidate, "name"))
            except (KeyError, TypeError):
                continue
            if name.casefold().startswith(symbol.casefold()) and name not in matches:
                matches.append(name)
        if len(matches) == 1:
            broker_symbol = matches[0]
            if api.symbol_select(broker_symbol, True):
                return broker_symbol
            raise Mt5SourceError(
                f"MT5 could not select broker symbol {broker_symbol!r}: {api.last_error()!r}"
            )
        if len(matches) > 1:
            raise Mt5SourceError(
                f"MT5 symbol {symbol!r} is ambiguous; matching symbols: {', '.join(matches)}"
            )
        raise Mt5SourceError(f"MT5 could not select symbol {symbol!r}: {original_error!r}")

    def _load_api(self) -> MetaTrader5Api:
        if self._api is None:
            try:
                self._api = importlib.import_module("MetaTrader5")
            except ImportError as exc:
                raise Mt5SourceError(
                    "MetaTrader5 is not installed; install the project extra with "
                    'python -m pip install -e ".[mt5]"'
                ) from exc
        return self._api

    @staticmethod
    def _require_utc(value: datetime, name: str) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError(f"{name} must be timezone-aware")
        return value.astimezone(UTC)

    @classmethod
    def _parse_rate(cls, rate: object, *, point_size: Decimal) -> Mt5Bar:
        try:
            epoch_seconds = int(str(cls._field(rate, "time")))
            open_time = datetime.fromtimestamp(epoch_seconds, UTC)
            return Mt5Bar(
                bar_open_time_utc=open_time,
                open_price=cls._decimal(rate, "open"),
                high_price=cls._decimal(rate, "high"),
                low_price=cls._decimal(rate, "low"),
                close_price=cls._decimal(rate, "close"),
                tick_volume=cls._integer(rate, "tick_volume"),
                real_volume=cls._integer(rate, "real_volume"),
                spread_points=cls._integer(rate, "spread"),
                point_size=point_size,
            )
        except (KeyError, OverflowError, OSError, TypeError, ValueError) as exc:
            raise Mt5SourceError("MT5 returned a malformed rate record") from exc

    @staticmethod
    def _field(rate: object, name: str) -> object:
        if isinstance(rate, Mapping):
            return rate[name]
        try:
            return cast(object, rate[name])  # type: ignore[index]
        except (KeyError, IndexError, TypeError):
            try:
                return getattr(rate, name)
            except AttributeError as exc:
                raise KeyError(name) from exc

    @classmethod
    def _decimal(cls, rate: object, name: str) -> Decimal:
        try:
            value = Decimal(str(cls._field(rate, name)))
        except InvalidOperation as exc:
            raise Mt5SourceError(f"MT5 returned an invalid {name} price") from exc
        if not value.is_finite():
            raise Mt5SourceError(f"MT5 returned a non-finite {name} price")
        return value

    @classmethod
    def _positive_decimal(cls, value: object, name: str) -> Decimal:
        result = cls._decimal(value, name)
        if result <= 0:
            raise Mt5SourceError(f"MT5 returned an invalid {name} value")
        return result

    @classmethod
    def _integer(cls, rate: object, name: str) -> int:
        value = int(str(cls._field(rate, name)))
        if value < 0:
            raise Mt5SourceError(f"MT5 returned a negative {name}")
        return value

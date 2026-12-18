"""Technical analysis contracts."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from marketresearch.schemas.common import (
    ContractModel,
    Percent,
    Price,
    Timeframe,
    UtcDatetime,
    VersionedContract,
)

Trend = Literal["UP", "DOWN", "RANGE"]
VolatilityState = Literal["LOW", "NORMAL", "HIGH", "EXTREME"]


class TimeframeState(ContractModel):
    """Indicators calculated from closed bars for one timeframe."""

    last_closed_bar_utc: UtcDatetime
    trend: Trend
    trend_strength: Percent
    rsi14: Percent
    ema20: Price
    ema50: Price
    atr14: float = Field(ge=0)
    atr_percentile: Percent
    momentum: float
    support_levels: tuple[Price, ...] = ()
    resistance_levels: tuple[Price, ...] = ()
    breakout: Literal["NONE", "UP", "DOWN"]


class TechnicalAnalysis(VersionedContract):
    """Technical evidence across the available timeframes."""

    timeframes: dict[Timeframe, TimeframeState] = Field(min_length=1)
    timeframe_alignment: Literal["UP", "DOWN", "MIXED", "UNCLEAR"]
    spread_points: int | None = Field(default=None, ge=0)
    volatility_state: VolatilityState

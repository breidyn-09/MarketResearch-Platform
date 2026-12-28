"""Deterministic closed-bar technical indicators with explicit cutoff filtering."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import timedelta
from statistics import fmean
from typing import Literal, cast

from pydantic import JsonValue

from marketresearch.agents.base import AgentContext
from marketresearch.config.settings import TechnicalConfig, load_app_config
from marketresearch.db.repositories.records import MarketBar
from marketresearch.schemas.agents import AgentResult
from marketresearch.schemas.common import AgentStatus, EvidenceRef, Timeframe
from marketresearch.schemas.market import (
    TechnicalAnalysis,
    TimeframeState,
    Trend,
    VolatilityState,
)

TECHNICAL_VERSION = "1.0.0"
SUPPORTED_TIMEFRAMES: tuple[Timeframe, ...] = ("M5", "M15", "H1", "H4", "D1")


class TechnicalAgent:
    """Compute reproducible indicators from bars available at one as-of time."""

    name = "Technical"
    version = TECHNICAL_VERSION
    stage = 10

    def __init__(self, config: TechnicalConfig | None = None) -> None:
        self.config = config if config is not None else load_app_config().technical

    def analyze(self, context: AgentContext) -> AgentResult:
        raw_bars = context.data.get("market_bars", ())
        bars = _coerce_bars(raw_bars)
        available = tuple(
            bar for bar in bars if bar.is_closed_bar and bar.known_time_utc <= context.as_of_utc
        )
        excluded_count = len(bars) - len(available)
        grouped: dict[Timeframe, list[MarketBar]] = {name: [] for name in SUPPORTED_TIMEFRAMES}
        for bar in available:
            grouped[bar.timeframe].append(bar)

        states: dict[Timeframe, TimeframeState] = {}
        used_bars: list[MarketBar] = []
        errors: list[str] = []
        gap_counts: dict[Timeframe, int] = {}
        quality_warnings: list[str] = []
        for timeframe in SUPPORTED_TIMEFRAMES:
            ordered = sorted(
                grouped[timeframe],
                key=lambda item: (item.bar_open_time_utc, item.market_data_id),
            )[-self.config.lookback_bars :]
            gap_count = _gap_count(ordered)
            gap_counts[timeframe] = gap_count
            if gap_count:
                message = f"{timeframe}: {gap_count} missing bar intervals"
                if timeframe == "D1":
                    # Daily FX bars can omit a calendar day when the market is closed.
                    # Preserve the gap count as a quality note without invalidating
                    # otherwise computable H1 and intraday evidence.
                    quality_warnings.append(message)
                else:
                    errors.append(message)
            try:
                state = calculate_timeframe_state(ordered, self.config)
            except ValueError as exc:
                errors.append(f"{timeframe}: {exc}")
                continue
            states[timeframe] = state
            used_bars.extend(ordered)

        if not states:
            message = "no timeframe has enough closed bars for the configured indicators"
            errors.append(message)
            return AgentResult(
                agent_name=self.name,
                agent_version=self.version,
                status="PARTIAL",
                as_of_utc=context.as_of_utc,
                observation="Technical evidence is insufficient.",
                interpretation=message,
                data={
                    "analysis": None,
                    "available_bar_count": len(available),
                    "excluded_open_or_future_known_bars": excluded_count,
                    "timeframe_counts": {key: len(value) for key, value in grouped.items()},
                    "timeframe_gap_counts": {key: value for key, value in gap_counts.items()},
                },
                evidence=(),
                errors=tuple(errors),
            )

        alignment = _timeframe_alignment(tuple(state.trend for state in states.values()))
        percentile_values = [state.atr_percentile for state in states.values()]
        median_percentile = sorted(percentile_values)[len(percentile_values) // 2]
        volatility_state = _volatility_from_percentile(median_percentile)
        analysis = TechnicalAnalysis(
            timeframes=states,
            timeframe_alignment=alignment,
            spread_points=_spread_points(used_bars),
            volatility_state=volatility_state,
        )
        status: AgentStatus = (
            "OK"
            if len(states) == len(SUPPORTED_TIMEFRAMES) and not errors
            else "PARTIAL"
        )
        if status == "PARTIAL" and not errors:
            errors.append("one or more timeframes were unavailable")
        confidence = len(states) / len(SUPPORTED_TIMEFRAMES)
        bias = {"UP": 0.5, "DOWN": -0.5, "MIXED": 0.0}.get(alignment)
        quality_note = (
            f" Daily-bar quality note: {'; '.join(quality_warnings)}."
            if quality_warnings
            else ""
        )
        evidence = tuple(
            EvidenceRef(
                kind="market_data",
                id=bar.market_data_id,
                known_time_utc=bar.known_time_utc,
                role=bar.timeframe,
            )
            for bar in sorted(
                {item.market_data_id: item for item in used_bars}.values(),
                key=lambda item: item.market_data_id,
            )
        )
        return AgentResult(
            agent_name=self.name,
            agent_version=self.version,
            status=status,
            as_of_utc=context.as_of_utc,
            observation=(
                f"{len(states)} of {len(SUPPORTED_TIMEFRAMES)} timeframes analyzed; "
                f"alignment={alignment}; volatility={volatility_state}.{quality_note}"
            ),
            interpretation="Deterministic indicators use closed bars available by the cutoff.",
            confidence=confidence,
            bias=bias,
            data={
                "analysis": analysis.model_dump(mode="json"),
                "available_bar_count": len(available),
                "excluded_open_or_future_known_bars": excluded_count,
                "timeframe_counts": {key: len(value) for key, value in grouped.items()},
                "timeframe_gap_counts": {key: value for key, value in gap_counts.items()},
                "quality_warnings": cast(JsonValue, quality_warnings),
            },
            evidence=evidence,
            errors=tuple(errors),
        )


def calculate_timeframe_state(
    bars: Sequence[MarketBar], config: TechnicalConfig
) -> TimeframeState:
    """Compute configured indicators from an ordered sequence of eligible bars."""
    if not bars:
        raise ValueError("no closed bars are available")
    timeframe = bars[-1].timeframe
    if any(bar.timeframe != timeframe for bar in bars):
        raise ValueError("bars from multiple timeframes were supplied")
    if any(not bar.is_closed_bar for bar in bars):
        raise ValueError("open bars cannot be used in technical indicators")
    closes = [float(bar.close_price) for bar in bars]
    highs = [float(bar.high_price) for bar in bars]
    lows = [float(bar.low_price) for bar in bars]
    last_close = closes[-1]
    required = max(
        config.ema_slow_period,
        config.rsi_period + 1,
        config.atr_period,
        config.donchian_period + 1,
        config.efficiency_ratio_period + 1,
        config.momentum_period + 1,
    )
    if len(bars) < required:
        raise ValueError(f"need at least {required} bars; received {len(bars)}")

    fast_ema = _ema(closes, config.ema_fast_period)
    slow_ema = _ema(closes, config.ema_slow_period)
    rsi = _rsi(closes, config.rsi_period)
    atr_values = _atr_series(highs, lows, closes, config.atr_period)
    atr = atr_values[-1]
    atr_window = [
        value for value in atr_values[-config.atr_percentile_window :] if value is not None
    ]
    if atr is None or not atr_window:
        raise ValueError("ATR is unavailable for the configured history")
    atr_percentile = 100 * sum(value <= atr for value in atr_window) / len(atr_window)
    efficiency = _efficiency_ratio(closes, config.efficiency_ratio_period)
    momentum = _rate_of_change(closes, config.momentum_period)

    direction = 1 if fast_ema > slow_ema else -1 if fast_ema < slow_ema else 0
    trend: Trend
    if direction == 0 or efficiency < 0.25:
        trend = "RANGE"
    elif direction > 0 and last_close >= fast_ema:
        trend = "UP"
    elif direction < 0 and last_close <= fast_ema:
        trend = "DOWN"
    else:
        trend = "RANGE"

    prior_high = max(highs[-config.donchian_period - 1 : -1])
    prior_low = min(lows[-config.donchian_period - 1 : -1])
    breakout: Literal["NONE", "UP", "DOWN"] = (
        "UP" if last_close > prior_high else "DOWN" if last_close < prior_low else "NONE"
    )
    supports, resistances = _fractal_levels(
        highs,
        lows,
        last_close,
        radius=config.fractal_radius,
        lookback=config.lookback_bars,
    )
    return TimeframeState(
        last_closed_bar_utc=bars[-1].known_time_utc,
        trend=trend,
        trend_strength=100 * efficiency,
        rsi14=rsi,
        ema20=fast_ema,
        ema50=slow_ema,
        atr14=atr,
        atr_percentile=atr_percentile,
        momentum=momentum,
        support_levels=supports,
        resistance_levels=resistances,
        breakout=breakout,
    )


def feature_vector_for_bars(
    bars: Sequence[MarketBar], config: TechnicalConfig
) -> tuple[float, ...]:
    """Return a five-dimensional, cutoff-safe feature vector for k-NN."""
    state = calculate_timeframe_state(bars, config)
    trend_z = (state.ema20 - state.ema50) / max(state.atr14, 1e-12)
    direction = 1.0 if state.trend == "UP" else -1.0 if state.trend == "DOWN" else 0.0
    return (
        trend_z,
        state.atr_percentile / 100,
        state.rsi14 / 100,
        state.momentum,
        direction,
    )


def _coerce_bars(value: object) -> tuple[MarketBar, ...]:
    if not isinstance(value, (list, tuple)):
        raise ValueError("market_bars must be a list or tuple of MarketBar records")
    if any(not isinstance(item, MarketBar) for item in value):
        raise ValueError("market_bars contains a non-MarketBar record")
    return tuple(value)


def _ema(values: Sequence[float], period: int) -> float:
    alpha = 2 / (period + 1)
    result = fmean(values[:period])
    for value in values[period:]:
        result = alpha * value + (1 - alpha) * result
    return result


def _rsi(closes: Sequence[float], period: int) -> float:
    changes = [right - left for left, right in zip(closes, closes[1:], strict=False)]
    gains = [max(change, 0.0) for change in changes]
    losses = [max(-change, 0.0) for change in changes]
    average_gain = fmean(gains[:period])
    average_loss = fmean(losses[:period])
    for gain, loss in zip(gains[period:], losses[period:], strict=True):
        average_gain = ((period - 1) * average_gain + gain) / period
        average_loss = ((period - 1) * average_loss + loss) / period
    if average_loss == 0:
        return 100.0 if average_gain > 0 else 50.0
    return 100 - 100 / (1 + average_gain / average_loss)


def _atr_series(
    highs: Sequence[float], lows: Sequence[float], closes: Sequence[float], period: int
) -> list[float | None]:
    true_ranges = [highs[0] - lows[0]]
    for index in range(1, len(closes)):
        true_ranges.append(
            max(
                highs[index] - lows[index],
                abs(highs[index] - closes[index - 1]),
                abs(lows[index] - closes[index - 1]),
            )
        )
    result: list[float | None] = [None] * (period - 1)
    previous = fmean(true_ranges[:period])
    result.append(previous)
    for true_range in true_ranges[period:]:
        previous = ((period - 1) * previous + true_range) / period
        result.append(previous)
    return result


def _efficiency_ratio(closes: Sequence[float], period: int) -> float:
    window = closes[-period - 1 :]
    movement = abs(window[-1] - window[0])
    volatility = sum(
        abs(right - left) for left, right in zip(window, window[1:], strict=False)
    )
    return movement / volatility if volatility else 0.0


def _rate_of_change(closes: Sequence[float], period: int) -> float:
    reference = closes[-period - 1]
    return (closes[-1] / reference - 1) if reference else 0.0


def _fractal_levels(
    highs: Sequence[float],
    lows: Sequence[float],
    last_close: float,
    *,
    radius: int,
    lookback: int,
) -> tuple[tuple[float, ...], tuple[float, ...]]:
    supports: list[float] = []
    resistances: list[float] = []
    start = max(radius, len(highs) - lookback)
    stop = len(highs) - radius
    for index in range(start, stop):
        left = range(index - radius, index)
        right = range(index + 1, index + radius + 1)
        neighbors = (*left, *right)
        if all(lows[index] < lows[other] for other in neighbors) and lows[index] < last_close:
            supports.append(lows[index])
        if all(highs[index] > highs[other] for other in neighbors) and highs[index] > last_close:
            resistances.append(highs[index])
    return (
        tuple(sorted(set(supports), reverse=True)[:3]),
        tuple(sorted(set(resistances))[:3]),
    )


def _timeframe_alignment(
    trends: tuple[str, ...],
) -> Literal["UP", "DOWN", "MIXED", "UNCLEAR"]:
    directions = {trend for trend in trends if trend in {"UP", "DOWN"}}
    if not directions:
        return "UNCLEAR"
    if directions == {"UP", "DOWN"}:
        return "MIXED"
    return "UP" if "UP" in directions else "DOWN"


def _volatility_from_percentile(percentile: float) -> VolatilityState:
    if percentile >= 95:
        return "EXTREME"
    if percentile >= 75:
        return "HIGH"
    if percentile <= 25:
        return "LOW"
    return "NORMAL"


def _spread_points(bars: Sequence[MarketBar]) -> int | None:
    preferred = [bar for bar in bars if bar.timeframe == "H1"]
    candidate = preferred[-1] if preferred else (bars[-1] if bars else None)
    return candidate.spread_points if candidate is not None else None


def _gap_count(bars: Sequence[MarketBar]) -> int:
    """Count likely missing candles while ignoring ordinary FX weekend closures."""
    if len(bars) < 2:
        return 0
    minutes = {"M5": 5, "M15": 15, "H1": 60, "H4": 240, "D1": 1_440}
    timeframe = bars[0].timeframe
    expected = timedelta(minutes=minutes[timeframe])
    weekend_boundary = timedelta(days=3) if timeframe == "D1" else timedelta(hours=12)
    return sum(
        expected < current.bar_open_time_utc - previous.bar_open_time_utc < weekend_boundary
        for previous, current in zip(bars, bars[1:], strict=False)
    )

"""Cutoff, minimum-sample, revision, and provenance checks for T17–T20 agents."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from hashlib import sha256

import pytest

from marketresearch.agents.base import AgentContext
from marketresearch.agents.economic import EconomicAgent, EconomicSeriesSnapshot
from marketresearch.agents.news import NewsAgent, NewsEntitySnapshot, NewsEventSnapshot
from marketresearch.agents.regime import RegimeAgent
from marketresearch.agents.statistical import StatisticalAgent
from marketresearch.agents.technical import feature_vector_for_bars
from marketresearch.config.settings import StatisticalConfig, TechnicalConfig
from marketresearch.db.repositories.records import (
    EconomicObservation,
    EconomicRelease,
    EconomicReleaseInput,
    Event,
    EventSource,
    MarketBar,
)
from marketresearch.schemas.agents import AgentResult, OutcomeDistribution, StatisticalAnalysis
from marketresearch.schemas.events import EntityView
from marketresearch.schemas.market import TechnicalAnalysis, TimeframeState


def _bar(index: int, *, start: datetime, price: Decimal | None = None) -> MarketBar:
    open_time = start + timedelta(hours=index)
    close = price or (Decimal("1.08") + Decimal(index % 37) * Decimal("0.00020"))
    return MarketBar(
        market_data_id=index + 1,
        asset_id=1,
        timeframe="H1",
        bar_open_time_utc=open_time,
        open_price=close,
        high_price=close + Decimal("0.00030"),
        low_price=close - Decimal("0.00030"),
        close_price=close + Decimal("0.00005"),
        spread_points=10,
        known_time_utc=open_time + timedelta(hours=1),
        source_id=1,
    )


def _context(cutoff: datetime, **data: object) -> AgentContext:
    return AgentContext(
        asset="EURUSD",
        asset_id=1,
        as_of_utc=cutoff,
        mode="BACKTEST",
        data=data,
    )


def test_statistical_agent_uses_only_matured_non_overlapping_analogs() -> None:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    bars = [_bar(index, start=start) for index in range(100)]
    cutoff = bars[-1].known_time_utc
    future_bar = _bar(100, start=start).model_copy(
        update={"known_time_utc": cutoff + timedelta(hours=1)}
    )
    agent = StatisticalAgent(
        StatisticalConfig(neighbors=10, minimum_effective_n=5, bootstrap_samples=100)
    )

    result = agent.analyze(_context(cutoff, market_bars=bars + [future_bar]))

    assert result.status == "OK"
    analysis = result.data["analysis"]
    assert analysis["sample_sufficient"] is True
    assert analysis["n_comparable"] == 10
    assert analysis["outcome_distribution"]["proportion_up_interval"][0] <= analysis[
        "outcome_distribution"
    ]["proportion_up_interval"][1]
    assert all(reference.known_time_utc <= cutoff for reference in result.evidence)


def test_statistical_agent_reuses_features_across_cutoffs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    bars = [_bar(index, start=start) for index in range(120)]
    config = StatisticalConfig(neighbors=10, minimum_effective_n=5, bootstrap_samples=100)
    agent = StatisticalAgent(config)
    calls = 0

    def counted_feature_vector(
        feature_bars: Sequence[MarketBar], technical_config: TechnicalConfig
    ) -> tuple[float, ...]:
        nonlocal calls
        calls += 1
        return feature_vector_for_bars(feature_bars, technical_config)

    monkeypatch.setattr(
        "marketresearch.agents.statistical.feature_vector_for_bars", counted_feature_vector
    )
    first_context = _context(bars[79].known_time_utc, market_bars=bars)
    second_context = _context(bars[-1].known_time_utc, market_bars=bars)

    agent.analyze(first_context)
    first_calls = calls
    cached_result = agent.analyze(second_context)
    second_calls = calls - first_calls
    fresh_result = StatisticalAgent(config).analyze(second_context)

    assert first_calls > 0
    assert second_calls < 45
    assert cached_result.data == fresh_result.data


def test_regime_agent_labels_reliability_as_unavailable_without_mature_sample() -> None:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    bars = [_bar(index, start=start) for index in range(70)]
    cutoff = bars[-1].known_time_utc
    context = _context(cutoff, market_bars=bars)
    from marketresearch.agents.technical import TechnicalAgent

    technical = TechnicalAgent().analyze(context)
    statistical = StatisticalAgent().analyze(context)
    context = context.model_copy(
        update={"previous_results": {"Technical": technical, "Statistical": statistical}}
    )

    result = RegimeAgent().analyze(context)

    assert result.status == "PARTIAL"
    assert result.data["analysis"]["signal_reliability"] is None
    assert result.data["analysis"]["reliability_basis"]["sample_size"] < 30


def test_regime_agent_explains_missing_reliability_for_ranging_h1() -> None:
    cutoff = datetime(2026, 12, 1, tzinfo=UTC)
    technical = TechnicalAnalysis(
        timeframes={
            "H1": TimeframeState(
                last_closed_bar_utc=cutoff,
                trend="RANGE",
                trend_strength=10,
                rsi14=50,
                ema20=1.1,
                ema50=1.1,
                atr14=0.001,
                atr_percentile=50,
                momentum=0.0,
                breakout="NONE",
            )
        },
        timeframe_alignment="MIXED",
        volatility_state="NORMAL",
    )
    distribution = OutcomeDistribution(
        mean=0.0,
        median=0.0,
        quantiles={0.05: -0.01, 0.25: -0.005, 0.5: 0.0, 0.75: 0.005, 0.95: 0.01},
        proportion_up=0.5,
        proportion_up_interval=(0.4, 0.6),
    )
    statistical = StatisticalAnalysis(
        method="synthetic",
        feature_vector=(0.0,),
        n_comparable=50,
        effective_n=50,
        horizon_minutes=60,
        outcome_distribution=distribution,
        base_rate_unconditional=0.5,
        sample_sufficient=True,
    )
    context = _context(cutoff).model_copy(
        update={
            "previous_results": {
                "Technical": AgentResult(
                    agent_name="Technical",
                    agent_version="test-1",
                    status="OK",
                    as_of_utc=cutoff,
                    data={"analysis": technical.model_dump(mode="json")},
                ),
                "Statistical": AgentResult(
                    agent_name="Statistical",
                    agent_version="test-1",
                    status="OK",
                    as_of_utc=cutoff,
                    data={"analysis": statistical.model_dump(mode="json")},
                ),
            }
        }
    )

    result = RegimeAgent().analyze(context)

    method = result.data["analysis"]["reliability_basis"]["method"]
    assert result.data["analysis"]["signal_reliability"] is None
    assert "current H1 trend is RANGE" in method


def test_economic_agent_reports_vintages_and_only_computable_surprises() -> None:
    cutoff = datetime(2026, 12, 1, tzinfo=UTC)

    def observation(
        *, identifier: int, series_id: int, period: date, value: str, known: datetime
    ) -> EconomicObservation:
        return EconomicObservation(
            observation_id=identifier,
            series_id=series_id,
            reference_period=period,
            value_numeric=Decimal(value),
            known_time_utc=known,
        )

    usd = EconomicSeriesSnapshot(
        series_id=1,
        source_id=1,
        provider_series_code="FEDFUNDS",
        indicator="Federal Funds Rate",
        country="US",
        observations=(
            observation(
                identifier=1,
                series_id=1,
                period=date(2026, 10, 1),
                value="5.00",
                known=cutoff - timedelta(days=20),
            ),
            observation(
                identifier=2,
                series_id=1,
                period=date(2026, 10, 1),
                value="5.25",
                known=cutoff - timedelta(days=10),
            ),
        ),
    )
    euro = EconomicSeriesSnapshot(
        series_id=2,
        source_id=2,
        provider_series_code="D.U2.EUR.4F.KR.DFR.LEV",
        indicator="ECB deposit facility rate",
        country="EA21",
        observations=(
            observation(
                identifier=3,
                series_id=2,
                period=date(2026, 11, 1),
                value="3.00",
                known=cutoff - timedelta(days=2),
            ),
        ),
    )
    cpi_release = EconomicRelease(
        release_id=10,
        series_id=1,
        reference_period=date(2026, 10, 1),
        release_time_utc=cutoff - timedelta(days=3),
        actual_value=Decimal("3.1"),
        forecast_value=Decimal("3.0"),
        previous_value=Decimal("3.2"),
        known_time_utc=cutoff - timedelta(days=3),
        source_id=1,
    )
    cpi = usd.model_copy(update={"indicator": "US CPI Inflation", "releases": (cpi_release,)})
    future = observation(
        identifier=4,
        series_id=1,
        period=date(2026, 11, 1),
        value="6.00",
        known=cutoff + timedelta(days=1),
    )
    cpi = cpi.model_copy(update={"observations": cpi.observations + (future,)})

    result = EconomicAgent().analyze(
        _context(cutoff, economic_series=(cpi, euro))
    )

    assert result.status == "OK"
    analysis = result.data["analysis"]
    assert analysis["policy_rate_differential"] == "2.25"
    assert analysis["stance"] == "USD_SUPPORTIVE"
    assert analysis["releases"][0]["surprise"] == "0.1"
    assert result.data["series"]["US:FEDFUNDS"]["revised_periods"] == ["2026-10-01"]
    assert all(reference.known_time_utc <= cutoff for reference in result.evidence)


def test_economic_release_contract_accepts_a_known_future_schedule() -> None:
    cutoff = datetime(2026, 12, 1, tzinfo=UTC)
    scheduled = EconomicReleaseInput(
        series_id=1,
        reference_period=date(2026, 11, 1),
        release_time_utc=cutoff + timedelta(days=5),
        forecast_value=Decimal("2.8"),
        known_time_utc=cutoff,
        source_id=1,
    )

    assert scheduled.release_time_utc > scheduled.known_time_utc


def test_news_agent_deduplicates_and_counts_independent_sources_without_sentiment() -> None:
    cutoff = datetime(2026, 12, 1, tzinfo=UTC)

    def event(identifier: int, known: datetime, *, text: str) -> Event:
        digest = sha256(b"same reported item").hexdigest()
        return Event(
            event_id=identifier,
            event_kind="NEWS",
            headline=text,
            summary="ECB deposit facility rate remains unchanged.",
            content_hash=digest,
            event_time_utc=known - timedelta(minutes=5),
            published_time_utc=known - timedelta(minutes=2),
            known_time_utc=known,
            discovered_at_utc=known,
        )

    first = event(1, cutoff - timedelta(hours=2), text="ECB keeps euro rates unchanged")
    duplicate = event(2, cutoff - timedelta(hours=1), text="ECB keeps euro rates unchanged")
    source_a = EventSource(
        event_source_id=1,
        event_id=1,
        source_id=1,
        url="https://news.example/a",
        url_hash=sha256(b"a").hexdigest(),
        is_original_source=True,
        independence_group="publisher-a",
        known_time_utc=cutoff - timedelta(hours=2),
    )
    source_b = EventSource(
        event_source_id=2,
        event_id=2,
        source_id=2,
        url="https://news.example/b",
        url_hash=sha256(b"b").hexdigest(),
        is_original_source=True,
        independence_group="publisher-b",
        known_time_utc=cutoff - timedelta(hours=1),
    )
    entity = NewsEntitySnapshot(
        entity=EntityView(
            entity_id=1,
            name="European Central Bank",
            entity_type="INSTITUTION",
            iso_code="ECB",
        ),
        known_time_utc=cutoff - timedelta(hours=3),
    )
    future_entity = NewsEntitySnapshot(
        entity=EntityView(
            entity_id=2,
            name="European Commission",
            entity_type="INSTITUTION",
            iso_code="EC",
        ),
        known_time_utc=cutoff + timedelta(minutes=1),
    )
    snapshots = (
        NewsEventSnapshot(
            event=first,
            sources=(source_a,),
            entities=(entity, future_entity),
            source_reliability={1: 0.9},
        ),
        NewsEventSnapshot(
            event=duplicate,
            sources=(source_b,),
            entities=(entity, future_entity),
            source_reliability={2: 0.8},
        ),
    )

    result = NewsAgent().analyze(_context(cutoff, news_events=snapshots))

    assert result.status == "OK"
    assert len(result.data["events"]) == 1
    news = result.data["events"][0]
    assert "ECB" in news["topics"] and "EUR" in news["topics"]
    assert news["sentiment"] is None
    assert len(news["sources"]) == 2
    assert [item["entity_id"] for item in news["entities"]] == [1]
    assert result.data["event_details"][0]["independent_source_count"] == 0
    assert result.data["event_details"][0]["publisher_group_count"] == 2
    assert result.data["event_details"][0]["source_independence_unresolved"] is True

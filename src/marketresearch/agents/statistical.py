"""Leakage-aware nearest-neighbor summaries of historical hourly returns."""

from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import datetime, timedelta
from math import sqrt
from statistics import fmean, median

from marketresearch.agents.base import AgentContext
from marketresearch.agents.technical import feature_vector_for_bars
from marketresearch.config.settings import StatisticalConfig, TechnicalConfig, load_app_config
from marketresearch.db.repositories.records import MarketBar
from marketresearch.schemas.agents import AgentResult, OutcomeDistribution, StatisticalAnalysis
from marketresearch.schemas.common import EvidenceRef

STATISTICAL_VERSION = "1.0.0"
_FEATURE_LOOKBACK = 500


@dataclass(frozen=True, slots=True)
class _Sample:
    index: int
    features: tuple[float, ...]
    outcome: float
    time_utc: datetime


class StatisticalAgent:
    """Compare the current H1 technical state with matured past analogues."""

    name = "Statistical"
    version = STATISTICAL_VERSION
    stage = 20

    def __init__(self, config: StatisticalConfig | None = None) -> None:
        self.config = config if config is not None else load_app_config().statistical
        self._feature_cache: dict[int, tuple[float, ...] | None] = {}

    def analyze(self, context: AgentContext) -> AgentResult:
        raw_bars = context.data.get("market_bars", ())
        if not isinstance(raw_bars, (list, tuple)) or any(
            not isinstance(item, MarketBar) for item in raw_bars
        ):
            raise ValueError("market_bars must contain MarketBar records")
        bars = tuple(
            sorted(
                (
                    bar
                    for bar in raw_bars
                    if isinstance(bar, MarketBar)
                    and bar.timeframe == "H1"
                    and bar.is_closed_bar
                    and bar.known_time_utc <= context.as_of_utc
                ),
                key=lambda item: (item.bar_open_time_utc, item.market_data_id),
            )
        )
        minimum_history = max(52, self.config.horizon_minutes // 60 + 1)
        if len(bars) < minimum_history:
            return self._insufficient(context, (), "not enough cutoff-safe H1 history")

        technical_config = load_app_config().technical
        horizon = timedelta(minutes=self.config.horizon_minutes)
        by_open = {bar.bar_open_time_utc: index for index, bar in enumerate(bars)}
        samples: list[_Sample] = []
        for index, bar in enumerate(bars):
            target_index = by_open.get(bar.bar_open_time_utc + horizon)
            if target_index is None or target_index <= index:
                continue
            future = bars[target_index]
            if (
                bar.known_time_utc + horizon > context.as_of_utc
                or future.known_time_utc > context.as_of_utc
            ):
                continue
            start_index = max(0, index - _FEATURE_LOOKBACK + 1)
            history = bars[start_index : index + 1]
            features = self._feature_vector(history, technical_config)
            if features is None:
                continue
            samples.append(
                _Sample(
                    index=index,
                    features=features,
                    outcome=float(future.close_price / bar.close_price - 1),
                    time_utc=bar.bar_open_time_utc,
                )
            )

        query_index = len(bars) - 1
        query_start = max(0, query_index - _FEATURE_LOOKBACK + 1)
        query = self._feature_vector(bars[query_start : query_index + 1], technical_config)
        if query is None:
            return self._insufficient(context, bars, "latest H1 bar lacks indicator history")
        if not samples:
            return self._insufficient(
                context, bars, "no historical outcomes matured by cutoff", query
            )

        means = tuple(
            fmean(sample.features[col] for sample in samples) for col in range(len(query))
        )
        scales = tuple(
            max(
                sqrt(
                    fmean((sample.features[col] - means[col]) ** 2 for sample in samples)
                ),
                1e-9,
            )
            for col in range(len(query))
        )

        def distance(features: tuple[float, ...]) -> float:
            return sqrt(
                sum(((features[col] - query[col]) / scales[col]) ** 2 for col in range(len(query)))
            )

        ranked = sorted(samples, key=lambda sample: (distance(sample.features), sample.index))
        selected: list[_Sample] = []
        for candidate in ranked:
            if any(
                abs((candidate.time_utc - previous.time_utc).total_seconds()) / 60
                < self.config.horizon_minutes
                for previous in selected
            ):
                continue
            selected.append(candidate)
            if len(selected) >= self.config.neighbors:
                break

        distribution = _distribution(
            [sample.outcome for sample in selected],
            bootstrap_samples=self.config.bootstrap_samples,
            seed=self.config.random_seed,
        )
        effective_n = float(len(selected))
        limitations: list[str] = []
        if len(selected) < self.config.minimum_effective_n:
            limitations.append(
                f"effective sample {len(selected)} is below minimum "
                f"{self.config.minimum_effective_n}"
            )
        analysis = StatisticalAnalysis(
            method="standardized H1 technical k-NN; overlapping outcome windows excluded",
            feature_vector=query,
            n_comparable=len(selected),
            effective_n=effective_n,
            horizon_minutes=self.config.horizon_minutes,
            outcome_distribution=distribution,
            base_rate_unconditional=(
                sum(sample.outcome > 0 for sample in samples) / len(samples)
            ),
            sample_limitations=tuple(limitations),
            sample_sufficient=effective_n >= self.config.minimum_effective_n,
        )
        evidence = tuple(
            EvidenceRef(
                kind="market_data",
                id=bar.market_data_id,
                known_time_utc=bar.known_time_utc,
                role="H1 analogue feature or matured outcome",
            )
            for bar in bars
        )
        return AgentResult(
            agent_name=self.name,
            agent_version=self.version,
            status="OK" if analysis.sample_sufficient else "PARTIAL",
            as_of_utc=context.as_of_utc,
            observation=(
                f"{len(selected)} non-overlapping analogues; "
                f"{len(samples)} matured historical outcomes available."
            ),
            interpretation=(
                "Historical conditional return distribution is descriptive and is not a forecast."
            ),
            confidence=min(1.0, effective_n / self.config.minimum_effective_n),
            data={"analysis": analysis.model_dump(mode="json")},
            evidence=evidence,
            errors=tuple(limitations),
        )

    def _feature_vector(
        self,
        bars: tuple[MarketBar, ...],
        technical_config: TechnicalConfig,
    ) -> tuple[float, ...] | None:
        """Reuse deterministic features for the same closed-bar endpoint."""
        if not bars:
            return None
        endpoint_id = bars[-1].market_data_id
        if endpoint_id in self._feature_cache:
            return self._feature_cache[endpoint_id]
        try:
            features = feature_vector_for_bars(bars, technical_config)
        except ValueError:
            self._feature_cache[endpoint_id] = None
            return None
        self._feature_cache[endpoint_id] = features
        return features

    def _insufficient(
        self,
        context: AgentContext,
        bars: tuple[MarketBar, ...],
        reason: str,
        feature_vector: tuple[float, ...] = (),
    ) -> AgentResult:
        analysis = StatisticalAnalysis(
            method="standardized H1 technical k-NN; overlapping outcome windows excluded",
            feature_vector=feature_vector,
            n_comparable=0,
            effective_n=0,
            horizon_minutes=self.config.horizon_minutes,
            sample_limitations=(reason,),
            sample_sufficient=False,
        )
        evidence = tuple(
            EvidenceRef(
                kind="market_data",
                id=bar.market_data_id,
                known_time_utc=bar.known_time_utc,
                role="cutoff-safe H1 input",
            )
            for bar in bars
        )
        return AgentResult(
            agent_name=self.name,
            agent_version=self.version,
            status="PARTIAL",
            as_of_utc=context.as_of_utc,
            observation="Statistical sample is insufficient.",
            interpretation=reason,
            confidence=0.0,
            data={"analysis": analysis.model_dump(mode="json")},
            evidence=evidence,
            errors=(reason,),
        )


def _distribution(
    returns: list[float], *, bootstrap_samples: int, seed: int
) -> OutcomeDistribution | None:
    if not returns:
        return None
    positive = sum(value > 0 for value in returns)
    proportion_up = positive / len(returns)
    rng = random.Random(seed)
    bootstrap_rates = [
        sum(rng.choice(returns) > 0 for _ in returns) / len(returns)
        for _ in range(bootstrap_samples)
    ]
    sorted_returns = sorted(returns)
    quantiles = {
        probability: _quantile(sorted_returns, probability)
        for probability in (0.05, 0.25, 0.5, 0.75, 0.95)
    }
    rates_sorted = sorted(bootstrap_rates)
    return OutcomeDistribution(
        mean=fmean(returns),
        median=median(returns),
        quantiles=quantiles,
        proportion_up=proportion_up,
        proportion_up_interval=(_quantile(rates_sorted, 0.025), _quantile(rates_sorted, 0.975)),
    )


def _quantile(values: list[float], probability: float) -> float:
    position = (len(values) - 1) * probability
    lower = int(position)
    upper = min(lower + 1, len(values) - 1)
    fraction = position - lower
    return values[lower] * (1 - fraction) + values[upper] * fraction

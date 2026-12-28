"""Deterministic market regime classification with qualified reliability."""

from __future__ import annotations

from typing import Literal

from marketresearch.agents.base import AgentContext
from marketresearch.agents.technical import TechnicalAgent
from marketresearch.schemas.agents import (
    AgentResult,
    OutcomeDistribution,
    RegimeAnalysis,
    ReliabilityBasis,
    StatisticalAnalysis,
)
from marketresearch.schemas.market import TechnicalAnalysis

REGIME_VERSION = "1.0.0"


class RegimeAgent:
    """Classify volatility and trend state from the upstream technical result."""

    name = "Regime"
    version = REGIME_VERSION
    stage = 30

    def analyze(self, context: AgentContext) -> AgentResult:
        technical_result = context.result_for(TechnicalAgent.name)
        if technical_result is None or technical_result.status == "FAILED":
            return self._unavailable(context, "Technical output is unavailable.")
        raw_technical = technical_result.data.get("analysis")
        if not isinstance(raw_technical, dict):
            return self._unavailable(context, "Technical analysis has no usable timeframe data.")
        technical = TechnicalAnalysis.model_validate(raw_technical)
        h1 = technical.timeframes.get("H1")
        if h1 is None:
            return self._unavailable(context, "H1 technical state is unavailable.")

        trend_regime: Literal["TRENDING", "RANGING", "TRANSITION"]
        if h1.trend == "RANGE" or h1.trend_strength <= 15:
            trend_regime = "RANGING"
        elif h1.trend_strength >= 30:
            trend_regime = "TRENDING"
        else:
            trend_regime = "TRANSITION"
        probabilities = {name: float(name == trend_regime) for name in (
            "TRENDING", "RANGING", "TRANSITION"
        )}

        reliability: float | None = None
        false_signal_risk: float | None = None
        interval: tuple[float, float] | None = None
        sample_size = 0
        method = "not estimable: Statistical output is unavailable"
        statistical_result = context.result_for("Statistical")
        if statistical_result is not None and statistical_result.status != "FAILED":
            statistical_raw = statistical_result.data.get("analysis")
            if isinstance(statistical_raw, dict):
                statistical = StatisticalAnalysis.model_validate(statistical_raw)
                sample_size = statistical.n_comparable
                distribution = statistical.outcome_distribution
                if not statistical.sample_sufficient:
                    method = "not estimable: statistical effective sample is below its minimum"
                elif distribution is None:
                    method = "not estimable: statistical outcome distribution is unavailable"
                elif h1.trend not in {"UP", "DOWN"}:
                    method = (
                        f"not estimable: current H1 trend is {h1.trend}; "
                        "directional reliability requires an UP or DOWN trend"
                    )
                else:
                    reliability, interval = _directional_reliability(h1.trend, distribution)
                    method = "historical k-NN directional return rate; descriptive proxy"

        analysis = RegimeAnalysis(
            volatility_regime=technical.volatility_state,
            trend_regime=trend_regime,
            regime_probabilities=probabilities,
            signal_reliability=reliability,
            false_signal_risk=false_signal_risk,
            reliability_basis=ReliabilityBasis(
                method=method,
                sample_size=sample_size,
                interval=interval,
            ),
            model_version=self.version,
        )
        evidence_by_identity = {
            evidence.identity: evidence
            for result in (technical_result, statistical_result)
            if result is not None
            for evidence in result.evidence
        }
        evidence = tuple(
            sorted(evidence_by_identity.values(), key=lambda item: (item.kind, item.id))
        )
        return AgentResult(
            agent_name=self.name,
            agent_version=self.version,
            status="OK" if reliability is not None else "PARTIAL",
            as_of_utc=context.as_of_utc,
            observation=(
                f"{trend_regime} trend regime; volatility={technical.volatility_state}; "
                f"directional reliability sample={sample_size}."
            ),
            interpretation=(
                "Regime thresholds are deterministic; reliability is omitted unless the "
                "matured historical analogue sample meets its configured minimum."
            ),
            confidence=1.0,
            data={"analysis": analysis.model_dump(mode="json")},
            evidence=evidence,
            errors=() if reliability is not None else (method,),
        )

    def _unavailable(self, context: AgentContext, reason: str) -> AgentResult:
        return AgentResult(
            agent_name=self.name,
            agent_version=self.version,
            status="PARTIAL",
            as_of_utc=context.as_of_utc,
            observation="Regime classification is unavailable.",
            interpretation=reason,
            confidence=0.0,
            data={"analysis": None},
            errors=(reason,),
        )


def _directional_reliability(
    trend: str, distribution: OutcomeDistribution
) -> tuple[float, tuple[float, float]]:
    up_rate = distribution.proportion_up
    lower, upper = distribution.proportion_up_interval
    if trend == "UP":
        return up_rate, (lower, upper)
    return 1 - up_rate, (1 - upper, 1 - lower)

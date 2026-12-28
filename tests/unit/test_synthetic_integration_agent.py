"""Synthetic precedence, conflict-retention, and ContextInputs checks for T23."""

from __future__ import annotations

from datetime import UTC, datetime

from marketresearch.agents.base import AgentContext
from marketresearch.agents.integration import IntegrationAgent
from marketresearch.config.settings import IntegrationConfig
from marketresearch.schemas.agents import (
    AgentResult,
    OutcomeDistribution,
    RegimeAnalysis,
    ReliabilityBasis,
    StatisticalAnalysis,
)
from marketresearch.schemas.common import EvidenceRef
from marketresearch.schemas.economic import EconomicAnalysis
from marketresearch.schemas.events import (
    ClaimVerificationItem,
    NewsEvent,
    VerificationItem,
    VerificationResult,
)
from marketresearch.schemas.market import TechnicalAnalysis, TimeframeState


def _inputs(
    *,
    cutoff: datetime,
    technical_alignment: str = "UP",
    statistical_up_rate: float = 0.7,
    statistical_confidence: float = 0.9,
    sample_sufficient: bool = True,
    reliability: float | None = 0.8,
    economic_stance: str = "MIXED",
    conflict_item: VerificationItem | None = None,
    event_importance: float = 0.9,
) -> AgentContext:
    reference = EvidenceRef(
        kind="market_data",
        id=1,
        known_time_utc=cutoff,
        role="synthetic fixture",
    )
    technical = TechnicalAnalysis(
        timeframes={
            "H1": TimeframeState(
                last_closed_bar_utc=cutoff,
                trend="UP" if technical_alignment == "UP" else "DOWN",
                trend_strength=50,
                rsi14=60,
                ema20=1.1,
                ema50=1.09,
                atr14=0.001,
                atr_percentile=50,
                momentum=0.01,
                breakout="NONE",
            )
        },
        timeframe_alignment=technical_alignment,
        volatility_state="NORMAL",
    )
    distribution = OutcomeDistribution(
        mean=0.001 if statistical_up_rate >= 0.5 else -0.001,
        median=0.0005 if statistical_up_rate >= 0.5 else -0.0005,
        quantiles={0.05: -0.002, 0.25: -0.001, 0.5: 0.0, 0.75: 0.001, 0.95: 0.002},
        proportion_up=statistical_up_rate,
        proportion_up_interval=(0.55, 0.82)
        if statistical_up_rate >= 0.5
        else (0.18, 0.45),
    )
    statistical = StatisticalAnalysis(
        method="synthetic test fixture",
        feature_vector=(0.1, 0.5, 0.6, 0.01, 1.0),
        n_comparable=40,
        effective_n=40 if sample_sufficient else 8,
        horizon_minutes=60,
        outcome_distribution=distribution,
        base_rate_unconditional=0.5,
        sample_limitations=() if sample_sufficient else ("small synthetic sample",),
        sample_sufficient=sample_sufficient,
    )
    regime = RegimeAnalysis(
        volatility_regime="NORMAL",
        trend_regime="TRENDING",
        regime_probabilities={"TRENDING": 1.0},
        signal_reliability=reliability,
        false_signal_risk=None,
        reliability_basis=ReliabilityBasis(
            method="synthetic test fixture",
            sample_size=40,
            interval=(0.6, 0.9) if reliability is not None else None,
        ),
        model_version="test-1",
    )
    economic = EconomicAnalysis(
        policy_rate_differential=0,
        stance=economic_stance,
    )
    conflict = (conflict_item,) if conflict_item is not None else ()
    verification = VerificationResult(
        items=conflict,
        counts={
            "VERIFIED": 0,
            "CONFLICTING": len(conflict),
            "UNVERIFIED": 0,
            "OUTDATED": 0,
        },
    )
    news_event = NewsEvent(
        event_id=41,
        headline="A reported event",
        claim_status="REPORT",
        importance=event_importance,
        known_time_utc=cutoff,
        discovered_at_utc=cutoff,
    )
    results = {
        "Technical": _result(
            "Technical",
            cutoff,
            {"analysis": technical.model_dump(mode="json")},
            confidence=0.9,
            bias=0.5,
            evidence=(reference,),
        ),
        "Statistical": _result(
            "Statistical",
            cutoff,
            {"analysis": statistical.model_dump(mode="json")},
            confidence=statistical_confidence,
        ),
        "Economic": _result(
            "Economic", cutoff, {"analysis": economic.model_dump(mode="json")}, confidence=0.6
        ),
        "Regime": _result("Regime", cutoff, {"analysis": regime.model_dump(mode="json")}),
        "News": _result("News", cutoff, {"events": [news_event.model_dump(mode="json")]}),
        "Geopolitical": _result("Geopolitical", cutoff, {"events": []}),
        "Verification": _result(
            "Verification", cutoff, {"verification": verification.model_dump(mode="json")}
        ),
    }
    output_ids = {name: index + 10 for index, name in enumerate(results)}
    return AgentContext(
        asset="EURUSD",
        asset_id=1,
        as_of_utc=cutoff,
        mode="BACKTEST",
        previous_results=results,
        previous_output_ids=output_ids,
    )


def _result(
    name: str,
    cutoff: datetime,
    data: dict[str, object],
    *,
    confidence: float | None = None,
    bias: float | None = None,
    evidence: tuple[EvidenceRef, ...] = (),
) -> AgentResult:
    return AgentResult(
        agent_name=name,
        agent_version="test-1",
        status="OK",
        as_of_utc=cutoff,
        observation=f"{name} synthetic result",
        confidence=confidence,
        bias=bias,
        data=data,
        evidence=evidence,
    )


def _context_state(context: AgentContext) -> str:
    result = IntegrationAgent().analyze(context)
    return result.data["market_context"]["overall_state"]


def test_integration_applies_directional_agreement_and_preserves_output_ids() -> None:
    cutoff = datetime(2026, 12, 1, tzinfo=UTC)
    result = IntegrationAgent().analyze(_inputs(cutoff=cutoff))

    assert result.data["market_context"]["overall_state"] == "BULLISH"
    context = result.data["market_context"]
    assert len(context["agent_summaries"]) == 7
    assert {item["agent_output_id"] for item in context["agent_summaries"]} == set(range(10, 17))
    assert result.data["market_context"]["agreements"]
    assert result.evidence[0].kind == "agent_output"


def test_integration_prioritizes_insufficient_sample_over_later_rules() -> None:
    cutoff = datetime(2026, 12, 1, tzinfo=UTC)
    context = _inputs(cutoff=cutoff, sample_sufficient=False, reliability=0.1)

    assert _context_state(context) == "INSUFFICIENT_DATA"


def test_integration_marks_high_importance_verification_conflict_critical() -> None:
    cutoff = datetime(2026, 12, 1, tzinfo=UTC)
    conflict = VerificationItem(
        event_id=41,
        status="CONFLICTING",
        independent_source_count=2,
        primary_source_present=False,
        contradictions=("date: sources disagree",),
        reasons=("synthetic conflict",),
    )

    result = IntegrationAgent().analyze(
        _inputs(cutoff=cutoff, conflict_item=conflict, event_importance=0.9)
    )

    assert result.data["market_context"]["overall_state"] == "CONFLICTING"
    assert result.data["critical_conflict"] is True
    assert any(
        "date: sources disagree" in item for item in result.data["market_context"]["contradictions"]
    )


def test_integration_preserves_noncritical_verification_conflict() -> None:
    cutoff = datetime(2026, 12, 1, tzinfo=UTC)
    conflict = VerificationItem(
        event_id=41,
        status="CONFLICTING",
        independent_source_count=2,
        primary_source_present=False,
        contradictions=("actor: sources disagree",),
        reasons=("synthetic conflict",),
    )

    result = IntegrationAgent().analyze(
        _inputs(cutoff=cutoff, conflict_item=conflict, event_importance=0.4)
    )

    assert result.data["market_context"]["overall_state"] == "BULLISH"
    assert "actor: sources disagree" in result.data["market_context"]["contradictions"]


def test_integration_consumes_claim_conflicts_without_treating_corroboration_as_truth() -> None:
    cutoff = datetime(2026, 12, 1, tzinfo=UTC)
    context = _inputs(cutoff=cutoff, event_importance=0.9)
    verification = VerificationResult(
        items=(),
        counts={
            "VERIFIED": 0,
            "CONFLICTING": 0,
            "UNVERIFIED": 0,
            "OUTDATED": 0,
        },
        claims=(
            ClaimVerificationItem(
                claim_id=501,
                event_id=41,
                event_source_id=10,
                source_id=1,
                claim_text="US CPI for 2026-01 was 3.1%.",
                attribution_role="PUBLISHER_REPORT",
                known_time_utc=cutoff,
                available_time_utc=cutoff,
                observed_time_utc=cutoff,
                extracted_time_utc=cutoff,
                analysis_time_utc=cutoff,
                status="CONTRADICTED",
                independent_source_count=2,
                comparison_basis=("structured assertion",),
                reasons=("independent publishers gave different values",),
                evidence=(
                    EvidenceRef(
                        kind="claim",
                        id=501,
                        known_time_utc=cutoff,
                    ),
                ),
            ),
            ClaimVerificationItem(
                claim_id=502,
                event_id=41,
                event_source_id=11,
                source_id=2,
                claim_text="A policy statement was published.",
                attribution_role="PUBLISHER_REPORT",
                known_time_utc=cutoff,
                available_time_utc=cutoff,
                observed_time_utc=cutoff,
                extracted_time_utc=cutoff,
                analysis_time_utc=cutoff,
                status="CORROBORATED",
                independent_source_count=2,
                comparison_basis=("same wording",),
                reasons=("repeated reporting is not proof",),
                evidence=(
                    EvidenceRef(
                        kind="claim",
                        id=502,
                        known_time_utc=cutoff,
                    ),
                ),
            ),
        ),
        claim_counts={
            "MATCH": 0,
            "COMPATIBLE": 0,
            "CORROBORATED": 1,
            "CONTRADICTED": 1,
            "UNVERIFIED": 0,
            "INSUFFICIENT_EVIDENCE": 0,
        },
    )
    verification_result = context.previous_results["Verification"].model_copy(
        update={
            "data": {"verification": verification.model_dump(mode="json")},
            "evidence": (
                EvidenceRef(kind="claim", id=501, known_time_utc=cutoff),
                EvidenceRef(kind="claim", id=502, known_time_utc=cutoff),
            ),
        }
    )
    context = context.model_copy(
        update={
            "previous_results": {
                **context.previous_results,
                "Verification": verification_result,
            }
        }
    )

    result = IntegrationAgent().analyze(context)

    assert result.data["market_context"]["overall_state"] == "CONFLICTING"
    assert any(
        "Claim 501 has contradictory evidence" in item
        for item in result.data["market_context"]["contradictions"]
    )
    assert any(
        "does not establish truth" in item
        for item in result.data["market_context"]["agreements"]
    )


def test_integration_does_not_call_a_directional_state_against_economic_stance() -> None:
    cutoff = datetime(2026, 12, 1, tzinfo=UTC)

    result = IntegrationAgent().analyze(
        _inputs(cutoff=cutoff, economic_stance="USD_SUPPORTIVE")
    )

    assert result.data["market_context"]["overall_state"] == "NEUTRAL"
    assert any(
        "Economic stance opposes" in item
        for item in result.data["market_context"]["contradictions"]
    )


def test_integration_marks_opposing_high_confidence_directions_critical() -> None:
    cutoff = datetime(2026, 12, 1, tzinfo=UTC)

    result = IntegrationAgent().analyze(
        _inputs(cutoff=cutoff, statistical_up_rate=0.3, statistical_confidence=0.95)
    )

    assert result.data["market_context"]["overall_state"] == "CONFLICTING"
    assert any(
        "Technical=UP" in item and "Statistical=DOWN" in item
        for item in result.data["market_context"]["contradictions"]
    )


def test_integration_uses_wait_when_reliability_is_below_threshold() -> None:
    cutoff = datetime(2026, 12, 1, tzinfo=UTC)

    result = IntegrationAgent(IntegrationConfig(signal_reliability_threshold=0.7)).analyze(
        _inputs(cutoff=cutoff, reliability=0.6)
    )

    assert result.data["market_context"]["overall_state"] == "WAIT"


def test_integration_returns_neutral_for_noncritical_direction_disagreement() -> None:
    cutoff = datetime(2026, 12, 1, tzinfo=UTC)

    result = IntegrationAgent().analyze(
        _inputs(cutoff=cutoff, statistical_up_rate=0.3, statistical_confidence=0.4)
    )

    assert result.data["market_context"]["overall_state"] == "NEUTRAL"
    assert any(
        "Technical indicates up" in item for item in result.data["market_context"]["contradictions"]
    )


def test_integration_does_not_create_context_without_persisted_output_ids() -> None:
    cutoff = datetime(2026, 12, 1, tzinfo=UTC)
    context = _inputs(cutoff=cutoff).model_copy(update={"previous_output_ids": {}})

    result = IntegrationAgent().analyze(context)

    assert result.status == "PARTIAL"
    assert result.data["market_context"] is None
    assert len(result.data["missing_agent_output_ids"]) == 7

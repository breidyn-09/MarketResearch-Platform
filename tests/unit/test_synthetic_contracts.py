"""Synthetic-only tests for the Pydantic contracts."""

from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal

import pytest
from pydantic import ValidationError

from marketresearch.schemas import (
    AgentResult,
    AgentSummary,
    ContextFactor,
    EconomicAnalysis,
    EntityView,
    EventSourceView,
    EvidenceRef,
    FinalAnalysis,
    GeopoliticalEvent,
    MarketContext,
    NewsEvent,
    OutcomeDistribution,
    ProbabilityInterval,
    RegimeAnalysis,
    ReleaseView,
    ReliabilityBasis,
    StatisticalAnalysis,
    TechnicalAnalysis,
    TimeframeState,
    TradeProposal,
    TransmissionHypothesis,
    VerificationItem,
    VerificationResult,
)
from marketresearch.schemas.common import ContractModel

SYNTHETIC_TIME = datetime(2025, 1, 2, 12, tzinfo=UTC)


def synthetic_evidence() -> EvidenceRef:
    return EvidenceRef(kind="market_data", id=1, known_time_utc=SYNTHETIC_TIME)


def synthetic_context() -> MarketContext:
    evidence = synthetic_evidence()
    return MarketContext(
        market_context_id=7,
        asset="EURUSD",
        as_of_utc=SYNTHETIC_TIME,
        overall_state="NEUTRAL",
        agent_summaries=(
            AgentSummary(
                agent_name="Technical",
                agent_output_id=4,
                status="OK",
                as_of_utc=SYNTHETIC_TIME,
                evidence=(evidence,),
            ),
        ),
        key_factors=(ContextFactor(text="Synthetic factor", evidence_refs=(evidence,)),),
    )


def synthetic_contracts() -> list[ContractModel]:
    state = TimeframeState(
        last_closed_bar_utc=SYNTHETIC_TIME,
        trend="RANGE",
        trend_strength=20,
        rsi14=50,
        ema20=1.1,
        ema50=1.1,
        atr14=0.01,
        atr_percentile=50,
        momentum=0,
        breakout="NONE",
    )
    release = ReleaseView(
        indicator="Synthetic indicator",
        country="US",
        reference_period=date(2025, 1, 1),
        actual=Decimal("2.1"),
        forecast=Decimal("2.0"),
        surprise=Decimal("0.1"),
        known_time_utc=SYNTHETIC_TIME,
        source_id=2,
    )
    entity = EntityView(entity_id=3, name="Synthetic entity", entity_type="INSTITUTION")
    source = EventSourceView.model_validate(
        {"source_id": 2, "url": "https://example.com/", "is_original_source": True}
    )
    news = NewsEvent(
        event_id=5,
        headline="Synthetic headline",
        claim_status="REPORT",
        sources=(source,),
        entities=(entity,),
        topics=("synthetic",),
        importance=0.5,
        known_time_utc=SYNTHETIC_TIME,
        discovered_at_utc=SYNTHETIC_TIME,
    )
    verification = VerificationItem(
        event_id=5, status="UNVERIFIED", independent_source_count=1, primary_source_present=False
    )
    return [
        state,
        TechnicalAnalysis(
            timeframes={"H1": state}, timeframe_alignment="UNCLEAR", volatility_state="NORMAL"
        ),
        release,
        EconomicAnalysis(releases=(release,), stance="UNCLEAR"),
        entity,
        source,
        news,
        GeopoliticalEvent(
            **news.model_dump(),
            event_type="Synthetic event",
            actors=(entity,),
            relationship_type="Synthetic relation",
            severity=0.5,
            transmission_hypothesis=TransmissionHypothesis(text="Synthetic hypothesis"),
        ),
        verification,
        VerificationResult(items=(verification,), counts={"UNVERIFIED": 1}),
        ProbabilityInterval(lower=0.2, upper=0.8),
        OutcomeDistribution(
            mean=0.01,
            median=0.01,
            quantiles={0.5: 0.01},
            proportion_up=0.5,
            proportion_up_interval=(0.2, 0.8),
        ),
        StatisticalAnalysis(
            method="synthetic",
            feature_vector=(0.2,),
            n_comparable=3,
            effective_n=2,
            horizon_minutes=60,
            sample_sufficient=False,
        ),
        RegimeAnalysis(
            volatility_regime="NORMAL",
            trend_regime="RANGING",
            regime_probabilities={"RANGING": 1},
            reliability_basis=ReliabilityBasis(method="synthetic", sample_size=2),
            model_version="synthetic",
        ),
        AgentResult(
            agent_name="Technical",
            agent_version="1",
            status="OK",
            as_of_utc=SYNTHETIC_TIME,
            data={"synthetic": True},
            evidence=(synthetic_evidence(),),
        ),
        synthetic_context(),
        TradeProposal(
            market_context_id=7,
            direction="LONG",
            entry_reference_price=Decimal("1.1"),
            stop_price=Decimal("1.0"),
            target_price=Decimal("1.2"),
            max_hold_minutes=60,
            risk_fraction=Decimal("0.005"),
            status="PROPOSED",
            rationale="Synthetic rationale",
        ),
    ]


@pytest.mark.parametrize("model", synthetic_contracts(), ids=lambda model: type(model).__name__)
def test_synthetic_contract_json_round_trip(model: ContractModel) -> None:
    restored = type(model).model_validate_json(model.model_dump_json())
    assert restored == model


def test_synthetic_models_reject_extra_fields_and_reassignment() -> None:
    evidence = synthetic_evidence()
    with pytest.raises(ValidationError, match="Extra inputs"):
        EvidenceRef.model_validate({**evidence.model_dump(), "unexpected": True})
    with pytest.raises(ValidationError, match="frozen"):
        evidence.id = 2  # type: ignore[misc]


def test_synthetic_evidence_role_fits_database_column_limit() -> None:
    evidence = EvidenceRef(
        kind="economic_observation",
        id=1,
        known_time_utc=SYNTHETIC_TIME,
        role="I" * 200,
    )
    assert len(evidence.role or "") == 200
    with pytest.raises(ValidationError, match="at most 200 characters"):
        EvidenceRef(
            kind="economic_observation",
            id=1,
            known_time_utc=SYNTHETIC_TIME,
            role="I" * 201,
        )


def test_synthetic_timestamps_require_timezone_and_normalize_utc() -> None:
    offset = timezone(timedelta(hours=-4))
    evidence = EvidenceRef(
        kind="event", id=1, known_time_utc=datetime(2025, 1, 2, 8, tzinfo=offset)
    )
    assert evidence.known_time_utc == SYNTHETIC_TIME
    assert evidence.known_time_utc.tzinfo is UTC
    with pytest.raises(ValidationError, match="timezone"):
        EvidenceRef(kind="event", id=1, known_time_utc=datetime(2025, 1, 2))


def test_synthetic_future_evidence_is_rejected() -> None:
    future = EvidenceRef(kind="event", id=1, known_time_utc=SYNTHETIC_TIME + timedelta(seconds=1))
    with pytest.raises(ValidationError, match="known after as_of_utc"):
        AgentResult(
            agent_name="News",
            agent_version="1",
            status="OK",
            as_of_utc=SYNTHETIC_TIME,
            data={},
            evidence=(future,),
        )
    payload = synthetic_context().model_dump()
    payload["key_factors"][0]["evidence_refs"] = (future,)
    with pytest.raises(ValidationError, match="known after as_of_utc"):
        MarketContext.model_validate(payload)


def test_synthetic_context_requires_successful_technical_output() -> None:
    payload = synthetic_context().model_dump()
    payload["agent_summaries"][0]["status"] = "FAILED"
    with pytest.raises(ValidationError, match="Technical with OK"):
        MarketContext.model_validate(payload)
    payload["overall_state"] = "INSUFFICIENT_DATA"
    assert MarketContext.model_validate(payload).overall_state == "INSUFFICIENT_DATA"


def test_synthetic_final_analysis_requires_matching_context_and_references() -> None:
    context = synthetic_context()
    payload = {
        "market_context_id": 7,
        "text": "Synthetic explanation",
        "state": "NEUTRAL",
        "claims": [{"text": "Synthetic claim", "evidence_refs": [synthetic_evidence()]}],
        "model_name": "synthetic",
        "prompt_version": "1",
    }
    with pytest.raises(ValidationError, match="requires a market_context"):
        FinalAnalysis.model_validate(payload)
    analysis = FinalAnalysis.model_validate(payload, context={"market_context": context})
    assert (
        FinalAnalysis.model_validate_json(
            analysis.model_dump_json(), context={"market_context": context}
        )
        == analysis
    )
    payload["market_context_id"] = 8
    with pytest.raises(ValidationError, match="does not match"):
        FinalAnalysis.model_validate(payload, context={"market_context": context})
    payload["market_context_id"] = 7
    payload["claims"] = [
        {
            "text": "Synthetic claim",
            "evidence_refs": [EvidenceRef(kind="event", id=99, known_time_utc=SYNTHETIC_TIME)],
        }
    ]
    with pytest.raises(ValidationError, match="unknown or mismatched"):
        FinalAnalysis.model_validate(payload, context={"market_context": context})
    payload["claims"] = []
    with pytest.raises(ValidationError, match="too_short"):
        FinalAnalysis.model_validate(payload, context={"market_context": context})


@pytest.mark.parametrize("score", [-0.01, 1.01, float("nan")])
def test_synthetic_probability_bounds(score: float) -> None:
    with pytest.raises(ValidationError):
        ProbabilityInterval(lower=score, upper=1)
    with pytest.raises(ValidationError, match="lower must not exceed upper"):
        ProbabilityInterval(lower=0.8, upper=0.2)


def test_synthetic_distribution_and_verification_consistency() -> None:
    with pytest.raises(ValidationError, match="effective_n"):
        StatisticalAnalysis(
            method="synthetic",
            feature_vector=(),
            n_comparable=1,
            effective_n=2,
            horizon_minutes=60,
            sample_sufficient=True,
        )
    item = VerificationItem(
        event_id=1, status="VERIFIED", independent_source_count=1, primary_source_present=True
    )
    with pytest.raises(ValidationError, match="counts must match"):
        VerificationResult(items=(item,), counts={"CONFLICTING": 1})
    with pytest.raises(ValidationError, match="only once"):
        VerificationResult(items=(item, item), counts={"VERIFIED": 2})


def test_synthetic_release_surprise_requires_matching_values() -> None:
    with pytest.raises(ValidationError, match="requires actual and forecast"):
        ReleaseView(
            indicator="Synthetic",
            country="US",
            reference_period=date(2025, 1, 1),
            surprise=Decimal("1"),
            known_time_utc=SYNTHETIC_TIME,
            source_id=1,
        )


def test_synthetic_trade_proposal_checks_price_direction_and_risk() -> None:
    payload = {
        "market_context_id": 7,
        "direction": "SHORT",
        "entry_reference_price": "1.1",
        "stop_price": "1.2",
        "target_price": "1.0",
        "max_hold_minutes": 60,
        "risk_fraction": "0.005",
        "status": "PROPOSED",
        "rationale": "Synthetic rationale",
    }
    assert TradeProposal.model_validate(payload).direction == "SHORT"
    with pytest.raises(ValidationError, match="SHORT requires"):
        TradeProposal.model_validate({**payload, "stop_price": "1.0"})
    with pytest.raises(ValidationError):
        TradeProposal.model_validate({**payload, "risk_fraction": "0.06"})

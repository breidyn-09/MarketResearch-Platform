"""Versioned rule-based integration into an evidence-linked MarketContext."""

from __future__ import annotations

from itertools import combinations
from typing import Literal, cast

from pydantic import JsonValue

from marketresearch.agents.base import AgentContext
from marketresearch.config.settings import IntegrationConfig, load_app_config
from marketresearch.schemas.agents import (
    AgentResult,
    RegimeAnalysis,
    StatisticalAnalysis,
)
from marketresearch.schemas.common import AgentStatus, EvidenceRef, MarketState
from marketresearch.schemas.context import AgentSummary, ContextFactor, MarketContext
from marketresearch.schemas.economic import EconomicAnalysis
from marketresearch.schemas.events import GeopoliticalEvent, NewsEvent, VerificationResult
from marketresearch.schemas.market import TechnicalAnalysis

INTEGRATION_VERSION = "1.0.0"


class IntegrationAgent:
    """Apply precedence rules without averaging agent outputs or dropping conflicts."""

    name = "Integration"
    version = INTEGRATION_VERSION
    stage = 40

    def __init__(self, config: IntegrationConfig | None = None) -> None:
        self.config = config if config is not None else load_app_config().integration

    def analyze(self, context: AgentContext) -> AgentResult:
        results = tuple(
            sorted(context.previous_results.values(), key=lambda item: item.agent_name.casefold())
        )
        missing_ids = tuple(
            result.agent_name
            for result in results
            if _output_id(context, result.agent_name) is None
        )
        if missing_ids:
            return AgentResult(
                agent_name=self.name,
                agent_version=self.version,
                status="PARTIAL",
                as_of_utc=context.as_of_utc,
                observation="MarketContext was not assembled because outputs were not persisted.",
                interpretation=(
                    "Every included agent summary needs its persisted AgentOutputId so the "
                    "context can be saved with relational ContextInputs."
                ),
                data={
                    "market_context": None,
                    "missing_agent_output_ids": list(missing_ids),
                    "rule_version": self.version,
                },
                errors=tuple(f"missing persisted output ID for {name}" for name in missing_ids),
            )

        mismatched_cutoffs = tuple(
            result.agent_name for result in results if result.as_of_utc != context.as_of_utc
        )
        if mismatched_cutoffs:
            return AgentResult(
                agent_name=self.name,
                agent_version=self.version,
                status="FAILED",
                as_of_utc=context.as_of_utc,
                data={"market_context": None},
                errors=tuple(
                    f"{name} result cutoff differs from integration cutoff"
                    for name in mismatched_cutoffs
                ),
            )

        result_by_name = {result.agent_name.casefold(): result for result in results}
        technical_result = result_by_name.get("technical")
        statistical_result = result_by_name.get("statistical")
        economic_result = result_by_name.get("economic")
        regime_result = result_by_name.get("regime")
        verification_result = result_by_name.get("verification")
        technical = _technical_analysis(technical_result)
        statistical = _statistical_analysis(statistical_result)
        economic = _economic_analysis(economic_result)
        regime = _regime_analysis(regime_result)
        verification = _verification_analysis(verification_result)

        minimum_evidence_missing: list[str] = []
        insufficient: list[str] = []
        if technical_result is None or technical_result.status == "FAILED":
            minimum_evidence_missing.append("Technical output is missing or failed.")
        elif technical_result.status != "OK" or technical is None:
            minimum_evidence_missing.append(
                "Technical evidence is partial or lacks usable timeframes."
            )
        elif "H1" not in technical.timeframes:
            minimum_evidence_missing.append("Technical output has no H1 timeframe.")
        if statistical_result is None or statistical_result.status == "FAILED":
            minimum_evidence_missing.append("Statistical output is missing or failed.")
        elif statistical is None or not statistical.sample_sufficient:
            minimum_evidence_missing.append(
                "Statistical effective sample is below its configured minimum."
            )
        elif statistical.effective_n < self.config.minimum_statistical_effective_n:
            minimum_evidence_missing.append(
                "Statistical effective sample is below the integration minimum."
            )
        for result in results:
            if result.status == "FAILED":
                insufficient.append(f"{result.agent_name} failed.")
            elif result.status == "PARTIAL":
                insufficient.append(f"{result.agent_name} returned partial evidence.")

        contradictions: list[str] = []
        agreements: list[str] = []
        critical_conflicts = _critical_verification_conflicts(
            verification,
            results,
            self.config.high_importance_threshold,
            contradictions,
        )
        high_confidence_bias_conflicts = _high_confidence_bias_conflicts(
            results,
            statistical,
            economic,
            self.config,
            contradictions,
        )
        critical_conflict = critical_conflicts or high_confidence_bias_conflicts

        technical_direction = (
            technical.timeframe_alignment
            if technical is not None and technical.timeframe_alignment in {"UP", "DOWN"}
            else None
        )
        statistical_direction = _statistical_direction(statistical, self.config)
        economic_direction = _economic_direction(economic)
        if technical is not None and technical.timeframe_alignment in {"MIXED", "UNCLEAR"}:
            contradictions.append(
                f"Technical timeframes are {technical.timeframe_alignment.lower()}."
            )
        if technical_direction is not None and statistical_direction is not None:
            if technical_direction == statistical_direction:
                agreements.append(
                    "Technical and Statistical both indicate "
                    f"{technical_direction.lower()} direction."
                )
            else:
                contradictions.append(
                    f"Technical indicates {technical_direction.lower()} while Statistical "
                    f"indicates {statistical_direction.lower()}."
                )
        else:
            insufficient.append(
                "Technical and Statistical do not provide matching directional evidence."
            )
        if economic is None:
            insufficient.append("Economic stance is unavailable.")
        elif economic.stance == "UNCLEAR":
            insufficient.append(
                "Economic stance is unclear because policy-rate evidence is incomplete."
            )
        elif economic_direction is not None and technical_direction is not None:
            if economic_direction == technical_direction:
                agreements.append(
                    f"Economic stance supports {economic_direction.lower()} direction."
                )
            else:
                contradictions.append(
                    f"Economic stance opposes the {technical_direction.lower()} "
                    "technical direction."
                )

        reliability = regime.signal_reliability if regime is not None else None
        if reliability is None:
            insufficient.append("Regime signal reliability is unavailable.")
        elif reliability < self.config.signal_reliability_threshold:
            insufficient.append(
                "Regime signal reliability is below the configured integration threshold."
            )

        if minimum_evidence_missing:
            overall_state: MarketState = "INSUFFICIENT_DATA"
        elif critical_conflict:
            overall_state = "CONFLICTING"
        elif reliability is None or reliability < self.config.signal_reliability_threshold:
            overall_state = "WAIT"
        elif (
            technical_direction == "UP"
            and statistical_direction == "UP"
            and economic is not None
            and economic_direction != "DOWN"
        ):
            overall_state = "BULLISH"
        elif (
            technical_direction == "DOWN"
            and statistical_direction == "DOWN"
            and economic is not None
            and economic_direction != "UP"
        ):
            overall_state = "BEARISH"
        else:
            overall_state = "NEUTRAL"

        summaries: list[AgentSummary] = []
        factors: list[ContextFactor] = []
        evidence_by_id: dict[tuple[str, int], EvidenceRef] = {}
        for result in results:
            output_id = _output_id(context, result.agent_name)
            if output_id is None:
                continue
            output_ref = EvidenceRef(
                kind="agent_output",
                id=output_id,
                known_time_utc=result.as_of_utc,
                role=result.agent_name,
            )
            for reference in result.evidence:
                evidence_by_id[reference.identity] = reference
            evidence_by_id[output_ref.identity] = output_ref
            summaries.append(
                AgentSummary(
                    agent_name=result.agent_name,
                    agent_output_id=output_id,
                    status=result.status,
                    as_of_utc=result.as_of_utc,
                    confidence=result.confidence,
                    bias=result.bias,
                    evidence=result.evidence,
                )
            )
            factor_refs = result.evidence or (output_ref,)
            factor_text = result.observation or f"{result.agent_name} returned {result.status}."
            factors.append(ContextFactor(text=factor_text, evidence_refs=factor_refs))

        if verification is not None:
            for item in verification.items:
                if item.status == "VERIFIED":
                    agreements.append(
                        f"Event {item.event_id} passed the configured provenance rule."
                    )
                elif item.status in {"CONFLICTING", "OUTDATED", "UNVERIFIED"}:
                    contradictions.extend(item.contradictions)
                    if item.status == "UNVERIFIED":
                        insufficient.append(f"Event {item.event_id} remains unverified.")
                    elif item.status == "OUTDATED":
                        insufficient.append(f"Event {item.event_id} is outdated.")
            contradicted_claims = tuple(
                claim for claim in verification.claims if claim.status == "CONTRADICTED"
            )
            if contradicted_claims:
                contradictions.extend(
                    f"Claim {claim.claim_id} has contradictory evidence: {claim.claim_text[:180]}"
                    for claim in contradicted_claims[:20]
                )
                if len(contradicted_claims) > 20:
                    contradictions.append(
                        f"{len(contradicted_claims) - 20} additional claim contradictions "
                        "are recorded in Verification."
                    )
            matched_count = sum(
                claim.status in {"MATCH", "CORROBORATED"} for claim in verification.claims
            )
            compatible_count = sum(
                claim.status == "COMPATIBLE" for claim in verification.claims
            )
            unverified_count = sum(
                claim.status == "UNVERIFIED" for claim in verification.claims
            )
            insufficient_claim_count = sum(
                claim.status == "INSUFFICIENT_EVIDENCE" for claim in verification.claims
            )
            if matched_count:
                agreements.append(
                    f"{matched_count} claim(s) have matching text or structured values; "
                    "publication lineage may be shared and a match does not establish truth."
                )
            if compatible_count:
                agreements.append(
                    f"{compatible_count} claim(s) are compatible on extracted "
                    "actor/action/target "
                    "fields, with some details missing."
                )
            if unverified_count:
                insufficient.append(
                    f"{unverified_count} structured claim(s) lack an independent comparison "
                    "or cutoff-safe baseline."
                )
            if insufficient_claim_count:
                insufficient.append(
                    f"{insufficient_claim_count} extracted claim(s) cannot be safely compared "
                    "with available evidence."
                )
            for claim in verification.claims[:50]:
                source = claim.source_url or "source URL unavailable"
                source_name = claim.source_name or "source name unavailable"
                origin = claim.original_source_url or "original source unresolved"
                extraction_confidence = (
                    f"{claim.extraction_confidence:.2f}"
                    if claim.extraction_confidence is not None
                    else "unavailable for this stored extraction"
                )
                factors.append(
                    ContextFactor(
                        text=(
                            f"Claim {claim.claim_id}: {claim.status}; extraction confidence="
                            f"{extraction_confidence}; source={source_name} ({source}); "
                            f"origin={origin}; "
                            f"basis={' / '.join(claim.comparison_basis) or 'none'}. "
                            f"{claim.claim_text[:220]}"
                        ),
                        evidence_refs=claim.evidence,
                    )
                )
            if len(verification.claims) > 50:
                insufficient.append(
                    f"{len(verification.claims) - 50} additional claim assessments remain in "
                    "the Verification output with their source links."
                )

        market_context = MarketContext(
            asset=context.asset,
            as_of_utc=context.as_of_utc,
            overall_state=overall_state,
            regime=regime,
            agreements=tuple(dict.fromkeys(agreements)),
            contradictions=tuple(dict.fromkeys(item for item in contradictions if item)),
            insufficient_information=tuple(
                dict.fromkeys((*minimum_evidence_missing, *insufficient))
            ),
            agent_summaries=tuple(summaries),
            key_factors=tuple(factors),
        )
        source_errors = tuple(
            f"{result.agent_name}: {error}"
            for result in results
            if result.status != "OK"
            for error in result.errors
        )
        agent_status: AgentStatus = (
            "PARTIAL"
            if overall_state == "INSUFFICIENT_DATA"
            or any(result.status != "OK" for result in results)
            else "OK"
        )
        state_bias = (
            1.0
            if overall_state == "BULLISH"
            else -1.0
            if overall_state == "BEARISH"
            else 0.0
            if overall_state == "NEUTRAL"
            else None
        )
        return AgentResult(
            agent_name=self.name,
            agent_version=self.version,
            status=agent_status,
            as_of_utc=context.as_of_utc,
            observation=(
                f"Integrated market state={overall_state} "
                f"from {len(results)} agent outputs."
            ),
            interpretation=(
                "The state follows versioned precedence rules. Inputs remain separately cited; "
                "conflicts are recorded instead of averaged away."
            ),
            bias=state_bias,
            data={
                "market_context": cast(JsonValue, market_context.model_dump(mode="json")),
                "rule_version": self.version,
                "critical_conflict": critical_conflict,
            },
            evidence=tuple(sorted(evidence_by_id.values(), key=lambda item: (item.kind, item.id))),
            errors=source_errors,
        )


def _output_id(context: AgentContext, agent_name: str) -> int | None:
    normalized = agent_name.casefold()
    return next(
        (
            output_id
            for name, output_id in context.previous_output_ids.items()
            if name.casefold() == normalized
        ),
        None,
    )


def _technical_analysis(result: AgentResult | None) -> TechnicalAnalysis | None:
    raw = result.data.get("analysis") if result is not None else None
    return TechnicalAnalysis.model_validate(raw) if isinstance(raw, dict) else None


def _statistical_analysis(result: AgentResult | None) -> StatisticalAnalysis | None:
    raw = result.data.get("analysis") if result is not None else None
    return StatisticalAnalysis.model_validate(raw) if isinstance(raw, dict) else None


def _economic_analysis(result: AgentResult | None) -> EconomicAnalysis | None:
    raw = result.data.get("analysis") if result is not None else None
    return EconomicAnalysis.model_validate(raw) if isinstance(raw, dict) else None


def _regime_analysis(result: AgentResult | None) -> RegimeAnalysis | None:
    raw = result.data.get("analysis") if result is not None else None
    return RegimeAnalysis.model_validate(raw) if isinstance(raw, dict) else None


def _verification_analysis(result: AgentResult | None) -> VerificationResult | None:
    raw = result.data.get("verification") if result is not None else None
    return VerificationResult.model_validate(raw) if isinstance(raw, dict) else None


def _statistical_direction(
    analysis: StatisticalAnalysis | None,
    config: IntegrationConfig,
) -> Literal["UP", "DOWN"] | None:
    if analysis is None or not analysis.sample_sufficient or analysis.outcome_distribution is None:
        return None
    proportion_up = analysis.outcome_distribution.proportion_up
    lower, upper = analysis.outcome_distribution.proportion_up_interval
    if proportion_up >= config.statistical_directional_threshold and lower > 0.5:
        return "UP"
    if proportion_up <= 1 - config.statistical_directional_threshold and upper < 0.5:
        return "DOWN"
    return None


def _economic_direction(
    analysis: EconomicAnalysis | None,
) -> Literal["UP", "DOWN"] | None:
    if analysis is None:
        return None
    if analysis.stance == "EUR_SUPPORTIVE":
        return "UP"
    if analysis.stance == "USD_SUPPORTIVE":
        return "DOWN"
    return None


def _event_importance(results: tuple[AgentResult, ...]) -> dict[int, float]:
    importance: dict[int, float] = {}
    for result in results:
        if result.agent_name.casefold() not in {"news", "geopolitical"}:
            continue
        raw_events = result.data.get("events")
        if not isinstance(raw_events, list):
            continue
        model = GeopoliticalEvent if result.agent_name.casefold() == "geopolitical" else NewsEvent
        for raw in raw_events:
            if not isinstance(raw, dict):
                continue
            event = model.model_validate(raw)
            importance[event.event_id] = event.importance
    return importance


def _critical_verification_conflicts(
    verification: VerificationResult | None,
    results: tuple[AgentResult, ...],
    threshold: float,
    contradictions: list[str],
) -> bool:
    if verification is None:
        return False
    importance = _event_importance(results)
    critical = False
    for item in verification.items:
        if item.status != "CONFLICTING":
            continue
        contradictions.extend(item.contradictions)
        event_importance = importance.get(item.event_id, 0.0)
        if event_importance >= threshold:
            critical = True
            contradictions.append(
                f"High-importance event {item.event_id} has unresolved source conflicts "
                f"(importance={event_importance:.2f})."
            )
    for claim in verification.claims:
        if claim.status != "CONTRADICTED":
            continue
        event_importance = importance.get(claim.event_id, 0.0)
        if event_importance >= threshold:
            critical = True
            contradictions.append(
                f"High-importance event {claim.event_id} includes contradicted claim "
                f"{claim.claim_id} (importance={event_importance:.2f})."
            )
    return critical


def _high_confidence_bias_conflicts(
    results: tuple[AgentResult, ...],
    statistical: StatisticalAnalysis | None,
    economic: EconomicAnalysis | None,
    config: IntegrationConfig,
    contradictions: list[str],
) -> bool:
    directions: list[tuple[str, Literal["UP", "DOWN"]]] = []
    for result in results:
        if result.confidence is None or result.confidence < config.high_confidence_threshold:
            continue
        if result.bias is not None and abs(result.bias) > 1e-9:
            directions.append((result.agent_name, "UP" if result.bias > 0 else "DOWN"))
        if result.agent_name.casefold() == "statistical" and result.bias is None:
            direction = _statistical_direction(statistical, config)
            if direction is not None:
                directions.append((result.agent_name, direction))
        if result.agent_name.casefold() == "economic" and result.bias is None:
            direction = _economic_direction(economic)
            if direction is not None:
                directions.append((result.agent_name, direction))
    conflict = False
    for (left_name, left_direction), (right_name, right_direction) in combinations(directions, 2):
        if left_direction != right_direction:
            conflict = True
            contradictions.append(
                f"High-confidence directional disagreement: {left_name}={left_direction}, "
                f"{right_name}={right_direction}."
            )
    return conflict

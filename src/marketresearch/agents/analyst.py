"""Evidence-citing Analyst with strict validation and deterministic fallback."""

from __future__ import annotations

import json
import re
from decimal import Decimal, InvalidOperation
from typing import cast

from pydantic import Field, JsonValue

from marketresearch.agents.base import AgentContext
from marketresearch.config.settings import Settings
from marketresearch.llm.client import LlmClient
from marketresearch.llm.ollama import OllamaChatClient
from marketresearch.schemas.agents import AgentResult
from marketresearch.schemas.common import AgentStatus, ContractModel, EvidenceRef
from marketresearch.schemas.context import AnalysisClaim, FinalAnalysis, MarketContext

ANALYST_VERSION = "1.0.0"
PROMPT_VERSION = "analyst-v1.0.0"
_NUMBER_PATTERN = re.compile(
    r"(?<![\w.])[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?%?(?!\w|\.\d)"
)
_ISO_DATETIME_PATTERN = re.compile(
    r"\b\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})\b"
)


class _DraftClaim(ContractModel):
    text: str = Field(min_length=1)
    evidence_ids: tuple[str, ...] = Field(min_length=1)


class _AnalysisDraft(ContractModel):
    text: str = Field(min_length=1)
    claims: tuple[_DraftClaim, ...] = Field(min_length=1)


class AnalystAgent:
    """Generate a contextual explanation and reject unsupported numbers or citations."""

    name = "Analyst"
    version = ANALYST_VERSION
    stage = 50

    def __init__(
        self,
        client: LlmClient | None = None,
        *,
        model_name: str | None = None,
        unavailable_reason: str | None = None,
    ) -> None:
        self.client = client
        self.model_name = model_name or (
            client.model_name if client is not None else "deterministic-template-v1"
        )
        self.unavailable_reason = unavailable_reason or "no local LLM client is configured"

    def analyze(self, context: AgentContext) -> AgentResult:
        market_context = _read_market_context(context)
        if market_context is None:
            return self._unavailable(context, "MarketContext input is missing or invalid.")
        if market_context.as_of_utc != context.as_of_utc:
            return self._unavailable(context, "MarketContext cutoff differs from Analyst cutoff.")
        if market_context.market_context_id is None:
            return self._unavailable(
                context,
                "MarketContext must be persisted before Analyst can create FinalAnalysis.",
            )
        if not market_context.evidence_catalog():
            return self._unavailable(context, "Persisted MarketContext has no citable evidence.")

        fallback_reason: str | None = None
        final_analysis: FinalAnalysis | None = None
        if self.client is not None:
            try:
                draft = self._generate_draft(market_context)
                final_analysis = _finalize_draft(
                    draft,
                    market_context,
                    model_name=self.model_name,
                )
            except Exception as exc:
                fallback_reason = f"LLM output rejected: {str(exc)[:240]}"
        else:
            fallback_reason = self.unavailable_reason

        if final_analysis is None:
            final_analysis = _deterministic_analysis(market_context)
        status: AgentStatus = "PARTIAL" if fallback_reason else "OK"
        return AgentResult(
            agent_name=self.name,
            agent_version=self.version,
            status=status,
            as_of_utc=context.as_of_utc,
            observation=(
                "Deterministic evidence-linked explanation generated."
                if fallback_reason
                else "LLM explanation passed evidence and numeric validation."
            ),
            interpretation=(
                "The Analyst summarizes only the persisted MarketContext and does not add "
                "facts or recommendations."
            ),
            data={
                "analysis": cast(JsonValue, final_analysis.model_dump(mode="json")),
                "fallback_reason": fallback_reason,
                "prompt_version": PROMPT_VERSION,
            },
            evidence=_analysis_evidence(final_analysis),
            errors=(fallback_reason,) if fallback_reason else (),
        )

    def _generate_draft(self, market_context: MarketContext) -> _AnalysisDraft:
        if self.client is None:
            raise RuntimeError(self.unavailable_reason)
        evidence = _context_evidence(market_context)
        allowed_ids = tuple(sorted(evidence))
        prompt = _prompt(market_context, allowed_ids)
        response_schema = cast(dict[str, object], _AnalysisDraft.model_json_schema())
        response = self.client.generate(prompt, response_schema=response_schema)
        return _AnalysisDraft.model_validate_json(response)

    def _unavailable(self, context: AgentContext, reason: str) -> AgentResult:
        return AgentResult(
            agent_name=self.name,
            agent_version=self.version,
            status="PARTIAL",
            as_of_utc=context.as_of_utc,
            observation="Analyst did not generate an explanation.",
            interpretation=reason,
            data={"analysis": None, "prompt_version": PROMPT_VERSION},
            errors=(reason,),
        )


def analyst_from_settings(settings: Settings) -> AnalystAgent:
    """Use local Ollama only when a model was explicitly configured."""
    if settings.llm_backend.casefold() != "ollama":
        return AnalystAgent(
            unavailable_reason=f"LLM backend {settings.llm_backend!r} has no configured adapter"
        )
    if settings.ollama_model is None or not settings.ollama_model.strip():
        return AnalystAgent(
            unavailable_reason="OLLAMA_MODEL is unset; using deterministic fallback"
        )
    client = OllamaChatClient(settings.ollama_model)
    return AnalystAgent(client, model_name=settings.ollama_model)


def _read_market_context(context: AgentContext) -> MarketContext | None:
    raw = context.data.get("market_context")
    if isinstance(raw, MarketContext):
        return raw
    if isinstance(raw, dict):
        return MarketContext.model_validate(raw)
    return None


def _context_evidence(market_context: MarketContext) -> dict[str, EvidenceRef]:
    refs: dict[tuple[str, int], EvidenceRef] = {}
    for summary in market_context.agent_summaries:
        output_ref = EvidenceRef(
            kind="agent_output",
            id=summary.agent_output_id,
            known_time_utc=summary.as_of_utc,
            role=summary.agent_name,
        )
        refs[output_ref.identity] = output_ref
        for reference in summary.evidence:
            refs[reference.identity] = reference
    for factor in market_context.key_factors:
        for reference in factor.evidence_refs:
            refs[reference.identity] = reference
    return {f"{kind}:{record_id}": reference for (kind, record_id), reference in refs.items()}


def _prompt(market_context: MarketContext, allowed_ids: tuple[str, ...]) -> str:
    context_json = market_context.model_dump_json(indent=2)
    evidence_json = json.dumps(allowed_ids, ensure_ascii=False)
    return (
        "You are the MarketResearch Analyst. Use only the supplied MarketContext JSON. "
        "Do not add outside facts, infer causality, or recommend a trade. Distinguish reports, "
        "verified information, and hypotheses. State uncertainty and preserve contradictions. "
        "Every claim must cite one or more exact evidence IDs from the allowlist. Return only "
        "JSON matching the supplied response schema.\n\n"
        f"Allowed evidence IDs: {evidence_json}\n\n"
        f"MarketContext JSON:\n{context_json}"
    )


def _finalize_draft(
    draft: _AnalysisDraft,
    market_context: MarketContext,
    *,
    model_name: str,
) -> FinalAnalysis:
    if market_context.market_context_id is None:
        raise ValueError("MarketContext is not persisted")
    evidence = _context_evidence(market_context)
    _validate_numbers((draft.text, *(claim.text for claim in draft.claims)), market_context)
    claims: list[AnalysisClaim] = []
    for draft_claim in draft.claims:
        refs: list[EvidenceRef] = []
        for evidence_id in draft_claim.evidence_ids:
            reference = evidence.get(evidence_id)
            if reference is None:
                raise ValueError(f"unknown evidence ID {evidence_id}")
            refs.append(reference)
        claims.append(AnalysisClaim(text=draft_claim.text, evidence_refs=tuple(refs)))
    return FinalAnalysis.model_validate(
        {
            "market_context_id": market_context.market_context_id,
            "text": draft.text,
            "state": market_context.overall_state,
            "confidence": market_context.overall_confidence,
            "claims": tuple(claims),
            "model_name": model_name,
            "prompt_version": PROMPT_VERSION,
        },
        context={"market_context": market_context},
    )


def _deterministic_analysis(market_context: MarketContext) -> FinalAnalysis:
    if market_context.market_context_id is None:
        raise ValueError("MarketContext is not persisted")
    evidence = _context_evidence(market_context)
    refs = tuple(evidence[key] for key in sorted(evidence))
    if not refs:
        raise ValueError("MarketContext has no evidence references")
    lines = [
        f"At {market_context.as_of_utc.isoformat()}, the integrated state for "
        f"{market_context.asset} is {market_context.overall_state}."
    ]
    for factor in market_context.key_factors:
        lines.append(factor.text)
    if market_context.contradictions:
        lines.append("Contradictions remain: " + "; ".join(market_context.contradictions))
    if market_context.insufficient_information:
        lines.append(
            "Information limits: " + "; ".join(market_context.insufficient_information)
        )
    state_claim = AnalysisClaim(
        text=f"The integrated state is {market_context.overall_state}.",
        evidence_refs=refs,
    )
    factor_claims = tuple(
        AnalysisClaim(text=factor.text, evidence_refs=factor.evidence_refs)
        for factor in market_context.key_factors
    )
    claims = (state_claim, *factor_claims)
    _validate_numbers(tuple(lines) + tuple(claim.text for claim in claims), market_context)
    return FinalAnalysis.model_validate(
        {
            "market_context_id": market_context.market_context_id,
            "text": "\n".join(lines),
            "state": market_context.overall_state,
            "confidence": market_context.overall_confidence,
            "claims": claims,
            "model_name": "deterministic-template-v1",
            "prompt_version": PROMPT_VERSION,
        },
        context={"market_context": market_context},
    )


def _validate_numbers(texts: tuple[str, ...], market_context: MarketContext) -> None:
    context_numbers = _number_values(market_context.model_dump_json())
    unsupported = sorted(
        {
            number
            for text in texts
            for number in _number_values(text)
            if number not in context_numbers
        }
    )
    if unsupported:
        raise ValueError(f"unsupported numeric values: {', '.join(unsupported)}")


def _number_values(text: str) -> set[str]:
    normalized: set[str] = set()
    # Timestamps identify the analysis cutoff; their date, fractional seconds, and
    # UTC offset are metadata rather than market claims. Python and JSON serialize
    # UTC offsets differently (+00:00 vs Z), so validate them outside numeric facts.
    without_timestamps = _ISO_DATETIME_PATTERN.sub(" ", text)
    for match in _NUMBER_PATTERN.findall(without_timestamps):
        token = match.rstrip("%").replace(",", "")
        try:
            number = Decimal(token)
        except InvalidOperation:
            continue
        if number.is_finite():
            normalized.add(format(number.normalize(), "f"))
    return normalized


def _analysis_evidence(analysis: FinalAnalysis) -> tuple[EvidenceRef, ...]:
    refs = {
        reference.identity: reference
        for claim in analysis.claims
        for reference in claim.evidence_refs
    }
    return tuple(sorted(refs.values(), key=lambda item: (item.kind, item.id)))

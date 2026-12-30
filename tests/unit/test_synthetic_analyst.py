"""Synthetic structured-output, evidence, and fallback checks for T24."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import cast

import pytest

from marketresearch.agents.analyst import AnalystAgent
from marketresearch.agents.base import AgentContext
from marketresearch.llm.ollama import OllamaChatClient
from marketresearch.schemas.agents import AgentResult
from marketresearch.schemas.context import AgentSummary, FinalAnalysis, MarketContext


class _FakeClient:
    model_name = "fake-local-model"

    def __init__(self, response: str) -> None:
        self.response = response
        self.last_prompt: str | None = None
        self.last_schema: dict[str, object] | None = None

    def generate(self, prompt: str, *, response_schema: dict[str, object]) -> str:
        self.last_prompt = prompt
        self.last_schema = response_schema
        return self.response


def _market_context(cutoff: datetime | None = None) -> MarketContext:
    as_of = cutoff or datetime(2026, 12, 18, 12, tzinfo=UTC)
    return MarketContext(
        market_context_id=90,
        asset="EURUSD",
        as_of_utc=as_of,
        overall_state="INSUFFICIENT_DATA",
        overall_confidence=0.2,
        insufficient_information=("Technical history is incomplete.",),
        agent_summaries=(
            AgentSummary(
                agent_name="Technical",
                agent_output_id=10,
                status="PARTIAL",
                as_of_utc=as_of,
            ),
        ),
    )


def _context(market_context: MarketContext | None = None) -> AgentContext:
    data: dict[str, object] = {}
    as_of = datetime(2026, 12, 18, 12, tzinfo=UTC)
    if market_context is not None:
        data["market_context"] = market_context
        as_of = market_context.as_of_utc
    return AgentContext(asset="EURUSD", asset_id=1, as_of_utc=as_of, mode="BACKTEST", data=data)


def _analysis(result: AgentResult, market_context: MarketContext) -> FinalAnalysis:
    return FinalAnalysis.model_validate(
        result.data["analysis"], context={"market_context": market_context}
    )


def _response(
    *,
    text: str = "The integrated assessment remains uncertain.",
    evidence_id: str = "agent_output:10",
) -> str:
    return json.dumps(
        {
            "text": text,
            "claims": [{"text": text, "evidence_ids": [evidence_id]}],
        }
    )


def test_analyst_accepts_structured_output_with_context_evidence() -> None:
    client = _FakeClient(_response())
    result = AnalystAgent(client).analyze(_context(_market_context()))

    analysis = _analysis(result, _market_context())
    assert result.status == "OK"
    assert analysis.model_name == "fake-local-model"
    assert analysis.claims[0].evidence_refs[0].id == 10
    assert client.last_prompt is not None
    assert "agent_output:10" in client.last_prompt
    assert client.last_schema is not None


@pytest.mark.parametrize(
    "response",
    (
        _response(text="The integrated assessment changed by 2025."),
        _response(evidence_id="event:999"),
        "not-json",
    ),
)
def test_analyst_rejects_unsupported_output_and_uses_deterministic_fallback(
    response: str,
) -> None:
    result = AnalystAgent(_FakeClient(response)).analyze(_context(_market_context()))

    analysis = _analysis(result, _market_context())
    assert result.status == "PARTIAL"
    assert analysis.model_name == "deterministic-template-v1"
    assert "2025" not in analysis.text
    assert result.errors


def test_analyst_uses_deterministic_fallback_without_a_configured_model() -> None:
    result = AnalystAgent().analyze(_context(_market_context()))

    analysis = _analysis(result, _market_context())
    assert result.status == "PARTIAL"
    assert analysis.model_name == "deterministic-template-v1"
    assert analysis.state == "INSUFFICIENT_DATA"


def test_analyst_fallback_accepts_iso_cutoff_with_microseconds() -> None:
    cutoff = datetime(2026, 12, 24, 7, 58, 26, 582621, tzinfo=UTC)
    market_context = _market_context(cutoff)

    result = AnalystAgent().analyze(_context(market_context))

    analysis = _analysis(result, market_context)
    assert analysis.text.startswith(f"At {cutoff.isoformat()},")
    assert result.status == "PARTIAL"


@pytest.mark.parametrize(
    "market_context,reason",
    (
        (None, "missing or invalid"),
        (_market_context().model_copy(update={"market_context_id": None}), "must be persisted"),
    ),
)
def test_analyst_requires_persisted_context(
    market_context: MarketContext | None, reason: str
) -> None:
    result = AnalystAgent().analyze(_context(market_context))

    assert result.status == "PARTIAL"
    assert reason in result.interpretation
    assert result.data["analysis"] is None


def test_ollama_client_uses_non_streaming_schema_request(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, object] = {}

    class _Response:
        def __enter__(self) -> _Response:
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def read(self, limit: int) -> bytes:
            captured["read_limit"] = limit
            return b'{"message":{"content":"structured output"}}'

    class _Opener:
        def open(self, request: object, *, timeout: float) -> _Response:
            captured["request"] = request
            captured["timeout"] = timeout
            return _Response()

    monkeypatch.setattr("marketresearch.llm.ollama.build_opener", lambda *_handlers: _Opener())
    client = OllamaChatClient("test-model")
    response = client.generate("prompt", response_schema={"type": "object"})

    request = cast(object, captured["request"])
    assert response == "structured output"
    assert request.full_url == "http://127.0.0.1:11434/api/chat"
    payload = json.loads(cast(bytes, request.data).decode("utf-8"))
    assert payload["stream"] is False
    assert payload["format"] == {"type": "object"}
    assert payload["model"] == "test-model"


@pytest.mark.parametrize(
    "url",
    (
        "https://127.0.0.1:11434",
        "http://ollama.example:11434",
        "http://user:password@127.0.0.1:11434",
    ),
)
def test_ollama_client_rejects_non_loopback_or_credential_urls(url: str) -> None:
    with pytest.raises(ValueError, match="local loopback"):
        OllamaChatClient("test-model", base_url=url)

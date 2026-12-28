"""Synthetic staged-runner tests, including failure isolation and recording."""

from __future__ import annotations

from datetime import UTC, datetime

from marketresearch.agents.base import AgentContext
from marketresearch.orchestrator.runner import AgentRunner
from marketresearch.schemas.agents import AgentResult


class SyntheticRecorder:
    """Keep agent results in memory with deterministic output IDs."""

    def __init__(self) -> None:
        self.saved: list[AgentResult] = []

    def save(self, result: AgentResult) -> int:
        self.saved.append(result)
        return len(self.saved)


class HealthyAgent:
    name = "healthy"
    version = "test-1"
    stage = 2

    def __init__(self) -> None:
        self.received_previous: AgentResult | None = None
        self.received_previous_output_id: int | None = None

    def analyze(self, context: AgentContext) -> AgentResult:
        self.received_previous = context.result_for("broken")
        self.received_previous_output_id = context.previous_output_ids.get("broken")
        return AgentResult(
            agent_name=self.name,
            agent_version=self.version,
            status="OK",
            as_of_utc=context.as_of_utc,
            observation="continued after earlier failure",
            confidence=0.5,
            data={"received_failure": self.received_previous is not None},
        )


class BrokenAgent:
    name = "broken"
    version = "test-1"
    stage = 1

    def analyze(self, context: AgentContext) -> AgentResult:
        del context
        raise RuntimeError("marked synthetic failure")


def test_synthetic_runner_records_failure_and_continues_in_stage_order() -> None:
    recorder = SyntheticRecorder()
    healthy = HealthyAgent()
    runner = AgentRunner([healthy, BrokenAgent()], recorder=recorder)
    cutoff = datetime(2026, 12, 18, 12, tzinfo=UTC)
    context = AgentContext(asset="EURUSD", asset_id=1, as_of_utc=cutoff, mode="BACKTEST")

    cycle = runner.run(context)

    assert cycle.status == "PARTIAL"
    assert [output.result.agent_name for output in cycle.outputs] == ["broken", "healthy"]
    assert cycle.outputs[0].result.status == "FAILED"
    assert cycle.outputs[0].result.errors == ("RuntimeError: marked synthetic failure",)
    assert cycle.outputs[0].output_id == 1
    assert cycle.outputs[1].result.status == "OK"
    assert cycle.outputs[1].output_id == 2
    assert healthy.received_previous is not None
    assert healthy.received_previous.status == "FAILED"
    assert healthy.received_previous_output_id == 1
    assert recorder.saved == list(cycle.results)


def test_synthetic_runner_captures_result_identity_mismatch() -> None:
    class WrongNameAgent:
        name = "expected"
        version = "test-1"
        stage = 1

        def analyze(self, context: AgentContext) -> AgentResult:
            return AgentResult(
                agent_name="different",
                agent_version=self.version,
                status="OK",
                as_of_utc=context.as_of_utc,
                data={},
            )

    cutoff = datetime(2026, 12, 18, 12, tzinfo=UTC)
    cycle = AgentRunner([WrongNameAgent()]).run(
        AgentContext(asset="EURUSD", asset_id=1, as_of_utc=cutoff, mode="LIVE")
    )

    assert cycle.status == "FAILED"
    assert cycle.results[0].status == "FAILED"
    assert "result name differs" in cycle.results[0].errors[0]

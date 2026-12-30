"""Agent results and their time-qualified evidence links."""

from __future__ import annotations

import json
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal

from marketresearch.db.repositories.base import (
    Repository,
    RepositoryIntegrityError,
    columns_for,
    require_inserted,
    sql_cutoff,
)
from marketresearch.db.repositories.records import AgentOutput, AgentOutputInput, EvidenceLink
from marketresearch.db.repositories.runs import RunsRepository
from marketresearch.schemas.agents import AgentResult
from marketresearch.schemas.common import ContractModel, EvidenceRef, PositiveId, UtcDatetime


class _KnownTime(ContractModel):
    known_time_utc: UtcDatetime


def _score(value: float | None) -> Decimal | None:
    if value is None:
        return None
    return Decimal(str(value)).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


class AgentOutputsRepository(Repository):
    def get_output(self, output_id: int, *, as_of: datetime) -> AgentOutput | None:
        cutoff = sql_cutoff(as_of)
        return self._one(
            AgentOutput,
            f"""SELECT {columns_for(AgentOutput, "o")} FROM dbo.AgentOutputs AS o
                JOIN dbo.AnalysisRuns AS r ON r.RunId = o.RunId
                WHERE o.AgentOutputId = ? AND o.AnalysisTimeUtc <= ? AND r.AsOfUtc <= ?""",
            output_id,
            cutoff,
            cutoff,
        )

    def get_reference(
        self,
        kind: str,
        record_id: int,
        *,
        as_of: datetime,
        role: str | None = None,
    ) -> EvidenceRef | None:
        """Resolve an evidence ID against its actual stored availability time."""
        tables = {
            "market_data": ("MarketData", "MarketDataId", "KnownTimeUtc"),
            "economic_observation": ("EconomicObservations", "ObservationId", "KnownTimeUtc"),
            "economic_release": ("EconomicReleases", "ReleaseId", "KnownTimeUtc"),
            "event": ("Events", "EventId", "KnownTimeUtc"),
            "claim": ("EventClaims", "ClaimId", "KnownTimeUtc"),
            "agent_output": ("AgentOutputs", "AgentOutputId", "AnalysisTimeUtc"),
        }
        if kind not in tables:
            raise ValueError(f"unknown evidence kind {kind}")
        table, key, time = tables[kind]
        join = ""
        run_filter = "AND r.AsOfUtc <= ?" if kind == "agent_output" else ""
        params: tuple[object, ...]
        if kind == "agent_output":
            join = "JOIN dbo.AnalysisRuns AS r ON r.RunId = t.RunId"
        elif kind == "claim":
            join = (
                "JOIN dbo.EventSources AS es ON es.EventSourceId = t.EventSourceId "
                "JOIN dbo.Events AS e ON e.EventId = es.EventId "
                "JOIN dbo.Sources AS src ON src.SourceId = es.SourceId"
            )
            run_filter = (
                "AND t.AvailableTimeUtc <= ? AND t.ObservedTimeUtc <= ? "
                "AND t.ExtractedTimeUtc <= ? AND es.KnownTimeUtc <= ? "
                "AND e.KnownTimeUtc <= ? AND src.CreatedAtUtc <= ?"
            )
        if kind == "market_data":
            run_filter = "AND t.IsClosedBar = 1"
        cutoff = sql_cutoff(as_of)
        if kind == "agent_output":
            params = (record_id, cutoff, cutoff)
        elif kind == "claim":
            params = (record_id, cutoff, cutoff, cutoff, cutoff, cutoff, cutoff, cutoff)
        else:
            params = (record_id, cutoff)
        row = self._one(
            _KnownTime,
            f"""SELECT t.[{time}] AS known_time_utc FROM dbo.[{table}] AS t {join}
                WHERE t.[{key}] = ? AND t.[{time}] <= ? {run_filter}""",
            *params,
        )
        if row is None:
            return None
        return EvidenceRef.model_validate(
            {"kind": kind, "id": record_id, "known_time_utc": row.known_time_utc, "role": role}
        )

    def add_output(
        self,
        run_id: int,
        result: AgentResult,
        *,
        model_name: str | None = None,
    ) -> int:
        run = RunsRepository(self.connection).get_run(run_id, as_of=result.as_of_utc)
        if run is None or run.as_of_utc != result.as_of_utc or run.status != "RUNNING":
            raise RepositoryIntegrityError(
                "agent result requires a running run with the same cutoff"
            )
        identities = [(ref.identity, ref.role) for ref in result.evidence]
        if len(identities) != len(set(identities)):
            raise RepositoryIntegrityError("duplicate evidence links")
        for ref in result.evidence:
            stored = self.get_reference(ref.kind, ref.id, as_of=result.as_of_utc, role=ref.role)
            if stored is None or stored.known_time_utc != ref.known_time_utc:
                raise RepositoryIntegrityError(
                    "evidence is missing or its known time does not match"
                )
        record = AgentOutputInput(
            run_id=run_id,
            agent_name=result.agent_name,
            agent_version=result.agent_version,
            model_name=model_name,
            status=result.status,
            asset_id=run.asset_id,
            analysis_time_utc=result.as_of_utc,
            observation=result.observation,
            interpretation=result.interpretation,
            confidence_score=_score(result.confidence),
            bias_score=_score(result.bias),
            data_json=json.dumps(result.data, ensure_ascii=False),
            error_message=json.dumps(result.errors, ensure_ascii=False),
            result_json=result.model_dump_json(),
        )
        keys = {
            "market_data": "market_data_id",
            "economic_observation": "observation_id",
            "economic_release": "release_id",
            "event": "event_id",
            "claim": "claim_id",
            "agent_output": "upstream_agent_output_id",
        }
        self._execute("SET XACT_ABORT OFF")
        self._execute("SAVE TRANSACTION SaveAgentOutput")
        try:
            output_id = require_inserted(
                self._insert("AgentOutputs", record, "agent_output_id")
            )
            for ref in result.evidence:
                link = EvidenceLink.model_validate({keys[ref.kind]: ref.id, "role": ref.role})
                payload = {"agent_output_id": output_id, **link.model_dump()}
                # The link's primary key is generated by SQL Server.
                self._execute(
                    """INSERT INTO dbo.AgentOutputEvidence
                       (AgentOutputId, MarketDataId, ObservationId, ReleaseId, EventId,
                        ClaimId, UpstreamAgentOutputId, Role)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    payload["agent_output_id"],
                    payload["market_data_id"],
                    payload["observation_id"],
                    payload["release_id"],
                    payload["event_id"],
                    payload["claim_id"],
                    payload["upstream_agent_output_id"],
                    payload["role"],
                )
        except Exception:
            try:
                self._execute("ROLLBACK TRANSACTION SaveAgentOutput")
            except Exception as rollback_error:
                raise RepositoryIntegrityError(
                    "agent output failed and SQL Server could not roll back its savepoint"
                ) from rollback_error
            raise
        return output_id

    def get_result(self, output_id: int, *, as_of: datetime) -> AgentResult | None:
        output = self.get_output(output_id, as_of=as_of)
        if output is None:
            return None
        links = self._all(
            EvidenceLink,
            f"""SELECT {columns_for(EvidenceLink, "e")} FROM dbo.AgentOutputEvidence AS e
                WHERE e.AgentOutputId = ? ORDER BY e.EvidenceId""",
            output_id,
        )
        references = []
        for link in links:
            candidates = (
                ("market_data", link.market_data_id),
                ("economic_observation", link.observation_id),
                ("economic_release", link.release_id),
                ("event", link.event_id),
                ("claim", link.claim_id),
                ("agent_output", link.upstream_agent_output_id),
            )
            kind, record_id = next((kind, key) for kind, key in candidates if key is not None)
            ref = self.get_reference(
                kind, record_id, as_of=output.analysis_time_utc, role=link.role
            )
            if ref is None:
                raise RepositoryIntegrityError("stored output references unavailable evidence")
            references.append(ref)
        try:
            data = json.loads(output.data_json) if output.data_json is not None else {}
            errors = json.loads(output.error_message) if output.error_message is not None else []
        except (ValueError, TypeError) as exc:
            raise RepositoryIntegrityError("stored agent JSON is invalid") from exc
        if output.result_json is not None:
            try:
                snapshot = AgentResult.model_validate_json(output.result_json)
            except ValueError as exc:
                raise RepositoryIntegrityError("stored AgentResult snapshot is invalid") from exc
            if (
                snapshot.agent_name != output.agent_name
                or snapshot.agent_version != output.agent_version
                or snapshot.status != output.status
                or snapshot.as_of_utc != output.analysis_time_utc
                or snapshot.observation != output.observation
                or snapshot.interpretation != output.interpretation
                or _score(snapshot.confidence) != output.confidence_score
                or _score(snapshot.bias) != output.bias_score
                or snapshot.data != data
                or list(snapshot.errors) != errors
                or snapshot.evidence != tuple(references)
            ):
                raise RepositoryIntegrityError(
                    "stored AgentResult snapshot does not match its relational fields"
                )
            return snapshot
        return AgentResult.model_validate(
            {
                "agent_name": output.agent_name,
                "agent_version": output.agent_version,
                "status": output.status,
                "as_of_utc": output.analysis_time_utc,
                "observation": output.observation,
                "interpretation": output.interpretation,
                "confidence": output.confidence_score,
                "bias": output.bias_score,
                "data": data,
                "evidence": references,
                "errors": errors,
            }
        )

    def list_results_for_run(
        self, run_id: int, *, as_of: datetime
    ) -> tuple[tuple[int, AgentResult], ...]:
        """Return all output IDs and results visible for a run at a cutoff."""
        cutoff = sql_cutoff(as_of)
        rows = self._all(
            _OutputId,
            """SELECT o.AgentOutputId AS id FROM dbo.AgentOutputs AS o
               JOIN dbo.AnalysisRuns AS r ON r.RunId = o.RunId
               WHERE o.RunId = ? AND o.AnalysisTimeUtc <= ? AND r.AsOfUtc <= ?
               ORDER BY o.AgentOutputId""",
            run_id,
            cutoff,
            cutoff,
        )
        results = []
        for row in rows:
            result = self.get_result(row.id, as_of=as_of)
            if result is None:
                raise RepositoryIntegrityError("run output disappeared during reconstruction")
            results.append((row.id, result))
        return tuple(results)


class _OutputId(ContractModel):
    id: PositiveId

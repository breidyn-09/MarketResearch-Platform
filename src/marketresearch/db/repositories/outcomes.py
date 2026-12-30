"""Outcomes available only after the evaluation horizon has elapsed."""

from __future__ import annotations

from datetime import datetime, timedelta

from marketresearch.db.repositories.base import (
    Repository,
    RepositoryIntegrityError,
    columns_for,
    sql_cutoff,
)
from marketresearch.db.repositories.contexts import ContextsRepository
from marketresearch.db.repositories.records import Outcome, OutcomeInput
from marketresearch.db.repositories.signals import SignalsRepository


class OutcomesRepository(Repository):
    def add_outcome(self, outcome: OutcomeInput) -> int | None:
        context = ContextsRepository(self.connection).get_record(
            outcome.market_context_id, as_of=outcome.evaluation_time_utc
        )
        if context is None:
            raise RepositoryIntegrityError("context must be known at evaluation time")
        origin = context.context_time_utc
        if outcome.signal_id is not None:
            signal = SignalsRepository(self.connection).get_signal(
                outcome.signal_id, as_of=outcome.evaluation_time_utc
            )
            if signal is None or signal.run_id != context.run_id:
                raise RepositoryIntegrityError("signal must belong to the context's run")
            origin = signal.signal_time_utc
        if outcome.evaluation_time_utc < origin + timedelta(minutes=outcome.horizon_minutes):
            raise RepositoryIntegrityError("outcome horizon has not elapsed")
        return self._insert(
            "Outcomes", outcome, "outcome_id", ("market_context_id", "signal_id", "horizon_minutes")
        )

    def list_outcomes(self, context_id: int, *, as_of: datetime) -> tuple[Outcome, ...]:
        cutoff = sql_cutoff(as_of)
        return self._all(
            Outcome,
            f"""SELECT {columns_for(Outcome, "o")} FROM dbo.Outcomes AS o
                JOIN dbo.MarketContexts AS c ON c.MarketContextId = o.MarketContextId
                JOIN dbo.AnalysisRuns AS r ON r.RunId = c.RunId
                LEFT JOIN dbo.Signals AS s ON s.SignalId = o.SignalId
                LEFT JOIN dbo.SignalDefinitions AS d ON d.SignalDefId = s.SignalDefId
                WHERE o.MarketContextId = ? AND o.EvaluationTimeUtc <= ?
                  AND c.ContextTimeUtc <= ? AND r.AsOfUtc <= ?
                  AND (o.SignalId IS NULL OR
                       (s.RunId = c.RunId AND s.SignalTimeUtc <= o.EvaluationTimeUtc
                        AND ((r.Mode = 'BACKTEST' AND d.FrozenAtUtc <= r.StartedAtUtc)
                             OR (r.Mode = 'LIVE' AND d.FrozenAtUtc <= s.SignalTimeUtc))))
                ORDER BY o.EvaluationTimeUtc, o.OutcomeId""",
            context_id,
            cutoff,
            cutoff,
            cutoff,
        )

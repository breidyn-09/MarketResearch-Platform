"""Frozen signal definitions and time-qualified signals."""

from __future__ import annotations

import json
from datetime import datetime

from marketresearch.db.repositories.base import (
    Repository,
    RepositoryIntegrityError,
    columns_for,
    sql_cutoff,
)
from marketresearch.db.repositories.records import (
    Signal,
    SignalDefinition,
    SignalDefinitionInput,
    SignalInput,
)
from marketresearch.db.repositories.runs import RunsRepository


class SignalsRepository(Repository):
    def ensure_definition(self, definition: SignalDefinitionInput) -> int:
        """Return an existing identical immutable definition or freeze it once."""
        json.loads(definition.definition_json)
        existing = self._one(
            SignalDefinition,
            f"""SELECT {columns_for(SignalDefinition, "d")} FROM dbo.SignalDefinitions AS d
                WHERE d.Name = ? AND d.Version = ?""",
            definition.name,
            definition.version,
        )
        if existing is not None:
            if json.loads(existing.definition_json) != json.loads(definition.definition_json):
                raise RepositoryIntegrityError("a frozen signal definition cannot be changed")
            return existing.signal_def_id
        self.add_definition(definition)
        inserted = self._one(
            SignalDefinition,
            f"""SELECT {columns_for(SignalDefinition, "d")} FROM dbo.SignalDefinitions AS d
                WHERE d.Name = ? AND d.Version = ?""",
            definition.name,
            definition.version,
        )
        if inserted is None:
            raise RepositoryIntegrityError("frozen signal definition disappeared after insert")
        return inserted.signal_def_id

    def get_definition(self, definition_id: int, *, as_of: datetime) -> SignalDefinition | None:
        return self._one(
            SignalDefinition,
            f"""SELECT {columns_for(SignalDefinition, "d")} FROM dbo.SignalDefinitions AS d
                WHERE d.SignalDefId = ? AND d.FrozenAtUtc <= ?""",
            definition_id,
            sql_cutoff(as_of),
        )

    def add_definition(self, definition: SignalDefinitionInput) -> int | None:
        """Insert a frozen definition; a name/version cannot be redefined."""
        json.loads(definition.definition_json)
        inserted = self._insert(
            "SignalDefinitions", definition, "signal_def_id", ("name", "version")
        )
        if inserted is not None:
            return inserted
        existing = self._one(
            SignalDefinition,
            f"""SELECT {columns_for(SignalDefinition, "d")} FROM dbo.SignalDefinitions AS d
                WHERE d.Name = ? AND d.Version = ?""",
            definition.name,
            definition.version,
        )
        if (
            existing is None
            or json.loads(existing.definition_json) != json.loads(definition.definition_json)
            or existing.frozen_at_utc != definition.frozen_at_utc
        ):
            raise RepositoryIntegrityError("a frozen signal definition cannot be changed")
        return None

    def get_signal(self, signal_id: int, *, as_of: datetime) -> Signal | None:
        cutoff = sql_cutoff(as_of)
        return self._one(
            Signal,
            f"""SELECT {columns_for(Signal, "s")} FROM dbo.Signals AS s
                JOIN dbo.AnalysisRuns AS r ON r.RunId = s.RunId
                JOIN dbo.SignalDefinitions AS d ON d.SignalDefId = s.SignalDefId
                WHERE s.SignalId = ? AND s.SignalTimeUtc <= ? AND r.AsOfUtc <= ?
                  AND ((r.Mode = 'BACKTEST' AND d.FrozenAtUtc <= r.StartedAtUtc)
                       OR (r.Mode = 'LIVE' AND d.FrozenAtUtc <= s.SignalTimeUtc
                           AND d.FrozenAtUtc <= ?))""",
            signal_id,
            cutoff,
            cutoff,
            cutoff,
        )

    def list_signals(self, run_id: int, *, as_of: datetime) -> tuple[Signal, ...]:
        cutoff = sql_cutoff(as_of)
        return self._all(
            Signal,
            f"""SELECT {columns_for(Signal, "s")} FROM dbo.Signals AS s
                JOIN dbo.AnalysisRuns AS r ON r.RunId = s.RunId
                JOIN dbo.SignalDefinitions AS d ON d.SignalDefId = s.SignalDefId
                WHERE s.RunId = ? AND s.SignalTimeUtc <= ? AND r.AsOfUtc <= ?
                  AND ((r.Mode = 'BACKTEST' AND d.FrozenAtUtc <= r.StartedAtUtc)
                       OR (r.Mode = 'LIVE' AND d.FrozenAtUtc <= s.SignalTimeUtc
                           AND d.FrozenAtUtc <= ?))
                ORDER BY s.SignalTimeUtc, s.SignalId""",
            run_id,
            cutoff,
            cutoff,
            cutoff,
        )

    def add_signal(self, signal: SignalInput) -> int | None:
        run = RunsRepository(self.connection).get_run(signal.run_id, as_of=signal.signal_time_utc)
        if run is None:
            raise RepositoryIntegrityError("run and frozen definition must be known at signal time")
        definition_cutoff = run.started_at_utc if run.mode == "BACKTEST" else signal.signal_time_utc
        definition = self.get_definition(signal.signal_def_id, as_of=definition_cutoff)
        if definition is None:
            raise RepositoryIntegrityError("run and frozen definition must be known at signal time")
        return self._insert("Signals", signal, "signal_id")

    def find_signal(
        self,
        definition_id: int,
        direction: str,
        signal_time: datetime,
        *,
        as_of: datetime,
    ) -> Signal | None:
        """Find an existing signal by its frozen definition and closed-bar identity."""
        return self._one(
            Signal,
            f"""SELECT {columns_for(Signal, "s")} FROM dbo.Signals AS s
                JOIN dbo.AnalysisRuns AS r ON r.RunId = s.RunId
                JOIN dbo.SignalDefinitions AS d ON d.SignalDefId = s.SignalDefId
                WHERE s.SignalDefId = ? AND s.Direction = ? AND s.SignalTimeUtc = ?
                  AND s.SignalTimeUtc <= ? AND r.AsOfUtc <= ?
                  AND ((r.Mode = 'BACKTEST' AND d.FrozenAtUtc <= r.StartedAtUtc)
                       OR (r.Mode = 'LIVE' AND d.FrozenAtUtc <= s.SignalTimeUtc))
                ORDER BY s.SignalId""",
            definition_id,
            direction,
            sql_cutoff(signal_time),
            sql_cutoff(as_of),
            sql_cutoff(as_of),
        )

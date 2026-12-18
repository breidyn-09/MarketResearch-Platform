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
                  AND d.FrozenAtUtc <= s.SignalTimeUtc AND d.FrozenAtUtc <= ?""",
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
                  AND d.FrozenAtUtc <= s.SignalTimeUtc AND d.FrozenAtUtc <= ?
                ORDER BY s.SignalTimeUtc, s.SignalId""",
            run_id,
            cutoff,
            cutoff,
            cutoff,
        )

    def add_signal(self, signal: SignalInput) -> int | None:
        run = RunsRepository(self.connection).get_run(signal.run_id, as_of=signal.signal_time_utc)
        definition = self.get_definition(signal.signal_def_id, as_of=signal.signal_time_utc)
        if run is None or definition is None:
            raise RepositoryIntegrityError("run and frozen definition must be known at signal time")
        return self._insert("Signals", signal, "signal_id")

"""Economic series, vintages, and releases."""

from __future__ import annotations

from datetime import datetime

from marketresearch.db.repositories.base import (
    Repository,
    RepositoryIntegrityError,
    columns_for,
    sql_cutoff,
)
from marketresearch.db.repositories.records import (
    EconomicObservation,
    EconomicObservationInput,
    EconomicRelease,
    EconomicReleaseInput,
    EconomicSeriesInput,
)
from marketresearch.schemas.common import ContractModel, PositiveId


class _SeriesId(ContractModel):
    series_id: PositiveId


class EconomicRepository(Repository):
    def ensure_series(self, series: EconomicSeriesInput) -> int:
        """Create an immutable series identity, or return the existing ID."""
        inserted = self._insert(
            "EconomicSeries", series, "series_id", ("source_id", "provider_series_code")
        )
        if inserted is not None:
            return inserted
        row = self._one(
            _SeriesId,
            """SELECT SeriesId AS series_id FROM dbo.EconomicSeries
               WHERE SourceId = ? AND ProviderSeriesCode = ?""",
            series.source_id,
            series.provider_series_code,
        )
        if row is None:
            raise RepositoryIntegrityError("series disappeared after insert")
        return row.series_id

    def add_observation(self, observation: EconomicObservationInput) -> int | None:
        return self._insert(
            "EconomicObservations",
            observation,
            "observation_id",
            ("series_id", "reference_period", "known_time_utc"),
        )

    def add_release(self, release: EconomicReleaseInput) -> int | None:
        return self._insert(
            "EconomicReleases",
            release,
            "release_id",
            ("series_id", "reference_period", "release_time_utc"),
        )

    def list_observations(
        self,
        series_id: int,
        *,
        as_of: datetime,
    ) -> tuple[EconomicObservation, ...]:
        """Return the latest available vintage per reference period."""
        cutoff = sql_cutoff(as_of)
        return self._all(
            EconomicObservation,
            f"""
            WITH available AS (
                SELECT {columns_for(EconomicObservation, "o")},
                       ROW_NUMBER() OVER (
                           PARTITION BY o.SeriesId, o.ReferencePeriod
                           ORDER BY o.KnownTimeUtc DESC, o.ObservationId DESC
                       ) AS vintage_rank
                FROM dbo.EconomicObservations AS o
                WHERE o.SeriesId = ? AND o.KnownTimeUtc <= ?
                  AND (o.SupersededTimeUtc IS NULL OR o.SupersededTimeUtc > ?)
            )
            SELECT {", ".join(f"[{name}]" for name in EconomicObservation.model_fields)}
            FROM available WHERE vintage_rank = 1 ORDER BY reference_period
            """,
            series_id,
            cutoff,
            cutoff,
        )

    def list_releases(self, series_id: int, *, as_of: datetime) -> tuple[EconomicRelease, ...]:
        return self._all(
            EconomicRelease,
            f"""
            SELECT {columns_for(EconomicRelease, "r")} FROM dbo.EconomicReleases AS r
            WHERE r.SeriesId = ? AND r.KnownTimeUtc <= ?
            ORDER BY r.ReleaseTimeUtc, r.ReleaseId
            """,
            series_id,
            sql_cutoff(as_of),
        )

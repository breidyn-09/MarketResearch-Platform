"""Cutoff-safe economic snapshots, revisions, release surprises, and rate stance."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Literal, cast

from pydantic import JsonValue

from marketresearch.agents.base import AgentContext
from marketresearch.db.repositories.records import (
    EconomicObservation,
    EconomicRelease,
)
from marketresearch.schemas.agents import AgentResult
from marketresearch.schemas.common import AgentStatus, ContractModel, EvidenceRef
from marketresearch.schemas.economic import EconomicAnalysis, ReleaseView

ECONOMIC_VERSION = "1.0.0"
POLICY_RATE_SPREAD_THRESHOLD = Decimal("0.50")


class EconomicSeriesSnapshot(ContractModel):
    """One series plus all versions and release records available to an analysis."""

    series_id: int
    source_id: int
    provider_series_code: str
    indicator: str
    country: str
    unit: str | None = None
    observations: tuple[EconomicObservation, ...] = ()
    releases: tuple[EconomicRelease, ...] = ()


class EconomicAgent:
    """Summarize already-ingested data without making unavailable forecast claims."""

    name = "Economic"
    version = ECONOMIC_VERSION
    stage = 10

    def analyze(self, context: AgentContext) -> AgentResult:
        raw_snapshots = context.data.get("economic_series", ())
        if not isinstance(raw_snapshots, (list, tuple)) or any(
            not isinstance(item, EconomicSeriesSnapshot) for item in raw_snapshots
        ):
            raise ValueError("economic_series must contain EconomicSeriesSnapshot records")
        snapshots = tuple(
            item for item in raw_snapshots if isinstance(item, EconomicSeriesSnapshot)
        )
        views: list[ReleaseView] = []
        upcoming: list[ReleaseView] = []
        summaries: dict[str, dict[str, JsonValue]] = {}
        evidence: dict[tuple[str, int], EvidenceRef] = {}
        policy_rates: dict[str, Decimal] = {}

        for snapshot in snapshots:
            observations = tuple(
                sorted(
                    (
                        item
                        for item in snapshot.observations
                        if item.known_time_utc <= context.as_of_utc
                    ),
                    key=lambda item: (
                        item.reference_period,
                        item.known_time_utc,
                        item.observation_id,
                    ),
                )
            )
            by_period: dict[date, list[EconomicObservation]] = {}
            for item in observations:
                by_period.setdefault(item.reference_period, []).append(item)
            latest_rows = [versions[-1] for versions in by_period.values()]
            latest_rows.sort(key=lambda item: item.reference_period)
            latest = latest_rows[-1] if latest_rows else None
            previous = latest_rows[-2] if len(latest_rows) >= 2 else None
            revised = bool(
                latest is not None
                and len(by_period[latest.reference_period]) > 1
                and by_period[latest.reference_period][0].value_numeric
                != by_period[latest.reference_period][-1].value_numeric
            )
            revised_periods = [
                period.isoformat()
                for period, versions in by_period.items()
                if len(versions) > 1
                and versions[0].value_numeric != versions[-1].value_numeric
            ]
            code = snapshot.provider_series_code
            series_key = f"{snapshot.country}:{code}"
            change = (
                latest.value_numeric - previous.value_numeric
                if latest is not None
                and previous is not None
                and latest.value_numeric is not None
                and previous.value_numeric is not None
                else None
            )
            days_since = (
                max(0, (context.as_of_utc.date() - latest.known_time_utc.date()).days)
                if latest is not None
                else None
            )
            summaries[series_key] = {
                "indicator": snapshot.indicator,
                "unit": snapshot.unit,
                "latest_reference_period": (
                    latest.reference_period.isoformat() if latest else None
                ),
                "latest_value": (
                    str(latest.value_numeric)
                    if latest and latest.value_numeric is not None
                    else None
                ),
                "previous_value": (
                    str(previous.value_numeric)
                    if previous and previous.value_numeric is not None
                    else None
                ),
                "change_from_previous_period": str(change) if change is not None else None,
                "days_since_known_time": days_since,
                "revised_since_first_available_vintage": revised,
                "revised_periods": cast(list[JsonValue], revised_periods),
            }
            relevant_observations: dict[int, EconomicObservation] = {}
            for row in (latest, previous):
                if row is not None:
                    relevant_observations[row.observation_id] = row
            for versions in by_period.values():
                if (
                    len(versions) > 1
                    and versions[0].value_numeric != versions[-1].value_numeric
                ):
                    relevant_observations[versions[0].observation_id] = versions[0]
                    relevant_observations[versions[-1].observation_id] = versions[-1]
            for row in relevant_observations.values():
                evidence[("economic_observation", row.observation_id)] = EvidenceRef(
                    kind="economic_observation",
                    id=row.observation_id,
                    known_time_utc=row.known_time_utc,
                    role=snapshot.indicator,
                )
            if latest is not None and latest.value_numeric is not None:
                normalized_code = code.upper()
                if "FEDFUNDS" in normalized_code:
                    policy_rates["USD"] = latest.value_numeric
                elif "DFR" in normalized_code or "DEPOSIT FACILITY" in snapshot.indicator.upper():
                    policy_rates["EUR"] = latest.value_numeric

            visible_releases = tuple(
                release
                for release in snapshot.releases
                if release.known_time_utc <= context.as_of_utc
            )
            for release in visible_releases:
                surprise = (
                    release.actual_value - release.forecast_value
                    if release.actual_value is not None and release.forecast_value is not None
                    else None
                )
                release_view = ReleaseView(
                    indicator=snapshot.indicator,
                    country=snapshot.country,
                    reference_period=release.reference_period,
                    actual=release.actual_value,
                    forecast=release.forecast_value,
                    previous=release.previous_value,
                    surprise=surprise,
                    revised_since_first_release=(
                        release.reference_period in by_period
                        and len(by_period[release.reference_period]) > 1
                        and by_period[release.reference_period][0].value_numeric
                        != by_period[release.reference_period][-1].value_numeric
                    ),
                    release_time_utc=release.release_time_utc,
                    known_time_utc=release.known_time_utc,
                    source_id=release.source_id,
                )
                (upcoming if release.release_time_utc > context.as_of_utc else views).append(
                    release_view
                )
                evidence[("economic_release", release.release_id)] = EvidenceRef(
                    kind="economic_release",
                    id=release.release_id,
                    known_time_utc=release.known_time_utc,
                    role=snapshot.indicator,
                )

        differential = (
            policy_rates["USD"] - policy_rates["EUR"]
            if "USD" in policy_rates and "EUR" in policy_rates
            else None
        )
        if differential is None:
            stance: Literal["USD_SUPPORTIVE", "EUR_SUPPORTIVE", "MIXED", "UNCLEAR"] = "UNCLEAR"
        elif differential >= POLICY_RATE_SPREAD_THRESHOLD:
            stance = "USD_SUPPORTIVE"
        elif differential <= -POLICY_RATE_SPREAD_THRESHOLD:
            stance = "EUR_SUPPORTIVE"
        else:
            stance = "MIXED"
        analysis = EconomicAnalysis(
            releases=tuple(views),
            policy_rate_differential=differential,
            upcoming_events=tuple(upcoming),
            stance=stance,
        )
        status: AgentStatus = "OK" if {"USD", "EUR"}.issubset(policy_rates) else "PARTIAL"
        errors = () if status == "OK" else ("one or both policy rate observations are unavailable",)
        return AgentResult(
            agent_name=self.name,
            agent_version=self.version,
            status=status,
            as_of_utc=context.as_of_utc,
            observation=(
                f"{len(snapshots)} economic series summarized; policy stance={stance}; "
                f"rate differential={differential}."
            ),
            interpretation=(
                "Stance uses only the explicit policy-rate differential rule; a release "
                "surprise is present only when an actual and forecast are both recorded."
            ),
            confidence=0.7 if status == "OK" else 0.2,
            data={
                "analysis": analysis.model_dump(mode="json"),
                "series": cast(JsonValue, summaries),
                "stance_rule": {
                    "version": self.version,
                    "USD_SUPPORTIVE": f"spread >= {POLICY_RATE_SPREAD_THRESHOLD}",
                    "EUR_SUPPORTIVE": f"spread <= {-POLICY_RATE_SPREAD_THRESHOLD}",
                    "MIXED": "spread is between thresholds",
                    "UNCLEAR": "either policy rate is unavailable by cutoff",
                },
            },
            evidence=tuple(sorted(evidence.values(), key=lambda item: (item.kind, item.id))),
            errors=errors,
        )

"""Economic releases and analysis contracts."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import model_validator

from marketresearch.schemas.common import (
    ContractModel,
    PositiveId,
    Text,
    UtcDatetime,
    VersionedContract,
)


class ReleaseView(ContractModel):
    """A release or scheduled release, with its availability timestamp."""

    indicator: Text
    country: Text
    reference_period: date
    actual: Decimal | None = None
    forecast: Decimal | None = None
    previous: Decimal | None = None
    surprise: Decimal | None = None
    revised_since_first_release: bool = False
    release_time_utc: UtcDatetime | None = None
    known_time_utc: UtcDatetime
    source_id: PositiveId

    @model_validator(mode="after")
    def check_surprise(self) -> ReleaseView:
        if self.surprise is not None:
            if self.actual is None or self.forecast is None:
                raise ValueError("surprise requires actual and forecast")
            if self.surprise != self.actual - self.forecast:
                raise ValueError("surprise must equal actual minus forecast")
        return self


class EconomicAnalysis(VersionedContract):
    """Economic evidence and the resulting stance."""

    releases: tuple[ReleaseView, ...] = ()
    policy_rate_differential: Decimal | None = None
    upcoming_events: tuple[ReleaseView, ...] = ()
    stance: Literal["USD_SUPPORTIVE", "EUR_SUPPORTIVE", "MIXED", "UNCLEAR"]

"""Contracts for the future decision phase. No order execution is performed here."""

from __future__ import annotations

from decimal import Decimal
from typing import Literal

from pydantic import Field, model_validator

from marketresearch.schemas.common import PositiveId, Probability, Text, VersionedContract


class TradeProposal(VersionedContract):
    """A bounded proposal with prices and a maximum holding period."""

    market_context_id: PositiveId
    direction: Literal["LONG", "SHORT"]
    entry_reference_price: Decimal = Field(gt=0)
    stop_price: Decimal = Field(gt=0)
    target_price: Decimal = Field(gt=0)
    max_hold_minutes: int = Field(gt=0)
    risk_fraction: Decimal = Field(gt=0, le=Decimal("0.05"))
    calibrated_probability: Probability | None = None
    status: Literal["PROPOSED", "REJECTED", "OPENED", "CLOSED", "EXPIRED"]
    rationale: Text

    @model_validator(mode="after")
    def check_price_direction(self) -> TradeProposal:
        if self.direction == "LONG" and not (
            self.stop_price < self.entry_reference_price < self.target_price
        ):
            raise ValueError("LONG requires stop < entry < target")
        if self.direction == "SHORT" and not (
            self.target_price < self.entry_reference_price < self.stop_price
        ):
            raise ValueError("SHORT requires target < entry < stop")
        return self

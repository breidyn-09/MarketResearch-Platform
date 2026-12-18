"""Public Pydantic contracts for market research."""

from marketresearch.schemas.agents import (
    AgentResult,
    OutcomeDistribution,
    RegimeAnalysis,
    ReliabilityBasis,
    StatisticalAnalysis,
)
from marketresearch.schemas.common import EvidenceRef, ProbabilityInterval
from marketresearch.schemas.context import (
    AgentSummary,
    AnalysisClaim,
    ContextFactor,
    FinalAnalysis,
    MarketContext,
)
from marketresearch.schemas.economic import EconomicAnalysis, ReleaseView
from marketresearch.schemas.events import (
    EntityView,
    EventSourceView,
    GeopoliticalEvent,
    NewsEvent,
    TransmissionHypothesis,
    VerificationItem,
    VerificationResult,
)
from marketresearch.schemas.market import TechnicalAnalysis, TimeframeState
from marketresearch.schemas.trading import TradeProposal

__all__ = [
    "AgentResult",
    "AgentSummary",
    "AnalysisClaim",
    "ContextFactor",
    "EconomicAnalysis",
    "EntityView",
    "EventSourceView",
    "EvidenceRef",
    "FinalAnalysis",
    "GeopoliticalEvent",
    "MarketContext",
    "NewsEvent",
    "OutcomeDistribution",
    "ProbabilityInterval",
    "RegimeAnalysis",
    "ReleaseView",
    "ReliabilityBasis",
    "StatisticalAnalysis",
    "TechnicalAnalysis",
    "TimeframeState",
    "TradeProposal",
    "TransmissionHypothesis",
    "VerificationItem",
    "VerificationResult",
]

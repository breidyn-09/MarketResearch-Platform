"""External data-source clients."""

from marketresearch.sources.base import (
    HttpClient,
    HttpRequestError,
    HttpResponse,
    HttpStatusError,
)
from marketresearch.sources.bls import (
    BlsFredComparison,
    BlsObservation,
    BlsSource,
    compare_with_fred,
)
from marketresearch.sources.fred import FredObservation, FredSeriesMetadata, FredSource

__all__ = [
    "BlsFredComparison",
    "BlsObservation",
    "BlsSource",
    "FredObservation",
    "FredSeriesMetadata",
    "FredSource",
    "HttpClient",
    "HttpRequestError",
    "HttpResponse",
    "HttpStatusError",
    "compare_with_fred",
]

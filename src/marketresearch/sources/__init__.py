"""External data-source clients."""

from marketresearch.sources.base import (
    HttpClient,
    HttpRequestError,
    HttpResponse,
    HttpStatusError,
)
from marketresearch.sources.fred import FredObservation, FredSeriesMetadata, FredSource

__all__ = [
    "FredObservation",
    "FredSeriesMetadata",
    "FredSource",
    "HttpClient",
    "HttpRequestError",
    "HttpResponse",
    "HttpStatusError",
]

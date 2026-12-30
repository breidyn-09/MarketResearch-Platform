"""Opt-in live checks of public GDELT and official RSS endpoints."""

from __future__ import annotations

import os

import pytest

from marketresearch.sources.base import HttpStatusError
from marketresearch.sources.gdelt import GdeltSource
from marketresearch.sources.rss import RSS_FEEDS, RSSSource

pytestmark = pytest.mark.skipif(
    os.environ.get("MARKETRESEARCH_RUN_EVENT_INTEGRATION") != "1",
    reason="set MARKETRESEARCH_RUN_EVENT_INTEGRATION=1 to access public event feeds",
)


def test_live_gdelt_returns_normalized_records_or_reports_a_rate_limit() -> None:
    try:
        gdelt_articles = GdeltSource().fetch_articles(max_records=15)
    except HttpStatusError as exc:
        if exc.status_code == 429:
            pytest.skip("GDELT rate-limited this network; retry after the provider cooldown")
        raise
    assert all(
        item.url.startswith(("http://", "https://")) and item.title for item in gdelt_articles
    )


def test_live_official_rss_feeds_return_normalized_records() -> None:
    source = RSSSource()
    for feed in RSS_FEEDS:
        dataset = source.fetch_feed(feed)
        assert dataset.feed == feed
        assert all(
            item.url.startswith(("http://", "https://")) and item.title
            for item in dataset.items
        )

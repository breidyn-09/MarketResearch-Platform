"""Small, bounded RSS/Atom reader for official public news feeds."""

from __future__ import annotations

import html
import json
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from marketresearch.sources.base import HttpClient

MAX_RSS_BYTES = 5_000_000
MAX_RSS_ITEMS = 1_000


@dataclass(frozen=True, slots=True)
class RSSFeed:
    """An official feed seeded in dbo.Sources."""

    source_name: str
    url: str
    naive_date_timezone: str | None = None


@dataclass(frozen=True, slots=True)
class RSSItem:
    """One feed entry normalized to article fields and retained raw values."""

    feed: RSSFeed
    title: str
    url: str
    summary: str | None
    published_time_utc: datetime | None
    language: str | None
    category: str | None
    raw_data_json: str


@dataclass(frozen=True, slots=True)
class RSSFeedDataset:
    """One official feed and its current items."""

    feed: RSSFeed
    items: tuple[RSSItem, ...]
    truncated: bool = False


RSS_FEEDS: tuple[RSSFeed, ...] = (
    RSSFeed("ECB Press Releases RSS", "https://www.ecb.europa.eu/rss/press.html"),
    RSSFeed(
        "Federal Reserve Monetary Policy RSS",
        "https://www.federalreserve.gov/feeds/press_monetary.xml",
    ),
    RSSFeed("BLS Employment Situation RSS", "https://www.bls.gov/feed/empsit.rss"),
    RSSFeed("BLS Consumer Price Index RSS", "https://www.bls.gov/feed/cpi.rss"),
    RSSFeed(
        "Eurostat Statistics Updates RSS",
        "https://ec.europa.eu/eurostat/api/dissemination/catalogue/rss/en/statistics-update.rss",
        naive_date_timezone="Europe/Brussels",
    ),
)

_TAG_PATTERN = re.compile(r"<[^>]*>")
_SPACE_PATTERN = re.compile(r"\s+")


class RSSSource:
    """Fetch and parse trusted RSS/Atom feeds without third-party dependencies."""

    def __init__(self, *, http: HttpClient | None = None) -> None:
        self.http = http if http is not None else HttpClient(min_interval_seconds=1.0)

    def fetch_feed(self, feed: RSSFeed) -> RSSFeedDataset:
        """Download one configured feed and parse its RSS 2.0 or Atom entries."""
        if feed not in RSS_FEEDS:
            raise ValueError("RSS feed is not in the approved official feed list")
        response = self.http.get(
            feed.url,
            headers={
                "Accept": "application/rss+xml, application/atom+xml, "
                "application/xml, text/xml, */*"
            },
        )
        if len(response.body) > MAX_RSS_BYTES:
            raise ValueError("RSS response exceeded the 5 MB safety limit")
        lowered = response.body.lower()
        if b"<!doctype" in lowered or b"<!entity" in lowered:
            raise ValueError("RSS response contains a forbidden DTD or entity declaration")
        try:
            root = ET.fromstring(response.body)
        except ET.ParseError as exc:
            raise ValueError("RSS source returned invalid XML") from exc

        channel_language = self._first_text(root, {"language"})
        items: list[RSSItem] = []
        truncated = False
        for element in root.iter():
            kind = self._local_name(element.tag)
            if kind not in {"item", "entry"}:
                continue
            if len(items) >= MAX_RSS_ITEMS:
                truncated = True
                break
            item = self._parse_item(feed, element, channel_language)
            if item is not None:
                items.append(item)
        return RSSFeedDataset(feed, tuple(items), truncated)

    @classmethod
    def _parse_item(
        cls,
        feed: RSSFeed,
        element: ET.Element,
        channel_language: str | None,
    ) -> RSSItem | None:
        title_raw = cls._first_text(element, {"title"})
        url = cls._item_link(element)
        if not title_raw or not url:
            return None
        title = cls._plain_text(title_raw)
        if not title:
            return None
        summary_raw = cls._first_text(
            element, {"description", "summary", "content", "encoded"}
        )
        summary = cls._plain_text(summary_raw) if summary_raw else None
        if summary == "":
            summary = None
        date_raw = cls._first_text(element, {"pubDate", "published", "updated", "date"})
        published_time = cls._parse_publication_time(date_raw, feed.naive_date_timezone)
        language = cls._first_text(element, {"language"}) or channel_language
        category = cls._first_text(element, {"category"})
        guid = cls._first_text(element, {"guid", "id"})
        author = cls._first_text(element, {"creator", "author"})
        original_source_url, original_source_name = cls._original_source(element)
        return RSSItem(
            feed=feed,
            title=title,
            url=url.strip(),
            summary=summary,
            published_time_utc=published_time,
            language=language,
            category=category,
            raw_data_json=_json_object(
                {
                    "feed_name": feed.source_name,
                    "feed_url": feed.url,
                    "title": title_raw,
                    "link": url.strip(),
                    "summary": summary_raw,
                    "published_raw": date_raw,
                    "guid": guid,
                    "author": author,
                    "category": category,
                    "language": language,
                    "original_source_url": original_source_url,
                    "original_source_name": original_source_name,
                }
            ),
        )

    @staticmethod
    def _local_name(tag: str) -> str:
        return tag.rsplit("}", maxsplit=1)[-1].split(":", maxsplit=1)[-1].casefold()

    @classmethod
    def _first_text(cls, element: ET.Element, names: set[str]) -> str | None:
        normalized_names = {name.casefold() for name in names}
        for child in element.iter():
            if cls._local_name(child.tag) in normalized_names:
                text = " ".join(part.strip() for part in child.itertext() if part.strip())
                if text:
                    return text
        return None

    @classmethod
    def _item_link(cls, element: ET.Element) -> str | None:
        for child in element.iter():
            if cls._local_name(child.tag) != "link":
                continue
            href = child.attrib.get("href")
            if href and href.strip():
                rel = child.attrib.get("rel", "alternate").casefold()
                if rel in {"alternate", ""}:
                    return href.strip()
            text = " ".join(part.strip() for part in child.itertext() if part.strip())
            if text:
                return text
        return None

    @classmethod
    def _original_source(cls, element: ET.Element) -> tuple[str | None, str | None]:
        """Read only an explicit RSS `<source url="...">` attribution."""
        for child in element.iter():
            if cls._local_name(child.tag) != "source":
                continue
            url = child.attrib.get("url")
            name = " ".join(part.strip() for part in child.itertext() if part.strip())
            return (url.strip() if url and url.strip() else None, name or None)
        return None, None

    @staticmethod
    def _plain_text(value: str) -> str:
        without_tags = _TAG_PATTERN.sub(" ", html.unescape(value))
        return _SPACE_PATTERN.sub(" ", without_tags).strip()

    @staticmethod
    def _parse_publication_time(
        raw_value: str | None, naive_timezone: str | None
    ) -> datetime | None:
        if raw_value is None or not raw_value.strip():
            return None
        value = raw_value.strip()
        try:
            parsed = parsedate_to_datetime(value)
        except (TypeError, ValueError, OverflowError):
            parsed = None
        if parsed is None:
            try:
                parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            except ValueError:
                parsed = None
        if parsed is None:
            for date_format in ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S"):
                try:
                    parsed = datetime.strptime(value, date_format)
                    break
                except ValueError:
                    continue
        if parsed is None:
            return None
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            if naive_timezone is None:
                return None
            try:
                parsed = parsed.replace(tzinfo=ZoneInfo(naive_timezone))
            except (ZoneInfoNotFoundError, ValueError):
                return None
        return parsed.astimezone(UTC)


def _json_object(value: dict[str, object]) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))

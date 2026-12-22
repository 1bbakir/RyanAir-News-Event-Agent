"""Step 1 of the pipeline: read news articles from RSS feeds.

Uses Google News RSS search (free, no API key). One feed per company we watch.
"""
from __future__ import annotations

import html
import re
from datetime import datetime, timezone
from time import mktime
from typing import Any
from urllib.parse import quote_plus

import feedparser
from pydantic import BaseModel

OWN_COMPANY = "Ryanair"
COMPETITORS = ["easyJet", "Wizz Air"]


def google_news_url(query: str) -> str:
    return (
        "https://news.google.com/rss/search?q="
        f"{quote_plus(query)}&hl=en-GB&gl=GB&ceid=GB:en"
    )


# company name -> feed URL
FEEDS: dict[str, str] = {
    name: google_news_url(name) for name in [OWN_COMPANY, *COMPETITORS]
}


class Article(BaseModel):
    """One raw news article, before any AI analysis."""

    title: str
    url: str
    source: str
    published_at: datetime | None = None
    summary: str = ""
    company: str  # which company's feed it came from


_TAGS = re.compile(r"<[^>]+>")


def _clean(text: str) -> str:
    return " ".join(html.unescape(_TAGS.sub(" ", text or "")).split())


def _published(entry: Any) -> datetime | None:
    parsed = entry.get("published_parsed") or entry.get("updated_parsed")
    if not parsed:
        return None
    return datetime.fromtimestamp(mktime(parsed), tz=timezone.utc)


def parse_feed(feed_source: str, company: str, limit: int = 10) -> list[Article]:
    """Parse a feed (URL or raw XML text) into Article objects."""
    feed = feedparser.parse(feed_source)
    articles: list[Article] = []
    for entry in feed.entries[:limit]:
        title = _clean(entry.get("title", ""))
        url = entry.get("link", "")
        if not title or not url:
            continue

        source = (entry.get("source") or {}).get("title") or feed.feed.get("title", "Unknown source")
        # Google News titles look like "Headline - Source"; drop the suffix.
        suffix = f" - {source}"
        if title.endswith(suffix):
            title = title[: -len(suffix)]

        summary = _clean(entry.get("summary", ""))
        if summary.startswith(title):  # Google repeats the title in the summary
            summary = ""

        articles.append(
            Article(
                title=title,
                url=url,
                source=source,
                published_at=_published(entry),
                summary=summary,
                company=company,
            )
        )
    return articles


def fetch_all(feeds: dict[str, str] | None = None, limit: int = 10) -> list[Article]:
    """Fetch every feed; one broken feed must not stop the others."""
    articles: list[Article] = []
    seen: set[str] = set()
    for company, url in (feeds or FEEDS).items():
        try:
            for article in parse_feed(url, company, limit):
                if article.url not in seen:
                    seen.add(article.url)
                    articles.append(article)
        except Exception as exc:  # noqa: BLE001 - log and continue
            print(f"[rss] failed to read feed for {company}: {exc}")
    return articles


if __name__ == "__main__":
    # Manual test: python -m backend.rss
    for a in fetch_all(limit=3):
        print(f"[{a.company}] {a.title} ({a.source})\n    {a.url}")

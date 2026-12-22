"""Glue: RSS -> analysis -> Supabase -> Slack card.

Run once:      python -m backend.pipeline
Run forever:   python -m backend.pipeline --loop   (every POLL_MINUTES, default 15)
"""
from __future__ import annotations

import os
import sys
import threading
import time
from typing import Any, Callable

from dotenv import load_dotenv

from backend.analyzer import analyze
from backend.rss import Article, fetch_all

LEVEL_ORDER = ["low", "medium", "high", "critical"]


def alert_levels() -> set[str]:
    """Levels that get a Slack card. ALERT_MIN_LEVEL in .env (default: high).

    Everything else is only stored in Supabase, so the PR team is not flooded.
    """
    minimum = os.environ.get("ALERT_MIN_LEVEL", "high").strip().lower()
    if minimum not in LEVEL_ORDER:
        minimum = "high"
    return set(LEVEL_ORDER[LEVEL_ORDER.index(minimum):])


def _row(article: Article, analysis) -> dict[str, Any]:
    """Build a news_events row (only columns that exist in supabase_schema.sql)."""
    return {
        "title": article.title,
        "summary": analysis.summary,
        "article_url": article.url,
        "source_name": article.source,
        "published_at": article.published_at.isoformat() if article.published_at else None,
        "company": analysis.company,
        "threat_level": analysis.threat_level,
        "threat_reason": analysis.threat_reason,
        "sentiment": analysis.sentiment,
        "is_competitor": analysis.is_competitor,
    }


def already_saved(repo, url: str) -> bool:
    response = (
        repo.client.table("news_events").select("id").eq("article_url", url).limit(1).execute()
    )
    return bool(response.data)


def run_once(
    repo,
    post_alert: Callable[[dict[str, Any]], str | None] | None = None,
    articles: list[Article] | None = None,
) -> dict[str, int]:
    """Process new articles once. Returns counters for logging and tests."""
    stats = {"fetched": 0, "skipped_old": 0, "skipped_irrelevant": 0, "saved": 0, "alerted": 0}
    articles = fetch_all() if articles is None else articles
    levels = alert_levels()
    stats["fetched"] = len(articles)

    for article in articles:
        if already_saved(repo, article.url):  # dedup: never analyse twice
            stats["skipped_old"] += 1
            continue

        analysis = analyze(article)
        if analysis.threat_level == "none":
            stats["skipped_irrelevant"] += 1
            continue

        saved = repo.create_news_event(_row(article, analysis))
        stats["saved"] += 1

        if post_alert and analysis.threat_level in levels:
            ts = post_alert(saved)
            stats["alerted"] += 1
            channel = os.environ.get("SLACK_ALERT_CHANNEL")
            if ts and channel:
                try:
                    repo.attach_slack_message(saved["id"], channel, ts)
                except Exception as exc:  # noqa: BLE001
                    print(f"[pipeline] could not store Slack ts: {exc}")
    return stats


def _slack_poster() -> Callable[[dict[str, Any]], str]:
    from frontend_app.backend_client import alert_from_news_event
    from frontend_app.slack.notify import send_alert

    return lambda row: send_alert(alert_from_news_event(row))


def _poll_forever(repo, poster, minutes: int, stop: "threading.Event | None" = None) -> None:
    """Run the pipeline every `minutes`. One failed run never stops the loop."""
    while True:
        try:
            print("[pipeline]", run_once(repo, poster), flush=True)
        except Exception as exc:  # noqa: BLE001 - e.g. network down, try again next time
            print(f"[pipeline] run failed: {exc}", flush=True)
        if stop is None:
            time.sleep(minutes * 60)
        elif stop.wait(minutes * 60):
            return


def start_news_watcher() -> "threading.Thread":
    """Start the news pipeline in a background thread (used by the Slack server)."""
    from database import NewsEventRepository, create_supabase_client

    repo = NewsEventRepository(create_supabase_client())
    minutes = int(os.environ.get("POLL_MINUTES", "15"))
    thread = threading.Thread(
        target=_poll_forever, args=(repo, _slack_poster(), minutes), name="news-watcher", daemon=True
    )
    thread.start()
    print(f"[pipeline] news watcher started, every {minutes} min", flush=True)
    return thread


def main() -> None:
    load_dotenv()
    from database import NewsEventRepository, create_supabase_client

    repo = NewsEventRepository(create_supabase_client())
    poster = _slack_poster()
    if "--loop" in sys.argv:
        _poll_forever(repo, poster, int(os.environ.get("POLL_MINUTES", "15")))
    else:
        print("[pipeline]", run_once(repo, poster))


if __name__ == "__main__":
    main()

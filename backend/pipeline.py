"""Glue: RSS -> analysis -> Supabase -> Slack card.

Run once:      python -m backend.pipeline
Run forever:   python -m backend.pipeline --loop   (every POLL_MINUTES, default 15)
"""
from __future__ import annotations

import os
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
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


# URLs the AI marked as "not about the airline" - remembered so they are not re-analysed every run
_irrelevant_urls: set[str] = set()


def _escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _post_card(repo, post_alert, row: dict[str, Any], stats: dict[str, int]) -> None:
    """Post a card and store its Slack ts. On failure the row stays 'pending' for the next run."""
    try:
        ts = post_alert(row)
    except Exception as exc:  # noqa: BLE001 - Slack down, rate limit ... retried next run
        stats["alert_failed"] += 1
        print(f"[pipeline] Slack post failed for {row.get('id')}, will retry: {exc}", flush=True)
        return
    stats["alerted"] += 1
    channel = os.environ.get("SLACK_ALERT_CHANNEL")
    if ts and channel:
        try:
            repo.attach_slack_message(row["id"], channel, ts)
        except Exception as exc:  # noqa: BLE001
            print(f"[pipeline] could not store Slack ts: {exc}", flush=True)


def _retry_pending(repo, post_alert, levels: set[str], stats: dict[str, int]) -> None:
    """Cards that failed to post in an earlier run (last 24 h) are posted now."""
    since = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat()
    try:
        pending = repo.pending_alerts(sorted(levels), since)
    except Exception as exc:  # noqa: BLE001 - e.g. migration not run yet
        print(f"[pipeline] could not check pending alerts: {exc}", flush=True)
        return
    for row in pending:
        stats["retried"] += 1
        _post_card(repo, post_alert, row, stats)


def _handle_duplicate(repo, article: Article, original: dict[str, Any], post_note, stats) -> None:
    """Same incident as a known story: store it linked to the original, no new card."""
    try:
        row = repo.get_news_event(original["event_id"])
    except Exception:  # noqa: BLE001 - original deleted -> treat as new next time
        return
    repo.create_news_event({
        "title": article.title,
        "summary": article.summary or row.get("summary"),
        "article_url": article.url,
        "source_name": article.source,
        "published_at": article.published_at.isoformat() if article.published_at else None,
        "company": row.get("company") or article.company,
        "threat_level": row["threat_level"],
        "threat_reason": f"Same incident as: {row['title']}",
        "sentiment": row.get("sentiment"),
        "is_competitor": row.get("is_competitor", False),
        "duplicate_of": row["id"],
    })
    stats["merged_duplicates"] += 1
    if post_note and row.get("slack_message_ts") and row.get("slack_channel_id"):
        try:
            post_note(
                row["slack_channel_id"],
                row["slack_message_ts"],
                f":newspaper: Also reported by *{_escape(article.source)}*: <{article.url}|{_escape(article.title)}>",
            )
        except Exception as exc:  # noqa: BLE001
            print(f"[pipeline] could not post 'also reported' note: {exc}", flush=True)


def run_once(
    repo,
    post_alert: Callable[[dict[str, Any]], str | None] | None = None,
    articles: list[Article] | None = None,
    memory=None,
    post_note: Callable[[str, str, str], None] | None = None,
) -> dict[str, int]:
    """Process new articles once. Returns counters for logging and tests."""
    stats = dict.fromkeys(
        ["fetched", "skipped_old", "skipped_irrelevant", "merged_duplicates",
         "saved", "alerted", "alert_failed", "retried"], 0)
    levels = alert_levels()
    if post_alert:
        _retry_pending(repo, post_alert, levels, stats)

    articles = fetch_all() if articles is None else articles
    stats["fetched"] = len(articles)

    for article in articles:
        if article.url in _irrelevant_urls or repo.url_exists(article.url):  # never analyse twice
            stats["skipped_old"] += 1
            continue

        original = None
        if memory is not None:
            try:
                original = memory.find_duplicate(article)
            except Exception as exc:  # noqa: BLE001 - memory is a bonus, never a blocker
                print(f"[pipeline] memory lookup failed: {exc}", flush=True)
        if original:
            _handle_duplicate(repo, article, original, post_note, stats)
            continue

        analysis = analyze(article)
        if analysis.threat_level == "none":
            _irrelevant_urls.add(article.url)
            stats["skipped_irrelevant"] += 1
            continue

        saved = repo.create_news_event(_row(article, analysis))
        stats["saved"] += 1
        if memory is not None:
            try:
                memory.remember(saved["id"], article, analysis)
            except Exception as exc:  # noqa: BLE001
                print(f"[pipeline] could not store in memory: {exc}", flush=True)

        if post_alert and analysis.threat_level in levels:
            _post_card(repo, post_alert, saved, stats)
    return stats


def _memory():
    """Short-term memory needs embeddings (OpenAI). Without a key the pipeline runs without it."""
    if not os.environ.get("OPENAI_API_KEY"):
        return None
    from backend.memory import NewsMemory

    memory = NewsMemory()
    print(f"[pipeline] memory: {memory.collection.count()} recent stories, pruned {memory.prune()}", flush=True)
    return memory


def _slack_poster() -> Callable[[dict[str, Any]], str]:
    from frontend_app.backend_client import alert_from_news_event
    from frontend_app.slack.notify import send_alert

    return lambda row: send_alert(alert_from_news_event(row))


def _slack_note_poster() -> Callable[[str, str, str], None]:
    from frontend_app.slack.notify import send_thread_note

    return send_thread_note


def _poll_forever(repo, poster, minutes: int, stop: "threading.Event | None" = None,
                  memory=None, post_note=None) -> None:
    """Run the pipeline every `minutes`. One failed run never stops the loop."""
    while True:
        try:
            print("[pipeline]", run_once(repo, poster, memory=memory, post_note=post_note), flush=True)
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
        target=_poll_forever,
        args=(repo, _slack_poster(), minutes),
        kwargs={"memory": _memory(), "post_note": _slack_note_poster()},
        name="news-watcher",
        daemon=True,
    )
    thread.start()
    print(f"[pipeline] news watcher started, every {minutes} min", flush=True)
    return thread


def main() -> None:
    load_dotenv()
    from database import NewsEventRepository, create_supabase_client

    repo = NewsEventRepository(create_supabase_client())
    poster = _slack_poster()
    memory, note = _memory(), _slack_note_poster()
    if "--loop" in sys.argv:
        _poll_forever(repo, poster, int(os.environ.get("POLL_MINUTES", "15")), memory=memory, post_note=note)
    else:
        print("[pipeline]", run_once(repo, poster, memory=memory, post_note=note))


if __name__ == "__main__":
    main()

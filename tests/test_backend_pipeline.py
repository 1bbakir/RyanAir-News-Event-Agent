from pathlib import Path

from backend import rss
from backend.analyzer import analyze
from backend.pipeline import run_once
from frontend_app.backend_client import alert_from_news_event

SAMPLE = (Path(__file__).parent / "fixtures" / "google_news_sample.xml").read_text()


def test_parse_feed_cleans_title_source_and_summary():
    articles = rss.parse_feed(SAMPLE, "Ryanair")
    first = articles[0]
    assert first.title == "Ryanair cancels 400 flights as French strike hits"
    assert first.source == "BBC News"
    assert first.summary == ""  # Google repeats the title; dropped
    assert first.published_at.year == 2026
    assert articles[1].summary == "Passenger numbers rose 9% year on year."


def test_fetch_all_dedups_and_survives_broken_feed(monkeypatch):
    real_parse = rss.parse_feed

    def fake_parse(source, company, limit=10):
        if company == "Broken":
            raise RuntimeError("down")
        return real_parse(SAMPLE, company, limit)

    monkeypatch.setattr(rss, "parse_feed", fake_parse)
    articles = rss.fetch_all({"Ryanair": "x", "Broken": "y"})
    assert [a.url for a in articles] == [
        "https://news.example.com/ryanair-strike",
        "https://news.example.com/ryanair-record",
    ]


def test_analyzer_placeholder_levels(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    strike, record, _ = rss.parse_feed(SAMPLE, "Ryanair")
    assert analyze(strike).threat_level == "high"
    assert analyze(record).sentiment == "positive"
    competitor = strike.model_copy(update={"company": "easyJet"})
    assert analyze(competitor).is_competitor is True


class FakeRepo:
    def __init__(self):
        self.rows, self.attached = {}, []

    def url_exists(self, url):
        return url in self.rows

    def create_news_event(self, row):
        saved = {"id": f"id-{len(self.rows)}", "slack_message_ts": None, "created_at": "2026-12-28T10:00:00+00:00", **row}
        self.rows[row["article_url"]] = saved
        return saved

    def get_news_event(self, event_id):
        return next(r for r in self.rows.values() if r["id"] == event_id)

    def attach_slack_message(self, event_id, channel, ts):
        self.attached.append((event_id, channel, ts))
        row = self.get_news_event(event_id)
        row["slack_message_ts"], row["slack_channel_id"] = ts, channel

    def pending_alerts(self, levels, since_iso):
        return [r for r in self.rows.values()
                if not r.get("slack_message_ts") and not r.get("duplicate_of") and r["threat_level"] in levels]


def test_run_once_saves_alerts_and_dedups(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("SLACK_ALERT_CHANNEL", "#ryanair-alerts")
    monkeypatch.setenv("ALERT_MIN_LEVEL", "medium")
    repo, posted = FakeRepo(), []
    articles = rss.fetch_all({"Ryanair": SAMPLE})

    def post(row):
        posted.append(alert_from_news_event(row))  # row must fit the Slack contract
        return "123.456"

    stats = run_once(repo, post, articles)
    assert stats["saved"] == 2 and stats["alerted"] == 1  # only the strike is alert-worthy
    assert posted[0].threat_level == "high"
    assert posted[0].sentiment == "negative"  # sentiment is stored, not lost
    assert repo.attached == [("id-0", "#ryanair-alerts", "123.456")]

    again = run_once(repo, post, articles)
    assert again["skipped_old"] == 2 and again["saved"] == 0


def test_alert_min_level(monkeypatch):
    from backend.pipeline import alert_levels

    monkeypatch.delenv("ALERT_MIN_LEVEL", raising=False)
    assert alert_levels() == {"high", "critical"}
    monkeypatch.setenv("ALERT_MIN_LEVEL", "medium")
    assert alert_levels() == {"medium", "high", "critical"}
    monkeypatch.setenv("ALERT_MIN_LEVEL", "nonsense")
    assert alert_levels() == {"high", "critical"}


def test_poll_forever_survives_errors_and_stops(monkeypatch):
    import threading

    from backend import pipeline

    calls = []

    def flaky(repo, poster, **_):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("network down")
        stop.set()
        return {}

    stop = threading.Event()
    monkeypatch.setattr(pipeline, "run_once", flaky)
    pipeline._poll_forever(None, None, minutes=0, stop=stop)
    assert len(calls) == 2  # first failure did not stop the loop


def test_server_does_not_start_watcher_in_mock_mode(monkeypatch):
    from unittest.mock import patch

    from frontend_app import backend_client

    monkeypatch.setenv("SLACK_BOT_TOKEN", "xoxb-test")
    with patch("slack_sdk.WebClient.auth_test", return_value={"ok": True, "user_id": "UB", "bot_id": "B", "team_id": "T"}):
        from frontend_app.slack import server

    monkeypatch.setattr(backend_client, "USE_MOCK", True)
    started = []
    monkeypatch.setattr("backend.pipeline.start_news_watcher", lambda: started.append(1))
    server._maybe_start_news_watcher()
    assert started == []

    monkeypatch.setattr(backend_client, "USE_MOCK", False)
    monkeypatch.setenv("NEWS_WATCHER", "true")
    server._maybe_start_news_watcher()
    assert started == [1]


def _articles():
    return rss.fetch_all({"Ryanair": SAMPLE})


def test_failed_slack_post_is_retried_next_run(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("SLACK_ALERT_CHANNEL", "#ryanair-alerts")
    repo, calls = FakeRepo(), []

    def broken(row):
        raise RuntimeError("slack is down")

    first = run_once(repo, broken, _articles())
    assert first["saved"] == 2 and first["alert_failed"] == 1 and not repo.attached

    def working(row):
        calls.append(row["title"])
        return "999.1"

    second = run_once(repo, working, _articles())
    assert second["retried"] == 1 and second["alerted"] == 1
    assert calls == ["Ryanair cancels 400 flights as French strike hits"]
    assert run_once(repo, working, _articles())["retried"] == 0  # not posted twice


def test_irrelevant_articles_are_not_reanalysed(monkeypatch):
    from backend import pipeline
    from backend.analyzer import Analysis

    pipeline._irrelevant_urls.clear()
    calls = []

    def fake_analyze(article):
        calls.append(article.url)
        return Analysis(sentiment="neutral", threat_level="none", threat_reason="-", summary="-",
                        company=article.company, is_competitor=False)

    monkeypatch.setattr(pipeline, "analyze", fake_analyze)
    repo = FakeRepo()
    run_once(repo, None, _articles())
    run_once(repo, None, _articles())
    assert len(calls) == 2  # two unique articles, analysed once each
    pipeline._irrelevant_urls.clear()


def test_same_incident_from_another_paper_becomes_thread_note(monkeypatch, tmp_path):
    import chromadb
    from chromadb.config import Settings

    from backend.memory import NewsMemory
    from backend.rss import Article

    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("SLACK_ALERT_CHANNEL", "C1")

    def embed(texts):  # same words -> same vector
        vocab = ["strike", "cancel", "record", "passenger", "french", "flights"]
        return [[float(w in t.lower()) for w in vocab] + [0.01] for t in texts]

    col = chromadb.PersistentClient(path=str(tmp_path), settings=Settings(anonymized_telemetry=False)) \
        .get_or_create_collection("test_news_memory", metadata={"hnsw:space": "cosine"})
    memory = NewsMemory(embed=embed, collection=col)
    repo, posted, notes = FakeRepo(), [], []

    stats = run_once(repo, lambda row: posted.append(row) or "111.2", _articles(), memory,
                     lambda ch, ts, text: notes.append((ch, ts, text)))
    assert stats["saved"] == 2 and len(posted) == 1 and col.count() == 2

    other_paper = Article(title="French strike: Ryanair cancels 400 flights", url="https://other.example/x",
                          source="The Guardian", company="Ryanair")
    again = run_once(repo, lambda row: posted.append(row) or "x", [other_paper], memory,
                     lambda ch, ts, text: notes.append((ch, ts, text)))

    assert again["merged_duplicates"] == 1 and again["saved"] == 0
    assert len(posted) == 1  # no second card
    assert notes and notes[0][:2] == ("C1", "111.2") and "The Guardian" in notes[0][2]
    dup = repo.rows["https://other.example/x"]
    assert dup["duplicate_of"] == "id-0" and dup["threat_level"] == "high"

    easyjet = other_paper.model_copy(update={"url": "https://other.example/y", "company": "easyJet"})
    assert memory.find_duplicate(easyjet) is None  # other company is never merged
    assert memory.search("strike cancellations")[0]["title"].startswith("Ryanair cancels")

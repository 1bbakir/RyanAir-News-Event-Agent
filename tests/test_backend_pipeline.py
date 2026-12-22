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


class FakeTable:
    def __init__(self, store):
        self.store, self.url = store, None

    def select(self, *_):
        return self

    def eq(self, _col, value):
        self.url = value
        return self

    def limit(self, _):
        return self

    def execute(self):
        class R:
            pass

        r = R()
        r.data = [1] if self.url in self.store else []
        return r


class FakeRepo:
    def __init__(self):
        self.rows, self.attached = {}, []
        self.client = self

    def table(self, _name):
        return FakeTable(self.rows)

    def create_news_event(self, row):
        saved = {"id": f"id-{len(self.rows)}", **row}
        self.rows[row["article_url"]] = saved
        return saved

    def attach_slack_message(self, event_id, channel, ts):
        self.attached.append((event_id, channel, ts))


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

    def flaky(repo, poster):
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

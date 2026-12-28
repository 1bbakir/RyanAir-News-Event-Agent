from unittest.mock import Mock

from backend import coverage
from backend.agent import answer_question

QUESTION = "What do you suggest the quality of PR comparing RyanAir to its competitors is based on the last couple of weeks news?"


def story(company, i):
    return dict(company=company, title="Report", summary="News", published_at="2026-12-22",
                article_url=f"https://example.org/{i}", source_name="BBC",
                threat_level="high", sentiment="negative")


def test_comparison(monkeypatch):
    rows = [story("Ryanair", i) for i in range(4)] + [story("easyJet", 5), story("Wizz Air", 6)]
    load = Mock(return_value=rows)
    monkeypatch.setattr(coverage, "load_rows", load)
    llm = Mock()
    invoke = llm.with_structured_output.return_value.invoke
    invoke.return_value = coverage.Advice(recommendation="Compare the first safety updates.", source_id=2)
    rows[0]["sentiment"] = None
    rows[4].update(title="Pilot seen drinking vodka", threat_level="low")
    rows[5].update(title="Emergency landing after Mayday", threat_level="medium")
    answer = answer_question(QUESTION, llm)
    load.assert_called_once_with(["Ryanair", "easyJet", "Wizz Air"], 14)
    invoke.assert_called_once()
    assert "*easyJet* · 100% negative · 1/1 flagged" in answer.text
    assert "*Wizz Air* · 100% negative · 1/1 flagged" in answer.text
    assert "*Ryanair* · 100% negative (3 rated) · 0/4 flagged" in answer.text
    assert "Compare the first safety updates. [2]" in answer.text
    assert len(answer.sources) == 3 and not answer.refused


def test_advice_falls_back_without_cutting_sentences():
    llm = Mock()
    invoke = llm.with_structured_output.return_value.invoke
    for bad in ("Review [99].", "x" * 300, "Click https://example.org", "Copy Wizz Air's safety record."):
        invoke.return_value = coverage.Advice(recommendation=bad, source_id=1)
        assert "passenger guidance." in coverage.recommendation("compare", [], [{"title": "News"}], llm)
    invoke.side_effect = TimeoutError
    assert "passenger guidance." in coverage.recommendation("compare", [], [], llm)


def test_same_risk_screen_regardless_of_alert_priority():
    for company in coverage.AIRLINES:
        row = dict(story(company, 1), title="Flight returns after cockpit security scare")
        for level in ("low", "critical"):
            assert coverage.risk_signal(dict(row, threat_level=level)) == "security"
        assert coverage.risk_signal(dict(row, title="No flights on Christmas Day")) is None
        assert coverage.risk_signal(dict(row, title="Emergency landing after passenger heart attack")) is None


def test_backfill_guards_against_overwriting_concurrent_ratings(monkeypatch):
    from backend import backfill_sentiment as job

    db = Mock()
    table = db.table.return_value
    table.select.return_value.is_.return_value.order.return_value.limit.return_value.execute.return_value.data = [
        dict(story("Ryanair", 1), id="abc", sentiment=None)]
    monkeypatch.setattr(job, "analyze_with_llm", lambda article: Mock(sentiment="negative"))
    assert job.backfill(db) == {"negative": 1}
    table.update.assert_not_called()
    guard = table.update.return_value.eq.return_value.is_
    guard.return_value.execute.return_value.data = []
    assert job.backfill(db, apply=True) == {}
    table.update.assert_called_once_with({"sentiment": "negative"})
    guard.assert_called_once_with("sentiment", "null")


def test_sparse_coverage(monkeypatch):
    llm = Mock()
    monkeypatch.setattr(coverage, "load_rows", lambda *_: [story("Ryanair", 1)])
    assert "Not enough" in answer_question(QUESTION, llm).text
    monkeypatch.setattr(coverage, "load_rows", lambda *_: [])
    assert answer_question(QUESTION, llm).refused
    llm.with_structured_output.assert_not_called()


def test_scope():
    assert coverage.scope("How should Ryanair improve its public image?") == ["Ryanair"]
    assert coverage.scope("Compare easyJet vs Wizz Air") == ["easyJet", "Wizz Air"]
    assert coverage.scope("What happened with Ryanair this week?") == []
    assert coverage.scope("How do we respond to the strike?") == []
    assert coverage.window_days("last week") == 7
    assert coverage.window_days("past 4 days") == 4
    assert coverage.window_days("last 30 days") == 14


def test_strategy_does_not_infer_disruption(monkeypatch):
    row = dict(story("Ryanair", 1), title="Zero flights on Christmas Day")
    monkeypatch.setattr(coverage, "load_rows", lambda *_: [row])
    llm = Mock()
    llm.with_structured_output.return_value.invoke.return_value = coverage.Advice(
        recommendation="Apologise for cancellations.", source_id=1)
    answer = answer_question("How should Ryanair improve its public image?", llm)
    assert "published schedule" in answer.text and "Apologise" not in answer.text

import json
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
    invoke.return_value = coverage.Advice(recommendation="Review.")
    rows[0]["sentiment"] = None
    answer = answer_question(QUESTION, llm)
    load.assert_called_once_with(["Ryanair", "easyJet", "Wizz Air"], 14)
    invoke.assert_called_once()
    payload = json.loads(invoke.call_args.args[0][1].content)
    assert len(payload["reports"]) == 4 and "https" not in str(payload)
    assert "Ryanair (4)" in answer.text and "100% negative" in answer.text
    assert "Review." in answer.text and "among 3 rated" in answer.text
    assert "1 of 6 reports lack" in answer.text
    assert len(answer.sources) == 4 and not answer.refused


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
        recommendation="Apologise for cancellations.")
    answer = answer_question("How should Ryanair improve its public image?", llm)
    assert "published schedule" in answer.text and "Apologise" not in answer.text

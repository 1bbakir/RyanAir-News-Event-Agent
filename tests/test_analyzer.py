from types import SimpleNamespace

from backend import analyzer
from backend.rss import Article


def _article(company="Ryanair", title="Ryanair cancels 400 flights as French strike hits"):
    return Article(title=title, url="https://x/1", source="BBC", company=company)


def _fake_completion(parsed, refusal=None):
    msg = SimpleNamespace(parsed=parsed, refusal=refusal)
    return SimpleNamespace(choices=[SimpleNamespace(message=msg)])


class FakeClient:
    def __init__(self, completion=None, error=None):
        self.calls = []
        self.completion, self.error = completion, error
        self.chat = SimpleNamespace(completions=SimpleNamespace(parse=self._parse))

    def _parse(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return self.completion


def test_without_key_uses_keywords(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    r = analyzer.analyze(_article())
    assert r.analyzed_by == "keywords" and r.threat_level == "high"


def test_llm_result_is_used_and_schema_is_sent(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    llm = analyzer.LLMAnalysis(
        sentiment="negative", threat_level="critical", threat_reason="Mass disruption.", summary="Strike."
    )
    client = FakeClient(_fake_completion(llm))
    monkeypatch.setattr(analyzer, "_client", client)

    r = analyzer.analyze(_article(company="easyJet"))
    assert r.analyzed_by == "llm" and r.threat_level == "critical"
    assert r.is_competitor is True and r.company == "easyJet"
    call = client.calls[0]
    assert call["response_format"] is analyzer.LLMAnalysis
    assert "easyJet" in call["messages"][1]["content"]


def test_llm_error_or_refusal_falls_back(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    monkeypatch.setattr(analyzer, "_client", FakeClient(error=RuntimeError("429")))
    assert analyzer.analyze(_article()).analyzed_by == "keywords"

    monkeypatch.setattr(analyzer, "_client", FakeClient(_fake_completion(None, "refused")))
    assert analyzer.analyze(_article()).analyzed_by == "keywords"

import re

import chromadb
import pytest
from chromadb.config import Settings

from backend import rag
from frontend_app import backend_client

VOCAB = ["strike", "atc", "cancel", "safety", "door", "emergency", "bag", "fee", "data",
         "breach", "competitor", "easyjet", "refund", "tone", "delay", "privacy", "spokesperson"]


def fake_embed(texts):
    """Tiny bag-of-words embedding so tests need no API key."""
    vectors = []
    for t in texts:
        words = re.findall(r"[a-z]+", t.lower())
        v = [float(sum(w.startswith(k) for w in words)) for k in VOCAB]
        vectors.append(v + [0.0 if any(v) else 1.0])  # extra "unknown topic" dimension
    return vectors


@pytest.fixture
def collection(tmp_path):
    client = chromadb.PersistentClient(path=str(tmp_path), settings=Settings(anonymized_telemetry=False))
    col = client.get_or_create_collection("test_guidelines", metadata={"hnsw:space": "cosine"})
    return rag.build_index(fake_embed, col)


def test_chunks_have_section_sources():
    chunks = rag.load_chunks()
    sources = {c.source for c in chunks}
    assert "safety_incidents.md#First response" in sources
    assert all("#" in s for s in sources)
    assert not any(s.lower().startswith("readme") for s in sources)


def test_index_is_not_rebuilt_when_unchanged(collection, capsys):
    rag.build_index(fake_embed, collection)
    assert "indexed" not in capsys.readouterr().out


def test_retrieve_finds_relevant_section(collection):
    hits = rag.retrieve("ATC strike cancels flights", fake_embed, collection)
    assert hits and hits[0].source.startswith("disruptions_and_strikes.md")


STRIKE_ROW = {"id": "1", "title": "Ryanair cancels flights after ATC strike", "summary": "Strike cancels 400 flights.",
              "company": "Ryanair", "threat_level": "high"}


def test_draft_ok_cites_only_retrieved_sources(collection):
    def writer(article, hits):
        assert "ATC strike" in article
        return rag.DraftAnswer(status="ok", draft="A Ryanair spokesperson said ...",
                               sources_used=[hits[0].source, "invented.md#Nope"], reason="Strike guideline.")

    result = rag.draft_pr_response(STRIKE_ROW, fake_embed, writer, collection)
    assert result.status == "ok"
    assert result.sources and "invented.md#Nope" not in result.sources


def test_refuses_when_nothing_relevant(collection):
    def writer(*_):
        raise AssertionError("LLM must not be called without guidelines")

    row = {"id": "2", "title": "Ryanair sponsors a football club", "summary": "Shirt sponsorship."}
    assert rag.draft_pr_response(row, fake_embed, writer, collection).status == "refused"


def test_llm_refusal_and_errors(collection):
    refuse = lambda *_: rag.DraftAnswer(status="refused", draft="", sources_used=[], reason="Not covered.")
    assert rag.draft_pr_response(STRIKE_ROW, fake_embed, refuse, collection).reason == "Not covered."

    def boom(*_):
        raise RuntimeError("429")

    assert rag.draft_pr_response(STRIKE_ROW, fake_embed, boom, collection).status == "error"


def test_backend_client_real_path_saves_draft(monkeypatch):
    saved = []

    class Repo:
        def get_news_event(self, article_id):
            return {**STRIKE_ROW, "id": article_id}

        def save_pr_draft(self, article_id, draft, citation, version=None):
            saved.append((article_id, draft, citation))

    monkeypatch.setattr(backend_client, "USE_MOCK", False)
    monkeypatch.setattr(backend_client, "_repo", Repo())
    monkeypatch.setattr(rag, "draft_pr_response", lambda row: rag.DraftResult(
        status="ok", draft="Statement", sources=["a.md#B"]))

    result = backend_client.draft_pr_response("uuid-1")
    assert result.status == "ok" and saved == [("uuid-1", "Statement", "a.md#B")]


def test_mock_ids_still_use_mock_with_real_backend(monkeypatch):
    monkeypatch.setattr(backend_client, "USE_MOCK", False)
    monkeypatch.setattr("frontend_app.mock_backend.time.sleep", lambda *_: None)
    assert backend_client.draft_pr_response("mock-003").status == "refused"


def test_prompt_forbids_invented_details():
    assert "[flight number]" in rag.DRAFT_PROMPT and "NEVER invent" in rag.DRAFT_PROMPT


def test_regenerate_increments_draft_version(monkeypatch):
    calls = []

    class Repo:
        def get_news_event(self, article_id):
            return {**STRIKE_ROW, "id": article_id, "draft_version": 2}

        def save_pr_draft(self, article_id, draft, citation, version=None):
            calls.append(version)

    monkeypatch.setattr(backend_client, "USE_MOCK", False)
    monkeypatch.setattr(backend_client, "_repo", Repo())
    monkeypatch.setattr(rag, "draft_pr_response", lambda row: rag.DraftResult(status="ok", draft="S", sources=["a"]))
    backend_client.draft_pr_response("uuid-1")
    assert calls == [3]


def test_approve_is_saved_for_real_articles_only(monkeypatch):
    approved = []

    class Repo:
        def approve_pr_draft(self, article_id, user_id, draft):
            approved.append((article_id, user_id, draft))

    monkeypatch.setattr(backend_client, "USE_MOCK", False)
    monkeypatch.setattr(backend_client, "_repo", Repo())
    backend_client.approve_draft("mock-001", "U1", "x")  # demo card -> nothing saved
    backend_client.approve_draft("uuid-1", "U1", "Final text")
    assert approved == [("uuid-1", "U1", "Final text")]

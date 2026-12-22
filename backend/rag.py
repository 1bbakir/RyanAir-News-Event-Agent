"""Step 3: RAG over brand guidelines -> draft PR response with cited sources.

  python -m backend.rag --rebuild          # (re)index knowledge/*.md into ChromaDB
  python -m backend.rag "ATC strike cancellations"   # see what gets retrieved

Rules from the brief:
- the draft is written ONLY from retrieved guideline sections,
- every draft cites its sources (file.md#Section),
- if no relevant guideline is found, the bot refuses instead of inventing.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any, Callable, Literal

from pydantic import BaseModel

from frontend_app.schemas import DraftResult

KNOWLEDGE_DIR = Path(os.environ.get("KNOWLEDGE_DIR", Path(__file__).resolve().parent.parent / "knowledge"))
CHROMA_PATH = os.environ.get("CHROMA_PATH", "chroma_db")
COLLECTION = "brand_guidelines"
EMBED_MODEL = os.environ.get("OPENAI_EMBED_MODEL", "text-embedding-3-small")
TOP_K = 4
# cosine distance: 0 = identical, 1 = unrelated. Above this a chunk is "not relevant".
MAX_DISTANCE = float(os.environ.get("RAG_MAX_DISTANCE", "0.75"))

Embedder = Callable[[list[str]], list[list[float]]]


class Chunk(BaseModel):
    source: str  # e.g. "safety_incidents.md#First response"
    text: str


class Hit(Chunk):
    distance: float


# ---------- loading ----------
def load_chunks(folder: Path = KNOWLEDGE_DIR) -> list[Chunk]:
    """Split every markdown file into one chunk per '## Section'."""
    chunks: list[Chunk] = []
    for path in sorted(folder.glob("*.md")):
        if path.name.lower() == "readme.md":
            continue
        title, section, lines = "", None, []

        def flush():
            body = "\n".join(lines).strip()
            if section and body:
                chunks.append(Chunk(source=f"{path.name}#{section}", text=f"{title} - {section}\n{body}"))

        for line in path.read_text(encoding="utf-8").splitlines():
            if line.startswith("## "):
                flush()
                section, lines = line[3:].strip(), []
            elif line.startswith("# "):
                title = line[2:].strip()
            else:
                lines.append(line)
        flush()
    return chunks


# ---------- embeddings + vector store ----------
def openai_embedder(texts: list[str]) -> list[list[float]]:
    from backend.analyzer import _openai_client

    response = _openai_client().embeddings.create(model=EMBED_MODEL, input=texts)
    return [item.embedding for item in response.data]


def _collection(path: str = CHROMA_PATH):
    import chromadb
    from chromadb.config import Settings

    client = chromadb.PersistentClient(path=path, settings=Settings(anonymized_telemetry=False))
    return client.get_or_create_collection(COLLECTION, metadata={"hnsw:space": "cosine"})


def build_index(embed: Embedder = openai_embedder, collection=None, force: bool = False):
    """Index knowledge/*.md. Skips work if the files did not change."""
    collection = collection or _collection()
    chunks = load_chunks()
    stored = collection.get(include=["documents"])
    current = dict(zip(stored["ids"], stored["documents"]))
    if not force and current == {c.source: c.text for c in chunks}:
        return collection  # files unchanged -> no new embedding calls

    existing = stored["ids"]
    if existing:
        collection.delete(ids=existing)
    if chunks:
        collection.add(
            ids=[c.source for c in chunks],
            documents=[c.text for c in chunks],
            embeddings=embed([c.text for c in chunks]),
            metadatas=[{"source": c.source} for c in chunks],
        )
    print(f"[rag] indexed {len(chunks)} guideline sections")
    return collection


def retrieve(query: str, embed: Embedder = openai_embedder, collection=None, k: int = TOP_K) -> list[Hit]:
    collection = collection or build_index(embed)
    if collection.count() == 0:
        return []
    result = collection.query(query_embeddings=embed([query]), n_results=min(k, collection.count()))
    hits = [
        Hit(source=meta["source"], text=doc, distance=dist)
        for doc, meta, dist in zip(result["documents"][0], result["metadatas"][0], result["distances"][0])
    ]
    return [h for h in hits if h.distance <= MAX_DISTANCE]


# ---------- drafting ----------
class DraftAnswer(BaseModel):
    """What the LLM must return."""

    status: Literal["ok", "refused"]
    draft: str
    sources_used: list[str]
    reason: str


DRAFT_PROMPT = """You write draft PR statements for Ryanair's communications team.
You get a news article and numbered excerpts from Ryanair's internal brand guidelines.

Rules:
- Use ONLY the guideline excerpts. Do not add facts, numbers or promises that are not in the article or the excerpts.
- NEVER invent specific details (flight numbers, dates, airports, passenger counts, names).
  If a guideline asks for a detail the article does not give, write a placeholder in square
  brackets, e.g. [flight number], so a human fills it in before publishing.
- If the excerpts do not tell you how Ryanair should respond to this kind of story, set status="refused",
  leave draft empty and explain in reason which guideline is missing.
- Otherwise set status="ok", write the statement (max 120 words, as "a Ryanair spokesperson"),
  and list in sources_used the exact source names of the excerpts you relied on.
- reason: one sentence on why these guidelines apply."""


def _article_text(row: dict[str, Any]) -> str:
    return (
        f"Company: {row.get('company') or 'Ryanair'}\n"
        f"Title: {row.get('title', '')}\n"
        f"Source: {row.get('source_name') or 'unknown'}\n"
        f"Threat level: {row.get('threat_level', 'unknown')}\n"
        f"Why it matters: {row.get('threat_reason') or '-'}\n"
        f"Summary: {row.get('summary') or '-'}"
    )


def llm_draft(article: str, hits: list[Hit]) -> DraftAnswer:
    from backend.analyzer import _openai_client

    excerpts = "\n\n".join(f"[{i}] source: {h.source}\n{h.text}" for i, h in enumerate(hits, 1))
    completion = _openai_client().chat.completions.parse(
        model=os.environ.get("OPENAI_MODEL", "gpt-4o-mini"),
        temperature=0.3,
        messages=[
            {"role": "system", "content": DRAFT_PROMPT},
            {"role": "user", "content": f"ARTICLE\n{article}\n\nGUIDELINE EXCERPTS\n{excerpts}"},
        ],
        response_format=DraftAnswer,
    )
    answer = completion.choices[0].message.parsed
    if answer is None:
        raise ValueError(completion.choices[0].message.refusal or "empty LLM answer")
    return answer


def draft_pr_response(
    row: dict[str, Any],
    embed: Embedder = openai_embedder,
    write: Callable[[str, list[Hit]], DraftAnswer] = llm_draft,
    collection=None,
) -> DraftResult:
    """Article row (from Supabase) -> DraftResult for the Slack frontend."""
    article = _article_text(row)
    try:
        hits = retrieve(f"{row.get('title', '')}\n{row.get('summary') or ''}", embed, collection)
        if not hits:
            return DraftResult(
                status="refused",
                reason="No brand guideline covers this kind of story, so no draft was written. Please ask the PR lead.",
            )
        answer = write(article, hits)
    except Exception as exc:  # noqa: BLE001
        return DraftResult(status="error", reason=f"Drafting failed: {exc}")

    if answer.status == "refused" or not answer.draft.strip():
        return DraftResult(status="refused", reason=answer.reason or "The guidelines do not cover this story.")

    retrieved = [h.source for h in hits]
    sources = [s for s in answer.sources_used if s in retrieved] or retrieved  # never cite unknown sources
    return DraftResult(status="ok", draft=answer.draft.strip(), sources=sources, reason=answer.reason)


if __name__ == "__main__":
    from dotenv import load_dotenv

    load_dotenv()
    if "--rebuild" in sys.argv:
        build_index(force=True)
    else:
        query = " ".join(a for a in sys.argv[1:]) or "flights cancelled because of an air traffic control strike"
        for hit in retrieve(query):
            print(f"{hit.distance:.2f}  {hit.source}")

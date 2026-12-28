"""Short-term memory: recent news stories in ChromaDB (brief, Week 2).

Two ChromaDB collections exist side by side in CHROMA_PATH:
  - brand_guidelines  (long-term, backend/rag.py)
  - news_memory       (short-term, this file): every analysed story of the last
                      MEMORY_DAYS days, searchable by meaning.

Used for:
  1. semantic dedup - five papers reporting the same incident -> one Slack card,
     the others are added to that card's thread as "also reported by ...";
  2. answering questions about recent news (agent tool, see backend/agent.py).
"""
from __future__ import annotations

import os
import time
from typing import Any

from backend.rag import CHROMA_PATH, Embedder, openai_embedder
from backend.rss import Article

COLLECTION = "news_memory"
MEMORY_DAYS = int(os.environ.get("MEMORY_DAYS", "14"))
DUPLICATE_HOURS = int(os.environ.get("DUPLICATE_HOURS", "48"))
# cosine distance below which two stories count as the same incident
DUPLICATE_DISTANCE = float(os.environ.get("DUPLICATE_DISTANCE", "0.25"))


def story_text(title: str, summary: str = "") -> str:
    return f"{title}\n{summary}".strip()


class NewsMemory:
    def __init__(self, embed: Embedder = openai_embedder, collection=None, path: str = CHROMA_PATH):
        if collection is None:
            import chromadb
            from chromadb.config import Settings

            client = chromadb.PersistentClient(path=path, settings=Settings(anonymized_telemetry=False))
            collection = client.get_or_create_collection(COLLECTION, metadata={"hnsw:space": "cosine"})
        self.collection = collection
        self.embed = embed
        self._cache: dict[str, list[float]] = {}  # avoid embedding the same text twice

    def _vector(self, text: str) -> list[float]:
        if text not in self._cache:
            if len(self._cache) > 500:
                self._cache.clear()
            self._cache[text] = self.embed([text])[0]
        return self._cache[text]

    def _query(self, text: str, k: int, since: float) -> list[dict[str, Any]]:
        if self.collection.count() == 0:
            return []
        result = self.collection.query(
            query_embeddings=[self._vector(text)],
            n_results=min(k, self.collection.count()),
            where={"seen_ts": {"$gte": since}},
        )
        return [
            {**meta, "distance": dist, "text": doc}
            for doc, meta, dist in zip(result["documents"][0], result["metadatas"][0], result["distances"][0])
        ]

    def find_duplicate(self, article: Article) -> dict[str, Any] | None:
        """The already-known story this article reports on, if any (same company, last 48 h)."""
        since = time.time() - DUPLICATE_HOURS * 3600
        for hit in self._query(story_text(article.title, article.summary), 3, since):
            if hit["distance"] <= DUPLICATE_DISTANCE and hit.get("company") == article.company:
                return hit
        return None

    def remember(self, event_id: str, article: Article, analysis) -> None:
        text = story_text(article.title, analysis.summary or article.summary)
        self.collection.upsert(
            ids=[event_id],
            documents=[text],
            embeddings=[self._vector(story_text(article.title, article.summary))],
            metadatas=[{
                "event_id": event_id,
                "title": article.title,
                "company": article.company,
                "source": article.source,
                "url": article.url,
                "threat_level": analysis.threat_level,
                "sentiment": analysis.sentiment,
                "published": article.published_at.isoformat() if article.published_at else "",
                "seen_ts": time.time(),
            }],
        )

    def search(self, query: str, k: int = 6, days: int = 7) -> list[dict[str, Any]]:
        """Recent stories most similar in meaning to `query`."""
        return self._query(query, k, time.time() - days * 86400)

    def prune(self) -> int:
        """Forget stories older than MEMORY_DAYS (it is short-term memory)."""
        old = self.collection.get(where={"seen_ts": {"$lt": time.time() - MEMORY_DAYS * 86400}})["ids"]
        if old:
            self.collection.delete(ids=old)
        return len(old)


_shared: "NewsMemory | None" = None


def get_memory() -> "NewsMemory | None":
    """One shared memory per process (news watcher + agent). None without an OpenAI key."""
    global _shared
    if _shared is None and os.environ.get("OPENAI_API_KEY"):
        _shared = NewsMemory()
    return _shared

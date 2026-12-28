"""The ONE place where the Slack frontend talks to the backend.

Integration with the real backend = change only this file.
"""
import os
from typing import Any

from dotenv import load_dotenv

from frontend_app.schemas import Alert, DraftResult

load_dotenv()  # read .env before USE_MOCK, even if this module is imported first
USE_MOCK = os.getenv("USE_MOCK_BACKEND", "true").lower() == "true"
OWN_COMPANY = "ryanair"


def alert_from_news_event(row: dict[str, Any]) -> Alert:
    """Convert a Supabase ``news_events`` row into the Slack alert contract."""

    company = row.get("company") or "Ryanair"
    is_competitor = row.get("is_competitor")
    if is_competitor is None:
        is_competitor = company.strip().lower() != OWN_COMPANY

    return Alert(
        article_id=str(row["id"]),
        title=row["title"],
        url=row["article_url"],
        source=row.get("source_name") or "Unknown source",
        published_at=row.get("published_at") or row.get("created_at"),
        company=company,
        is_competitor=is_competitor,
        sentiment=row.get("sentiment") or "neutral",
        threat_level=row["threat_level"],
        threat_reason=row.get("threat_reason"),
        summary=row.get("summary") or "",
    )


_repo = None


def _repository():
    global _repo
    if _repo is None:
        from database import NewsEventRepository, create_supabase_client

        _repo = NewsEventRepository(create_supabase_client())
    return _repo


def _is_mock(article_id: str) -> bool:
    # "@bot demo" cards use mock ids, so the demo keeps working with the real backend on.
    return USE_MOCK or article_id.startswith("mock-")


def draft_pr_response(article_id: str) -> DraftResult:
    """Run the RAG workflow for an article and return a draft (or a refusal)."""
    if _is_mock(article_id):
        from frontend_app.mock_backend import draft_pr_response as mock_draft

        return mock_draft(article_id)

    from backend.rag import draft_pr_response as rag_draft

    repo = _repository()
    row = repo.get_news_event(article_id)
    result = rag_draft(row)
    if result.status == "ok":
        try:
            version = (row.get("draft_version") or 0) + 1  # Regenerate -> version 2, 3 ...
            repo.save_pr_draft(article_id, result.draft, ", ".join(result.sources), version)
        except Exception as exc:  # noqa: BLE001 - the draft is still shown in Slack
            print(f"[backend_client] could not save draft: {exc}")
    return result


def approve_draft(article_id: str, user_id: str, draft: str | None = None) -> None:
    """Store the approval (who, when, which text) in Supabase. Raises if it could not be saved."""
    if _is_mock(article_id):
        return
    _repository().approve_pr_draft(article_id, user_id, draft)

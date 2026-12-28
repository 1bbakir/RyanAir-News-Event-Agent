"""Supabase persistence for news events and generated PR drafts."""

from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Any

from supabase import Client, create_client


def create_supabase_client() -> Client:
    """Create a server-side Supabase client from environment variables."""

    url = os.environ.get("SUPABASE_URL")
    key = os.environ.get("SUPABASE_SECRET_KEY")
    if not url or not key:
        raise RuntimeError(
            "SUPABASE_URL and SUPABASE_SECRET_KEY are required for database access"
        )

    return create_client(url, key)


class NewsEventRepository:
    """Small data-access layer for the public.news_events table."""

    def __init__(self, client: Client) -> None:
        self.client = client

    def create_news_event(self, event: dict[str, Any]) -> dict[str, Any]:
        response = (
            self.client.table("news_events")
            .upsert(event, on_conflict="article_url")
            .execute()
        )
        if not response.data:
            raise RuntimeError("Supabase did not return the inserted news event")
        return response.data[0]

    def attach_slack_message(
        self,
        event_id: str,
        channel_id: str,
        message_ts: str | None,
    ) -> None:
        response = (
            self.client.table("news_events")
            .update(
                {
                    "slack_channel_id": channel_id,
                    "slack_message_ts": message_ts,
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                }
            )
            .eq("id", event_id)
            .select("id")
            .execute()
        )
        if not response.data:
            raise LookupError(f"News event {event_id} was not found")

    def get_news_event(self, event_id: str) -> dict[str, Any]:
        response = (
            self.client.table("news_events")
            .select("*")
            .eq("id", event_id)
            .single()
            .execute()
        )
        if not response.data:
            raise LookupError(f"News event {event_id} was not found")
        return response.data

    def save_pr_draft(
        self, event_id: str, draft: str, citation: str, version: int | None = None
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()
        payload = {
            "pr_draft": draft,
            "pr_citation": citation,
            "pr_draft_generated_at": now,
            "updated_at": now,
        }
        if version is not None:  # approval workflow columns (see supabase_schema.sql)
            payload.update({"draft_version": version, "pr_status": "draft"})
        response = (
            self.client.table("news_events")
            .update(payload)
            .eq("id", event_id)
            .select("id")
            .execute()
        )
        if not response.data:
            raise LookupError(f"News event {event_id} was not found")

    def url_exists(self, url: str) -> bool:
        response = (
            self.client.table("news_events")
            .select("id")
            .eq("article_url", url)
            .limit(1)
            .execute()
        )
        return bool(response.data)

    def pending_alerts(self, levels: list[str], since_iso: str) -> list[dict[str, Any]]:
        """Alert-worthy stories saved after `since_iso` whose Slack card was never posted."""
        response = (
            self.client.table("news_events")
            .select("*")
            .is_("slack_message_ts", "null")
            .is_("duplicate_of", "null")
            .in_("threat_level", levels)
            .gte("created_at", since_iso)
            .execute()
        )
        return response.data or []

    def approve_pr_draft(self, event_id: str, user_id: str, draft: str | None) -> None:
        """Record who approved which text, and when."""
        now = datetime.now(timezone.utc).isoformat()
        response = (
            self.client.table("news_events")
            .update(
                {
                    "pr_status": "approved",
                    "approved_by": user_id,
                    "approved_at": now,
                    "approved_draft": draft,
                    "updated_at": now,
                }
            )
            .eq("id", event_id)
            .select("id")
            .execute()
        )
        if not response.data:
            raise LookupError(f"News event {event_id} was not found")

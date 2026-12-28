"""Click flow with a fake Slack client: ack first, status updates, approve."""
import os
from unittest.mock import MagicMock, patch

import pytest

os.environ.setdefault("SLACK_BOT_TOKEN", "xoxb-test")


@pytest.fixture(scope="module")
def server():
    with patch("slack_sdk.WebClient.auth_test", return_value={"ok": True, "user_id": "UB", "bot_id": "B", "team_id": "T"}):
        from frontend_app.slack import server as srv
    return srv


def _alert_body(article_id="mock-001"):
    from frontend_app.mock_backend import MOCK_ALERTS
    from frontend_app.slack import blocks

    msg = blocks.alert_message(next(a for a in MOCK_ALERTS if a.article_id == article_id))
    return {
        "actions": [{"value": article_id}],
        "channel": {"id": "C1"},
        "user": {"id": "U1"},
        "message": {"ts": "100.1", **msg},
    }


def _run_now(server):
    """Run background jobs immediately, so the test can check the result."""
    return patch.object(server.executor, "submit", side_effect=lambda fn, *a: fn(*a))


def test_draft_click_acks_first_then_updates_alert_and_thread(server):
    with patch("frontend_app.backend_client.draft_pr_response") as draft, _run_now(server):
        from frontend_app.schemas import DraftResult

        draft.return_value = DraftResult(status="ok", draft="Sorry", sources=["crisis_communication.md"])
        client, ack = MagicMock(), MagicMock()
        client.chat_postMessage.return_value = {"ts": "200.2"}
        server.on_draft_clicked(ack, _alert_body(), client)

    ack.assert_called_once()
    updates = [c.kwargs for c in client.chat_update.call_args_list]
    alert_updates = [u for u in updates if u["ts"] == "100.1"]
    assert "Drafting" in str(alert_updates[0]["attachments"])
    assert "Draft ready" in str(alert_updates[-1]["attachments"])
    draft_update = next(u for u in updates if u["ts"] == "200.2")
    assert "approve_draft" in str(draft_update["attachments"])


def test_refusal_puts_try_again_on_alert(server):
    with _run_now(server), patch("frontend_app.mock_backend.time.sleep"):
        client = MagicMock()
        client.chat_postMessage.return_value = {"ts": "200.2"}
        server.on_draft_clicked(MagicMock(), _alert_body("mock-004"), client)  # mock-004 -> refused
    last_alert = [c.kwargs for c in client.chat_update.call_args_list if c.kwargs["ts"] == "100.1"][-1]
    assert "Try again" in str(last_alert["attachments"])


def test_approve_updates_draft(server):
    from frontend_app.schemas import DraftResult
    from frontend_app.slack import blocks

    draft = blocks.draft_message(DraftResult(status="ok", draft="Hi", sources=["a.md"]), "U1", "mock-001")
    body = {"actions": [{"value": "mock-001"}], "channel": {"id": "C1"}, "user": {"id": "U2"},
            "message": {"ts": "300.3", "thread_ts": "100.1", **draft}}
    with _run_now(server):
        client, ack = MagicMock(), MagicMock()
        server.on_approve(ack, body, client)
    ack.assert_called_once()
    assert "Approved by <@U2>" in str(client.chat_update.call_args.kwargs["attachments"])


def test_approve_saves_the_shown_text_and_warns_on_failure(server, monkeypatch):
    from frontend_app import backend_client
    from frontend_app.schemas import DraftResult
    from frontend_app.slack import blocks

    draft = blocks.draft_message(DraftResult(status="ok", draft="Fees & <rules>", sources=["a.md"]), "U1", "uuid-9")
    body = {"actions": [{"value": "uuid-9"}], "channel": {"id": "C1"}, "user": {"id": "U2"},
            "message": {"ts": "300.3", "thread_ts": "100.1", **draft}}
    saved = []
    monkeypatch.setattr(backend_client, "approve_draft", lambda *a: saved.append(a))
    with _run_now(server):
        client = MagicMock()
        server.on_approve(MagicMock(), body, client)
    assert saved == [("uuid-9", "U2", "Fees & <rules>")]
    client.chat_postEphemeral.assert_not_called()

    def boom(*_):
        raise RuntimeError("db down")

    monkeypatch.setattr(backend_client, "approve_draft", boom)
    with _run_now(server):
        client = MagicMock()
        server.on_approve(MagicMock(), body, client)
    assert "could not be saved" in client.chat_postEphemeral.call_args.kwargs["text"]


def test_mention_question_goes_to_agent_in_background(server, monkeypatch):
    import sys
    import types

    from frontend_app import backend_client

    monkeypatch.setattr(backend_client, "USE_MOCK", False)
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    fake = types.ModuleType("backend.agent")
    fake.answer_question = lambda q: types.SimpleNamespace(
        text=f"answer to {q}", tools_used=["search_recent_news"], sources=["https://x"], refused=False)
    monkeypatch.setitem(sys.modules, "backend.agent", fake)

    client, say = MagicMock(), MagicMock()
    client.chat_postMessage.return_value = {"ts": "500.5"}
    with _run_now(server):
        server.on_mention({"text": "<@UBOT> what about easyJet?", "channel": "C1", "ts": "400.4"}, say, client)
    assert client.chat_postMessage.call_args.kwargs["thread_ts"] == "400.4"
    update = client.chat_update.call_args.kwargs
    assert update["ts"] == "500.5" and "answer to what about easyJet?" in str(update["blocks"])
    assert "recent news memory" in str(update["blocks"])
    say.assert_not_called()


def test_mention_demo_and_help_still_work(server, monkeypatch):
    from frontend_app import backend_client

    monkeypatch.setattr(backend_client, "USE_MOCK", False)
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    client, say = MagicMock(), MagicMock()
    server.on_mention({"text": "<@UBOT> demo", "channel": "C1", "ts": "1"}, say, client)
    assert client.chat_postMessage.call_count == 5
    server.on_mention({"text": "<@UBOT>", "channel": "C1", "ts": "2"}, say, client)
    say.assert_called_once()

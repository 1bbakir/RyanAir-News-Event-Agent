from frontend.mock_backend import MOCK_ALERTS
from backend.schemas import DraftResult
from frontend.slack import blocks


def test_coverage_keeps_full_advice_and_all_numbered_links():
    text = "Summary " * 40 + "\n\n*Recommendation*  Compare response times [6]."
    urls = ["https://example.org/" + "a" * 840 + str(i) for i in range(6)]
    message = blocks.agent_answer_message(text, ["coverage"], urls)
    assert message["text"] == text
    parts = [block["text"]["text"] for block in message["blocks"]]
    assert all(len(part) <= 3000 for part in parts)
    assert parts[1].endswith("response times [6].")
    for i, url in enumerate(urls, 1):
        assert f"<{url}|[{i}]>" in "".join(parts)


def test_news_sections_preserve_long_links_and_plain_fallback():
    url = "https://example.org/" + "a" * 800
    story = f"**Strike**\n<{url}|BBC> · Published: 21 Dec 2026"
    message = blocks.agent_answer_message("\n\n".join([story] * 5), ["search_recent_news"], [url])
    assert len(message["blocks"]) == 6
    assert url in message["blocks"][4]["text"]["text"]
    assert "https" not in message["text"] and "BBC" in message["text"]


def test_every_alert_renders_with_button():
    for alert in MOCK_ALERTS:
        msg = blocks.alert_message(alert)
        assert msg["text"]
        card = msg["attachments"][0]
        assert card["color"].startswith("#")
        actions = card["blocks"][-1]["elements"]
        assert actions[0]["action_id"] == blocks.DRAFT_ACTION_ID
        assert actions[0]["value"] == alert.article_id


def test_high_threat_is_red():
    high = next(a for a in MOCK_ALERTS if a.threat_level == "high")
    assert blocks.alert_color(high) == blocks.COLOR_HIGH


def test_draft_cites_sources():
    msg = blocks.draft_message(DraftResult(status="ok", draft="Hi", sources=["tone_of_voice.md"]), "U1")
    assert "tone_of_voice.md" in str(msg)


def test_refusal_has_no_draft_text():
    msg = blocks.draft_message(DraftResult(status="refused", reason="nothing found"), "U1")
    assert msg["text"] == "Draft not generated"


def test_agent_markdown_is_converted_to_slack():
    from frontend.slack.blocks import to_slack_mrkdwn

    out = to_slack_mrkdwn("* **First Statement**: confirm facts\n## Sources\nSee [BBC](https://bbc.co.uk/x)")
    assert out == "• *First Statement*: confirm facts\n*Sources*\nSee <https://bbc.co.uk/x|BBC>"

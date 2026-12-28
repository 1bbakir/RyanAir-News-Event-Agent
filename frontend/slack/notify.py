"""Entry point for the BACKEND to push an alert into Slack.

Backend usage (after analysing an article):
    from frontend.slack.notify import send_alert
    send_alert(alert)          # alert is a backend.schemas.Alert
"""
import os

from dotenv import load_dotenv
from slack_sdk import WebClient

from backend.schemas import Alert
from frontend.slack.blocks import alert_message

load_dotenv()

_client = WebClient(token=os.environ.get("SLACK_BOT_TOKEN"))


def send_alert(alert: Alert, channel: str | None = None) -> str:
    """Post a colour-coded alert card. Returns the Slack message timestamp (id)."""
    channel = channel or os.environ["SLACK_ALERT_CHANNEL"]
    response = _client.chat_postMessage(channel=channel, **alert_message(alert))
    return response["ts"]


def send_thread_note(channel: str, thread_ts: str, text: str) -> None:
    """Post a short note in the thread of an existing alert card."""
    _client.chat_postMessage(channel=channel, thread_ts=thread_ts, text=text, unfurl_links=False)


if __name__ == "__main__":
    # Quick manual test: python -m frontend.slack.notify
    from frontend.mock_backend import MOCK_ALERTS

    for a in MOCK_ALERTS:
        print("posted", send_alert(a))

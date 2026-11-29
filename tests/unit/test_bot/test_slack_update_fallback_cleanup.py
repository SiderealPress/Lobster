"""
When chat.update cannot replace a "..." placeholder (e.g. ``msg_too_long`` --
chat.update has a lower length limit than chat.postMessage), the router falls
back to posting the real text as a new message. The placeholder it could not
update must then be deleted, otherwise a stray "..." stays in the channel
above the real reply forever.

Observed in production: one part of a long multi-part scheduled post hit
msg_too_long on chat.update, was re-posted directly, and left an orphaned
"..." behind.

All Slack calls are mocked -- nothing is sent to a real workspace.
"""

from unittest.mock import MagicMock

import pytest
from slack_sdk.errors import SlackApiError

from tests.unit.test_bot.test_slack_typing_indicator import load_slack_router

CHANNEL = "C0TEST12345"
PLACEHOLDER_TS = "1234567890.123456"
REPLY = "A reply that is too long for chat.update"


def _too_long() -> SlackApiError:
    return SlackApiError("msg_too_long", {"ok": False, "error": "msg_too_long"})


def _user_client(post_side_effect=None) -> MagicMock:
    client = MagicMock()
    post_response = MagicMock()
    post_response.get = lambda key, default=None: PLACEHOLDER_TS if key == "ts" else default
    client.chat_postMessage.return_value = post_response
    if post_side_effect is not None:
        client.chat_postMessage.side_effect = post_side_effect
    client.chat_update.side_effect = _too_long()
    return client


@pytest.fixture
def router():
    return load_slack_router()


def _deleted_ts(client: MagicMock) -> list[str]:
    return [c.kwargs["ts"] for c in client.chat_delete.call_args_list]


# --- outbound typing placeholder (proactive / no inbound placeholder) -------

def test_typing_placeholder_deleted_when_update_falls_back_to_post(router):
    client = _user_client()
    router.user_client = client

    assert router._send_with_typing_indicator(CHANNEL, REPLY, None) is True

    # placeholder post + fallback post with the real text
    assert client.chat_postMessage.call_args_list[-1].kwargs["text"] == REPLY
    assert _deleted_ts(client) == [PLACEHOLDER_TS]


def test_typing_placeholder_kept_when_fallback_post_also_fails(router):
    """If the real text never reached Slack, do not remove the only visible trace."""
    post_ok = MagicMock()
    post_ok.get = lambda key, default=None: PLACEHOLDER_TS if key == "ts" else default
    client = _user_client(post_side_effect=[post_ok, SlackApiError("boom", {"error": "boom"})])
    router.user_client = client

    assert router._send_with_typing_indicator(CHANNEL, REPLY, None) is False
    client.chat_delete.assert_not_called()


def test_delete_failure_does_not_affect_delivery_result(router):
    client = _user_client()
    client.chat_delete.side_effect = SlackApiError("message_not_found", {"error": "message_not_found"})
    router.user_client = client

    assert router._send_with_typing_indicator(CHANNEL, REPLY, None) is True


def test_successful_update_deletes_nothing(router):
    client = _user_client()
    client.chat_update.side_effect = None
    router.user_client = client

    assert router._send_with_typing_indicator(CHANNEL, REPLY, None) is True
    client.chat_delete.assert_not_called()


# --- inbound placeholder (posted when the user's message arrived) -----------

def test_inbound_placeholder_deleted_when_update_falls_back_to_post(router):
    client = _user_client()
    router.user_client = client

    assert router._update_placeholder(CHANNEL, PLACEHOLDER_TS, REPLY, None) is True

    assert client.chat_postMessage.call_args_list[-1].kwargs["text"] == REPLY
    assert _deleted_ts(client) == [PLACEHOLDER_TS]


def test_inbound_placeholder_kept_when_fallback_post_also_fails(router):
    client = _user_client(post_side_effect=SlackApiError("boom", {"error": "boom"}))
    router.user_client = client

    assert router._update_placeholder(CHANNEL, PLACEHOLDER_TS, REPLY, None) is False
    client.chat_delete.assert_not_called()

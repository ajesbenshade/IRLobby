"""Push a saved message to everyone with that conversation's websocket open.

REST and the websocket are separate processes in production (gunicorn and daphne) that share
the Redis channel layer. Both apps send over REST, so without this an open chat would not
update until the next refetch.

Delivery is best effort. The message is already saved, and clients catch up over REST when
they reconnect, so a channel-layer outage must never fail the send.
"""

from __future__ import annotations

import logging

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.db import transaction

logger = logging.getLogger(__name__)


def conversation_group(conversation_id) -> str:
    return f"chat_{conversation_id}"


def message_event(message) -> dict:
    return {
        "type": "chat_message",
        "payload": {
            "type": "chat.message",
            "conversationId": message.conversation_id,
            "id": message.id,
            "message": message.text,
            "userId": message.sender_id,
            "user": {"id": message.sender_id, "firstName": message.sender.first_name},
            "createdAt": message.created_at.isoformat(),
        },
    }


def _deliver(group: str, event: dict) -> None:
    layer = get_channel_layer()
    if layer is None:
        return
    try:
        async_to_sync(layer.group_send)(group, event)
    except Exception:
        logger.warning("chat.broadcast_failed", extra={"group": group}, exc_info=True)


def broadcast_message(message) -> None:
    """Send after commit, so a receiver that refetches at once can read the row."""
    group, event = conversation_group(message.conversation_id), message_event(message)
    transaction.on_commit(lambda: _deliver(group, event))

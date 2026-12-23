import json
import logging
import time
from urllib.parse import parse_qs

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncWebsocketConsumer
from django.conf import settings
from django.contrib.auth.models import AnonymousUser
from redis.asyncio import Redis
from redis.exceptions import RedisError

from activities.access import user_can_access_activity_chat
from activities.models import Activity, ActivityParticipant
from matches.models import Match
from users.social import blocked_user_ids
from utils.sanitize import strip_html

from .access import can_read_conversation, can_send_in_conversation
from .models import Conversation, Message
from .realtime import conversation_group, message_event


def _query_activity_id(scope):
    raw = scope.get("query_string", b"") or b""
    if isinstance(raw, str):
        raw = raw.encode()
    params = parse_qs(raw.decode("utf-8", errors="ignore"))
    values = params.get("activityId") or params.get("activity_id") or []
    if not values or not str(values[0]).strip():
        return None
    return values[0]


# Close code for a socket whose viewer can no longer read the conversation. Clients stop
# reconnecting on it; any other close is treated as a dropped connection.
CLOSE_NOT_ALLOWED = 4403

PRESENCE_TTL_SECONDS = 120
TYPING_TTL_SECONDS = 10
READ_RECEIPT_TTL_SECONDS = 60 * 60 * 24 * 7

_redis_client = None
logger = logging.getLogger(__name__)


async def get_redis_client():
    global _redis_client
    if _redis_client is None:
        _redis_client = Redis.from_url(settings.REDIS_URL, decode_responses=True)
    return _redis_client


async def _best_effort(operation, default=None):
    """Presence, typing, and read markers are hints. Losing Redis must not drop the chat."""
    try:
        return await operation(await get_redis_client())
    except (RedisError, OSError):
        logger.warning("chat.presence_unavailable", exc_info=True)
        return default


async def set_user_online(user_id):
    await _best_effort(
        lambda redis: redis.setex(f"user_online:{user_id}", PRESENCE_TTL_SECONDS, "1")
    )


async def clear_user_online(user_id):
    await _best_effort(lambda redis: redis.delete(f"user_online:{user_id}"))


async def is_user_online(user_id):
    return bool(await _best_effort(lambda redis: redis.get(f"user_online:{user_id}")))


def _decode_object(text_data):
    """The JSON object in a text frame, or None for binary, malformed, or non-object frames."""
    if text_data is None:
        return None
    try:
        payload = json.loads(text_data)
    except (TypeError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def _positive_int(value):
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


class ActivityChatConsumer(AsyncWebsocketConsumer):
    async def connect(self):
        # disconnect() also runs for a connection rejected below.
        self.user = None
        self.activity_rooms = set()  # Track which activity rooms this user is in

        # Check if user is authenticated
        user = self.scope.get("user", AnonymousUser())
        if user.is_anonymous:
            await self.close()
            return

        activity_id = _query_activity_id(self.scope)
        if activity_id is not None:
            is_authorized = await self.check_activity_access(user, activity_id)
            if not is_authorized:
                await self.close()
                return

        await self.accept()
        self.user = user
        await set_user_online(self.user.id)

    async def disconnect(self, close_code):
        # Leave all activity rooms
        for room in self.activity_rooms:
            await self.channel_layer.group_discard(room, self.channel_name)
            await self.channel_layer.group_send(
                room,
                {
                    "type": "presence_update",
                    "payload": {
                        "type": "activity.presence",
                        "userId": self.user.id,
                        "isOnline": False,
                    },
                },
            )
        if self.user is not None:
            await clear_user_online(self.user.id)

    async def receive(self, text_data=None, bytes_data=None):
        text_data_json = _decode_object(text_data)
        if text_data_json is None:
            await self.send(text_data=json.dumps({"error": "Invalid JSON format"}))
            return

        try:
            message_type = text_data_json.get("type")

            if message_type == "ping":
                await self.send(text_data=json.dumps({"type": "pong"}))
            elif message_type == "join_activity":
                await self.join_activity(text_data_json)
            elif message_type == "leave_activity":
                await self.leave_activity(text_data_json)
            elif message_type == "send_message":
                await self.send_activity_message(text_data_json)
            elif message_type == "typing":
                await self.handle_typing(text_data_json)
            elif message_type == "read_message":
                await self.handle_read_receipt(text_data_json)

        except Exception:
            logger.exception("chat.activity_socket_error")
            await self.send(text_data=json.dumps({"error": "Something went wrong. Try again."}))
        else:
            await set_user_online(self.user.id)

    async def join_activity(self, data):
        activity_id = data.get("activityId")
        if not activity_id:
            await self.send(text_data=json.dumps({"error": "activityId is required"}))
            return

        # Check if user is authorized to join this activity chat
        is_authorized = await self.check_activity_access(self.user, activity_id)
        if not is_authorized:
            await self.send(
                text_data=json.dumps({"error": "Not authorized to join this activity chat"})
            )
            return

        room_group_name = f"activity_chat_{activity_id}"
        self.activity_rooms.add(room_group_name)

        # Join the activity chat room
        await self.channel_layer.group_add(room_group_name, self.channel_name)

        await self.send(
            text_data=json.dumps(
                {
                    "type": "joined_activity",
                    "activityId": activity_id,
                    "message": f"Joined activity chat {activity_id}",
                }
            )
        )

        await self.channel_layer.group_send(
            room_group_name,
            {
                "type": "presence_update",
                "payload": {
                    "type": "activity.presence",
                    "userId": self.user.id,
                    "isOnline": True,
                },
            },
        )

    async def leave_activity(self, data):
        activity_id = data.get("activityId")
        if not activity_id:
            return

        room_group_name = f"activity_chat_{activity_id}"
        if room_group_name in self.activity_rooms:
            self.activity_rooms.remove(room_group_name)
            await self.channel_layer.group_discard(room_group_name, self.channel_name)

    async def send_activity_message(self, data):
        activity_id = data.get("activityId")
        message_text = data.get("message")

        if not activity_id or not message_text:
            await self.send(text_data=json.dumps({"error": "activityId and message are required"}))
            return

        # Check authorization
        is_authorized = await self.check_activity_access(self.user, activity_id)
        if not is_authorized:
            await self.send(text_data=json.dumps({"error": "Not authorized to send messages"}))
            return

        # Save message to database
        saved_message = await self.save_activity_message(self.user, activity_id, message_text)

        if saved_message:
            # Send message to activity room
            room_group_name = f"activity_chat_{activity_id}"
            await self.channel_layer.group_send(
                room_group_name,
                {
                    "type": "chat_message",
                    "data": {
                        "id": saved_message.id,
                        "message": saved_message.text,
                        "userId": saved_message.sender.id,
                        "user": {
                            "id": saved_message.sender.id,
                            "firstName": saved_message.sender.first_name,
                        },
                        "createdAt": saved_message.created_at.isoformat(),
                    },
                    "activityId": activity_id,
                },
            )

    async def chat_message(self, event):
        # Send message to WebSocket, unless the sender is blocked either way with this user.
        if await self.sender_is_blocked((event.get("data") or {}).get("userId")):
            return
        await self.send(text_data=json.dumps(event))

    @database_sync_to_async
    def sender_is_blocked(self, sender_id):
        user = getattr(self, "user", None)
        if user is None or sender_id is None or sender_id == user.id:
            return False
        return sender_id in blocked_user_ids(user)

    async def handle_typing(self, data):
        activity_id = _positive_int(data.get("activityId"))
        room_group_name = f"activity_chat_{activity_id}"
        # Joining checks access. Without it, anyone could send events into any gathering's room.
        if activity_id is None or room_group_name not in self.activity_rooms:
            return

        is_typing = bool(data.get("isTyping", True))
        key = f"typing:activity:{activity_id}:{self.user.id}"
        if is_typing:
            await _best_effort(lambda redis: redis.setex(key, TYPING_TTL_SECONDS, "1"))
        else:
            await _best_effort(lambda redis: redis.delete(key))

        await self.channel_layer.group_send(
            room_group_name,
            {
                "type": "typing_indicator",
                "payload": {
                    "type": "activity.typing",
                    "activityId": activity_id,
                    "userId": self.user.id,
                    "isTyping": is_typing,
                },
            },
        )

    async def handle_read_receipt(self, data):
        activity_id = _positive_int(data.get("activityId"))
        message_id = _positive_int(data.get("messageId"))
        room_group_name = f"activity_chat_{activity_id}"
        if activity_id is None or message_id is None or room_group_name not in self.activity_rooms:
            return

        key = f"read:activity:{activity_id}:{self.user.id}"
        await _best_effort(
            lambda redis: redis.setex(key, READ_RECEIPT_TTL_SECONDS, str(message_id))
        )

        await self.channel_layer.group_send(
            room_group_name,
            {
                "type": "read_receipt",
                "payload": {
                    "type": "activity.read",
                    "activityId": activity_id,
                    "userId": self.user.id,
                    "messageId": message_id,
                },
            },
        )

    async def typing_indicator(self, event):
        if await self.sender_is_blocked((event.get("payload") or {}).get("userId")):
            return
        await self.send(text_data=json.dumps(event))

    async def read_receipt(self, event):
        if await self.sender_is_blocked((event.get("payload") or {}).get("userId")):
            return
        await self.send(text_data=json.dumps(event))

    async def presence_update(self, event):
        if await self.sender_is_blocked((event.get("payload") or {}).get("userId")):
            return
        await self.send(text_data=json.dumps(event))

    @database_sync_to_async
    def check_activity_access(self, user, activity_id):
        try:
            activity = Activity.objects.get(id=activity_id)
        except (Activity.DoesNotExist, ValueError, TypeError):
            return False
        return user_can_access_activity_chat(user, activity)

    @database_sync_to_async
    def save_activity_message(self, user, activity_id, message_text):
        try:
            activity = Activity.objects.get(id=activity_id)
            participants = (
                ActivityParticipant.objects.filter(activity=activity, status="confirmed")
                .select_related("user")
                .order_by("joined_at", "id")
            )

            if participants.count() >= 2:
                # Create or get match for this activity with deterministic ordering
                user_a = participants.first().user
                user_b = participants.last().user

                match, created = Match.get_or_create_normalized(
                    activity=activity, user_one=user_a, user_two=user_b
                )

                # Create or get conversation
                conversation, created = Conversation.objects.get_or_create(match=match)

                # Save message
                message = Message.objects.create(
                    conversation=conversation, sender=user, text=message_text
                )
                return message
        except Exception:
            logger.exception("chat.activity_message_save_failed")
        return None


class ChatConsumer(AsyncWebsocketConsumer):
    async def connect(self):
        started_at = time.monotonic()
        self.conversation_id = self.scope["url_route"]["kwargs"]["conversation_id"]
        self.room_group_name = conversation_group(self.conversation_id)
        # disconnect() also runs for a rejected connection, which must not touch the room.
        self.joined = False

        # Check if user is authenticated and authorized
        user = self.scope.get("user", AnonymousUser())
        if user.is_anonymous:
            logger.info(
                "chat.websocket_connect_rejected",
                extra={"conversation_id": self.conversation_id, "reason": "anonymous"},
            )
            await self.close()
            return

        # Check if user is part of this conversation
        is_authorized = await self.check_conversation_access(user, self.conversation_id)
        if not is_authorized:
            logger.info(
                "chat.websocket_connect_rejected",
                extra={
                    "conversation_id": self.conversation_id,
                    "user_id": user.id,
                    "reason": "unauthorized",
                    "duration_ms": round((time.monotonic() - started_at) * 1000, 2),
                },
            )
            await self.close()
            return

        # Join room group
        await self.channel_layer.group_add(self.room_group_name, self.channel_name)
        self.joined = True

        await self.accept()
        await set_user_online(user.id)
        await self.send_presence_snapshot(user)
        await self.channel_layer.group_send(
            self.room_group_name,
            {
                "type": "presence_update",
                "payload": {
                    "type": "chat.presence",
                    "conversationId": int(self.conversation_id),
                    "userId": user.id,
                    "isOnline": True,
                },
            },
        )
        logger.info(
            "chat.websocket_connected",
            extra={
                "conversation_id": self.conversation_id,
                "user_id": user.id,
                "duration_ms": round((time.monotonic() - started_at) * 1000, 2),
            },
        )

    async def disconnect(self, close_code):
        if not self.joined:
            return
        # Leave room group
        await self.channel_layer.group_discard(self.room_group_name, self.channel_name)
        user = self.scope.get("user", AnonymousUser())
        if user and not user.is_anonymous:
            await clear_user_online(user.id)
            await self.channel_layer.group_send(
                self.room_group_name,
                {
                    "type": "presence_update",
                    "payload": {
                        "type": "chat.presence",
                        "conversationId": int(self.conversation_id),
                        "userId": user.id,
                        "isOnline": False,
                    },
                },
            )

    async def receive(self, text_data=None, bytes_data=None):
        text_data_json = _decode_object(text_data)
        if text_data_json is None:
            await self.send(
                text_data=json.dumps({"type": "error", "message": "Invalid JSON payload."})
            )
            return

        message_type = text_data_json.get("type")
        if message_type == "ping":
            # Browsers cannot send protocol pings, so the web client uses this to notice a
            # connection that a proxy dropped without closing.
            await self.send(text_data=json.dumps({"type": "pong"}))
            await set_user_online(self.scope["user"].id)
            return
        if message_type == "typing":
            await self.handle_typing(text_data_json)
            await set_user_online(self.scope["user"].id)
            return
        if message_type == "read_message":
            await self.handle_read_receipt(text_data_json)
            await set_user_online(self.scope["user"].id)
            return

        message = strip_html(str(text_data_json.get("message") or "")).strip()
        if not message:
            await self.send(
                text_data=json.dumps({"type": "error", "message": "Message is required."})
            )
            return

        user = self.scope["user"]

        # Friend/DM rules and blocks can change while the socket is open: check every send.
        if not await self.check_can_send(user, self.conversation_id):
            await self.send(
                text_data=json.dumps(
                    {"type": "error", "message": "You cannot send messages in this conversation."}
                )
            )
            return

        # Save message to database
        saved_message = await self.save_message(user, self.conversation_id, message)

        # Send message to room group
        await self.channel_layer.group_send(self.room_group_name, message_event(saved_message))
        await set_user_online(user.id)

    async def chat_message(self, event):
        # Access can end while the socket is open: unfriended, RSVP withdrawn, stopped praying.
        if not await self.check_conversation_access(self.scope["user"], self.conversation_id):
            await self.close(code=CLOSE_NOT_ALLOWED)
            return
        # Send message to WebSocket, unless the sender is blocked either way with this user.
        if await self.sender_is_blocked(event["payload"].get("userId")):
            return
        await self.send(text_data=json.dumps(event["payload"]))

    @database_sync_to_async
    def sender_is_blocked(self, sender_id):
        user = self.scope.get("user")
        if user is None or user.is_anonymous or sender_id is None or sender_id == user.id:
            return False
        return sender_id in blocked_user_ids(user)

    async def handle_typing(self, data):
        is_typing = bool(data.get("isTyping", True))
        user = self.scope["user"]
        key = f"typing:chat:{self.conversation_id}:{user.id}"
        if is_typing:
            await _best_effort(lambda redis: redis.setex(key, TYPING_TTL_SECONDS, "1"))
        else:
            await _best_effort(lambda redis: redis.delete(key))

        await self.channel_layer.group_send(
            self.room_group_name,
            {
                "type": "typing_indicator",
                "payload": {
                    "type": "chat.typing",
                    "conversationId": int(self.conversation_id),
                    "userId": user.id,
                    "isTyping": is_typing,
                },
            },
        )

    async def handle_read_receipt(self, data):
        message_id = _positive_int(data.get("messageId"))
        if message_id is None:
            return

        user = self.scope["user"]
        key = f"read:chat:{self.conversation_id}:{user.id}"
        await _best_effort(
            lambda redis: redis.setex(key, READ_RECEIPT_TTL_SECONDS, str(message_id))
        )

        await self.channel_layer.group_send(
            self.room_group_name,
            {
                "type": "read_receipt",
                "payload": {
                    "type": "chat.read",
                    "conversationId": int(self.conversation_id),
                    "userId": user.id,
                    "messageId": message_id,
                },
            },
        )

    async def typing_indicator(self, event):
        if await self.sender_is_blocked(event["payload"].get("userId")):
            return
        await self.send(text_data=json.dumps(event["payload"]))

    async def read_receipt(self, event):
        if await self.sender_is_blocked(event["payload"].get("userId")):
            return
        await self.send(text_data=json.dumps(event["payload"]))

    async def presence_update(self, event):
        if await self.sender_is_blocked(event["payload"].get("userId")):
            return
        await self.send(text_data=json.dumps(event["payload"]))

    async def send_presence_snapshot(self, user):
        participant_ids = await self.get_conversation_participant_ids(self.conversation_id)
        users = []
        for participant_id in participant_ids:
            users.append(
                {
                    "userId": participant_id,
                    "isOnline": participant_id == user.id or await is_user_online(participant_id),
                }
            )

        await self.send(
            text_data=json.dumps(
                {
                    "type": "chat.presence_snapshot",
                    "conversationId": int(self.conversation_id),
                    "users": users,
                }
            )
        )

    @database_sync_to_async
    def check_conversation_access(self, user, conversation_id):
        try:
            conversation = Conversation.objects.select_related(
                "match__activity", "prayer_request"
            ).get(id=conversation_id)
        except Conversation.DoesNotExist:
            return False
        return can_read_conversation(user, conversation)

    @database_sync_to_async
    def check_can_send(self, user, conversation_id):
        try:
            conversation = Conversation.objects.select_related(
                "match__activity", "prayer_request"
            ).get(id=conversation_id)
        except Conversation.DoesNotExist:
            return False
        return can_send_in_conversation(user, conversation)

    @database_sync_to_async
    def get_conversation_participant_ids(self, conversation_id):
        conversation = Conversation.objects.select_related("match").get(id=conversation_id)
        if conversation.prayer_request_id:
            from prayers.models import PrayerParticipant

            return list(
                PrayerParticipant.objects.filter(
                    prayer_request_id=conversation.prayer_request_id,
                    status=PrayerParticipant.STATUS_PRAYING,
                )
                .order_by("joined_at", "id")
                .values_list("user_id", flat=True)
            )
        if conversation.match_id is None:
            return []
        return [conversation.match.user_a_id, conversation.match.user_b_id]

    @database_sync_to_async
    def save_message(self, user, conversation_id, message_text):
        conversation = Conversation.objects.get(id=conversation_id)
        message = Message.objects.create(conversation=conversation, sender=user, text=message_text)
        return message

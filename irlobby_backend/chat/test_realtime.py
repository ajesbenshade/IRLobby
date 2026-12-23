"""Live delivery, and how the sockets behave when a connection or Redis goes away."""

from datetime import timedelta
from unittest.mock import AsyncMock, patch

from asgiref.sync import async_to_sync
from channels.db import database_sync_to_async
from channels.testing import WebsocketCommunicator
from django.test import TransactionTestCase
from django.urls import reverse
from django.utils import timezone
from redis.exceptions import ConnectionError as RedisConnectionError
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import AccessToken

from activities.models import Activity, ActivityParticipant
from irlobby_backend.asgi import application
from matches.models import Match
from users.models import User

from .consumers import CLOSE_NOT_ALLOWED
from .models import Conversation, Message
from .tests import FakeRedis


class RealtimeBase(TransactionTestCase):
    def setUp(self):
        self.user = self.make("rt-user")
        self.other = self.make("rt-other")
        self.outsider = self.make("rt-outsider")
        self.activity = Activity.objects.create(
            host=self.other,
            is_approved=True,
            title="Saturday Breakfast",
            description="Test",
            location="Hall",
            latitude=40.0,
            longitude=-74.0,
            time=timezone.now() + timedelta(days=1),
            capacity=10,
            tags=[],
            images=[],
        )
        self.match = Match.objects.create(
            user_a=self.user, user_b=self.other, activity=self.activity
        )
        self.conversation = Conversation.objects.create(match=self.match)
        self.rsvp = ActivityParticipant.objects.create(
            activity=self.activity, user=self.user, status="confirmed", include_self=True
        )
        self.redis = FakeRedis()
        patcher = patch(
            "chat.consumers.get_redis_client", new=AsyncMock(side_effect=lambda: self.redis)
        )
        self.get_redis = patcher.start()
        self.addCleanup(patcher.stop)

    def make(self, name):
        return User.objects.create_user(
            username=name, email=f"{name}@example.com", password="password123", first_name=name
        )

    def socket(self, user, path=None):
        token = str(AccessToken.for_user(user))
        path = path or f"/ws/chat/{self.conversation.id}/"
        return WebsocketCommunicator(
            application, f"{path}?token={token}", headers=[(b"origin", b"http://localhost:5173")]
        )

    async def open_chat(self, user):
        comm = self.socket(user)
        connected, _ = await comm.connect()
        self.assertTrue(connected)
        await self.drain(comm)
        return comm

    async def drain(self, comm):
        frames = []
        while not await comm.receive_nothing(timeout=0.05, interval=0.01):
            frames.append(await comm.receive_json_from())
        return frames

    def post_message(self, user, text):
        client = APIClient()
        client.force_authenticate(user)
        with patch("chat.views.send_new_message_notification"):
            return client.post(
                reverse("message-list", args=[self.conversation.id]),
                {"message": text},
                format="json",
            )


class BroadcastTests(RealtimeBase):
    def test_a_rest_message_reaches_an_open_socket(self):
        async def run():
            comm = await self.open_chat(self.other)
            response = await database_sync_to_async(self.post_message)(self.user, "On my way")
            frames = await self.drain(comm)
            await comm.disconnect()
            return response, frames

        response, frames = async_to_sync(run)()
        self.assertEqual(response.status_code, 201)
        [frame] = [item for item in frames if item["type"] == "chat.message"]
        self.assertEqual(frame["message"], "On my way")
        self.assertEqual(frame["id"], response.data["id"])
        self.assertEqual(frame["conversationId"], self.conversation.id)
        self.assertNotIn("email", frame["user"])

    def test_a_channel_layer_outage_does_not_fail_the_send(self):
        class DownLayer:
            async def group_send(self, group, event):
                raise RedisConnectionError("redis is down")

        with patch("chat.realtime.get_channel_layer", return_value=DownLayer()):
            response = self.post_message(self.user, "Still saved")
        self.assertEqual(response.status_code, 201)
        self.assertTrue(Message.objects.filter(text="Still saved").exists())

    def test_losing_access_closes_the_socket_instead_of_delivering(self):
        async def run():
            comm = await self.open_chat(self.user)
            await database_sync_to_async(self.rsvp.delete)()
            await database_sync_to_async(self.post_message)(self.other, "Members only")
            return await comm.receive_output(timeout=1)

        output = async_to_sync(run)()
        self.assertEqual(output["type"], "websocket.close")
        self.assertEqual(output["code"], CLOSE_NOT_ALLOWED)

    def test_conversations_list_the_latest_chat_first_with_the_gathering_name(self):
        quiet = Activity.objects.create(
            host=self.other,
            is_approved=True,
            title="Quilting",
            description="Test",
            location="Hall",
            latitude=40.0,
            longitude=-74.0,
            time=timezone.now() + timedelta(days=2),
            capacity=10,
            tags=[],
            images=[],
        )
        ActivityParticipant.objects.create(
            activity=quiet, user=self.user, status="confirmed", include_self=True
        )
        Conversation.objects.create(
            match=Match.objects.create(user_a=self.user, user_b=self.other, activity=quiet)
        )
        Message.objects.create(conversation=self.conversation, sender=self.other, text="Hi")

        client = APIClient()
        client.force_authenticate(self.user)
        results = client.get(reverse("conversation-list")).data["results"]
        self.assertEqual(
            [row["activityTitle"] for row in results], ["Saturday Breakfast", "Quilting"]
        )


class SocketResilienceTests(RealtimeBase):
    def test_ping_is_answered_and_is_not_a_message(self):
        async def run():
            comm = await self.open_chat(self.user)
            await comm.send_json_to({"type": "ping"})
            reply = await comm.receive_json_from()
            await comm.disconnect()
            return reply

        self.assertEqual(async_to_sync(run)(), {"type": "pong"})
        self.assertFalse(Message.objects.exists())

    def test_malformed_frames_get_an_error_and_the_socket_stays_open(self):
        async def run():
            comm = await self.open_chat(self.user)
            replies = []
            for frame in ("not json", "[]", '"text"'):
                await comm.send_to(text_data=frame)
                replies.append(await comm.receive_json_from())
            await comm.send_to(bytes_data=b"\x00\x01")
            replies.append(await comm.receive_json_from())
            await comm.send_json_to({"type": "read_message", "messageId": "abc"})
            await comm.send_json_to({"type": "ping"})
            replies.append(await comm.receive_json_from())
            await comm.disconnect()
            return replies

        *errors, last = async_to_sync(run)()
        self.assertEqual({reply["type"] for reply in errors}, {"error"})
        self.assertEqual(last, {"type": "pong"})

    def test_a_rejected_connection_does_not_touch_the_room_or_presence(self):
        self.redis.values[f"user_online:{self.outsider.id}"] = "1"

        async def run():
            watcher = await self.open_chat(self.user)
            intruder = self.socket(self.outsider)
            connected, _ = await intruder.connect()
            await intruder.disconnect()
            frames = await self.drain(watcher)
            await watcher.disconnect()
            return connected, frames

        connected, frames = async_to_sync(run)()
        self.assertFalse(connected)
        self.assertEqual(frames, [])
        self.assertIn(f"user_online:{self.outsider.id}", self.redis.values)

    def test_a_rejected_activity_socket_disconnects_cleanly(self):
        async def run():
            comm = WebsocketCommunicator(
                application, "/ws/", headers=[(b"origin", b"http://localhost:5173")]
            )
            connected, _ = await comm.connect()
            await comm.disconnect()
            return connected

        self.assertFalse(async_to_sync(run)())

    def test_chat_works_while_the_presence_store_is_down(self):
        self.get_redis.side_effect = RedisConnectionError("redis is down")

        async def run():
            comm = await self.open_chat(self.user)
            await comm.send_json_to({"type": "typing", "isTyping": True})
            typing = await comm.receive_json_from()
            await comm.send_json_to({"message": "hello"})
            message = await comm.receive_json_from()
            await comm.disconnect()
            return typing, message

        typing, message = async_to_sync(run)()
        self.assertEqual(typing["type"], "chat.typing")
        self.assertEqual(message["message"], "hello")

    def test_activity_events_need_a_joined_room(self):
        async def run():
            member = self.socket(self.user, "/ws/")
            intruder = self.socket(self.outsider, "/ws/")
            await member.connect()
            await intruder.connect()
            await member.send_json_to({"type": "join_activity", "activityId": self.activity.id})
            await self.drain(member)

            await intruder.send_json_to(
                {"type": "typing", "activityId": self.activity.id, "isTyping": True}
            )
            await intruder.send_json_to(
                {"type": "read_message", "activityId": self.activity.id, "messageId": 1}
            )
            from_outside = await self.drain(member)

            await member.send_json_to(
                {"type": "typing", "activityId": self.activity.id, "isTyping": True}
            )
            from_member = await self.drain(member)
            await member.disconnect()
            await intruder.disconnect()
            return from_outside, from_member

        from_outside, from_member = async_to_sync(run)()
        self.assertEqual(from_outside, [])
        self.assertEqual(from_member[0]["payload"]["type"], "activity.typing")

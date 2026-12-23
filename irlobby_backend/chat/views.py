from django.db.models import F, Max, Q
from django.shortcuts import get_object_or_404
from rest_framework import generics, serializers
from rest_framework.permissions import IsAuthenticated

from moderation.models import BlockedUser
from users.push_notifications import send_new_message_notification
from users.social import blocked_user_ids

from .access import can_read_conversation, can_send_in_conversation
from .models import Conversation, Message
from .realtime import broadcast_message
from .serializers import ConversationSerializer, MessageSerializer
from .throttles import DirectMessageThrottle


def _user_can_use_conversation(user, conversation) -> bool:
    return can_read_conversation(user, conversation)


class ConversationListView(generics.ListAPIView):
    serializer_class = ConversationSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        user = self.request.user
        blocked_ids = BlockedUser.objects.filter(blocker=user).values_list("blocked_id", flat=True)
        blocked_by_ids = BlockedUser.objects.filter(blocked=user).values_list(
            "blocker_id", flat=True
        )
        exclude_ids = set(blocked_ids) | set(blocked_by_ids)

        conversations = (
            Conversation.objects.filter(Q(match__user_a=user) | Q(match__user_b=user))
            # 1:1 chats are listed by /api/messages/direct/, not here.
            .filter(match__activity__isnull=False)
            .select_related("match__activity")
            .exclude(match__user_a_id__in=exclude_ids)
            .exclude(match__user_b_id__in=exclude_ids)
        )
        allowed_ids = [
            conversation.id
            for conversation in conversations
            if _user_can_use_conversation(user, conversation)
        ]
        # Ordered, so pages are stable. The chat someone just wrote in comes first.
        return (
            Conversation.objects.filter(id__in=allowed_ids)
            .annotate(last_message_id=Max("messages__id"))
            .order_by(F("last_message_id").desc(nulls_last=True), "-id")
        )


class MessageListView(generics.ListCreateAPIView):
    serializer_class = MessageSerializer
    permission_classes = [IsAuthenticated]
    throttle_classes = [DirectMessageThrottle]

    def get_queryset(self):
        conversation_id = self.kwargs["conversation_id"]
        conversation = get_object_or_404(
            Conversation.objects.select_related("match__activity", "prayer_request"),
            id=conversation_id,
        )

        if not _user_can_use_conversation(self.request.user, conversation):
            return Message.objects.none()

        messages = Message.objects.filter(conversation=conversation).order_by("created_at", "id")
        # Messages from people blocked either way are hidden from this viewer.
        hidden = blocked_user_ids(self.request.user)
        if hidden:
            messages = messages.exclude(sender_id__in=hidden)
        return messages

    def perform_create(self, serializer):
        conversation_id = self.kwargs["conversation_id"]
        conversation = get_object_or_404(
            Conversation.objects.select_related("match__activity", "prayer_request"),
            id=conversation_id,
        )

        if not can_send_in_conversation(self.request.user, conversation):
            raise serializers.ValidationError(
                "Not authorized to send messages in this conversation"
            )

        message = serializer.save(conversation=conversation, sender=self.request.user)
        broadcast_message(message)
        send_new_message_notification(message)

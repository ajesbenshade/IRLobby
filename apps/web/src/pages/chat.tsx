import { ChatSkeleton, PageState } from '@/components/AppState';
import { SafeImage } from '@/components/SafeImage';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { useAuth } from '@/hooks/useAuth';
import { errorMessage } from '@/lib/apiErrors';
import { openChatSocket, type ChatSocketStatus } from '@/lib/chatSocket';
import { config } from '@/lib/config';
import { asArrayResponse, type PaginatedResponse } from '@/lib/paginated';
import { apiRequest } from '@/lib/queryClient';
import { API_ROUTES, API_ROUTE_BUILDERS } from '@shared/schema';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { format } from 'date-fns';
import { ArrowLeft, MessageCircle, Send } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';

interface ConversationMessage {
  id: number;
  userId: number;
  user?: {
    id: number;
    firstName?: string;
    email?: string;
    avatarUrl?: string;
    avatar_url?: string;
  };
  message: string;
  createdAt: string;
}

interface ConversationItem {
  id: number;
  match: string;
  matchId: number;
  activityId?: number | null;
  activityTitle?: string | null;
  messages: ConversationMessage[];
  created_at: string;
}

const conversationTitle = (conversation: ConversationItem | undefined) =>
  conversation?.activityTitle?.trim() || 'Chat';

export default function Chat() {
  const navigate = useNavigate();
  const params = useParams<{ matchId: string }>();
  const matchId = Number(params.matchId);
  const [message, setMessage] = useState('');
  const [socketStatus, setSocketStatus] = useState<ChatSocketStatus>('connecting');
  const messagesEndRef = useRef<HTMLDivElement>(null);
  const messageListRef = useRef<HTMLDivElement>(null);
  const sendingRef = useRef(false);
  const queryClient = useQueryClient();
  const { user } = useAuth();

  const { data: conversations = [], isLoading: isLoadingConversations } = useQuery<
    ConversationItem[] | PaginatedResponse<ConversationItem>
  >({
    queryKey: [API_ROUTES.MESSAGES_CONVERSATIONS],
    queryFn: async () => {
      const response = await apiRequest('GET', API_ROUTES.MESSAGES_CONVERSATIONS);
      return response.json() as Promise<ConversationItem[] | PaginatedResponse<ConversationItem>>;
    },
  });

  const conversationItems = asArrayResponse(conversations);

  const selectedConversation = conversationItems.find(
    (conversation) => conversation.matchId === matchId,
  );

  const {
    data: messages = [],
    isLoading,
    error,
    refetch,
    isRefetching,
  } = useQuery<ConversationMessage[] | PaginatedResponse<ConversationMessage>>({
    queryKey: [API_ROUTES.MESSAGES_CONVERSATIONS, selectedConversation?.id, 'messages'],
    queryFn: async () => {
      const response = await apiRequest(
        'GET',
        API_ROUTE_BUILDERS.conversationMessages(selectedConversation?.id ?? 0),
      );
      return response.json() as Promise<
        ConversationMessage[] | PaginatedResponse<ConversationMessage>
      >;
    },
    enabled: !!selectedConversation,
  });

  const messageItems = asArrayResponse(messages);

  const sendMessageMutation = useMutation({
    mutationFn: async (messageText: string) => {
      if (!selectedConversation) {
        throw new Error('No conversation selected.');
      }

      const response = await apiRequest(
        'POST',
        API_ROUTE_BUILDERS.conversationMessages(selectedConversation.id),
        {
          message: messageText,
        },
      );
      return response.json();
    },
    onSuccess: () => {
      setMessage('');
      void queryClient.invalidateQueries({
        queryKey: [API_ROUTES.MESSAGES_CONVERSATIONS, selectedConversation?.id, 'messages'],
      });
      void queryClient.invalidateQueries({
        queryKey: [API_ROUTES.MESSAGES_CONVERSATIONS],
      });
    },
    onSettled: () => {
      sendingRef.current = false;
    },
  });

  useEffect(() => {
    const list = messageListRef.current;
    if (!list) return;
    list.scrollTop = list.scrollHeight;
  }, [messageItems]);

  useEffect(() => {
    const conversationId = selectedConversation?.id;
    if (!conversationId) return;

    const refresh = () => {
      void queryClient.invalidateQueries({
        queryKey: [API_ROUTES.MESSAGES_CONVERSATIONS, conversationId, 'messages'],
      });
      void queryClient.invalidateQueries({ queryKey: [API_ROUTES.MESSAGES_CONVERSATIONS] });
    };

    return openChatSocket({
      conversationId,
      websocketUrl: config.websocketUrl,
      onStatus: setSocketStatus,
      onReconnected: refresh,
      onMessage: (payload) => {
        if (payload.type === 'chat.message' && payload.conversationId === conversationId) {
          refresh();
        }
      },
    });
  }, [queryClient, selectedConversation?.id]);

  const handleSendMessage = () => {
    const text = message.trim();
    if (!text || sendingRef.current || sendMessageMutation.isPending) return;
    sendingRef.current = true;
    sendMessageMutation.mutate(text);
  };

  const handleKeyPress = (e: React.KeyboardEvent) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      handleSendMessage();
    }
  };

  const statusLine =
    socketStatus === 'reconnecting' || socketStatus === 'connecting'
      ? 'Reconnecting…'
      : socketStatus === 'denied'
      ? 'This chat is no longer available.'
      : 'Messages arrive here while this chat is open.';

  const chatHeader = (
    <header className="flex items-center gap-3 border-b border-border bg-background p-4">
      <Button
        variant="ghost"
        size="sm"
        onClick={() => navigate('/app/gatherings')}
        className="shrink-0 p-2"
        aria-label="Back to gatherings"
      >
        <ArrowLeft className="h-5 w-5" />
      </Button>
      <div className="min-w-0 flex-1">
        <h2 className="truncate font-semibold text-foreground">
          {conversationTitle(selectedConversation)}
        </h2>
        <p className="truncate text-xs text-muted-foreground">{statusLine}</p>
      </div>
    </header>
  );

  if (isLoadingConversations) {
    return <ChatSkeleton header={chatHeader} />;
  }

  if (!selectedConversation) {
    return (
      <div className="flex h-[calc(100dvh-4rem-env(safe-area-inset-top))] flex-col overflow-hidden bg-background">
        {chatHeader}
        <PageState
          icon={MessageCircle}
          title="Conversation not found"
          description="This chat may still be getting created, or is no longer available."
          actionLabel="Back to gatherings"
          onAction={() => navigate('/app/gatherings')}
          className="flex-1"
        />
      </div>
    );
  }

  if (isLoading) {
    return <ChatSkeleton header={chatHeader} />;
  }

  return (
    <div className="flex h-[calc(100dvh-4rem-env(safe-area-inset-top))] flex-col overflow-hidden bg-background">
      {chatHeader}

      {error && (
        <div className="space-y-2 px-4 py-2">
          <p className="text-sm text-red-600 dark:text-red-300">
            {error instanceof Error && /403|not authorized/i.test(error.message)
              ? 'Chat opens for people who are going.'
              : 'Failed to load messages.'}
          </p>
          <Button
            size="sm"
            variant="outline"
            onClick={() => void refetch()}
            disabled={isRefetching}
          >
            {isRefetching ? 'Retrying...' : 'Retry'}
          </Button>
        </div>
      )}

      <div ref={messageListRef} className="min-h-0 flex-1 space-y-4 overflow-y-auto p-4">
        {messageItems.length === 0 ? (
          <PageState
            icon={MessageCircle}
            title="No messages yet"
            description="Send a quick hello to start coordinating the plan."
            className="min-h-[45vh]"
          />
        ) : (
          messageItems.map((msg) => {
            const isOwn = user?.id != null && String(msg.userId) === String(user.id);
            const senderName = isOwn ? 'You' : msg.user?.firstName || 'Them';
            const avatarUrl = msg.user?.avatarUrl || msg.user?.avatar_url;
            const when = new Date(msg.createdAt);
            return (
              <div key={msg.id} className={`flex ${isOwn ? 'justify-end' : 'justify-start'}`}>
                <div className="flex max-w-[85%] items-end gap-2 sm:max-w-xs">
                  {!isOwn ? (
                    <SafeImage
                      src={avatarUrl}
                      alt=""
                      className="h-8 w-8 shrink-0 rounded-full object-cover"
                      fallback={
                        <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-[#f9e8ee] text-xs font-semibold text-[#a2033f]">
                          {senderName.charAt(0)}
                        </div>
                      }
                    />
                  ) : null}
                  <div
                    className={`min-w-0 rounded-2xl px-4 py-2 ${
                      isOwn
                        ? 'bg-primary text-primary-foreground'
                        : 'border border-border bg-card text-foreground'
                    }`}
                  >
                    <p className="mb-1 text-xs opacity-70">{senderName}</p>
                    <p className="break-words text-sm">{msg.message}</p>
                    <p className={`mt-1 text-xs ${isOwn ? 'opacity-70' : 'text-muted-foreground'}`}>
                      {Number.isNaN(when.getTime()) ? '' : format(when, 'h:mm a')}
                    </p>
                  </div>
                </div>
              </div>
            );
          })
        )}
        <div ref={messagesEndRef} />
      </div>

      <div className="border-t border-border bg-background/80 p-4 pb-[max(1rem,env(safe-area-inset-bottom))] backdrop-blur">
        {sendMessageMutation.isError ? (
          <p className="mb-2 text-sm text-red-700">
            {errorMessage(sendMessageMutation.error, "That message didn't send. Try again.")}
          </p>
        ) : null}
        <div className="flex items-center gap-2">
          <Input
            value={message}
            onChange={(e) => setMessage(e.target.value)}
            onKeyDown={handleKeyPress}
            placeholder="Type a message..."
            className="min-w-0 flex-1"
            disabled={sendMessageMutation.isPending || socketStatus === 'denied'}
            aria-label="Message text"
          />
          <Button
            onClick={handleSendMessage}
            disabled={!message.trim() || sendMessageMutation.isPending || socketStatus === 'denied'}
            size="sm"
            className="shrink-0 px-3"
            aria-label="Send message"
          >
            <Send className="h-4 w-4" />
          </Button>
        </div>
      </div>
    </div>
  );
}

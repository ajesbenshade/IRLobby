import { getFreshAccessToken } from './authSession';

/** The server closes with this when the viewer can no longer read the conversation. */
export const CLOSE_NOT_ALLOWED = 4403;

const PING_MS = 25_000;
const PONG_TIMEOUT_MS = 10_000;
const MAX_DELAY_MS = 30_000;

export type ChatSocketStatus = 'connecting' | 'open' | 'reconnecting' | 'denied' | 'closed';

/** 1s, 2s, 4s, … capped at 30s, plus a little jitter so tabs do not reconnect together. */
export function reconnectDelayMs(attempt: number, random: () => number = Math.random): number {
  const base = Math.min(1000 * 2 ** Math.max(0, attempt), MAX_DELAY_MS);
  return base + Math.floor(random() * 250);
}

export function chatSocketUrl(websocketUrl: string, conversationId: number, token: string): string {
  const base = websocketUrl.replace(/\/$/, '');
  return `${base}/ws/chat/${conversationId}/?token=${encodeURIComponent(token)}`;
}

type ChatSocketOptions = {
  conversationId: number;
  websocketUrl: string;
  onMessage: (payload: Record<string, unknown>) => void;
  onStatus: (status: ChatSocketStatus) => void;
  /** Called after a reconnect so the page can load messages missed while the socket was down. */
  onReconnected: () => void;
};

/**
 * One chat socket. Reconnects with backoff after a drop, pings so a silent Cloudflare drop is
 * noticed, and stops when the server says this member may not read the chat. The returned
 * function closes the socket and cancels every timer.
 */
export function openChatSocket(options: ChatSocketOptions): () => void {
  let socket: WebSocket | null = null;
  let attempt = 0;
  let openedOnce = false;
  let stopped = false;
  let reconnectTimer: number | null = null;
  let pingTimer: number | null = null;
  let pongTimer: number | null = null;
  let connectGeneration = 0;

  const clearTimer = (id: number | null) => {
    if (id != null) window.clearTimeout(id);
  };

  const stopPing = () => {
    if (pingTimer != null) window.clearInterval(pingTimer);
    pingTimer = null;
    clearTimer(pongTimer);
    pongTimer = null;
  };

  const scheduleReconnect = () => {
    if (stopped || reconnectTimer != null) return;
    options.onStatus(openedOnce ? 'reconnecting' : 'connecting');
    const delay = reconnectDelayMs(attempt);
    attempt += 1;
    reconnectTimer = window.setTimeout(() => {
      reconnectTimer = null;
      void connect();
    }, delay);
  };

  const connect = async () => {
    if (stopped) return;
    const generation = ++connectGeneration;
    options.onStatus(openedOnce ? 'reconnecting' : 'connecting');

    let token: string | null;
    try {
      token = await getFreshAccessToken();
    } catch {
      scheduleReconnect();
      return;
    }
    if (stopped || generation !== connectGeneration) return;
    if (!token) {
      options.onStatus('denied');
      stopped = true;
      return;
    }

    let next: WebSocket;
    try {
      next = new WebSocket(chatSocketUrl(options.websocketUrl, options.conversationId, token));
    } catch {
      scheduleReconnect();
      return;
    }
    socket = next;

    next.onopen = () => {
      if (stopped || socket !== next) return;
      const reconnected = openedOnce;
      openedOnce = true;
      attempt = 0;
      options.onStatus('open');
      if (reconnected) options.onReconnected();
      stopPing();
      pingTimer = window.setInterval(() => {
        if (next.readyState !== WebSocket.OPEN) return;
        next.send(JSON.stringify({ type: 'ping' }));
        clearTimer(pongTimer);
        pongTimer = window.setTimeout(() => {
          // A proxy dropped the connection without a close frame. Start over.
          if (socket === next) next.close();
        }, PONG_TIMEOUT_MS);
      }, PING_MS);
    };

    next.onmessage = (event) => {
      if (stopped || socket !== next || typeof event.data !== 'string') return;
      let payload: unknown;
      try {
        payload = JSON.parse(event.data);
      } catch {
        return;
      }
      if (!payload || typeof payload !== 'object') return;
      const record = payload as Record<string, unknown>;
      if (record.type === 'pong') {
        clearTimer(pongTimer);
        pongTimer = null;
        return;
      }
      options.onMessage(record);
    };

    next.onclose = (event) => {
      if (socket === next) socket = null;
      stopPing();
      if (stopped || generation !== connectGeneration) return;
      if (event.code === CLOSE_NOT_ALLOWED) {
        stopped = true;
        options.onStatus('denied');
        return;
      }
      scheduleReconnect();
    };

    next.onerror = () => {
      // onclose follows and decides whether to reconnect.
    };
  };

  const reconnectNow = () => {
    if (stopped) return;
    if (
      socket &&
      (socket.readyState === WebSocket.OPEN || socket.readyState === WebSocket.CONNECTING)
    ) {
      return;
    }
    clearTimer(reconnectTimer);
    reconnectTimer = null;
    attempt = 0;
    void connect();
  };

  const onOnline = () => reconnectNow();
  const onVisible = () => {
    if (document.visibilityState === 'visible') reconnectNow();
  };

  window.addEventListener('online', onOnline);
  document.addEventListener('visibilitychange', onVisible);
  void connect();

  return () => {
    stopped = true;
    connectGeneration += 1;
    window.removeEventListener('online', onOnline);
    document.removeEventListener('visibilitychange', onVisible);
    clearTimer(reconnectTimer);
    reconnectTimer = null;
    stopPing();
    if (socket) {
      socket.onopen = null;
      socket.onmessage = null;
      socket.onclose = null;
      socket.onerror = null;
      socket.close();
      socket = null;
    }
    options.onStatus('closed');
  };
}

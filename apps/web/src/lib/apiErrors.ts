/** Shared by every API caller: what went wrong, whether to retry, and what to tell the member. */

export const NETWORK_ERROR_MESSAGE =
  "We can't reach The Foyer right now. Check your connection and try again.";
export const SERVER_ERROR_MESSAGE = 'The Foyer is having trouble right now. Try again in a moment.';
export const SESSION_EXPIRED_MESSAGE = 'Your session has expired. Please sign in again.';

const MAX_RETRIES = 2;
const MAX_MESSAGE_LENGTH = 300;

/** No usable answer from the server: offline, DNS, timeout, or a dropped tunnel. Safe to retry a read. */
export class NetworkError extends Error {
  constructor(message = NETWORK_ERROR_MESSAGE) {
    super(message);
    this.name = 'NetworkError';
  }
}

export const statusOf = (error: unknown): number | undefined => {
  if (typeof error === 'object' && error && 'status' in error) {
    const status = (error as { status?: unknown }).status;
    return typeof status === 'number' ? status : undefined;
  }
  return undefined;
};

export const bodyOf = (error: unknown): unknown =>
  typeof error === 'object' && error && 'body' in error
    ? (error as { body?: unknown }).body
    : undefined;

/** The request may have been processed even though no answer came back. */
export const isTransientError = (error: unknown) => {
  const status = statusOf(error);
  return status === undefined || status === 408 || status >= 500;
};

/** Reads only. A 4xx is an answer, so it is never retried. */
export const shouldRetryQuery = (failureCount: number, error: unknown) =>
  failureCount < MAX_RETRIES && isTransientError(error);

export const retryDelay = (attempt: number) => Math.min(1000 * 2 ** attempt, 10_000);

/** Cloudflare and nginx answer with whole HTML pages, which must not reach the screen. */
const readableText = (value: string) => {
  const text = value.trim();
  return text && text.length <= MAX_MESSAGE_LENGTH && !text.startsWith('<') ? text : '';
};

export function extractApiErrorMessage(value: unknown, fallback = 'Request failed') {
  if (typeof value === 'string') {
    return readableText(value) || fallback;
  }

  if (!value || typeof value !== 'object') {
    return fallback;
  }

  const data = value as Record<string, unknown>;
  const directMessage = data.detail ?? data.error ?? data.message;
  if (typeof directMessage === 'string' && directMessage.trim()) {
    return directMessage;
  }

  for (const entry of Object.values(data)) {
    if (typeof entry === 'string' && entry.trim()) return entry;
    if (Array.isArray(entry) && typeof entry[0] === 'string') return entry[0];
  }

  return fallback;
}

/** `400: Title is required.` as thrown by `apiRequest`, without the status. */
export const errorMessage = (error: unknown, fallback: string) => {
  if (error instanceof Error) {
    const text = error.message.replace(/^\d+:\s*/, '').trim();
    if (text) return text;
  }
  return fallback;
};

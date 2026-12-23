import { API_ROUTES } from '@shared/schema';

import { fetchWithTimeout, resolveUrl } from './http';

/** Fired on `window` whenever the stored token changes in this tab. */
export const AUTH_TOKEN_EVENT = 'irlobby:auth-token-changed';
/** Fired once when the server says the session is over. Not fired by signing out. */
export const SESSION_EXPIRED_EVENT = 'irlobby:session-expired';

const ACCESS_TOKEN_KEY = 'authToken';
const REFRESH_TOKEN_KEY = 'refreshToken';
const USER_ID_KEY = 'userId';
const REFRESH_BUFFER_MS = 60 * 1000;
const REFRESH_LOCK = 'foyer-session-refresh';

export type RefreshOutcome =
  | { status: 'refreshed'; token: string }
  /** The refresh token is no longer good. The stored session has been cleared. */
  | { status: 'rejected' }
  /** No answer. The session may be fine, so it is kept. */
  | { status: 'unavailable' };

export const readAccessToken = () => localStorage.getItem(ACCESS_TOKEN_KEY);

const announceToken = () => window.dispatchEvent(new Event(AUTH_TOKEN_EVENT));

export function storeSession(accessToken: string, userId: string) {
  localStorage.setItem(ACCESS_TOKEN_KEY, accessToken);
  localStorage.setItem(USER_ID_KEY, userId);
  announceToken();
}

export function clearSession() {
  localStorage.removeItem(ACCESS_TOKEN_KEY);
  localStorage.removeItem(REFRESH_TOKEN_KEY);
  localStorage.removeItem(USER_ID_KEY);
  announceToken();
}

function tokenExpiryMs(token: string): number | null {
  try {
    const [, payload] = token.split('.');
    const normalized = payload.replace(/-/g, '+').replace(/_/g, '/');
    const padded = normalized.padEnd(Math.ceil(normalized.length / 4) * 4, '=');
    const { exp } = JSON.parse(atob(padded)) as { exp?: unknown };
    return typeof exp === 'number' ? exp * 1000 : null;
  } catch {
    return null;
  }
}

const isExpiring = (token: string) => {
  const expiry = tokenExpiryMs(token);
  return expiry !== null && expiry - Date.now() <= REFRESH_BUFFER_MS;
};

async function requestRefresh(staleToken: string): Promise<RefreshOutcome> {
  // Refresh tokens rotate and the old one is blacklisted, so if another tab refreshed while this
  // one waited, sending ours would be rejected and sign both tabs out. Use its result instead.
  const fromAnotherTab = (): RefreshOutcome | null => {
    const current = readAccessToken();
    if (!current) return { status: 'rejected' };
    return current !== staleToken && !isExpiring(current)
      ? { status: 'refreshed', token: current }
      : null;
  };

  const already = fromAnotherTab();
  if (already) return already;

  const storedRefreshToken = localStorage.getItem(REFRESH_TOKEN_KEY);
  let response: Response;
  try {
    response = await fetchWithTimeout(resolveUrl(API_ROUTES.AUTH_REFRESH), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(storedRefreshToken ? { refresh: storedRefreshToken } : {}),
      credentials: 'include',
    });
  } catch {
    return { status: 'unavailable' };
  }

  if (response.status === 400 || response.status === 401) {
    const newer = fromAnotherTab();
    if (newer) return newer;
    clearSession();
    window.dispatchEvent(new Event(SESSION_EXPIRED_EVENT));
    return { status: 'rejected' };
  }

  const data = response.ok
    ? ((await response.json().catch(() => null)) as { access?: unknown; refresh?: unknown } | null)
    : null;
  if (typeof data?.access !== 'string') {
    return { status: 'unavailable' };
  }
  if (!readAccessToken()) {
    // Signed out while the refresh was in flight.
    return { status: 'rejected' };
  }

  localStorage.setItem(ACCESS_TOKEN_KEY, data.access);
  if (window.location.protocol === 'https:') {
    // Production keeps the refresh token in an HttpOnly cookie only.
    localStorage.removeItem(REFRESH_TOKEN_KEY);
  } else if (typeof data.refresh === 'string') {
    localStorage.setItem(REFRESH_TOKEN_KEY, data.refresh);
  }
  announceToken();
  return { status: 'refreshed', token: data.access };
}

let refreshInFlight: Promise<RefreshOutcome> | null = null;

/** One refresh at a time, in this tab and across tabs. `staleToken` is the one that stopped working. */
export function refreshSession(staleToken: string): Promise<RefreshOutcome> {
  if (!refreshInFlight) {
    const run = () => requestRefresh(staleToken);
    const started = navigator.locks
      ? Promise.resolve(navigator.locks.request(REFRESH_LOCK, run)).then((outcome) => outcome)
      : run();
    refreshInFlight = started.finally(() => {
      refreshInFlight = null;
    });
  }
  return refreshInFlight;
}

/**
 * The token to send now, refreshed first when it is about to expire. Null when signed out.
 * If the refresh gets no answer the current token is returned and the server decides.
 */
export async function getFreshAccessToken(): Promise<string | null> {
  const token = readAccessToken();
  if (!token || !isExpiring(token)) return token;
  const outcome = await refreshSession(token);
  if (outcome.status === 'refreshed') return outcome.token;
  return outcome.status === 'rejected' ? null : token;
}

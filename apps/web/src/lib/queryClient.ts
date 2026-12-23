import { API_ROUTES } from '@shared/schema';
import { QueryClient, type QueryFunction } from '@tanstack/react-query';

import {
  NetworkError,
  SERVER_ERROR_MESSAGE,
  SESSION_EXPIRED_MESSAGE,
  extractApiErrorMessage,
  retryDelay,
  shouldRetryQuery,
} from './apiErrors';
import { getFreshAccessToken, readAccessToken, refreshSession } from './authSession';
import { fetchWithTimeout, resolveUrl } from './http';

export { extractApiErrorMessage } from './apiErrors';

type HttpMethod = 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE' | 'HEAD' | 'OPTIONS';

interface ApiRequestOptions extends Omit<RequestInit, 'body' | 'method'> {
  method?: HttpMethod | string;
  body?: unknown;
}

type ApiRequestArgs = [HttpMethod, string, unknown?] | [string, ApiRequestOptions?];

const HTTP_METHODS: ReadonlySet<string> = new Set([
  'GET',
  'POST',
  'PUT',
  'PATCH',
  'DELETE',
  'HEAD',
  'OPTIONS',
]);

/** A photo on a phone connection takes longer than a JSON call. */
const UPLOAD_TIMEOUT_MS = 90_000;

/**
 * Signing in must not depend on an old session: a stale bearer token is a 401 on any route, and
 * a 401 here means wrong credentials rather than an expired session.
 */
const NO_SESSION_PATHS: readonly string[] = [
  API_ROUTES.USER_LOGIN,
  API_ROUTES.USER_REGISTER,
  API_ROUTES.AUTH_TOKEN,
  API_ROUTES.AUTH_LOGOUT,
  API_ROUTES.AUTH_GOOGLE_MOBILE,
  API_ROUTES.AUTH_APPLE_MOBILE,
  API_ROUTES.AUTH_REQUEST_PASSWORD_RESET,
  API_ROUTES.AUTH_RESET_PASSWORD,
  API_ROUTES.AUTH_PASSWORD_RESET_CONFIRM,
];

const apiError = (status: number, message: string, body?: unknown) =>
  Object.assign(new Error(`${status}: ${message}`), { status, body });

async function readResponseBody(res: Response) {
  const text = await res.text().catch(() => '');
  if (!text) {
    return '';
  }

  try {
    return JSON.parse(text) as unknown;
  } catch {
    return text;
  }
}

/** `status` and `body` let callers read error codes (e.g. church_calendar_unavailable). */
async function throwIfResNotOk(res: Response) {
  if (!res.ok) {
    const body = await readResponseBody(res);
    const fallback = res.status >= 500 ? SERVER_ERROR_MESSAGE : res.statusText || 'Request failed';
    throw apiError(res.status, extractApiErrorMessage(body, fallback), body);
  }
}

export async function parseJsonResponse<T>(res: Response): Promise<T> {
  await throwIfResNotOk(res);
  return (await res.json()) as T;
}

function readArguments(args: ApiRequestArgs) {
  const [first, second, third] = args;
  if (typeof second === 'string') {
    return { method: first.toUpperCase(), url: second, data: third, headers: {}, options: {} };
  }

  const { headers: optionHeaders, method: optionMethod, body, ...options } = second ?? {};
  const method = String(optionMethod ?? 'GET').toUpperCase();
  let data = body;
  if (typeof body === 'string') {
    try {
      data = JSON.parse(body);
    } catch {
      data = body;
    }
  }
  return {
    method: HTTP_METHODS.has(method) ? method : 'GET',
    url: first,
    data,
    headers: Object.fromEntries(new Headers(optionHeaders).entries()),
    options,
  };
}

/** Throws `NetworkError` when nothing answered, or an Error with `status` and `body` otherwise. */
export async function apiRequest(...args: ApiRequestArgs): Promise<Response> {
  const { method, url, data, headers, options } = readArguments(args);
  const isUpload = data instanceof FormData;

  const send = (token: string | null) => {
    const requestHeaders: Record<string, string> = { ...headers };
    if (token) {
      requestHeaders.Authorization = `Bearer ${token}`;
    }
    // The browser sets the multipart boundary itself.
    if (data !== undefined && !isUpload && !requestHeaders['content-type']) {
      requestHeaders['Content-Type'] = 'application/json';
    }
    return fetchWithTimeout(
      resolveUrl(url),
      {
        ...options,
        method,
        headers: requestHeaders,
        body: data === undefined ? undefined : isUpload ? data : JSON.stringify(data),
        credentials: options.credentials ?? 'include',
      },
      isUpload ? UPLOAD_TIMEOUT_MS : undefined,
    );
  };

  if (NO_SESSION_PATHS.includes(url)) {
    const response = await send(null);
    await throwIfResNotOk(response);
    return response;
  }

  const hadToken = readAccessToken() !== null;
  const token = await getFreshAccessToken();
  if (hadToken && !token) {
    throw apiError(401, SESSION_EXPIRED_MESSAGE);
  }

  let response = await send(token);
  if (response.status === 401 && token) {
    const outcome = await refreshSession(token);
    if (outcome.status === 'rejected') throw apiError(401, SESSION_EXPIRED_MESSAGE);
    if (outcome.status === 'unavailable') throw new NetworkError();
    response = await send(outcome.token);
  }

  await throwIfResNotOk(response);
  return response;
}

const defaultQueryFn: QueryFunction<unknown> = async ({ queryKey }) =>
  (await apiRequest('GET', queryKey[0] as string)).json();

export const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      queryFn: defaultQueryFn,
      refetchInterval: false,
      refetchOnWindowFocus: false,
      staleTime: 5 * 60 * 1000,
      gcTime: 10 * 60 * 1000,
      retry: shouldRetryQuery,
      retryDelay,
      networkMode: 'offlineFirst',
    },
    mutations: {
      retry: false,
      networkMode: 'offlineFirst',
    },
  },
});

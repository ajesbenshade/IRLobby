import { NetworkError } from './apiErrors';
import { config } from './config';

const REQUEST_TIMEOUT_MS = 15_000;

export function resolveUrl(url: string) {
  const baseUrl = config.apiBaseUrl;
  if (!baseUrl || url.startsWith('http')) {
    return url;
  }

  const normalizedBase = baseUrl.endsWith('/') ? baseUrl.slice(0, -1) : baseUrl;
  return url.startsWith('/') ? `${normalizedBase}${url}` : `${normalizedBase}/${url}`;
}

/** `fetch` that gives up after a while and reports every "no answer" the same way. */
export async function fetchWithTimeout(
  url: string,
  options: RequestInit,
  timeoutMs = REQUEST_TIMEOUT_MS,
) {
  const controller = new AbortController();
  const timeoutId = setTimeout(() => controller.abort(), timeoutMs);

  try {
    return await fetch(url, { ...options, signal: controller.signal });
  } catch {
    throw new NetworkError();
  } finally {
    clearTimeout(timeoutId);
  }
}

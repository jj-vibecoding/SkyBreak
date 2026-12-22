// Shared-secret auth helper.
//
// When the backend is started with SKYBREAK_API_KEY set, it injects the key
// into index.html as window.__SKYBREAK_API_KEY__ and rejects unauthenticated
// /api/* requests with 401. apiFetch() attaches the key so callers do not have
// to think about it.
//
// When no key is configured the wrapper is a plain fetch passthrough, so local
// development and the existing call sites keep working unchanged.

export function getApiKey() {
  if (typeof window === 'undefined') return undefined;
  const key = window.__SKYBREAK_API_KEY__;
  return key || undefined;
}

export function withApiKey(headers = {}) {
  const key = getApiKey();
  return key ? { ...headers, 'X-API-Key': key } : headers;
}

// fetch() with the auth header merged in. Accepts the same arguments as fetch.
export function apiFetch(url, options = {}) {
  const headers = withApiKey(options.headers || {});
  // Default to JSON content type for requests that carry a body, matching the
  // existing call sites' behaviour.
  if (options.body !== undefined && !headers['Content-Type'] && !headers['content-type']) {
    headers['Content-Type'] = 'application/json';
  }
  return fetch(url, { ...options, headers });
}

// Patch window.fetch so every /api/ request carries the key. This keeps the
// ~34 existing call sites untouched; they keep using plain fetch().
// No-op when no key is configured, so nothing changes for local development.
export function installApiKeyInterceptor() {
  if (typeof window === 'undefined' || typeof window.fetch !== 'function') return;
  if (window.__skybreakFetchPatched) return;
  if (!getApiKey()) return;

  const original = window.fetch.bind(window);
  window.__skybreakFetchPatched = true;
  window.fetch = (input, init = {}) => {
    const url = typeof input === 'string' ? input : (input && input.url) || '';
    if (!url.includes('/api/')) return original(input, init);
    return original(input, withApiKey(init.headers || {}));
  };
}

export default apiFetch;
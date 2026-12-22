"""Frontend behaviour of the optional shared-secret API auth.

The backend guard (``tests/test_api_shared_secret_auth.py``) only proves that
the API rejects unauthenticated requests. The matching frontend half — the
``window.fetch`` interceptor in ``utils/apiAuth.js`` — had no coverage, which is
how the "every route returns 401 once SKYBREAK_API_KEY is set" bug shipped:
the interceptor replaced ``init.headers`` with a plain object, so a caller that
passed ``Headers``/``Request`` lost its headers (and the method/url/body).

These tests execute the real module in node against a fake ``window``.
"""
import pathlib
import shutil
import subprocess

import pytest

REPO = pathlib.Path(__file__).resolve().parent.parent
MODULE = REPO / "frontend" / "src" / "utils" / "apiAuth.js"

NODE_PREAMBLE = """
import assert from 'node:assert/strict';
"""

# Minimal browser-ish global: the module reads `window.__SKYBREAK_API_KEY__` and
# patches `window.fetch`.
HARNESS = """
const calls = [];
// Node's own fetch rejects relative URLs, so the module's patched fetch is
// recorded instead of forwarded.
const originalFetch = (input, init) => { calls.push([input, init]); return Promise.resolve('resp'); };
globalThis.window = { fetch: originalFetch, __SKYBREAK_API_KEY__: 'k1' };
globalThis.fetch = originalFetch;
"""


def _run_node(script):
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not available in this environment")
    proc = subprocess.run(
        [node, "--input-type=module", "-e", HARNESS + script],
        capture_output=True, text=True, timeout=60,
    )
    assert proc.returncode == 0, (
        f"node test failed\nstdout: {proc.stdout}\nstderr: {proc.stderr}"
    )


def _script(body):
    return NODE_PREAMBLE + body.replace("__MODULE_URI__", MODULE.as_uri())


def test_module_exists():
    assert MODULE.is_file(), "frontend/src/utils/apiAuth.js is missing"


def test_interceptor_is_installed_before_render():
    """index.js must install the interceptor before the app renders."""
    src = (REPO / "frontend" / "src" / "index.js").read_text()

    assert "installApiKeyInterceptor" in src
    assert src.index("installApiKeyInterceptor()") < src.index("root.render")


def test_interceptor_keeps_method_body_and_headers():
    """The regression: POST calls must survive the header injection."""
    _run_node(_script("""
const { installApiKeyInterceptor } = await import('__MODULE_URI__');
installApiKeyInterceptor();
await window.fetch('/api/settings', {
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify({ price_fetch_interval_hours: '6' }),
});
const [url, init] = calls[0];
assert.equal(url, '/api/settings');
assert.equal(init.method, 'POST');
assert.equal(init.body, JSON.stringify({ price_fetch_interval_hours: '6' }));
assert.equal(init.headers['Content-Type'], 'application/json');
assert.equal(init.headers['X-API-Key'], 'k1');
"""))


def test_interceptor_preserves_headers_instance():
    """Callers passing a Headers instance must not lose it (or the request)."""
    _run_node(_script("""
const { installApiKeyInterceptor } = await import('__MODULE_URI__');
installApiKeyInterceptor();
const headers = new Headers({ 'X-Custom': 'yes' });
await window.fetch('/api/flights', { method: 'GET', headers });
const [url, init] = calls[0];
assert.ok(init.headers instanceof Headers, 'Headers instance must be preserved');
assert.equal(init.headers.get('X-Custom'), 'yes');
assert.equal(init.headers.get('X-API-Key'), 'k1');
"""))


def test_interceptor_preserves_request_object():
    """A Request instance must be forwarded, not downgraded to a plain object."""
    _run_node(_script("""
const { installApiKeyInterceptor } = await import('__MODULE_URI__');
installApiKeyInterceptor();
const req = new Request('https://example.test/api/health', { method: 'GET' });
await window.fetch(req);
const [input] = calls[0];
assert.ok(input instanceof Request, 'Request instance must be passed through');
"""))


def test_interceptor_leaves_non_api_requests_alone():
    _run_node(_script("""
const { installApiKeyInterceptor } = await import('__MODULE_URI__');
installApiKeyInterceptor();
await window.fetch('/static/js/main.js');
const [input, init] = calls[0];
assert.equal(input, '/static/js/main.js');
assert.equal(init, undefined, 'non-API requests must be forwarded untouched');
"""))


def test_apiFetch_merges_headers_without_dropping_options():
    _run_node(_script("""
const { apiFetch } = await import('__MODULE_URI__');
await apiFetch('/api/airports', { method: 'POST', body: '{"code":"EDDF"}' });
const [url, init] = calls[0];
assert.equal(url, '/api/airports');
assert.equal(init.method, 'POST');
assert.equal(init.body, '{"code":"EDDF"}');
assert.equal(init.headers['Content-Type'], 'application/json');
assert.equal(init.headers['X-API-Key'], 'k1');
"""))


def test_apiFetch_keeps_explicit_content_type():
    _run_node(_script("""
const { apiFetch } = await import('__MODULE_URI__');
await apiFetch('/api/backup/import', {
  method: 'POST',
  headers: { 'Content-Type': 'text/plain' },
  body: 'x',
});
assert.equal(calls[0][1].headers['Content-Type'], 'text/plain');
"""))


def test_no_key_configured_is_a_passthrough():
    """Local development (no SKYBREAK_API_KEY) must not change any request."""
    _run_node(_script("""
delete window.__SKYBREAK_API_KEY__;
const { installApiKeyInterceptor, apiFetch } = await import('__MODULE_URI__');
installApiKeyInterceptor();
assert.equal(window.fetch, originalFetch, 'fetch must stay untouched without a key');
await apiFetch('/api/flights', { method: 'POST', body: '{}' });
const [url, init] = calls[0];
assert.equal(init.headers['X-API-Key'], undefined);
assert.equal(init.headers['Content-Type'], 'application/json');
"""))

"""Execute browser request boundaries with mocked fetch, without provider secrets."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_frontend_plugin_request_is_local_and_network_only() -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node required for frontend boundary test")
    api_source = (ROOT / "src/static/api.js").read_text()
    runtime_source = (ROOT / "src/static/plugin-runtime.js").read_text()
    sdk_source = runtime_source.split("function sdk(", 1)[1].split("async function runHook", 1)[0]
    script = """
import assert from 'node:assert/strict';
globalThis.window = { location: { protocol: 'http:' } };
globalThis.document = {};
const calls = [];
globalThis.fetch = async (url, options = {}) => {
    calls.push({ url, options });
    return { ok: true, status: 200, json: async () => (
        url === '/bootstrap' ? {access_token: 'local-token'} : {ok: true}
    ) };
};
const apiUrl = 'data:text/javascript;base64,' + Buffer.from(API_SOURCE).toString('base64');
const apiModule = await import(apiUrl);
const makeSdk = new Function('api', 'apiFetch', 'window', 'document',
    'return function sdk(' + SDK_SOURCE + '; return sdk("test.plugin", "Test");');
const sdk = makeSdk({}, apiModule.apiFetch, window, document)('test.plugin', 'Test');
await sdk.request('/oauth/start', {method: 'POST', cache: 'force-cache'});
assert.equal(calls[1].url, '/plugins/test.plugin/oauth/start');
assert.equal(calls[1].options.cache, 'no-store');
assert.equal(calls[1].options.redirect, 'error');
assert.equal(calls[1].options.headers['X-Tavern-Token'], 'local-token');
for (const path of ['https://evil/x', '//evil/x', '/../config', '/%2e%2e/config',
    '/%252e%252e/config', '/x?next=https://evil', '/x#fragment', '/x\\\\y']) {
    assert.throws(() => sdk.request(path, {method: 'POST'}));
}
const count = calls.length;
await assert.rejects(apiModule.apiFetch('https://evil', {method: 'POST'}));
await assert.rejects(apiModule.apiFetch('//evil', {method: 'POST'}));
assert.equal(calls.length, count);
"""
    script = script.replace("API_SOURCE", json.dumps(api_source)).replace(
        "SDK_SOURCE", json.dumps(sdk_source)
    )
    subprocess.run([node, "--input-type=module", "-e", script], check=True, cwd=ROOT)

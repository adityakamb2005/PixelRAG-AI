import test from 'node:test';
import assert from 'node:assert/strict';

// Opt-in real service probes. Missing configuration fails, never silently passes.
const required = ['PIXELRAG_TEST_API_URL', 'PIXELRAG_TEST_TOKEN_A', 'PIXELRAG_TEST_TOKEN_B', 'PIXELRAG_TEST_DOCUMENT_A', 'PIXELRAG_TEST_PAGE_A', 'PIXELRAG_TEST_SUPABASE_URL', 'PIXELRAG_TEST_SUPABASE_PUBLISHABLE_KEY'];
const env = process.env;
for (const name of required) if (!env[name]) throw new Error(`Live security tests require ${name}.`);
const origin = new URL(env.PIXELRAG_TEST_API_URL);
if (origin.protocol !== 'https:' && !['localhost', '127.0.0.1', '[::1]'].includes(origin.hostname)) throw new Error('Remote API requires HTTPS.');
const doc = env.PIXELRAG_TEST_DOCUMENT_A;
const page = env.PIXELRAG_TEST_PAGE_A;
assert.match(doc, /^[a-f0-9-]{36}$/i);
assert.match(page, /^[a-f0-9-]{36}$/i);

function request(route, token) {
  return fetch(new URL(route, origin), { headers: token ? { Authorization: `Bearer ${token}` } : {}, redirect: 'error', signal: AbortSignal.timeout(15000) });
}
test('live API: anonymous access is denied and private internal routes do not exist publicly', async () => {
  assert.equal((await request('/v1/documents')).status, 401);
  assert.equal((await request('/internal/v1/retrieve', env.PIXELRAG_TEST_TOKEN_A)).status, 404);
});
test('live API: owner can resolve page; foreign user gets indistinguishable 404', async () => {
  const routes = [`/v1/documents/${doc}`, `/v1/documents/${doc}/content`, `/v1/documents/${doc}/pages/${page}/image`, `/v1/documents/${doc}/pages`, `/v1/documents/${doc}/jobs/latest`];
  for (const route of routes) {
    assert.equal((await request(route, env.PIXELRAG_TEST_TOKEN_A)).status, 200, 'Owner access requires an existing ready fixture.');
    assert.equal((await request(route, env.PIXELRAG_TEST_TOKEN_B)).status, 404, 'Foreign IDs must not reveal metadata.');
  }
});
test('live Supabase: direct application writes and private bucket listing are denied', async () => {
  const base = env.PIXELRAG_TEST_SUPABASE_URL;
  const headers = { apikey: env.PIXELRAG_TEST_SUPABASE_PUBLISHABLE_KEY, Authorization: `Bearer ${env.PIXELRAG_TEST_TOKEN_A}`, 'Content-Type': 'application/json' };
  const mutation = await fetch(`${base}/rest/v1/documents?id=eq.${doc}`, { method: 'PATCH', headers, body: JSON.stringify({ title: 'Must never be written' }), signal: AbortSignal.timeout(15000), redirect: 'error' });
  assert.ok([401, 403].includes(mutation.status), 'Authenticated direct update must be denied.');
  for (const bucket of ['documents', 'page-images', 'retrieval-artifacts']) {
    const response = await fetch(`${base}/storage/v1/object/list/${bucket}`, { method: 'POST', headers, body: JSON.stringify({ prefix: '', limit: 1 }), signal: AbortSignal.timeout(15000), redirect: 'error' });
    if (response.status === 200) assert.deepEqual(await response.json(), [], 'No private objects may be listed.');
    else assert.ok([400, 401, 403].includes(response.status));
  }
});

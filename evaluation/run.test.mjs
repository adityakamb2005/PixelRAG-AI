import test from 'node:test';
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { runEvaluation, validateManifest } from './run.mjs';

const pdf = Buffer.from('%PDF-test-only-mock-transport');
const manifest = { fixture_id: 'unit-only', pdf_path: 'private.pdf', sha256: createHash('sha256').update(pdf).digest('hex'), permission_confirmed: true, contains_handwriting: true,
  questions: [{ id: 'supported', query: 'Explain rotation', answerable: true, relevant_pages: [1], expected_concepts: ['rotation'] }, { id: 'unsupported', query: 'Unknown fact', answerable: false, relevant_pages: [], expected_concepts: [] }] };

test('evaluation rejects false provenance and inconsistent human labels before any network request', () => {
  assert.throws(() => validateManifest({ ...manifest, contains_handwriting: false }), /real handwriting/);
  assert.throws(() => validateManifest({ ...manifest, questions: [manifest.questions[0], manifest.questions[0]] }), /unique IDs/);
  assert.throws(() => validateManifest({ ...manifest, questions: [{ ...manifest.questions[0], relevant_pages: [] }, manifest.questions[1]] }), /disagree/);
});

function fixtureTransport({ persisted = items => items, original = {}, nextCursor = null,
  download = () => new Response(pdf, { headers: { 'content-type': 'application/pdf' } }) } = {}) {
  const history = [];
  return async (url, options) => {
    if (url.pathname === '/original') {
      assert.equal(options.headers.Authorization, undefined);
      assert.equal(options.credentials, 'omit');
      assert.equal(options.redirect, 'error');
      return download();
    }
    assert.equal(options.headers.Authorization, 'Bearer test-token');
    const route = url.pathname;
    let body;
    if (route === '/v1/documents') body = { document: { id: 'doc', status: 'ready', page_count: 1 } };
    else if (route === '/v1/documents/doc/pages') body = { items: [{ id: 'page', document_id: 'doc', page_number: 1 }] };
    else if (route === '/v1/documents/doc/content') body = { content_type: 'application/pdf', url: 'https://storage.invalid/original',
      expires_at: new Date(Date.now() + 300000).toISOString(), ...original };
    else if (route === '/v1/conversations') {
      history.length = 0;
      body = { id: 'conversation' };
    } else if (route.endsWith('/messages') && options.method === 'POST') {
      const supported = history.length === 0;
      const base = { conversation_id: 'conversation', status: 'completed' };
      const user = { ...base, id: `u${history.length}`, role: 'user', content: JSON.parse(options.body).content, citations: [] };
      const answer = { ...base, id: `a${history.length}`, role: 'assistant',
        answer_status: supported ? 'grounded' : 'insufficient_evidence', content: 'MOCK TEST ONLY',
        citations: supported ? [{ document_id: 'doc', page_id: 'page', page_number: 1, index_version: 'version' }] : [] };
      history.push(user, answer);
      body = { user_message: user, assistant_message: answer };
    } else if (route.endsWith('/messages') && options.method === 'GET') {
      assert.equal(url.searchParams.get('limit'), '100');
      const results = persisted(structuredClone(history));
      if (nextCursor && !url.searchParams.has('cursor')) body = { items: results.slice(0, 2), next_cursor: nextCursor };
      else body = { items: nextCursor ? results.slice(2) : results, next_cursor: null };
    } else if (route.endsWith('/image')) body = { content_type: 'image/png', url: 'https://storage.invalid/private', expires_at: new Date(Date.now() + 300000).toISOString() };
    else throw new Error('Unexpected mock request');
    return Response.json(body);
  };
}

test('mock transport verifies signed sources and persisted turns without marking a milestone complete', async () => {
  const fetchImpl = fixtureTransport({ nextCursor: 'cursor/?# fixture' });
  const report = await runEvaluation({ apiUrl: 'http://localhost:8000', token: 'test-token', manifest, pdf, fetchImpl });
  assert.equal(report.automatic_gate_pass, true);
  assert.equal(report.milestone_complete, false);
  assert.equal(report.original_pdf_source_authorized, true);
  assert.equal(report.original_pdf_bytes_verified, true);
  assert.equal(report.persisted_history_verified, true);
  assert.ok(report.results.every(r => r.browser_page_navigation === 'pending'));
  assert.ok(!JSON.stringify(report).includes('test-token'));
  assert.ok(!JSON.stringify(report).includes('https://storage.invalid/private'));
  const invalidExpiryFetch = async (url, options) => {
    const response = await fetchImpl(url, options);
    return url.pathname.endsWith('/image') ? Response.json({ ...await response.json(), expires_at: 'invalid-date' }) : response;
  };
  const invalidReport = await runEvaluation({ apiUrl: 'http://localhost:8000', token: 'test-token', manifest, pdf, fetchImpl: invalidExpiryFetch });
  assert.equal(invalidReport.results[0].source_membership_valid, false);
  assert.equal(invalidReport.automatic_gate_pass, false);
});

test('the signed original must return exactly the uploaded bytes within the expected size', async () => {
  const wrong = Buffer.from(pdf);
  wrong[wrong.length - 1] ^= 1;
  for (const download of [
    () => new Response(wrong, { headers: { 'content-type': 'application/pdf' } }),
    () => new Response(Buffer.concat([pdf, pdf]), { headers: { 'content-type': 'application/pdf' } }),
    () => new Response(pdf.subarray(0, -1), { headers: { 'content-type': 'application/pdf' } }),
    () => new Response(pdf, { headers: { 'content-type': 'image/png' } }),
    () => new Response(pdf, { headers: { 'content-type': 'application/pdf', 'content-encoding': 'gzip' } }),
    () => Response.redirect('https://storage.invalid/elsewhere'),
  ]) {
    const report = await runEvaluation({ apiUrl: 'http://localhost:8000', token: 'test-token', manifest, pdf,
      fetchImpl: fixtureTransport({ download }) });
    assert.equal(report.original_pdf_source_authorized, true);
    assert.equal(report.original_pdf_bytes_verified, false);
    assert.equal(report.automatic_gate_pass, false);
  }
});
test('evaluator catches changed persisted citations and invalid original viewer authorization', async () => {
  const run = options => runEvaluation({ apiUrl: 'http://localhost:8000', token: 'test-token', manifest, pdf,
    fetchImpl: fixtureTransport(options) });
  const changed = await run({ persisted: history => {
    history[1].citations[0].page_number = 2;
    return history;
  } });
  assert.equal(changed.persisted_history_verified, false);
  assert.equal(changed.automatic_gate_pass, false);
  assert.equal(changed.results[0].source_membership_valid, true);
  const invalid = await run({ original: { content_type: 'image/png' } });
  assert.equal(invalid.original_pdf_source_authorized, false);
  assert.equal(invalid.automatic_gate_pass, false);
});

test('signed sources must use HTTPS outside loopback', async () => {
  const run = fetchImpl => runEvaluation({ apiUrl: 'http://localhost:8000', token: 'test-token', manifest, pdf, fetchImpl });
  const invalid = await run(fixtureTransport({ original: { url: 'http://storage.invalid/original' } }));
  assert.equal(invalid.original_pdf_source_authorized, false);
  assert.equal(invalid.automatic_gate_pass, false);
  const fetchImpl = fixtureTransport({ original: { url: 'http://127.0.0.1:8080/original' } });
  const invalidImage = await run(async (url, options) => {
    const response = await fetchImpl(url, options);
    return url.pathname.endsWith('/image') ? Response.json({ ...await response.json(), url: 'http://storage.invalid/image' }) : response;
  });
  assert.equal(invalidImage.original_pdf_source_authorized, true);
  assert.equal(invalidImage.results[0].source_membership_valid, false);
  assert.equal(invalidImage.automatic_gate_pass, false);
});

test('evaluation refuses wrong PDF bytes and remote cleartext before API calls', async () => {
  await assert.rejects(runEvaluation({ apiUrl: 'http://remote.invalid', token: 'test', manifest, pdf }), /HTTPS/);
  await assert.rejects(runEvaluation({ apiUrl: 'http://localhost:8000', token: 'test', manifest, pdf: Buffer.from('different') }), /does not match/);
  await assert.rejects(runEvaluation({ apiUrl: 'http://localhost:8000', token: 'test', manifest, pdf, timeoutMs: NaN }), /timeout/);
});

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

test('mock transport verifies evaluator flow only; never marks real milestone completed', async () => {
  let questions = 0;
  const fetchImpl = async (url, options) => {
    assert.equal(options.headers.Authorization, 'Bearer test-token');
    const route = url.pathname;
    let body;
    if (route === '/v1/documents') body = { document: { id: 'doc', status: 'ready', page_count: 1 } };
    else if (route === '/v1/documents/doc/pages') body = { items: [{ id: 'page', page_number: 1 }] };
    else if (route === '/v1/conversations') body = { id: 'conversation' };
    else if (route.endsWith('/messages')) {
      const supported = questions++ === 0;
      body = { assistant_message: { status: 'completed', answer_status: supported ? 'grounded' : 'insufficient_evidence', content: 'MOCK TEST ONLY', citations: supported ? [{ document_id: 'doc', page_id: 'page', page_number: 1, index_version: 'version' }] : [] } };
    } else if (route.endsWith('/image')) body = { content_type: 'image/png', url: 'https://storage.invalid/private', expires_at: new Date(Date.now() + 300000).toISOString() };
    else throw new Error('Unexpected mock request');
    return Response.json(body);
  };
  const report = await runEvaluation({ apiUrl: 'http://localhost:8000', token: 'test-token', manifest, pdf, fetchImpl });
  assert.equal(report.automatic_gate_pass, true);
  assert.equal(report.milestone_complete, false);
  assert.ok(report.results.every(r => r.browser_page_navigation === 'pending'));
  assert.ok(!JSON.stringify(report).includes('test-token'));
  assert.ok(!JSON.stringify(report).includes('https://storage.invalid/private'));
  questions = 0;
  const invalidExpiryFetch = async (url, options) => {
    const response = await fetchImpl(url, options);
    return url.pathname.endsWith('/image') ? Response.json({ ...await response.json(), expires_at: 'invalid-date' }) : response;
  };
  const invalidReport = await runEvaluation({ apiUrl: 'http://localhost:8000', token: 'test-token', manifest, pdf, fetchImpl: invalidExpiryFetch });
  assert.equal(invalidReport.results[0].source_membership_valid, false);
  assert.equal(invalidReport.automatic_gate_pass, false);
});

test('evaluation refuses wrong PDF bytes and remote cleartext before API calls', async () => {
  await assert.rejects(runEvaluation({ apiUrl: 'http://remote.invalid', token: 'test', manifest, pdf }), /HTTPS/);
  await assert.rejects(runEvaluation({ apiUrl: 'http://localhost:8000', token: 'test', manifest, pdf: Buffer.from('different') }), /does not match/);
  await assert.rejects(runEvaluation({ apiUrl: 'http://localhost:8000', token: 'test', manifest, pdf, timeoutMs: NaN }), /timeout/);
});

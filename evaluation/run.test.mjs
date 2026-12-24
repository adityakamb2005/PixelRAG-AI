import test from 'node:test';
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { runEvaluation, validateManifest } from './run.mjs';

const pdf = Buffer.from('%PDF-test-only-mock-transport');
const documentId = '00112233-4455-4677-8899-aabbccddeeff';
const jobId = '10112233-4455-4677-8899-aabbccddeeff';
const pageId = 'cca7efdd-7f37-5bc8-82b6-2a2de64eeade';
const conversationId = '30112233-4455-4677-8899-aabbccddeeff';
const indexVersion = '40112233-4455-4677-8899-aabbccddeeff';
const secondPageId = 'a5b19aa8-6dc3-588a-8361-bba9b4a56aea';
const citationId = '60112233-4455-4677-8899-aabbccddeeff';
const auth = { token: 'test-token', secondUserToken: 'other-test-token' };
const documentRoute = `/v1/documents/${documentId}`;
const messagesRoute = `/v1/conversations/${conversationId}/messages`;
const manifest = { fixture_id: 'unit-only', pdf_path: 'private.pdf', sha256: createHash('sha256').update(pdf).digest('hex'), permission_confirmed: true, contains_handwriting: true,
  questions: [{ id: 'supported', query: 'Explain rotation', answerable: true, relevant_pages: [1], expected_concepts: ['rotation'] }, { id: 'unsupported', query: 'Unknown fact', answerable: false, relevant_pages: [], expected_concepts: [] }] };

test('evaluation rejects false provenance and inconsistent human labels before any network request', () => {
  assert.throws(() => validateManifest({ ...manifest, contains_handwriting: false }), /real handwriting/);
  assert.throws(() => validateManifest({ ...manifest, questions: [manifest.questions[0], manifest.questions[0]] }), /unique IDs/);
  assert.throws(() => validateManifest({ ...manifest, questions: [{ ...manifest.questions[0], relevant_pages: [] }, manifest.questions[1]] }), /disagree/);
});

function fixtureTransport({ persisted = items => items, original = {}, nextCursor = null, jobOverride = {}, citeSecondPage = false,
  mapPages = pages => pages, mapCitations = citations => citations,
  secondUserResponse = ({ path }) => path === '/v1/documents' ? 200 : 404,
  download = () => new Response(pdf, { headers: { 'content-type': 'application/pdf' } }) } = {}) {
  const history = [];
  return async (url, options) => {
    if (url.pathname === '/original') {
      assert.equal(options.headers.Authorization, undefined);
      assert.equal(options.credentials, 'omit');
      assert.equal(options.redirect, 'error');
      return download();
    }
    const route = url.pathname;
    if (options.headers.Authorization === `Bearer ${auth.secondUserToken}`) {
      assert.equal(options.method, 'GET');
      return Response.json({ private: 'Never read or retain this body' }, {
        status: secondUserResponse({ path: route, turnCount: history.length / 2 }),
      });
    }
    assert.equal(options.headers.Authorization, `Bearer ${auth.token}`);
    let body;
    const job = { id: jobId, document_id: documentId, kind: 'ingest', status: 'queued' };
    const pages = [{ id: pageId, document_id: documentId, page_number: 1 }];
    if (citeSecondPage) pages.push({ id: secondPageId, document_id: documentId, page_number: 2 });
    if (route === '/v1/documents') body = { document: { id: documentId, status: 'queued' }, job };
    else if (route === documentRoute) body = { id: documentId, status: 'ready', page_count: pages.length };
    else if (route === `${documentRoute}/jobs/latest`) body = { ...job, status: 'completed', attempt: 1, error_code: null,
      ...(typeof jobOverride === 'function' ? jobOverride(history.length) : jobOverride) };
    else if (route === `${documentRoute}/pages`) body = { items: mapPages(pages) };
    else if (route === `${documentRoute}/content`) body = { content_type: 'application/pdf', url: 'https://storage.invalid/original',
      expires_at: new Date(Date.now() + 300000).toISOString(), ...original };
    else if (route === '/v1/conversations') {
      history.length = 0;
      body = { id: conversationId, document_ids: [documentId], scope_available: true };
    } else if (route === messagesRoute && options.method === 'POST') {
      const supported = history.length === 0;
      const base = { conversation_id: conversationId, status: 'completed' };
      const user = { ...base, id: `u${history.length}`, role: 'user', content: JSON.parse(options.body).content, citations: [] };
      const answer = { ...base, id: `a${history.length}`, role: 'assistant',
        answer_status: supported ? 'grounded' : 'insufficient_evidence', content: 'MOCK TEST ONLY',
        citations: supported ? mapCitations([{ id: citationId, document_id: documentId, page_id: pages.at(-1).id,
          page_number: pages.length, rank: 1, index_version: indexVersion }]) : [] };
      history.push(user, answer);
      body = { user_message: user, assistant_message: answer };
    } else if (route === messagesRoute && options.method === 'GET') {
      assert.equal(url.searchParams.get('limit'), '100');
      const results = persisted(structuredClone(history));
      if (nextCursor && !url.searchParams.has('cursor')) body = { items: results.slice(0, 2), next_cursor: nextCursor };
      else body = { items: nextCursor ? results.slice(2) : results, next_cursor: null };
    } else if (route.endsWith('/image')) body = { content_type: 'image/png', url: 'https://storage.invalid/private', expires_at: new Date(Date.now() + 300000).toISOString() };
    else throw new Error('Unexpected mock request');
    return Response.json(body);
  };
}

const run = fetchImpl => runEvaluation({ apiUrl: 'http://localhost:8000', ...auth, manifest, pdf, fetchImpl, pollMs: 0 });

test('mock transport verifies signed sources and persisted turns without marking a milestone complete', async () => {
  const fetchImpl = fixtureTransport({ nextCursor: 'cursor/?# fixture' });
  const report = await run(fetchImpl);
  assert.equal(report.automatic_gate_pass, true);
  assert.equal(report.milestone_complete, false);
  assert.equal(report.original_pdf_source_authorized, true);
  assert.equal(report.original_pdf_bytes_verified, true);
  assert.equal(report.persisted_history_verified, true);
  assert.equal(report.two_user_isolation_verified, true);
  assert.deepEqual(report.observed_document_statuses, ['queued', 'ready']);
  assert.deepEqual(report.ingestion_job, { id: jobId, status: 'completed', attempt: 1 });
  assert.equal(report.completed_job_unchanged, true);
  assert.deepEqual(report.canonical_page_ids, [pageId]);
  assert.equal(report.cited_index_version_consistent, true);
  assert.deepEqual(report.cited_index_versions, [indexVersion]);
  assert.ok(report.results.every(r => r.browser_page_navigation === 'pending'));
  assert.ok(!JSON.stringify(report).includes('test-token'));
  assert.ok(!JSON.stringify(report).includes('https://storage.invalid/private'));
  const invalidExpiryFetch = async (url, options) => {
    const response = await fetchImpl(url, options);
    return response.ok && url.pathname.endsWith('/image') ? Response.json({ ...await response.json(), expires_at: 'invalid-date' }) : response;
  };
  const invalidReport = await run(invalidExpiryFetch);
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
    const report = await run(fixtureTransport({ download }));
    assert.equal(report.original_pdf_source_authorized, true);
    assert.equal(report.original_pdf_bytes_verified, false);
    assert.deepEqual(report.results, []);
    assert.equal(report.persisted_history_verified, false);
    assert.equal(report.automatic_gate_pass, false);
  }
});
test('evaluator catches changed persisted citations and invalid original viewer authorization', async () => {
  const changed = await run(fixtureTransport({ persisted: history => {
    history[1].citations[0].page_number = 2;
    return history;
  } }));
  assert.equal(changed.persisted_history_verified, false);
  assert.equal(changed.automatic_gate_pass, false);
  assert.equal(changed.results[0].source_membership_valid, true);
  const invalid = await run(fixtureTransport({ original: { content_type: 'image/png' } }));
  assert.equal(invalid.original_pdf_source_authorized, false);
  assert.equal(invalid.automatic_gate_pass, false);
});

test('signed sources must use HTTPS outside loopback', async () => {
  const invalid = await run(fixtureTransport({ original: { url: 'http://storage.invalid/original' } }));
  assert.equal(invalid.original_pdf_source_authorized, false);
  assert.equal(invalid.automatic_gate_pass, false);
  const fetchImpl = fixtureTransport({ original: { url: 'http://127.0.0.1:8080/original' } });
  const invalidImage = await run(async (url, options) => {
    const response = await fetchImpl(url, options);
    return response.ok && url.pathname.endsWith('/image') ? Response.json({ ...await response.json(), url: 'http://storage.invalid/image' }) : response;
  });
  assert.equal(invalidImage.original_pdf_source_authorized, true);
  assert.equal(invalidImage.results[0].source_membership_valid, false);
  assert.equal(invalidImage.automatic_gate_pass, false);
});

test('evaluation refuses wrong PDF bytes and remote cleartext before API calls', async () => {
  await assert.rejects(runEvaluation({ apiUrl: 'http://remote.invalid', ...auth, manifest, pdf }), /HTTPS/);
  await assert.rejects(runEvaluation({ apiUrl: 'http://localhost:8000', ...auth, manifest, pdf: Buffer.from('different') }), /does not match/);
  await assert.rejects(runEvaluation({ apiUrl: 'http://localhost:8000', ...auth, manifest, pdf, timeoutMs: NaN }), /timeout/);
});

test('evaluation needs a working distinct second user before creating any resources', async () => {
  const input = { apiUrl: 'http://localhost:8000', ...auth, manifest, pdf };
  const forbidden = () => assert.fail('No network calls expected');
  await assert.rejects(runEvaluation({ ...input, secondUserToken: auth.token, fetchImpl: forbidden }), /distinct/);
  await assert.rejects(runEvaluation({ ...input, secondUserToken: undefined, fetchImpl: forbidden }), /distinct/);
  const fetchImpl = fixtureTransport({ secondUserResponse: () => 401 });
  await assert.rejects(run(async (url, options) => {
    assert.equal(options.headers.Authorization, `Bearer ${auth.secondUserToken}`);
    assert.equal(options.method, 'GET');
    return fetchImpl(url, options);
  }), /before upload/);
});

test('foreign source exposure stops generation and foreign history exposure fails the final gate', async () => {
  const leakedSource = await run(fixtureTransport({ secondUserResponse: ({ path }) => {
    if (path === '/v1/documents' || path.endsWith('/content')) return 200;
    return 404;
  } }));
  assert.equal(leakedSource.second_user_statuses.original_pdf, 200);
  assert.equal(leakedSource.two_user_isolation_verified, false);
  assert.equal(leakedSource.automatic_gate_pass, false);
  assert.deepEqual(leakedSource.results, []);
  assert.ok(!JSON.stringify(leakedSource).includes('Never read or retain this body'));

  const leakedHistory = await run(fixtureTransport({ secondUserResponse: ({ path, turnCount }) => {
    if (path === '/v1/documents' || (path === messagesRoute && turnCount > 0)) return 200;
    return 404;
  } }));
  assert.equal(leakedHistory.second_user_statuses.messages, 404);
  assert.equal(leakedHistory.second_user_statuses.persisted_messages, 200);
  assert.equal(leakedHistory.persisted_history_verified, true);
  assert.equal(leakedHistory.automatic_gate_pass, false);
});

test('a ready document must have the original completed durable ingestion job', async () => {
  for (const jobOverride of [{ id: indexVersion }, { status: 'indexing' }, { attempt: 0 }]) {
    await assert.rejects(run(fixtureTransport({ jobOverride })), /completed durable ingestion job/);
  }
});

test('the indexing deadline aborts a stalled status request', async () => {
  const fixture = fixtureTransport();
  let pollingAborted = false;
  const fetchImpl = (url, options) => {
    if (url.pathname !== documentRoute) return fixture(url, options);
    return new Promise((resolve, reject) => {
      const watchdog = setTimeout(() => reject(new Error('Status request exceeded the test deadline')), 1500);
      options.signal.addEventListener('abort', () => {
        clearTimeout(watchdog);
        pollingAborted = true;
        reject(options.signal.reason);
      }, { once: true });
    });
  };
  await assert.rejects(runEvaluation({ apiUrl: 'http://localhost:8000', ...auth, manifest, pdf,
    fetchImpl, pollMs: 0, timeoutMs: 150 }), /Timed out waiting for real visual indexing/);
  assert.equal(pollingAborted, true);
});

test('a matching page number with a noncanonical page ID fails before requesting answers', async () => {
  await assert.rejects(run(fixtureTransport({ mapPages: pages => [{ ...pages[0], id: citationId }] })),
    /canonical page mapping/);
});

test('duplicate ranks, mixed index versions and a replacement job fail acceptance', async () => {
  const duplicateRank = await run(fixtureTransport({ mapCitations: ([citation]) =>
    [citation, { ...citation, id: conversationId }] }));
  assert.equal(duplicateRank.results[0].source_membership_valid, false);
  assert.equal(duplicateRank.automatic_gate_pass, false);

  const mixedVersions = await run(fixtureTransport({ mapCitations: ([citation]) =>
    [citation, { ...citation, id: conversationId, rank: 2, index_version: jobId }] }));
  assert.equal(mixedVersions.persisted_history_verified, true);
  assert.equal(mixedVersions.cited_index_version_consistent, false);
  assert.equal(mixedVersions.automatic_gate_pass, false);

  const replacementJob = await run(fixtureTransport({ jobOverride: count => count ? { id: indexVersion } : {} }));
  assert.equal(replacementJob.completed_job_unchanged, false);
  assert.equal(replacementJob.automatic_gate_pass, false);
});

test('second-user isolation also checks the actual cited image when it is not the first page', async () => {
  const report = await runEvaluation({ apiUrl: 'http://localhost:8000', ...auth, pdf, pollMs: 0,
    manifest: { ...manifest, questions: [{ ...manifest.questions[0], relevant_pages: [2] }, manifest.questions[1]] },
    fetchImpl: fixtureTransport({ citeSecondPage: true, secondUserResponse: ({ path }) => {
      if (path === '/v1/documents' || path.endsWith(`/${secondPageId}/image`)) return 200;
      return 404;
    } }) });
  assert.equal(report.results[0].automatic_pass, true);
  assert.equal(report.second_user_page_image_statuses[pageId], 404);
  assert.equal(report.second_user_page_image_statuses[secondPageId], 200);
  assert.equal(report.two_user_isolation_verified, false);
  assert.equal(report.automatic_gate_pass, false);
});

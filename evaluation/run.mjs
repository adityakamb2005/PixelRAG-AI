import { readFile, stat, mkdir, writeFile } from 'node:fs/promises';
import { createHash, randomUUID } from 'node:crypto';
import path from 'node:path';
import { isDeepStrictEqual } from 'node:util';
import { fileURLToPath } from 'node:url';

const uuid = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i;

function canonicalPageId(documentId, pageNumber) {
  const namespace = Buffer.from(documentId.replaceAll('-', ''), 'hex');
  const bytes = createHash('sha1').update(namespace).update(`page:${pageNumber}`).digest().subarray(0, 16);
  bytes[6] = (bytes[6] & 0x0f) | 0x50;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const hex = bytes.toString('hex');
  return [hex.slice(0, 8), hex.slice(8, 12), hex.slice(12, 16), hex.slice(16, 20), hex.slice(20)].join('-');
}

export function validateManifest(manifest) {
  if (!manifest || manifest.permission_confirmed !== true || manifest.contains_handwriting !== true)
    throw new Error('Manifest must confirm permission and real handwriting.');
  if (!manifest.fixture_id || typeof manifest.pdf_path !== 'string' || !/\.pdf$/i.test(manifest.pdf_path) || !/^[a-f0-9]{64}$/.test(manifest.sha256))
    throw new Error('Manifest requires fixture_id, PDF path and SHA-256.');
  if (!Array.isArray(manifest.questions) || manifest.questions.length < 2)
    throw new Error('At least two human-labelled questions are required.');
  const ids = new Set();
  for (const q of manifest.questions) {
    if (!q.id || ids.has(q.id) || typeof q.query !== 'string' || !q.query.trim() || q.query.length > 8000 || typeof q.answerable !== 'boolean')
      throw new Error('Questions need unique IDs, bounded queries and answerability.');
    ids.add(q.id);
    if (!Array.isArray(q.relevant_pages) || q.relevant_pages.some(p => !Number.isInteger(p) || p < 1 || p > 100) || new Set(q.relevant_pages).size !== q.relevant_pages.length)
      throw new Error('Ground truth pages must be unique integers from 1 to 100.');
    if (!Array.isArray(q.expected_concepts) || q.expected_concepts.some(c => typeof c !== 'string' || !c.trim()))
      throw new Error('Expected concepts must be a string array.');
    if (q.answerable ? (!q.relevant_pages.length || !q.expected_concepts.length) : q.relevant_pages.length)
      throw new Error('Answerability and ground truth disagree.');
  }
  if (!manifest.questions.some(q => q.answerable) || !manifest.questions.some(q => !q.answerable))
    throw new Error('Include an answerable question and an unsupported question.');
  return manifest;
}

function secureTransport(url) {
  return url.protocol === 'https:' ||
    (url.protocol === 'http:' && ['localhost', '127.0.0.1', '[::1]'].includes(url.hostname));
}

function validSignedAsset(asset, types) {
  const expiry = Date.parse(asset?.expires_at);
  if (!types.includes(asset?.content_type) || !Number.isFinite(expiry) || expiry <= Date.now()) return false;
  try {
    const url = new URL(asset.url);
    return secureTransport(url) && !url.username && !url.password;
  } catch {
    return false;
  }
}

async function verifyOriginalBytes(asset, expectedSize, expectedHash, fetchImpl) {
  try {
    const response = await fetchImpl(new URL(asset.url), {
      method: 'GET', headers: { 'Accept-Encoding': 'identity' }, credentials: 'omit',
      redirect: 'error', cache: 'no-store', referrerPolicy: 'no-referrer', signal: AbortSignal.timeout(60_000),
    });
    const type = response.headers.get('content-type')?.split(';', 1)[0].trim().toLowerCase();
    const encoding = response.headers.get('content-encoding')?.toLowerCase() ?? 'identity';
    const length = response.headers.get('content-length');
    if (response.status !== 200 || type !== 'application/pdf' || encoding !== 'identity' ||
        (length !== null && (!/^\d+$/.test(length) || Number(length) !== expectedSize))) {
      await response.body?.cancel();
      return false;
    }
    if (!response.body) return false;
    const hash = createHash('sha256');
    let bytes = 0;
    for await (const chunk of response.body) {
      bytes += chunk.byteLength;
      if (bytes > expectedSize) return false;
      hash.update(chunk);
    }
    return bytes === expectedSize && hash.digest('hex') === expectedHash;
  } catch {
    // Never print a signed URL from a failed network request.
    return false;
  }
}

async function persistedMessages(request, conversationId, expectedCount) {
  const history = new Map();
  const seen = new Set();
  let cursor = null;
  // Each accepted request creates one user and one assistant message in a fresh conversation.
  for (let page = 0; page <= Math.ceil(expectedCount / 100); page++) {
    const query = new URLSearchParams({ limit: '100' });
    if (cursor) query.set('cursor', cursor);
    const result = await request(`/v1/conversations/${conversationId}/messages?${query}`);
    if (!Array.isArray(result.items) || result.items.length > 100) return null;
    for (const message of result.items) {
      if (!message?.id || message.conversation_id !== conversationId || history.has(message.id)) return null;
      history.set(message.id, message);
    }
    if (history.size > expectedCount) return null;
    cursor = result.next_cursor;
    if (cursor === null) return history.size === expectedCount ? history : null;
    if (typeof cursor !== 'string' || !cursor || cursor.length > 2000 || seen.has(cursor) || !result.items.length) return null;
    seen.add(cursor);
  }
  return null;
}

export async function runEvaluation({ apiUrl, token, secondUserToken, manifest, pdf, fetchImpl = fetch, pollMs = 2000, maxPolls = Number.POSITIVE_INFINITY, timeoutMs = 7_200_000, pause = ms => new Promise(r => setTimeout(r, ms)) }) {
  validateManifest(manifest);
  const base = new URL(apiUrl);
  if (!['http:', 'https:'].includes(base.protocol) || base.username || base.password || base.search || base.hash || base.pathname !== '/')
    throw new Error('API URL must be an HTTP(S) origin.');
  if (!secureTransport(base))
    throw new Error('Remote API requires HTTPS.');
  if (!token || !secondUserToken || token === secondUserToken)
    throw new Error('Two distinct real user access tokens are required.');
  if (!Number.isFinite(timeoutMs) || timeoutMs < 1 || timeoutMs > 86_400_000) throw new Error('Evaluation timeout must be positive and at most 24 hours.');
  if (pdf.length > 52428800 || pdf.subarray(0, 5).toString() !== '%PDF-' || createHash('sha256').update(pdf).digest('hex') !== manifest.sha256)
    throw new Error('PDF size, signature or hash does not match the manifest.');
  const fetchApi = (route, { method = 'GET', body, key, accessToken = token, signal = AbortSignal.timeout(120000) } = {}) => {
    const headers = { Authorization: `Bearer ${accessToken}` };
    if (key) headers['Idempotency-Key'] = key;
    if (body && !(body instanceof FormData)) headers['Content-Type'] = 'application/json';
    return fetchImpl(new URL(route, base), { method, headers, body: body instanceof FormData ? body : body ? JSON.stringify(body) : undefined, signal, redirect: 'error' });
  };
  const request = async (route, options) => {
    const response = await fetchApi(route, options);
    if (!response.ok) throw new Error(`Evaluation API request failed (${response.status}) at ${route.split('?')[0]}.`);
    return response.json();
  };
  const secondUserStatus = async (route, options) => {
    const response = await fetchApi(route, { ...options, accessToken: secondUserToken });
    // Keep the status only. An unexpected success may have returned private data.
    await response.body?.cancel();
    return response.status;
  };
  if (await secondUserStatus('/v1/documents?limit=1') !== 200)
    throw new Error('The second user must be able to list their own documents before upload.');
  const started = Date.now();
  const form = new FormData();
  form.set('file', new Blob([pdf], { type: 'application/pdf' }), 'handwritten-avl.pdf');
  form.set('title', `AVL evaluation ${manifest.fixture_id}`.slice(0, 200));
  const uploaded = await request('/v1/documents', { method: 'POST', body: form, key: randomUUID() });
  let document = uploaded.document;
  const queuedJob = uploaded.job;
  if (!uuid.test(document?.id) || document.status !== 'queued' ||
      !uuid.test(queuedJob?.id) || queuedJob.document_id !== document.id ||
      queuedJob.kind !== 'ingest' || queuedJob.status !== 'queued')
    throw new Error('Upload did not return a queued document and its durable ingestion job.');
  const documentRoute = `/v1/documents/${document.id}`;
  const observedDocumentStatuses = new Set([document.status]);
  const indexingDeadline = performance.now() + timeoutMs;
  const indexingTimeout = () => new Error('Timed out waiting for real visual indexing.');
  for (let attempt = 0; document.status !== 'ready'; attempt++) {
    if (['failed', 'deleting'].includes(document.status)) throw new Error(`Document ended in ${document.status}.`);
    const remaining = indexingDeadline - performance.now();
    if (attempt >= maxPolls || remaining <= 0) throw indexingTimeout();
    await pause(Math.min(pollMs, remaining));
    const requestBudget = indexingDeadline - performance.now();
    if (requestBudget <= 0) throw indexingTimeout();
    const signal = AbortSignal.timeout(Math.ceil(Math.min(requestBudget, 120000)));
    try {
      document = await request(documentRoute, { signal });
    } catch (error) {
      if (signal.aborted && requestBudget <= 120000) throw indexingTimeout();
      throw error;
    }
    if (performance.now() >= indexingDeadline) throw indexingTimeout();
    if (document?.id !== uploaded.document.id) throw new Error('Document identity changed while polling.');
    observedDocumentStatuses.add(document.status);
  }
  const completedJob = await request(`${documentRoute}/jobs/latest`);
  if (completedJob.id !== queuedJob.id || completedJob.document_id !== document.id ||
      completedJob.kind !== 'ingest' || completedJob.status !== 'completed' ||
      !Number.isInteger(completedJob.attempt) || completedJob.attempt < 1 || completedJob.error_code !== null)
    throw new Error('Ready document is missing its completed durable ingestion job.');
  const { items: pages } = await request(`${documentRoute}/pages`);
  const pageMap = new Map(pages.map(p => [p.id, p]));
  if (pages.length !== document.page_count || pageMap.size !== pages.length ||
      pages.length < 1 || pages.length > 100 ||
      pages.some((page, index) => page.id !== canonicalPageId(document.id, index + 1) ||
        page.document_id !== document.id || page.page_number !== index + 1))
    throw new Error('Incomplete canonical page mapping.');
  const originalSource = await request(`${documentRoute}/content`);
  const originalSourceAuthorized = validSignedAsset(originalSource, ['application/pdf']);
  const originalPdfVerified = originalSourceAuthorized &&
    await verifyOriginalBytes(originalSource, pdf.length, manifest.sha256, fetchImpl);
  const conversation = await request('/v1/conversations', { method: 'POST', body: { title: 'Handwritten AVL evaluation', document_ids: [document.id] } });
  if (!uuid.test(conversation?.id) || !isDeepStrictEqual(conversation.document_ids, [document.id]) || conversation.scope_available !== true)
    throw new Error('Conversation did not retain the owned ready document as its only source.');
  const conversationRoute = `/v1/conversations/${conversation.id}`;
  const foreignChecks = {
    document: await secondUserStatus(documentRoute),
    ingestion_job: await secondUserStatus(`${documentRoute}/jobs/latest`),
    page_list: await secondUserStatus(`${documentRoute}/pages`),
    original_pdf: await secondUserStatus(`${documentRoute}/content`),
    page_image: await secondUserStatus(`${documentRoute}/pages/${pages[0].id}/image`),
    conversation: await secondUserStatus(conversationRoute),
    messages: await secondUserStatus(`${conversationRoute}/messages`),
  };
  const results = [];
  const expectedMessages = new Map();
  const initialIsolationVerified = Object.values(foreignChecks).every(status => status === 404);
  const questionsAllowed = originalPdfVerified && initialIsolationVerified;
  const foreignCitedImages = new Map([[pages[0].id, foreignChecks.page_image]]);
  const citedIndexVersions = new Set();
  for (const question of questionsAllowed ? manifest.questions : []) {
    const turnStarted = Date.now();
    const { assistant_message: answer, user_message: user } = await request(`/v1/conversations/${conversation.id}/messages`, { method: 'POST', key: randomUUID(), body: { content: question.query, top_k: 5 } });
    if (answer?.status !== 'completed' || answer.role !== 'assistant' || answer.conversation_id !== conversation.id ||
        user?.status !== 'completed' || user.role !== 'user' || user.conversation_id !== conversation.id ||
        user.content !== question.query || !answer.id || !user.id || answer.id === user.id ||
        expectedMessages.has(answer.id) || expectedMessages.has(user.id))
      throw new Error('API did not return a complete answer turn in the expected conversation.');
    expectedMessages.set(user.id, user);
    expectedMessages.set(answer.id, answer);
    const citations = answer.citations;
    if (!Array.isArray(citations) || citations.length > 5)
      throw new Error('API returned citations outside the requested retrieval limit.');
    let validSources = true;
    const citationIds = new Set();
    const citationRanks = new Set();
    for (const citation of citations) {
      const page = pageMap.get(citation.page_id);
      if (citation.document_id !== document.id || !page || page.page_number !== citation.page_number ||
          !uuid.test(citation.id) || citationIds.has(citation.id) || !uuid.test(citation.index_version) ||
          !Number.isInteger(citation.rank) || citation.rank < 1 || citation.rank > 5 || citationRanks.has(citation.rank)) {
        validSources = false;
        continue;
      }
      citationIds.add(citation.id);
      citationRanks.add(citation.rank);
      citedIndexVersions.add(citation.index_version);
      const imageRoute = `${documentRoute}/pages/${citation.page_id}/image`;
      const asset = await request(imageRoute);
      if (!validSignedAsset(asset, ['image/png', 'image/jpeg'])) validSources = false;
      if (!foreignCitedImages.has(citation.page_id))
        foreignCitedImages.set(citation.page_id, await secondUserStatus(imageRoute));
    }
    const relevant = citations.some(c => question.relevant_pages.includes(c.page_number));
    const automaticPass = validSources && (question.answerable
      ? answer.answer_status === 'grounded' && relevant
      : answer.answer_status === 'insufficient_evidence' && citations.length === 0);
    results.push({ question_id: question.id, answerable: question.answerable, expected_pages: question.relevant_pages, expected_concepts: question.expected_concepts,
      answer, source_membership_valid: validSources, cited_relevant_page: relevant, automatic_pass: automaticPass, latency_ms: Date.now() - turnStarted,
      human_explanation_review: 'pending', browser_page_navigation: 'pending' });
  }
  if (questionsAllowed) foreignChecks.persisted_messages = await secondUserStatus(`${conversationRoute}/messages`);
  const isolationVerified = questionsAllowed && foreignChecks.persisted_messages === 404 &&
    [...foreignCitedImages.values()].every(status => status === 404);
  const history = questionsAllowed && await persistedMessages(request, conversation.id, expectedMessages.size);
  const historyVerified = !!history && [...expectedMessages].every(([id, message]) => isDeepStrictEqual(history.get(id), message));
  const jobUnchanged = questionsAllowed && isDeepStrictEqual(await request(`${documentRoute}/jobs/latest`), completedJob);
  const indexVersionConsistent = citedIndexVersions.size === 1;
  return { run_id: randomUUID(), completed_at: new Date().toISOString(), fixture_id: manifest.fixture_id, pdf_sha256: manifest.sha256,
    document_id: document.id, conversation_id: conversation.id, elapsed_ms: Date.now() - started,
    observed_document_statuses: [...observedDocumentStatuses],
    ingestion_job: { id: completedJob.id, status: completedJob.status, attempt: completedJob.attempt },
    completed_job_unchanged: jobUnchanged, canonical_page_ids: pages.map(page => page.id),
    cited_index_versions: [...citedIndexVersions], cited_index_version_consistent: indexVersionConsistent,
    original_pdf_source_authorized: originalSourceAuthorized, original_pdf_bytes_verified: originalPdfVerified,
    persisted_history_verified: historyVerified, second_user_statuses: foreignChecks,
    second_user_page_image_statuses: Object.fromEntries(foreignCitedImages), two_user_isolation_verified: isolationVerified,
    automatic_gate_pass: originalPdfVerified && historyVerified && isolationVerified && jobUnchanged && indexVersionConsistent &&
      results.every(r => r.automatic_pass), milestone_complete: false,
    limitations: ['Public responses expose cited pages, not raw retrieval ranks: no Recall@5 claim.', 'Human diagram explanation review and browser navigation still required.', 'Inspect AI index manifest separately for upstream/model/hardware provenance.'], results };
}

async function main() {
  const manifestPath = process.argv[2];
  if (!manifestPath) throw new Error('Usage: node evaluation/run.mjs .local/evaluation/manifest.json');
  const absolute = path.resolve(manifestPath);
  const manifest = validateManifest(JSON.parse(await readFile(absolute, 'utf8')));
  const pdfPath = path.resolve(path.dirname(absolute), manifest.pdf_path);
  if ((await stat(pdfPath)).size > 52428800) throw new Error('PDF exceeds upload limit.');
  const result = await runEvaluation({ apiUrl: process.env.PIXELRAG_EVAL_API_URL ?? 'http://localhost:8000', token: process.env.PIXELRAG_EVAL_USER_TOKEN,
    secondUserToken: process.env.PIXELRAG_EVAL_SECOND_USER_TOKEN, manifest, pdf: await readFile(pdfPath), timeoutMs: Number(process.env.PIXELRAG_EVAL_TIMEOUT_SECONDS ?? 7200) * 1000 });
  const outputDir = path.resolve('.local/evaluation/results');
  await mkdir(outputDir, { recursive: true });
  const output = path.join(outputDir, `${result.run_id}.json`);
  await writeFile(output, JSON.stringify(result, null, 2) + '\n');
  console.log(`Private evaluation report: ${output}`);
  console.log(`Automatic gate: ${result.automatic_gate_pass ? 'passed' : 'failed'}; human/browser gates pending.`);
  if (!result.automatic_gate_pass) process.exitCode = 1;
}
if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) main().catch(error => { console.error(error.message); process.exitCode = 1; });

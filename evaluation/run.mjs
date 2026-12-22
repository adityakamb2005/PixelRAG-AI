import { readFile, stat, mkdir, writeFile } from 'node:fs/promises';
import { createHash, randomUUID } from 'node:crypto';
import path from 'node:path';
import { isDeepStrictEqual } from 'node:util';
import { fileURLToPath } from 'node:url';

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

export async function runEvaluation({ apiUrl, token, manifest, pdf, fetchImpl = fetch, pollMs = 2000, maxPolls = Number.POSITIVE_INFINITY, timeoutMs = 7_200_000, pause = ms => new Promise(r => setTimeout(r, ms)) }) {
  validateManifest(manifest);
  const base = new URL(apiUrl);
  if (!['http:', 'https:'].includes(base.protocol) || base.username || base.password || base.search || base.hash || base.pathname !== '/')
    throw new Error('API URL must be an HTTP(S) origin.');
  if (!secureTransport(base))
    throw new Error('Remote API requires HTTPS.');
  if (!token) throw new Error('A real user access token is required.');
  if (!Number.isFinite(timeoutMs) || timeoutMs < 1 || timeoutMs > 86_400_000) throw new Error('Evaluation timeout must be positive and at most 24 hours.');
  if (pdf.length > 52428800 || pdf.subarray(0, 5).toString() !== '%PDF-' || createHash('sha256').update(pdf).digest('hex') !== manifest.sha256)
    throw new Error('PDF size, signature or hash does not match the manifest.');
  const request = async (route, { method = 'GET', body, key } = {}) => {
    const headers = { Authorization: `Bearer ${token}` };
    if (key) headers['Idempotency-Key'] = key;
    if (body && !(body instanceof FormData)) headers['Content-Type'] = 'application/json';
    const response = await fetchImpl(new URL(route, base), { method, headers, body: body instanceof FormData ? body : body ? JSON.stringify(body) : undefined, signal: AbortSignal.timeout(120000), redirect: 'error' });
    if (!response.ok) throw new Error(`Evaluation API request failed (${response.status}) at ${route.split('?')[0]}.`);
    return response.json();
  };
  const started = Date.now();
  const form = new FormData();
  form.set('file', new Blob([pdf], { type: 'application/pdf' }), 'handwritten-avl.pdf');
  form.set('title', `AVL evaluation ${manifest.fixture_id}`.slice(0, 200));
  const uploaded = await request('/v1/documents', { method: 'POST', body: form, key: randomUUID() });
  let document = uploaded.document;
  if (!document?.id) throw new Error('Upload response is missing document identity.');
  for (let attempt = 0; document.status !== 'ready'; attempt++) {
    if (['failed', 'deleting'].includes(document.status)) throw new Error(`Document ended in ${document.status}.`);
    if (attempt >= maxPolls || Date.now() - started >= timeoutMs) throw new Error('Timed out waiting for real visual indexing.');
    await pause(pollMs);
    document = await request(`/v1/documents/${document.id}`);
  }
  const { items: pages } = await request(`/v1/documents/${document.id}/pages`);
  const pageMap = new Map(pages.map(p => [p.id, p]));
  if (pages.length !== document.page_count || pageMap.size !== pages.length ||
      pages.length < 1 || pages.length > 100 ||
      pages.some((page, index) => !page.id || page.document_id !== document.id || page.page_number !== index + 1))
    throw new Error('Incomplete canonical page mapping.');
  const originalSource = await request(`/v1/documents/${document.id}/content`);
  const originalSourceAuthorized = validSignedAsset(originalSource, ['application/pdf']);
  const originalPdfVerified = originalSourceAuthorized &&
    await verifyOriginalBytes(originalSource, pdf.length, manifest.sha256, fetchImpl);
  const conversation = await request('/v1/conversations', { method: 'POST', body: { title: 'Handwritten AVL evaluation', document_ids: [document.id] } });
  const results = [];
  const expectedMessages = new Map();
  for (const question of manifest.questions) {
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
    let validSources = true;
    for (const citation of citations) {
      const page = pageMap.get(citation.page_id);
      if (citation.document_id !== document.id || !page || page.page_number !== citation.page_number || !citation.index_version) {
        validSources = false;
        continue;
      }
      const asset = await request(`/v1/documents/${document.id}/pages/${citation.page_id}/image`);
      if (!validSignedAsset(asset, ['image/png', 'image/jpeg'])) validSources = false;
    }
    const relevant = citations.some(c => question.relevant_pages.includes(c.page_number));
    const automaticPass = validSources && (question.answerable
      ? answer.answer_status === 'grounded' && relevant
      : answer.answer_status === 'insufficient_evidence' && citations.length === 0);
    results.push({ question_id: question.id, answerable: question.answerable, expected_pages: question.relevant_pages, expected_concepts: question.expected_concepts,
      answer, source_membership_valid: validSources, cited_relevant_page: relevant, automatic_pass: automaticPass, latency_ms: Date.now() - turnStarted,
      human_explanation_review: 'pending', browser_page_navigation: 'pending' });
  }
  const history = await persistedMessages(request, conversation.id, expectedMessages.size);
  const historyVerified = !!history && [...expectedMessages].every(([id, message]) => isDeepStrictEqual(history.get(id), message));
  return { run_id: randomUUID(), completed_at: new Date().toISOString(), fixture_id: manifest.fixture_id, pdf_sha256: manifest.sha256,
    document_id: document.id, conversation_id: conversation.id, elapsed_ms: Date.now() - started,
    original_pdf_source_authorized: originalSourceAuthorized, original_pdf_bytes_verified: originalPdfVerified,
    persisted_history_verified: historyVerified,
    automatic_gate_pass: originalPdfVerified && historyVerified && results.every(r => r.automatic_pass), milestone_complete: false,
    limitations: ['Public responses expose cited pages, not raw retrieval ranks: no Recall@5 claim.', 'Human diagram explanation review and browser navigation still required.', 'Inspect AI index manifest separately for upstream/model/hardware provenance.'], results };
}

async function main() {
  const manifestPath = process.argv[2];
  if (!manifestPath) throw new Error('Usage: node evaluation/run.mjs .local/evaluation/manifest.json');
  const absolute = path.resolve(manifestPath);
  const manifest = validateManifest(JSON.parse(await readFile(absolute, 'utf8')));
  const pdfPath = path.resolve(path.dirname(absolute), manifest.pdf_path);
  if ((await stat(pdfPath)).size > 52428800) throw new Error('PDF exceeds upload limit.');
  const result = await runEvaluation({ apiUrl: process.env.PIXELRAG_EVAL_API_URL ?? 'http://localhost:8000', token: process.env.PIXELRAG_EVAL_USER_TOKEN, manifest, pdf: await readFile(pdfPath), timeoutMs: Number(process.env.PIXELRAG_EVAL_TIMEOUT_SECONDS ?? 7200) * 1000 });
  const outputDir = path.resolve('.local/evaluation/results');
  await mkdir(outputDir, { recursive: true });
  const output = path.join(outputDir, `${result.run_id}.json`);
  await writeFile(output, JSON.stringify(result, null, 2) + '\n');
  console.log(`Private evaluation report: ${output}`);
  console.log(`Automatic gate: ${result.automatic_gate_pass ? 'passed' : 'failed'}; human/browser gates pending.`);
  if (!result.automatic_gate_pass) process.exitCode = 1;
}
if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) main().catch(error => { console.error(error.message); process.exitCode = 1; });

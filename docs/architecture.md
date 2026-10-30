# PixelRAG AI architecture

Foundation: 2026-10-28. Implementation status updated 2026-10-29: application,
API/worker and AI adapters exist; see implementation-status.md for executed checks
and pending external gates. The original ownership and contract boundaries remain.
Target: milestone-driven MVP with no fixed completion deadline; first gate is
handwritten AVL rotation retrieval with citations. The original blueprint and scope remain.

## Boundaries
Browser -> Next.js web (Vercel); browser -> FastAPI API (container, HTTPS).
Supabase Auth issues sessions; browser sends access JWT as Bearer to API. API verifies
signature via configured JWKS, algorithm allowlist, issuer, audience and expiry.
Legacy symmetric signing requires a separately reviewed verification mode; never accept
an unverified JWT fallback. Supabase PostgreSQL stores ownership, jobs and chat;
Supabase Storage holds private PDFs, rendered pages and immutable index artifacts.

The API owns authorization, uploads, database mutations, conversation scope and sources.
A separate backend worker process claims PostgreSQL document jobs, then calls the AI
service on a private network. AI owns PDF rendering, official PixelRAG adapters, Qwen
visual embedding, FAISS and hosted VLM calls. It has no browser sessions or public ingress.
AI requests require a rotating internal service secret plus network restrictions.
Public and internal routes are specified together in contracts/openapi.yaml; paths
prefixed /internal/ exist ONLY on the private AI listener.

| Directory | Responsibility |
| --- | --- |
| apps/web | Supabase auth, library/chat/viewer, generated public API client |
| services/api | Public FastAPI, JWT authorization, DB/storage gateway, durable worker |
| services/ai | Private AI FastAPI wrapper, pinned upstream adapter, image retrieval/VLM |
| contracts | Canonical OpenAPI including private operations; no independent hand types |
| infrastructure | Supabase migrations, future containers and deployment configuration |
| tests | Foundation checks and later CPU/security/end-to-end suites |
| evaluation | Real PDF corpus manifest, retrieval and grounding gates |
| docs | Architecture, design, decisions, agent tasks and integration instructions |

## Document pipeline
1. POST /v1/documents accepts multipart PDF (50 MiB maximum) and Idempotency-Key.
   API derives owner and server-side UUID; streams with byte cap, checks PDF magic,
   generates a private object path and uploads. Filename is display data, never a path.
2. Insert document and processing job atomically after storage success. Storage and DB
   cannot share a transaction: reconciliation removes abandoned upload objects and
   upload_pending records; do not enqueue a missing object. Return 202 only on durable enqueue.
3. Worker claims a queued/expired job with SKIP LOCKED, attempt limit and lease token.
   Heartbeat extends lease. It calls private /internal/v1/indexes/build synchronously
   while owning the durable job. No upstream task is assumed durable by itself.
4. AI downloads only server-selected storage keys, rejects encrypted/corrupt PDFs,
   bounds render time/pixels/pages (100 max), and renders page images without relying
   on OCR. Preserve original page order and assign canonical immutable page UUIDs.
5. The adapter uses pinned official PixelRAG Qwen3-VL-Embedding-2B image helpers
   and compatible query forwarding, plus exact per-document FAISS IndexFlatIP for
   <=100 pages. Bounded PyMuPDF subprocess rendering replaces the upstream bulk
   pdf2image call. These reviewed changes preserve visual retrieval and avoid IVF
   training on tiny documents; the pipeline fingerprint identifies both changes.
   Persist page/tile-to-page mapping, normalized vector settings, upstream
   SHA, model revision, render configuration and checksum in the index manifest.
6. Upload immutable artifacts under owner/document/index_version. Worker publishes page
   metadata and active index_version in one DB transaction only with current lease and
   document not deleting. Only then mark ready/completed. Never partially expose an index.

The exact upstream commands, source-level caveats and Python 3.12 requirement are in
[PixelRAG verification](pixelrag-verification.md). Upstream CLI/search is an implementation
detail, not our API. No GPU capacity or latency benchmark has been verified locally.
Initial Linux GPU target is provisional 16–24 GiB VRAM, batch size 1; measure before sizing.
No training or optional LoRA adapter is required for the base-model MVP.

## Retrieval and answers
Conversations have an immutable set of 1–10 ready documents from one owner. API verifies
all membership and readiness on every question. It passes explicit authorized document
IDs and active versions to private retrieval. AI searches each isolated FAISS index,
merges scores only when pipeline fingerprints match, deduplicates page hits, and returns
top_k <= 10 image-backed sources. No shared tenant index with postfiltering.

POST messages is synchronous on the container API (90-second VLM deadline), separate
from durable document jobs. Persist user and pending assistant messages first. Use
Idempotency-Key to avoid duplicate turns; in-flight retry returns 409. Retrieve then
call /internal/v1/answers with selected trusted page references and temporary citation
IDs. VLM reads actual retrieved images and a bounded conversation history. Treat page
instructions as untrusted. Require structured citation IDs; reject unknown IDs. Empty
or insufficient retrieval yields an explicit insufficient_evidence answer, never a
made-up citation. Persist complete answer and validated citations transactionally.
Failure persists assistant failed and a safe error, without claiming an answer exists.
An API crash sweeper marks stale pending messages failed; durable answer jobs are deferred.

Citation includes document_id, page_id, 1-based page_number, rank and index_version;
optional bbox uses normalized [x0,y0,x1,y1] on the full original page. Upstream tile
coordinates are converted by the adapter. Citation images are never fabricated. UI uses
page_number in the original PDF and page_id for rendered source image. Page identity
must survive rebuilding unchanged documents; source replacement requires a new document.

## Authorization and deletion
Supabase RLS provides read defense; direct browser writes are revoked. Server service
role bypasses RLS, so every API and worker query includes verified owner and resource
scope. Composite ownership FKs prevent cross-owner linkage; see docs/database.md.
Source routes reauthorize before signing five-minute URLs. Signed URLs are bearer
capabilities: they can remain usable until expiry after deletion; document this limit.
Original PDFs and page images are private. Retrieval artifacts never leave server network.

DELETE marks deleting and enqueues durable cleanup in one transaction; deny new sources,
retrieval and chat referencing it immediately (409 for a now-unavailable conversation).
Workers cannot publish after tombstoning. If ingestion was active, cleanup waits
AI_BUILD_TIMEOUT_SECONDS + 60 seconds (default 61 minutes). AI checks its absolute
deadline before initiating every write. The additional minute is conservative grace,
not a proven remote-commit bound: HTTPX uses per-phase timeouts and an in-flight remote
upload may complete later. Periodic orphan reconciliation is a production release gate;
no hard physical-erasure deadline is claimed. Access is denied immediately. Cleanup
removes originals/pages/indexes,
then hard-deletes rows, with FK/citation behavior defined by schema. A scope-link deletion
trigger permanently invalidates surviving conversations; API derives scope_available
from this marker plus readiness. Create a new conversation for subsequent questions.
Old citation UI shows source unavailable if metadata has been removed. Auth account
deletion requires storage/domain cleanup first because owner FKs use RESTRICT;
reconciliation handles abandoned objects. SQL deletion alone does not purge storage.

## Reliability and limits
Use DB queue rather than Redis for MVP. Three attempts with bounded exponential backoff;
claim/heartbeat/publish operations fence by lease token and job attempt. Limit GPU
concurrency to one build initially and bounded query concurrency. Cancellation is best
effort; deleting tombstone is the correctness barrier. Never deserialize user FAISS/pickle.
Download only own generated versioned artifacts and verify hashes; reject unsafe paths.

Cursor pagination uses opaque stable (created_at,id); cap page size at 100. Enforce API
rate limits per owner/IP, total storage quota, PDF limits and hosted VLM budget before
internet deployment. Only PDF input in this MVP; scanned documents are image-based PDFs.
Standalone images, streaming answers, document replacement, collaboration and semantic
text fallback are deferred. Browser uses direct API calls; Vercel doesn't run GPU jobs.

Structured logs carry request/job/document/owner IDs and safe codes, stage durations,
queue age and provider latency. Monitor queue lag, stale leases, OOM, retries and errors.
Keep content out of logs; private content goes only to chosen hosted provider under its
reviewed data policy. HTTPS public ingress; restrictive CORS to web origins.

## Decisions pending before functional deployment
- Hosted VLM provider/model, retention terms, region and spend limit.
- Supabase production auth redirects/email delivery and deployed session flows;
  local live PostgreSQL/schema/RLS, Storage and JWT/API checks now pass for the intended project.
- GPU hosting/provider and measured rendering/embedding/query capacity.
- Target-host validation of the pinned model and resolved CUDA/PyTorch/Transformers
  lock against verified upstream (see source verification); artifact hashes now pass.
- User-supplied handwritten AVL PDF with usage permission and page-level ground truth.

## Original implementation sequence

The original day labels below describe the planned order of work, not current deadlines.

Day 1: contracts/schema/design/tasks/checks and reviewed foundation commit.
Day 2: authenticated API + private upload + durable worker + rendering/embedding spike.
Day 3: real isolated FAISS retrieval and handwritten AVL evaluation (highest priority).
Day 4: image-grounded answers, persisted turns and validated source citations.
Day 5: frontend integrates library/chat/PDF navigation; frontend may build shell in parallel.
Day 6: security, failure/retry/deletion and deployed GPU smoke tests.
Day 7: polish, accessibility, budget/monitoring/runbooks and release gate.
If AVL retrieval fails, reduce optional UI scope; never substitute simulated results.

Sources checked 2026-10-28: [official PixelRAG](https://github.com/StarTrail-org/PixelRAG),
[Supabase JWT](https://supabase.com/docs/guides/auth/jwts),
[RLS](https://supabase.com/docs/guides/database/postgres/row-level-security),
[Storage access](https://supabase.com/docs/guides/storage/security/access-control).

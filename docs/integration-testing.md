# Integration and testing strategy

## Foundation checks
Run `npm ci` then `npm run validate` from the root. The root npm lock pins validation
tooling; web and Python services have separate committed locks. Contract
lint checks syntax/references. Node tests exercise canonical security and schema
expectations plus executable SQL in an embedded PostgreSQL harness. The harness
stubs Supabase auth/storage schemas and roles; SQL behavior is real PostgreSQL,
but no real user sessions, Storage HTTP or signing service is involved.

`npm run test:runtime` additionally starts a loopback-only PGlite wire bridge and
runs Python asyncpg against actual repository/worker code and all numbered migrations. It
checks upload/enqueue, manifest publication, persisted turns/citations, key replay,
source isolation, deletion, lost leases, bounded retry/backoff and explicit retry.
Auth/storage/AI are named test doubles. The bridge serializes one connection and
does not prove concurrent PostgreSQL lock behavior; its Terminate handshake needs
test-only immediate pool termination. The API CI job also runs the native race
suite on a disposable PostgreSQL server. Hosted Supabase validation remains a
release gate. The API test virtualenv must be installed first.

With both locked Python test environments installed, set
`PIXELRAG_RUNTIME_REAL_AI=1` before running `npm run test:runtime`. This also starts
a disposable loopback AI process and exercises private service authentication, PDF
rasterization, FAISS publication and reload after restarting AI, and a persistent
citation on original page two. The test uses fixture authentication, object
storage, embeddings and hosted generation. It also checks that another user
cannot get the original PDF or cited image. CI enables this test.

`npm run test:evaluation` tests evaluator behavior with mock transport only.
`npm run test:live` is opt-in and fails when real test configuration is absent;
it is never silently counted as passed. Its actual two-user probes are separate
from schema policy tests. See tests/integration/README.md for variables.

Record commands, outcomes and scope in integration reports. A green foundation CI
is not an application release. No feature claims before implementation and tests.
No GPU/provider/production secrets in ordinary CI. CI must fail on real failures;
do not use `continue-on-error` or mark pending external checks passed.

## Incremental integration
1. Integrator freezes baseline contract and ownership, commits foundation, then assigns
   independent workstream tasks. Use disjoint shared files or worktrees, never both
   agents changing the same path. Contract changes land before dependent implementation.
2. Backend/AI first integrate one document with real page images and embeddings.
   Generate TypeScript client types and backend schema parity tests from the same spec.
3. Commit small vertical slices: auth/private upload, durable index job, scoped retrieval,
   grounded answers/citations, then frontend navigation. Pull the new baseline into
   worktrees before the next slice; resolve conflicts at the integrator.
4. Each slice includes positive/failure/ownership tests and a recorded smoke result.
   Only the frontend agent writes UI, following docs/design-system.md.

## Test layers when services are implemented
| Layer | Required evidence |
| --- | --- |
| Contract | Public FastAPI OpenAPI parity, generated TypeScript compilation, error envelopes, limits, internal paths absent from public listener |
| API unit | JWT signature/issuer/audience/expiry/algorithm rejection, owner predicates, request hashing/idempotent replay, source membership, structured errors |
| Real Supabase integration | Two actual users plus anon; A cannot list/read/delete/query/sign B; RLS direct mutation denials; private storage guarded even with permissive policy; signed expiry |
| Durable jobs | Atomic document/enqueue rollback, concurrent claim, lost lease/heartbeat, crash and reclaim, attempt cap/backoff, stale publication, duplicate retry, delete during render/build/publish |
| AI CPU | Bounded PDF rendering, invalid/encrypted PDF/limits, full source-page mapping, traversal rejection, manifest coverage and checksums; mocks only for failures |
| AI GPU | Real Qwen image/query embeddings, finite normalized vectors, matching fingerprint, immutable FAISS round trip, only selected document indexes searched |
| Answer grounding | Only retrieved images sent; empty evidence abstains; unknown citations rejected; diagram answer manually checked; failure persisted; no invented confidence |
| Frontend | Auth/session change cache reset, upload states, accessible responsive panes, precise original page navigation, signed URL refresh, failed turn handling |
| End-to-end | Actual handwritten AVL PDF through uploaded PDF, ready index, relevant rotation page, image-grounded answer, clickable citation and correct displayed original |
| Deployed smoke | Web auth redirect/CORS, private AI inaccessible, non-root containers/readiness, restart recovery, queue monitoring, provider cost cap and secret scan |

Keep fixtures independent of production; mocks may validate behavior, never retrieval
quality. GPU tests are an explicit separately provisioned gate. If the private corpus
or credentials/hardware are unavailable, record pending, do not fabricate a pass.

## AVL evidence gate
Obtain a usage-permitted handwritten PDF and annotate its hash, rotation types and
1-based expected page numbers before retrieval. Include LL/RR/LR/RL diagram questions,
at least one text-only distractor and an unsupported question. Use evaluation protocol
for thresholds and evidence. Do not tune queries on reported holdout results silently.
Capture index/model/upstream fingerprint, actual top-k IDs/scores, expected pages,
answer/citation IDs and UI navigation proof. Record provider model and costs privately.

## Deployment and operations
Frontend builds/deploys independently to Vercel after consumer tests. API and worker
share backend code but run separate container processes. GPU AI stays private with
persistent/cache volumes; durable objects live in Supabase, not just the GPU disk.
No embedding on Vercel. CI build locks are separate for web, API and AI; keep CUDA
dependencies out of ordinary CPU validation images. Run migrations as a reviewed
deployment step, not as arbitrary application startup side effects.

Before release verify secrets not in browser build/logs, restrictive storage and
ownership, byte/page/render limits, provider budgets and rate limits. Monitor queue
lag/age, retries, failed jobs, OOM, empty retrieval rate, provider errors/latency and
source signing failures. Test DB/object backup and restoration. Reconcile abandoned
objects, expired leases, stale pending messages and deletion jobs on a schedule.

## Current limits
UI, API, durable worker, private AI adapters, CPU locks, container definitions and
CI configuration are implemented. Live Supabase schema/RLS, real JWT/API access and
private Storage security probes now pass; temporary users/objects were cleaned up
and SQL authorization fixtures were rolled back. These checks did not process a PDF.
Real Qwen embeddings and 20-page LL retrieval now have user-executed free T4 evidence
with locally verified private reports; see [results](../evaluation/colab-results.md).
Production GPU ingestion, hosted VLM, multi-connection job races, Docker image builds and
deployed smoke checks remain unverified. CPU image builds were attempted after starting Docker Desktop, but failed
on its internal storage I/O/read-only filesystem; a disposable PostgreSQL image pull
failed too. The first real handwritten AVL milestone remains pending. See
implementation-status.md for the recorded local evidence.

The root suite now also exercises the credential-safe environment inspector and the
read-only deployment SQL verifier, including rejection of public buckets and browser
write grants. `npm run check:environment` is an offline configuration check and exits
1 on missing/invalid values. It is not part of the passing live acceptance evidence.
Web CI includes ESLint alongside type checks, tests, fixture browser checks and build.
Use the [deployment runbook](deployment.md) for actual migration/hosting steps.

# Integration checks

`npm run test:foundation` executes `schema.test.mjs` using in-memory PGlite PostgreSQL.
The test bootstrap supplies minimal Supabase roles, auth.uid/auth.users and storage
tables. It executes the actual migration and exercises constraints, permissions and RLS.
It does not implement Supabase Auth JWT validation or Storage's HTTP/signed URL behavior.
No private PDF, model download, provider secret, Docker daemon or GPU is needed.

Install the API test virtualenv, then run `npm run test:runtime` at root for actual
asyncpg calls into API/repository/worker SQL through a loopback PGlite socket. This
executes upload -> ready -> chat/citation -> deletion with named mock auth/storage/AI,
plus stale-lease/retry behavior. All numbered migrations run in order. Single serialized
connection reused by all cases and test-only pool termination are wire-emulation limitations;
real multi-connection lock/restart behavior needs real PostgreSQL integration.

## Opt-in real private PDF upload/failure probe

The runtime harness can additionally upload actual permitted PDF bytes through the
ASGI API and real repository/queue SQL, checking the stored hash/size/owner path,
missing-session/foreign-owner denials, durable job claiming, unavailable-AI backoff,
absence of published pages/indexes, and cleanup. Its Auth and Storage boundaries remain
explicit test doubles; the AI boundary only fails and never produces embeddings or
answers. This is CPU ingestion/failure evidence, not live Supabase, GPU or VLM evidence.

Set both values in the invoking process, using the exact SHA from already-verified
private evaluation evidence. Do not put private content or credentials in commands:

```powershell
$env:PIXELRAG_RUNTIME_REAL_PDF='A:\PixelRAG-AI.local\evaluation\colab\advanced-trees.pdf'
$env:PIXELRAG_RUNTIME_REAL_PDF_SHA256=(Get-Content .local/evaluation/colab/retrieval.json -Raw | ConvertFrom-Json).pdf.sha256
npm.cmd run test:runtime
```

Neither value is a credential. The source file is read-only; PDF bytes stay in the
local test process/temporary upload spool and in-memory Storage double. Tests compare
hashes/lengths rather than printing byte assertions. No PDF or report is committed.
Without these variables the additional probe is explicitly skipped. Partial, invalid,
missing-file or mismatched-hash opt-in configuration fails instead of silently skipping.
Remove the variables from the invoking process after the controlled run.

`deployment.test.mjs` checks private ingress, privilege/resource configuration and
locked builds. Compose syntax can be checked without a running Docker daemon.

## Disposable native PostgreSQL concurrency suite

Point `PIXELRAG_TEST_PG_BIN` to a trusted local PostgreSQL binary directory
containing `postgres`, `pg_ctl` and `initdb`. On Windows the following uses the
reviewed 17.12 test binaries if available in the ignored A: cache.

```powershell
. .\scripts\dev-environment.ps1
$env:PIXELRAG_TEST_PG_BIN = (Resolve-Path .local/validation/postgres-17.12/dist/bin).Path
services/api/.venv/Scripts/python.exe -m pytest -q --asyncio-mode=auto -o asyncio_default_fixture_loop_scope=function tests/integration --ignore=tests/integration/test_runtime.py
```

The suite initializes its own disposable loopback cluster with SCRAM and a
random role/password, applies the numbered migrations over test Supabase schemas and
stops its own server. All data is synthetic. Omitting the binary setting skips
the native tests. Separate sessions exercise skip-locked claims, reclaim and
backoff, heartbeat expiry during a document lock wait, deletion racing
publication, simultaneous same-key reservations, immutable index retention and
frozen-account admission. The API CI job requires the runner's PostgreSQL server
binaries and uses the same isolated test fixture. PGlite covers the application
workflow on one serialized connection.

## Opt-in live security checks

`npm run test:live` requires an existing ready document/page owned by test user A,
an unrelated test user B, and these process environment variables:

- PIXELRAG_TEST_API_URL
- PIXELRAG_TEST_TOKEN_A, PIXELRAG_TEST_TOKEN_B (actual short-lived user access tokens)
- PIXELRAG_TEST_DOCUMENT_A, PIXELRAG_TEST_PAGE_A (actual UUIDs)
- PIXELRAG_TEST_SUPABASE_URL, PIXELRAG_TEST_SUPABASE_PUBLISHABLE_KEY

Use disposable test accounts/project. The suite attempts a direct title update that
must be denied; if grants are wrong it can change that test document. It probes
owner/foreign/anonymous reads, signing membership, internal routes and direct storage
listing/DB writes. Missing configuration fails rather than silently skipping. Tokens
and signed responses must not be committed or printed. These probes have not run here.
Signed-expiry, forged-JWT live probes and concurrent job races remain additional gates.

Later tests must run on a disposable real Supabase project plus API/worker/AI containers:

1. Owner A cannot list/read/mutate B documents, pages, jobs, conversations, messages,
   citations or original/image signed URLs, including guessed UUIDs and mixed scopes.
2. Reject missing/expired/wrong issuer/audience/algorithm JWTs, owner spoofing, malicious
   filename/path, oversized/corrupt/encrypted PDFs and provider/renderer prompt injection.
3. Verify upload transaction recovery, duplicate idempotency, lease expiry, bounded retry,
   stale worker publication, crashes, deleting while processing and object reconciliation.
4. Confirm private buckets and direct client storage writes/read listing are denied;
   signing requires ownership, URLs expire, and internal upstream endpoints are unreachable.
5. Run evaluation/README.md with a real handwritten AVL PDF and actual embeddings/VLM;
   use Playwright to click citations and assert the original PDF's one-based page number.
6. Verify container GPU startup, limits, monitoring, credentials absent from web bundle,
   CORS, rate/quota limits, and logs free of content/signed URLs/secrets.

Mocks may test error handling, but passing mock tests never counts as retrieval evidence.

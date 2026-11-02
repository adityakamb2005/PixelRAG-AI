# Public API and durable worker

This directory implements the Python 3.12 FastAPI public application and durable
PostgreSQL worker. Runtime requires configured Supabase/PostgreSQL and private AI;
there is no synthetic fallback. Apply both migrations in order before startup.
The canonical public and internal wire schemas live in `contracts/openapi.yaml`.

```powershell
uv sync --locked --extra test
uv run --locked --env-file ../../.env uvicorn pixelrag_api.main:app --host 127.0.0.1 --port 8000 --no-access-log
# Separate terminal/container with the same configured environment:
uv run --locked --env-file ../../.env python -m pixelrag_api.worker
uv run pytest -q
```

These commands run from `services/api` and load the ignored root environment.
Complete database/server-key configuration before startup; start the worker only
after the real private AI service is provisioned to avoid exhausting queued retries.
See [local setup](../../docs/local-setup.md) for commands from the repository root.

Serialize database rows through explicit response models: `citations.label` maps
to public `rank`, empty pending/failed message text maps to null, and every message
includes nullable `answer_status`. Completed assistants use `grounded` or
`insufficient_evidence`; other messages use null. Derive conversation
`scope_available` from readiness and the permanent scope invalidation timestamp.
Removing a document invalidates old scope, so reject new messages for that
conversation and require a newly selected scope in a new conversation.

Implemented modules: `main` (public routes), `models`, `config`, `auth` (JWKS),
`repository` (owner-scoped transactions), `gateways` (Storage/AI), and `worker`
(SKIP LOCKED claims, heartbeat/fencing, retries, manifest checks/publication,
deletion and recovery). Supabase Auth owns registration/login. Verify JWT signature, allowed
algorithm, issuer, audience and expiry against the project's current signing keys;
derive owner ID from `sub`, never a client-provided owner ID.

Use `SUPABASE_SECRET_KEY` for a current server-only `sb_secret_...` key. The legacy
`SUPABASE_SERVICE_ROLE_KEY` environment name remains supported; if both are set,
`SUPABASE_SECRET_KEY` takes precedence. New opaque keys travel only in `apikey`;
legacy service-role JWTs retain their bearer header. Publishable keys are rejected
as server storage credentials. These API keys do not provide SQL migration access.
`CORS_ORIGINS` is read from the same validated startup settings as the API, including
the local `.env`; use an explicit comma-separated list of browser origins.

Percent-encode reserved characters in the database password when putting it in
`DATABASE_URL` (for example `@` becomes `%40`). An extra unescaped `@` is rejected
at configuration time, without exposing the connection string. A live integration
check found this could otherwise appear as an unrelated DNS failure in asyncpg.
Database connection/resource failures and pooler circuit breakers return a redacted,
retryable 503 with `Retry-After` and normal CORS headers. SQL defects remain 500;
database exception messages and credentials are never returned to clients.

All mutating operations run on the container API with server-only credentials.
Supabase service-role requests bypass RLS, so every read/write query must explicitly
filter the verified owner and IDs. Unknown and foreign-owned IDs return the same
404 response. Private AI HTTP endpoints require a distinct internal bearer secret
and network isolation; browser Supabase tokens cannot call them.

The upload route streams a PDF (maximum 50 MiB) to a server-generated private
storage path, verifies MIME/header/hash, then atomically persists the document and
job. No signed browser uploads are included in this first contract. Storage cannot
participate in a PostgreSQL transaction: compensate failed database commits and
sweep orphan objects. Never enqueue an incomplete upload. Rendering enforces the
100-page limit in an isolated worker with resource/time limits.

The upload body cap uses validated startup configuration before multipart parsing,
including chunked bodies. Oversized responses retain CORS error headers. Durable
upload publication locks and rechecks its original reservation: a request delayed
past stale-upload reconciliation cannot recreate a document pointing to a purged PDF.

Upload and message requests require UUID `Idempotency-Key`; the database reserves
the key and canonical request digest before expensive work. Same completed key and
digest returns original IDs/result; different digest or an active attempt returns
409. Message processing persists user + pending assistant rows before invoking
retrieval/generation, and terminally marks the assistant failed on timeout/error.
Reconcile abandoned pending rows after API restarts. The API owns the 90-second
generation deadline; it must run on container infrastructure, not a Vercel function.

Use a PostgreSQL transaction/connection for multi-step writes, not independent
PostgREST calls. Service-only `enqueue_document` demonstrates an atomic state/job
transition. Claim, heartbeat, publication, retry, deletion, quota and idempotency
transactions are implemented; see `docs/database.md` for fencing rules.
The same durable queue handles job kinds `ingest` and `delete`; deletion first
fences active ingestion and queues cleanup atomically. Cleanup never changes a
document from deleting back to ready.

Deletion immediately denies new sources. If an ingest build was recently attempted, cleanup
is delayed `AI_BUILD_TIMEOUT_SECONDS + 60` (default 61 minutes), and the AI must share
the configured deadline for initiating artifact writes. This includes requeued or
failed attempts: a transport failure does not prove remote inference stopped.
Repeated DELETE preserves an active cleanup job's lease and grace; after terminal
cleanup failure it can enqueue a fresh capped cleanup job. In-flight remote uploads can
finish after the grace period; repeated orphan reconciliation is still required before
claiming complete physical erasure. Cleanup exhaustion retains a deleting tombstone
until explicit retry or operator reconciliation. Prior signed URLs can remain usable until expiry.
Sources are signed under a database read lock and use `Cache-Control: no-store`.
Immediately before signing, stored object keys must equal the canonical owned
`owner/document/original.pdf` or `owner/document/page_uuid.png` path. An owned row
cannot authorize an inconsistent cross-owner or unrelated object key. Nested cleanup
deletes at most 1,000 scoped keys per Storage request and relists offset zero; failed
batches can resume without skipping remaining objects or changing tenant scope.
Unchanged listings after deletion fail safely for a later durable retry, rather than
looping indefinitely while a stale or inconsistent Storage response makes no progress.
The worker uses conservative stages: rendering while the synchronous AI build runs,
then indexing while completed artifacts are verified. It does not invent progress.
Worker logs include safe stage, duration and job ID, never parser/provider exceptions.

JSON responses from AI and Storage are bounded while streaming (4 MiB; signing
responses 64 KiB), as are JWKS responses (128 KiB), with total request deadlines.
These calls request identity encoding and reject unexpected compression before
decoding, ambiguous JSON keys/nonfinite constants, and redirects. Artifact hashes
are checked using bounded streams. These offline-validated safeguards still need
target-host transport verification. The owner limiter retains at most 10,000 active
owner windows; shared ingress/IP limits remain required for public deployment.

Tests exercise real RSA signatures/claim rejection and mocked HTTP/AI/storage
boundaries; the root asyncpg/PostgreSQL harness exercises actual repository/worker
SQL with stub Supabase schemas. These are separate from live Supabase/GPU/AVL gates.
Before internet deployment configure shared ingress/IP limits and VLM spend controls;
the in-process owner limiter is a single-replica safeguard. Run one ingestion worker
initially. Auth account deletion requires domain/storage cleanup before auth deletion.

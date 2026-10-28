# Public API and durable worker

This directory implements the Python 3.12 FastAPI public application and durable
PostgreSQL worker. Runtime requires configured Supabase/PostgreSQL and private AI;
there is no synthetic fallback. Apply both migrations in order before startup.
The canonical public and internal wire schemas live in `contracts/openapi.yaml`.

```powershell
uv sync --locked --extra test
uv run uvicorn pixelrag_api.main:app --host 0.0.0.0 --port 8000
# Separate terminal/container with the same configured environment:
uv run python -m pixelrag_api.worker
uv run pytest -q
```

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

Deletion immediately denies new sources. If an ingest build was active, cleanup
is delayed `AI_BUILD_TIMEOUT_SECONDS + 60` (default 61 minutes), and the AI must share
the configured deadline for initiating artifact writes. In-flight remote uploads can
finish after the grace period; repeated orphan reconciliation is still required before
claiming complete physical erasure. Cleanup exhaustion retains a deleting tombstone
for operator reconciliation. Prior signed URLs can remain usable until expiry.
Sources are signed under a database read lock and use `Cache-Control: no-store`.
The worker uses conservative stages: rendering while the synchronous AI build runs,
then indexing while completed artifacts are verified. It does not invent progress.

Tests exercise real RSA signatures/claim rejection and mocked HTTP/AI/storage
boundaries; the root asyncpg/PostgreSQL harness exercises actual repository/worker
SQL with stub Supabase schemas. These are separate from live Supabase/GPU/AVL gates.
Before internet deployment configure shared ingress/IP limits and VLM spend controls;
the in-process owner limiter is a single-replica safeguard. Run one ingestion worker
initially. Auth account deletion requires domain/storage cleanup before auth deletion.

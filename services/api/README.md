# API boundary

This directory owns the FastAPI application and durable PostgreSQL worker. Day 1
provides the database foundation; HTTP endpoints and the worker are not implemented.
The canonical public and internal wire schemas live in `contracts/openapi.yaml`.

Serialize database rows through explicit response models: `citations.label` maps
to public `rank`, empty pending/failed message text maps to null, and every message
includes nullable `answer_status`. Completed assistants use `grounded` or
`insufficient_evidence`; other messages use null. Derive conversation
`scope_available` from readiness and the permanent scope invalidation timestamp.
Removing a document invalidates old scope, so reject new messages for that
conversation and require a newly selected scope in a new conversation.

Planned modules: `auth`, `documents`, `conversations`, `messages`, `jobs`, `storage`,
`ai_client`, `settings`. Keep routes thin; domain services own authorization and
transactions. Supabase Auth owns registration/login. Verify JWT signature, allowed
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
transition. Claim, heartbeat, publish, retry, deletion and idempotency transaction
code remain Day 2 work; see `docs/database.md` for required fencing rules.
The same durable queue handles job kinds `ingest` and `delete`; deletion first
fences active ingestion and queues cleanup atomically. Cleanup never changes a
document from deleting back to ready.

Before implementation, generate or validate FastAPI models against the canonical
OpenAPI document; do not create a competing schema. Tests must cover two users,
expired tokens, upload limits, transaction rollback, duplicate requests, stale
worker leases, signed-URL refresh and sources from deleted documents.

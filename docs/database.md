# Database foundation

`infrastructure/migrations/0001_initial.sql` targets a fresh Supabase PostgreSQL
project with existing `auth.users`, `auth.uid()`, `storage.buckets`, `storage.objects`
and the `anon`, `authenticated`, `service_role` roles. It runs in one transaction.
It is an initial migration, not an idempotent production upgrade. Apply once using
the migration owner; do not paste into a project with colliding table/bucket names.

## Entity relationships

| Table | Purpose and invariants |
| --- | --- |
| `documents` | One immutable PDF per UUID, verified hash/size, owner, private path, lifecycle and published index version. |
| `document_pages` | Immutable rendered source page; unique document + 1-based page number; page ID, image hash and dimensions. |
| `processing_jobs` | Durable `ingest`/`delete` queue; at most one active job per document; attempts, availability, lease token/expiry. |
| `conversations` | Owner, title and `scope_invalidated_at`; scope selected once at creation. |
| `conversation_documents` | Fixed document scope; composite foreign keys prohibit foreign-owner documents. |
| `messages` | User or assistant content; assistant pending/completed/failed states, answer status and safe generation metadata. |
| `citations` | Assistant-only message source; page, owner, conversation scope, retrieval score, index version and numeric label. |
| `idempotency_requests` | Internal UUID key + canonical request digest reservation and durable safe response IDs. |

All user relationships carry `owner_id`. Composite foreign keys enforce equal
owners across document/page/job and conversation/message/citation references. A
citation cannot reference a user message or a document outside its conversation.
UUID IDs are stable; page numbers start at 1. Source page rows reject all updates;
uploading changed content creates a new document. A retry may reuse exact existing
page rows after checking image hashes, but must not delete pages cited by messages.
Reindexing publishes a fresh index version without changing page identity.

The API must enforce a transactionally fixed scope of 1–10 ready, owned documents
when creating a conversation. There is no endpoint to change scope. Scope count,
document readiness and state transitions beyond enqueue are service-layer
invariants; the migration does not claim to enforce them with triggers. Citation
page number is read from the referenced page, never copied from VLM output.

Removing any scope link, including a cascade from document deletion, triggers
`scope_invalidated_at` on the surviving conversation. The API must reject new
messages for invalidated conversations even when the remaining documents are
ready. This timestamp must never be cleared to silently change an existing scope;
create a new conversation instead.

## Wire serialization

`contracts/openapi.yaml` is canonical; table rows are not returned unfiltered.
Document and conversation titles have a 200-character limit. Document `filename`
maps to the public filename; IDs, title, lifecycle, count and timestamps retain
their meaning. `page_id` is the immutable `document_pages.id`; `page_number` is
read from that page row and remains 1-based. API `Job.kind` is the queue `kind`,
either `ingest` or `delete`. Derive conversation `scope_available` from a null
`scope_invalidated_at`, a nonempty fixed scope and every scoped document being
ready; any invalidation permanently makes it false.

For messages, serialize empty pending/failed database `content = ''` as public
`content: null`; completed content is nonempty. Always emit `answer_status`: user,
pending and failed messages use null; completed assistants use `grounded` or
`insufficient_evidence`. The service must set this value only after validating the
model result and citations, and leave it null before successful completion. Safe
database `error_code` maps to the contract's error code/error object fields with
user-safe text supplied by the API, never raw provider exceptions. Citation
`label` maps to public `rank` (1–10), and its page/document IDs and index version
come from retrieval metadata. Optional bounding boxes are omitted in the initial
MVP because this schema does not persist or validate them. Storage paths, worker
leases, model metadata and other internal columns are not public response fields.

## Access model

Authenticated users have SELECT-only access to their own ordinary application rows
via RLS. Anonymous users have no table grants. No browser role can mutate tables,
invoke the enqueue function, or read idempotency data. The trusted API uses the
service role, which bypasses RLS: verified JWT `sub` and explicit owner predicates
are mandatory in every domain operation. Provider metadata must contain safe model,
latency and token fields only because owners can read their own message rows.

All three buckets are private: `documents`, `page-images`, `retrieval-artifacts`.
A restrictive storage policy denies direct anon/authenticated operations on these
buckets, even if an unrelated permissive policy is installed. API/worker access
uses server-only credentials through the Storage API. Do not mutate storage object
metadata directly using SQL. Browser downloads use API-issued short-lived signed
URLs (at most five minutes), following an ownership/readiness check. Signed URLs
are bearer capabilities: possession grants access until expiry; deleting a user
session does not revoke an already-issued URL. Never cache them in messages/logs.

Paths are generated by services, never accepted as client input:

- PDF: `documents/{owner_id}/{document_id}/original.pdf` (bucket shown separately).
- PNG: `page-images/{owner_id}/{document_id}/{page_id}.png`.
- Index: `retrieval-artifacts/{owner_id}/{document_id}/{index_version}/...`.

The documents/page tables store only the portion following the bucket. Index
manifests must record page-ID mapping, vector count/dimension, normalized similarity
semantics, model and upstream revision, preprocessing/config fingerprint, source
hash and checksums. No global shared FAISS index is used in the MVP.

## Ingestion transaction and worker protocol

1. Reserve `(owner_id, operation, Idempotency-Key)` using a unique constraint in a
   short transaction. Hash normalized route parameters/title and actual PDF bytes;
   for messages hash conversation ID, question and generation options. Cross-route
   reuse is distinguished by `operation`; different body with same operation/key is
   409. Active duplicates are 409. Completed duplicates replay safe persisted data.
2. Stream/validate/store PDF outside the transaction. On failure, record the safe
   failed result and clean its temporary object. Before committing, verify stored
   size/hash; sniff the PDF header and enforce 50 MiB. Renderer rejects malformed,
   encrypted or over-100-page PDFs. File names never become filesystem paths.
3. In one database transaction insert `documents` and call service-only
   `enqueue_document`, then complete the idempotency response with document/job IDs.
   The SQL function locks and owner-checks the document, inserts a job and changes
   its status together. RPC alone does not cover a separate document insert.
4. Worker claim implementation must use `FOR UPDATE SKIP LOCKED`, claim only queued
   jobs with `available_at <= now()`, atomically increment attempt, assign a fresh
   lease UUID/expiry and move document to processing. Consistently lock the document
   before its job for claim, retry, publish and deletion to avoid lock inversions.
   Dispatch by `kind`: the stages above describe `ingest` only. A `delete` job may
   use `indexing` as its active cleanup stage, but keeps the document `deleting`
   throughout and must never publish ready or call the embedding model.
5. Heartbeat and every stage/publish update require matching job ID, lease token,
   attempt and unexpired lease. Ingest work additionally requires a non-deleting
   document; cleanup work requires a deleting document and cannot publish an index.
   A stale worker may finish compute but cannot publish. Use DB time for leases;
   heartbeat more frequently
   than expiry, with embedding-stage leases long enough for bounded GPU batches.
6. Write attempt outputs under a unique staging directory/version. Validate complete
   index/manifest/checksums before upload. Under a final fenced transaction insert
   immutable pages, set document page count/index version/fingerprint and ready,
   and mark job completed. Never expose partially written index files. API retrieval
   resolves the published version and allowed document IDs itself.
7. A reaper locks expired jobs. Retryable failures requeue with exponential backoff,
   clear leases and preserve the bounded attempt count. After three attempts mark
   job failed + finished timestamp. For ingest, mark the document failed in the
   same transaction. For exhausted cleanup, keep the document deleting with a safe
   error code; operator/reconciliation retries must resume cleanup rather than
   restore the document or leave it eligible for retrieval. A manual ingest retry
   creates a new job only for failed documents; rate-limit explicit retries.

The Day 2 implementation in `services/api/pixelrag_api/repository.py` and `worker.py`
implements upload/enqueue/idempotency completion, SKIP LOCKED claims, heartbeats,
fenced publication, retries/reclaim, tombstones/cleanup and abandoned-upload/pending
message reconciliation. Migration `0002_runtime_guards.sql` adds one-pending-turn
uniqueness, recovery indexes and clock-based sequential message timestamps. The
database job queue avoids introducing Redis/Celery in a seven-day MVP.

## Chat, deletion and recovery

Persist user message, pending assistant and idempotency resource IDs atomically.
Perform retrieval/VLM requests outside the database transaction, with a 90-second
API deadline. Success commits assistant text and validated citations together;
failure commits a failed assistant with a safe code and a stable retry result.
The model may cite only retrieved page IDs. A completed replay must not call the
model again. Reconcile stale pending rows after crashes rather than silently
generating duplicate answers. Serialize per-conversation generation or define an
explicit concurrent-message conflict before implementing chat.

Deletion first marks the owned document `deleting` under lock and, in the same
transaction, terminalizes/fences any active ingest job and creates a queued
`processing_jobs.kind = 'delete'` cleanup job. The active-job uniqueness constraint
allows one active job of either kind per document. Claim/search and
new signed-URL issuance must exclude it. Fence/stop active workers, delete storage
objects through Storage API, then delete the row. Repeat cleanup safely after
crashes. When ingestion was active, defer cleanup by the shared
`AI_BUILD_TIMEOUT_SECONDS + 60` (default 61 minutes); AI rejects initiation of new writes
after its matching monotonic deadline, including late model-thread returns. This
grace is conservative, not a hard remote-commit bound: an in-flight upload may finish
later because HTTPX timeouts are per phase. Tombstone denial is immediate. Periodic
physical-orphan reconciliation remains a production release gate; no complete
physical-erasure deadline is claimed. Operational sweeps must remove orphan artifacts.
Hard deletion cascades pages, jobs,
scope links and citations; conversations/messages remain with their scope
invalidated by the scope-link deletion trigger. The API must reject new messages
for those conversations, and the UI must show deleted
or unavailable sources when old answer labels no longer resolve. This intentional
cleanup does not retain deleted document thumbnails or citation text. Lock and
recheck document status when committing answers to prevent new citations during
deletion. User account deletion must run this cleanup first because user FKs are
RESTRICT; auth deletion cannot silently orphan stored PDFs.

Retain completed idempotency keys at least 24 hours. Cleanup must not evict active
keys until reconciliation resolves their resources; expiry is not permission to
start a duplicate in-flight operation. Never persist JWTs, provider credentials,
signed URLs or raw PDF bytes in idempotency response JSON. Migration reversals on
real data require a reviewed forward migration and backup; no destructive rollback
script is supplied.

The worker now prunes at most 100 terminal keys per maintenance tick, using
`FOR UPDATE SKIP LOCKED` and matching owner/row IDs. Both `expires_at` and at least
24 hours since the latest terminal/deletion update must pass. Every in-progress
key and every failed upload with nonempty resource reservations is retained.
Reservation retries a disappearing conflict row up to three times, and never
authorizes work without a newly inserted reservation. Isolated SQL checks cover
retention, owner-scoped replay and batch boundaries; the single-connection harness
does not establish real concurrent PostgreSQL race behavior.

Abandoned upload reconciliation locks one eligible reservation at a time, up to
20 per tick, and checks for the owner's committed document before purging any
private objects. All Storage calls in the sweep share a 30-second deadline.
Each row commits independently. A failed purge retains its object reference and
the ten-minute age check delays its next attempt. Clearing a reference preserves
an existing terminal response, including a quota failure. An interrupted request
that was still in progress receives a retryable 502. This sweep covers objects
identified by durable upload reservations. Untracked late writes after successful
cleanup still require separate reconciliation.

Starting a chat turn verifies and refreshes its in-progress reservation inside
the transaction that creates the two messages. Publication and error updates
match the reserved resource IDs. If recovery has closed the key or another
request has reused it after expiry, a late completion rolls back its answer and
citations. Late failures leave the replacement reservation available to its owner.

Deletion retains idempotency keys and request digests through their retention
window while clearing cached response content/resource IDs. A deleted document's
upload replay and deleted conversation's turn replay become stable 404 results;
turn replays for surviving conversations whose source was hard-deleted become
stable 409 results. Ordinary retained message history remains available, with
unavailable sources indicated. This deletion exception avoids replaying removed
content or allowing the same key to create a replacement resource.

## Validation

Day 1 local validation is explicitly separate from live Supabase verification.
The actual migration executed successfully in PGlite PostgreSQL with test-only
Supabase schemas/roles. `node --test tests/integration/schema.test.mjs` passed all
14 runtime tests on 2026-10-28: RLS/grants, ownership foreign keys, page immutability,
ready metadata, service-only atomic enqueue and rollback, active-job uniqueness,
lease/attempt constraints, scoped assistant citations, restrictive storage policy, idempotency uniqueness
and deleted-source scope invalidation. These are real SQL execution checks, not
proof of Supabase Auth or Storage HTTP behavior. The environment has a Docker CLI
but no running Docker Linux daemon, and no `psql` binary was found; the migration
has not been applied to a Supabase instance. Run the following against a disposable
Supabase project after configuring a connection string; never print that string
or commit it:

Use private PostgreSQL connection environment variables rather than a password URL
in command arguments. The [deployment runbook](deployment.md) gives exact preflight,
ordered apply and read-only verification commands with stop-on-error behavior.

QA must execute the migration on a clean database and test: owner A/B SELECT
isolation using real JWT claims; anonymous/mutation/function denials; cross-owner
FK and out-of-scope citation failures; user-message citation rejection; private
buckets and signed capability expiry; duplicate active-job rejection; atomic
enqueue rollback; immutable page updates; race/recovery cases above. A plain
Postgres test harness may stub Supabase schemas/roles to validate DDL and relational
invariants, but cannot verify Storage HTTP signed-URL behavior or Supabase JWTs.

For the intended hosted project `buqndechebpkatgaqugv`, apply `0001_initial.sql`
before `0002_runtime_guards.sql`. The first migration creates eight tables, their
indexes/ownership foreign keys, triggers, grants/RLS, three private storage buckets
and a restrictive Storage policy. The second depends on `messages` and
`idempotency_requests`, and adds pending-turn/recovery guards. Neither contains
destructive DROP/TRUNCATE operations; both are transactional and intended for a
fresh schema. Do not rerun either blindly against an already configured project.

Migration `0003_account_write_gate.sql` adds private owner-scoped write admission.
Apply it once after 0002 and before upgrading the worker. Ordinary writes hold a
shared owner gate through commit. To begin separately authorized offboarding,
the migration owner executes `SELECT pixelrag_private.freeze_account($1::uuid)`
with a bound, verified Auth user ID in a standalone transaction. Commit the
freeze before draining documents. A repeat freeze preserves the first timestamp.
The API and worker may read the gate and request admission. Only the operator
can freeze an account. The triggers fence new content, ingest progress and late
publication while allowing terminal failures and durable deletion work.

Freeze alone leaves read sessions, signed capabilities and external writes
already in flight to reconcile. Keep the Auth identity and source reservations
until the private object inventory and late-write windows have been checked.

After authenticated SQL access is available and migration execution succeeds, run
[the catalog verification SQL](../scripts/verify-database.sql). It checks application
tables, owner constraints, indexes, RLS/grants, queue/idempotency guards and private
buckets/policies. Use the connection commands and secret-safe environment workflow
in [deployment preparation](deployment.md). A publishable or server API key grants
HTTP access only; it cannot replace a database password or an authenticated migration
owner connection. Local embedded SQL checks do not establish hosted migration status.

Official guidance inspected 2026-10-28: [RLS](https://supabase.com/docs/guides/database/postgres/row-level-security),
[Storage access control](https://supabase.com/docs/guides/storage/security/access-control),
[Database functions](https://supabase.com/docs/guides/database/functions).

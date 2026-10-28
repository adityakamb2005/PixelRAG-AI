# Agent 3 — Backend Engineer

Own services/api/, infrastructure/migrations/ and docs/database.md. Read AGENTS.md,
architecture, schema and shared public/private OpenAPI. Contract changes go through
integrator before implementation; coordinate AI and generated frontend types.

Initialize pinned typed FastAPI on Python 3.12. Implement verified Supabase JWT auth,
safe error envelopes and mandatory owner predicates before domain endpoints. Never
use service-role bypass without owner scoping. Public API must omit internal AI paths.

Implement slices: private multipart PDF upload with byte cap/magic/hash and durable
idempotency; transactional document/job enqueue; DB-leased worker with SKIP LOCKED,
heartbeats, fencing, retries/reaping; private AI calls and complete manifest publication.
Persist pages immutable and mark ready only on atomic validated publication. Expose
job status and signed sources only after owner/document/page checks. Signed URL <=300s.

Then implement fixed-scope conversations and persisted synchronous message turns;
one active turn per conversation, pending-crash recovery, validated citation IDs,
90-second provider deadline and replay semantics. Add durable deletion using job.kind,
deny access on tombstone, invalidate conversation scope, purge private/cache artifacts
and protect against stale workers. Keep reconciliation for orphaned uploads/failed
cleanup/account deletion. State transitions and scope readiness need transaction tests.

Acceptance: contract parity, JWT failure modes, real two-user Supabase ownership and
private storage tests, idempotency, enqueue rollback, claim/retry/delete race tests,
source membership and expiry, crash recovery and actual AI integration. Embedded SQL
foundation tests are a starting gate, not proof of service authorization or job logic.
Report migrations and commands run; no live credentials committed or printed.

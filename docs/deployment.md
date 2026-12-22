# Deployment and live integration runbook

Public deployment remains gated on full tenant isolation and visual retrieval evidence.
Live PostgreSQL/schema/RLS, private Storage and real JWT/API checks passed on 2026-10-29.
The actual worker ran an idle smoke check, then stopped pending a ready AI service.
CUDA/model and hosted VLM configuration are still missing. Current evidence and
limits are recorded in [implementation status](implementation-status.md).

For the current Intel-to-cloud inference setup, use the
[private cloud GPU staging runbook](cloud-gpu.md). It provides a one-L4 host proposal,
immutable model artifact hashes, resolved CUDA locks, AI-only environment and Compose
profile, encrypted SSH forwarding and real GPU/provider acceptance commands. This is
prepared configuration; no paid host has been approved or provisioned.

## Inspect configuration safely

```powershell
npm.cmd run check:environment
```

This offline check loads ignored root `.env` and `apps/web/.env.local`, with process
environment taking precedence. It prints names/status/actions, never configured
values. Exit 1 means something is missing or invalid. A configured value is not a
connectivity test. Container-only model paths must be checked inside the container.
Use `npm` on Linux/macOS; `npm.cmd` avoids PowerShell's blocked npm.ps1 shim without
changing execution policy. Use supported Node 24 LTS for deployment.

Server configuration accepts a new `SUPABASE_SECRET_KEY=sb_secret_...` or the legacy
`SUPABASE_SERVICE_ROLE_KEY` JWT. The new variable takes precedence; remove an unused
placeholder if retaining the legacy name. Browser configuration accepts only the
publishable key or legacy anon key. Keep each service's environment separate in hosting:
the VLM key belongs to AI only, database access to API/worker only, public values to web.

## Apply and verify the intended Supabase database

The existing project was verified through migration 0002. Preserve that history.
Migration 0003 adds the private account write gate and is pending live rollout.
Before deploying the updated API or worker, confirm the target and backup, then
apply only the reviewed outstanding migration with separate release authorization.
Run the current verifier after 0003. The full sequence below is for a fresh database.

The target project for this integration is `buqndechebpkatgaqugv`. In its Dashboard,
verify that project reference before using **Connect** to obtain a supported direct
or session-pooler connection. A publishable/secret REST key cannot apply SQL. Use a
migration-owner database login. Do not use the transaction pooler for migration work.

`0001_initial.sql` creates eight application tables,
constraints, triggers, owner read policies and three private buckets; it revokes
browser mutation rights and adds a restrictive Storage guard. It must run once on
a fresh project without colliding application tables or bucket names. `0002_runtime_guards.sql`
depends on those tables and adds pending-turn uniqueness/recovery indexes and the
message timestamp default. Neither migration drops user data; neither is rerunnable.
They each contain their own transaction. Do not wrap them in another transaction or
rerun 0001 to recover from an error in 0002. `0003_account_write_gate.sql`
adds the private schema, operator freeze function and admission triggers.
Keep `pixelrag_private` out of PostgREST's exposed schemas.

Install a PostgreSQL client. Set `PGHOST`, `PGPORT`, `PGDATABASE`, `PGUSER`, and
`PGPASSWORD` privately in that terminal from the verified Dashboard connection;
set `PGSSLMODE=require`. Use a provider CA and `verify-full` where supported by the
deployment. Do not put a credential URL in command history or command arguments.
When using DATABASE_URL, percent-encode reserved password characters such as @
before storing it privately. An unescaped @ caused asyncpg to resolve the wrong
hostname during live integration. The API now rejects that ambiguous form early.
Run these commands from the repository root:

```powershell
psql -X --set=ON_ERROR_STOP=on --command="select current_database(), current_user;"
psql -X --set=ON_ERROR_STOP=on --command="select name, to_regclass('public.' || name) as existing_relation from unnest(array['documents','document_pages','processing_jobs','conversations','conversation_documents','messages','citations','idempotency_requests']) as name; select id, public from storage.buckets where id in ('documents','page-images','retrieval-artifacts');"
```

For a fresh apply, all eight relations must be null and none of the three buckets may
already exist. If any exist, inspect the actual schema/migration history before
continuing. The reported database name alone does not establish project identity;
the Dashboard connection and project reference are the target check. Back up any
existing data and resolve collisions through a reviewed forward migration.

Run each command only if its predecessor exits successfully:

```powershell
psql -X --set=ON_ERROR_STOP=on --file=infrastructure/migrations/0001_initial.sql
if ($LASTEXITCODE -ne 0) { throw 'Initial migration failed; stop and inspect safely.' }
psql -X --set=ON_ERROR_STOP=on --file=infrastructure/migrations/0002_runtime_guards.sql
if ($LASTEXITCODE -ne 0) { throw 'Runtime guards failed; do not reapply the initial migration.' }
psql -X --set=ON_ERROR_STOP=on --file=infrastructure/migrations/0003_account_write_gate.sql
if ($LASTEXITCODE -ne 0) { throw 'Account write gate migration failed.' }
psql -X --set=ON_ERROR_STOP=on --single-transaction --file=scripts/verify-database.sql
if ($LASTEXITCODE -ne 0) { throw 'Database verification failed.' }
```

The read-only verifier checks required tables/RLS, browser and service grants,
composite ownership FKs, runtime indexes, idempotency uniqueness, enqueue privileges,
private buckets, the restrictive Storage policy, enabled account write triggers
and gate function grants, execution modes and search paths. It selects no
document content.
It is a deployment sanity check, not a replacement for behavior tests with real
users or a migration-history system. Keep the success/exit-code receipt without
credentials. If 0001 is confirmed applied and 0002 failed, diagnose and apply only
the missing migration. Supabase SQL Editor in this same verified project is an
alternative when no database network connection is available: execute the reviewed
files in order, then the verifier; retain actual success/error evidence.

## Configure live Auth and start local integration

The intended project's public JWKS returned HTTP 200 with one ES256/P-256 key on
2026-10-29, compatible with the API's algorithm allowlist. Retain asymmetric signing;
this metadata check does not verify a real user token. Set the site URL to the actual app origin and allow the exact
`<APP_URL>/auth/callback` redirect. Test email confirmation, recovery, login, refresh,
reload and logout with a disposable test account; public `/auth/v1/settings` access
does not prove these flows. Match API CORS origins exactly, including port/scheme.

Use [local setup](local-setup.md) to start AI, API, then a single worker in separate
terminals. Start API only after database/server configuration is supplied. Check
`http://127.0.0.1:8000/healthz` and private AI `http://127.0.0.1:8001/healthz`; these
are process liveness checks. Verify database access and authenticated operations
separately. Do not start a worker against an unprovisioned AI service: queued work
would consume its finite retry budget. Keep the existing upload's idempotency key
when recovering an uncertain outcome; inspect document/job state before another upload.

Run the opt-in [two-user live security probes](../tests/integration/README.md), then
the [real AVL evaluation](../evaluation/README.md). A ready owned PDF/page and two
real user access tokens are required. Keep the permitted PDF and relevance labels
private. Include LL/RR/LR/RL, balance factors, B-Tree insertion and heap questions
only where that content actually occurs. The permitted original Advanced Trees
PDF and its 20 rendered pages have been hash-verified locally, and the
isolated free-T4 experiment retrieved LL page 7 at rank one. Follow the current
[application runbook](application-e2e.md) and [recorded evidence](implementation-status.md);
actual hosted application answers/clicked citations remain unverified. Record measured
source/answer results.

## Hosting configuration

| Process | Hosting and configuration |
| --- | --- |
| Web | Vercel project rooted at `apps/web`, locked npm install, supported Node 24 LTS; four public variables supplied before build; include repository files outside the root so the contract generator can read `contracts/openapi.yaml`. Configure production Auth redirect and API origin. |
| API | Backend CPU container with HTTPS ingress to port 8000; DB/server key, issuer/JWKS, exact CORS, private AI URL/token. CPU Docker build and real network/readiness checks required on the target host. |
| Worker | Same backend image, independent `python -m pixelrag_api.worker` process, no ingress. Run one worker until multi-connection lease/delete/restart tests pass. |
| AI | Private Linux NVIDIA GPU container, source-pinned PixelRAG, reviewed immutable Qwen snapshot and full tested CUDA dependency lock. No published port 8001. Supply server Storage key, internal token and reviewed VLM account/model. |
| Persistence | PostgreSQL holds durable jobs/chat/ownership; private Supabase buckets hold original PDFs, PNGs and immutable FAISS artifacts. The GPU snapshot is read-only; model cache volume persists downloads. Local scratch is disposable. |

Use the [container commands](../infrastructure/docker/README.md). Compose publishes
API only on loopback; configure an HTTPS reverse proxy on the target host. Validate
CPU images, GPU driver/runtime, resource ceilings, outbound provider/storage access
and restart recovery before changing DNS or publishing Vercel. Existing CI builds
CPU images; remote CI and target-host execution remain unverified here.

### Private AI and provider credential cutover

Treat `AI_SERVICE_TOKEN` and `VLM_API_KEY` as separate credentials. The API and
worker use the shared internal token to call the AI service. Only the AI service
uses the provider key. Each process reads one value at startup.

1. Confirm the staging revision, provider account/model and document-data approval.
   Schedule the cutover, stop admitting new application requests and pause worker
   claims. Let in-flight requests finish or verify lease recovery before resuming.
2. To rotate the internal token, update the private secret for AI, API and worker
   together. Restart AI first, then restart API and keep the worker paused.
   From the permitted private network, use the
   [private authentication probes](cloud-gpu.md#connect-the-existing-backend-securely)
   with the replacement token. Require 401 for absent, invalid and, if still
   safely available for the probe, retired credentials. Require 422 for the new
   token with the empty validation request. The listener stays private.
3. To rotate the provider key, place the replacement only in the AI environment
   and restart AI. Run a real, permitted-image answer in staging and verify model
   identity when configured, valid citation IDs and safe provider telemetry.
   Revoke the superseded key through the authorized provider interface and retain
   only a revocation receipt. Revoke a suspected compromised provider key at
   once and keep AI-dependent traffic paused until a replacement passes.
4. Resume exactly one worker and authenticated traffic after private readiness.
   Verify persisted indexes still load, a queued job can be processed, and the
   retried answer has the expected access and citation behavior. Record revision,
   timestamps, status codes and outcome without storing any secret value.

On a failed smoke, keep affected traffic paused and diagnose. Roll back only to
a credential still authorized and uncompromised. This cutover requires staging
execution before release.

## Operations and release evidence

Configure the hosting platform's private log collector and alerts for API 5xx,
provider timeouts, GPU OOM, oldest queued job, expired leases, repeated failures and
documents stuck deleting. Use the [private queue probe and alert rehearsal](operations.md#schedule-private-queue-alerts)
for the database signals. Retain only safe IDs, codes and durations. Disable
request-body, Authorization and signed-URL capture in proxies and error monitors.
Collector integration and alert delivery still need verification on the intended host.

Set shared ingress/IP rate limits and provider spend caps before public access.
Follow the [operations and restore procedure](operations.md), including separate
private object backups and manifest/index integrity. Local tests cover orphan and
account cleanup, concurrent worker fencing and encrypted restoration. Configure
the staging schedule and verify cleanup and restore on an authorized target.
Recheck active builds, immutable versions and delayed writes before deleting
objects. An old inventory alone cannot establish cleanup eligibility.

For a failed rollout, stop new traffic/work, retain durable queue/database state,
and restore the previous reviewed container/web revision. Preserve published index
versions and pinned model configuration. Do not reverse SQL migrations or delete
storage to roll back application code. Do not rotate a JWT key without allowing
for existing session behavior. Already-issued source URLs can remain usable for
up to five minutes; tombstoning denies new access immediately.

The release record must include live schema verification, two-user isolation and
Storage denials, callback/recovery/session evidence, concurrent worker race tests,
real GPU/image generation and citation navigation, CPU/GPU image results, budgets,
monitoring and restore evidence. Local unit, fixture-browser and embedded SQL checks
are separate evidence and cannot mark these release gates passed.

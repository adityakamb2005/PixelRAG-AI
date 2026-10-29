# Implementation and live integration evidence

Date: 2026-10-29 (Asia/Calcutta). **Live MVP acceptance remains blocked; no public
deployment was performed.** Resumed from clean commit `43901cd` on the single `main`
worktree; foundation `bf3b2b6` and all existing work were preserved. Frontend, backend
and AI specialists worked on disjoint paths while the integrator handled tooling,
QA and deployment preparation (four concurrent slots including the integrator).

## Latest environment follow-up

The user reports both migrations, `0001_initial.sql` and `0002_runtime_guards.sql`,
were successfully executed. They were not rerun. Hosted schema/RLS and private
bucket verification remain pending authenticated access; user-reported migration
completion is distinct from an independently observed database verification.

The root `.env` had reverted to template values. Restored the intended project URL,
public key from the existing web configuration, issuer/JWKS, local AI URL and a new
random internal token. CORS now allows both `http://localhost:3000` and
`http://127.0.0.1:3000`. The web file was preserved, and both environment files remain
ignored. No application code, UI, contract or dependency changes were needed.

Only `SUPABASE_SECRET_KEY` and `DATABASE_URL` block API configuration/startup.
Neither is available in project environment files or process/user/machine environment
variables. The user explicitly chose to leave live connection checks pending.
Frontend HTTP 200/no-store was verified; API port 8000 and AI port 8001 were
unreachable. No worker was started and no upload was retried. The canonical liveness
route is `/healthz`; `/health/live` and a readiness endpoint are not implemented.
Real Auth session forwarding, PostgreSQL, private Storage and inference remain unverified.

This follow-up reran root `npm ci` and `npm run validate` (26 foundation/integration
checks plus 3 evaluator tests), `npm run test:runtime` (4 passed), backend tests
(36 passed), and frontend TypeScript, zero-warning ESLint and unit tests (26 passed)
using the existing temporary Node 24.15.0 runtime. No new dependencies were added.
Production build, fixture browser and AI-suite results below are retained from the
previous integration session; those suites were not rerun for environment-only edits.

When resuming, enter the intended project's server secret key and database connection
string directly in ignored root `.env`; never paste them into chat. Then run the
read-only verifier, start the API using the existing root-env startup command, and
verify both CORS origins and authenticated requests. Use the same root environment
for API/AI so their internal token matches; provision actual AI dependencies before
starting ingestion work.

## Implemented
- Web: Next.js, Supabase SSR authentication/callback/recovery, responsive library,
  uploads/job states, fixed-scope conversations, safe Markdown, original PDF.js viewer,
  citation page mapping, signed-link refresh and account-state clearing.
- Backend: public contract operations, asymmetric JWT verification, ownership-safe
  PostgreSQL queries, private Storage, idempotency, persistent messages/citations,
  durable leased worker, bounded retries/fencing, verified index publication and deletion.
- AI: private authenticated operations, bounded PyMuPDF rendering, official source-pinned
  PixelRAG GPU adapter, isolated FAISS IndexFlatIP, checksum/pipeline manifests and
  actual-image hosted VLM transport with citation allowlist and evidence abstention.
- DevOps/QA: separate locks, non-root container definitions, private AI topology,
  CPU/GPU image profiles, CI jobs, real SQL wire harness, opt-in live security probes,
  evaluator command and configuration/run instructions.

## Resumed integration changes

- API and AI accept current `SUPABASE_SECRET_KEY` configuration, retain legacy
  service-role keys and send opaque `sb_secret_` values through `apikey` only.
  Publishable keys are rejected as server Storage credentials.
- API CORS now reads validated startup settings, including `.env`, and rejects
  unauthorized origins while exposing allowed-origin auth errors correctly.
- Web configuration rejects server/privileged keys without including them in setup
  props. ESLint is pinned/configured, with a CI gate and preserved auth hydration/UI.
  Lock review found no version changes to pre-existing package entries; lint tooling
  added its dependencies without upgrading the existing implementation.
- Added `npm run check:environment` (status-only, no secrets) and read-only
  `scripts/verify-database.sql`, tested against both migrations with denial cases.
- Prepared ignored root `.env` using the already configured project URLs, loopback
  AI URL and a random internal token. Database/server/VLM/model placeholders remain;
  no external credentials were invented. Existing web configuration was preserved.
- Added exact migration, startup, deployment, monitoring and release steps in the
  [deployment runbook](deployment.md). No contract or schema changes were needed.

## Local validation

| Executed command/check | Result and evidence scope |
| --- | --- |
| Root `npm.cmd ci` | Passed, 11 packages; audit reported 0 vulnerabilities. |
| Root `npm.cmd --cache .local/npm-cache run validate` | OpenAPI lint passed; 26 foundation/integration checks and 3 evaluator tests passed. Includes actual migration SQL with stub Supabase schemas, not hosted Supabase. |
| Root `npm.cmd --cache .local/npm-cache run test:runtime` | 4 passed after backend integration: public contract parity and real asyncpg/repository/worker SQL, with mocked Auth/Storage/AI and one serialized database connection. |
| `services/api/.venv/Scripts/python.exe -m pytest services/api/tests -q` | 36 passed using the existing synchronized test environment, including JWT, current/legacy key headers, config, CORS and authorization failures. |
| AI `uv sync --project services/ai --locked --extra test`; `uv run --project services/ai --locked --extra test pytest services/ai/tests -q` | Sync passed; 48 tests passed, 2 third-party deprecation warnings. Real rendering and FAISS; fake embeddings and mocked provider transport. |
| Web plain `npm ci` | Passed with no force/legacy flags, 584 packages; audit reported 0 vulnerabilities. ESLint plugin peer warnings remain; actual lint is checked separately. |
| Web API generation, TypeScript, Vitest | Passed; 26 unit tests, including recovery/error hydration regression cases. |
| Web ESLint / Next.js production build | Both passed after auth-hydration review, under supported temporary Node 24.15.0; lint has zero warnings. |
| Web Playwright fixture tests | 3 passed: desktop/source navigation/refresh/theme, mobile and keyboard auth. Auth/API/PDF fixtures are not live Supabase/retrieval evidence. |
| `docker compose --env-file .env.example -f infrastructure/docker/compose.yaml config --no-env-resolution --quiet` | Passed. |
| Root `npm.cmd run check:environment` | Expected exit 1: missing database, server key, local CUDA model and VLM configuration. No values printed. |
| Temporary private CPU AI process, `GET /healthz` | HTTP 200 with `status: ok`; stopped temporary process. Liveness only. |
| Public project Auth settings / JWKS | Both HTTP 200. Email/signup enabled with confirmation required; one ES256/P-256 public signing key advertised. No real login/session/token was tested. |
| `git diff --check` | Passed on reviewed changes; environment/log paths confirmed ignored. |

The frontend was restored at `http://127.0.0.1:3000` (PID 9540) with HTTP 200/no-store.
The fixture API/Auth listeners were stopped. No public API is running on port 8000;
the temporary AI liveness process was stopped after its probe.

The root host is Node 25.9.0 and Python 3.12.16. Frontend checks use an exact temporary
Node 24.15.0 runtime without changing the system installation. uv 0.13.6 is available
under `.local/tools/uv/uv.exe` although not on the shell PATH. PowerShell's blocked
npm.ps1 shim was handled with npm.cmd; no execution-policy change was made.

AI tests use real PDF rasterization and real FAISS, with named fake embedding adapters
and mocked VLM transport. Backend tests include real signed JWT verification; route
transports/storage/AI are isolated test doubles. The SQL wire suite runs both actual
migrations and actual API/repository/worker SQL, with stub Supabase roles/auth/storage/AI.
It exercises one serialized database connection; it cannot prove lock races.

Docker Desktop was initially stopped and was started successfully (engine 29.7.2).
Both CPU image builds were attempted. Registry TLS problems occurred first; after
retrying the pinned uv image, builds failed on Docker internal I/O/read-only BuildKit
storage errors. Pulling a disposable PostgreSQL 17.6 image failed too, preventing
additional real multi-connection tests. No Docker reset/prune or security bypass was
performed. A graceful Desktop stop timed out; its remaining processes may require
operator attention. Images/runs are unverified. A root npm attempt also hit system
drive ENOSPC; rerunning with the ignored A-drive cache passed. No unrelated files
were removed. GitHub workflows are configured; no remote CI result is claimed.
GPU direct dependencies are pinned; the full Linux CUDA lock remains pending.

## Remaining dependencies and limitations
Public frontend configuration targets `buqndechebpkatgaqugv`; project settings/JWKS
respond, but SQL migration-owner access and a server-only Storage key are unavailable.
The Supabase plugin was found in the directory but is not connected; the browser
access host was unavailable, so no authenticated dashboard session was inspected.
The user now reports successful migrations; no independent hosted schema check,
private bucket HTTP verification, authenticated API startup or worker execution is
claimed. Current upload connection errors remain until API
configuration/startup is unblocked; the UI was not connected to a substitute server.

GPU host/driver/model revision, hosted vision-language model/account and a permitted
handwritten AVL PDF are absent. This host reports Intel Iris Xe graphics and no
`nvidia-smi`; the AI environment has FAISS but lacks torch/transformers/official
PixelRAG inference dependencies. No matching Trees PDF was found in the project,
attachments, Downloads or Documents searches.
No live Qwen inference, semantic retrieval recall, provider answer or complete AVL
workflow has run. No mock test counts as that milestone.

Before public release: execute real two-user Auth/Storage and signed-expiry probes,
concurrent PostgreSQL lease/delete tests, Linux CPU/GPU image builds, callback/email
flows, browser citation navigation on real content, budget/shared ingress limits,
orphan-object/account deletion reconciliation, monitoring and backup restoration.
Physical cleanup after an active build waits 61 minutes at default settings, but an
in-flight remote upload may finish later. Broad orphan reconciliation remains a release
gate; no hard physical-erasure deadline is claimed. Tombstone authorization takes effect
immediately. Issued URLs last up to five minutes.
Resizable pane dividers, full PDF text/annotation accessibility and broader polished
states remain follow-up UI work documented in the frontend README.

## Exact remaining manual actions

1. Connect the Supabase plugin to the intended project, or privately configure
   `DATABASE_URL` and `SUPABASE_SECRET_KEY` in ignored root `.env`, with migration-owner
   SQL access separate from REST keys. Do not paste credentials into chat or Git.
2. Both migrations are reported applied. Do not rerun them; use the read-only
   [database verification step](deployment.md) once authenticated SQL access is
   available. Hosted schema/buckets have not yet been independently checked.
3. Verify site/redirect/email settings and real signup/login/recovery/refresh/logout.
   Supply two disposable user sessions for live API/RLS/Storage isolation tests.
4. Provision private Linux CUDA hosting, reviewed Qwen snapshot and complete compatible
   GPU lock; configure a reviewed image-capable hosted VLM and account budget.
5. Start API on 8000, AI privately on 8001, then one separate durable worker; verify
   authenticated operations, upload/job recovery and private sources before evaluation.
6. Supply a usage-permitted Advanced Trees/AVL PDF with page annotations. Run real
   upload-to-citation evaluation and inspect LL/RR/LR/RL/balance/B-Tree/heap answers
   only where those topics occur. No retrieval latency/accuracy numbers exist yet.
7. Resolve host disk/Docker storage issues without deleting unrelated data, rerun CPU
   image builds and real PostgreSQL concurrency/restart tests, then target GPU checks.
8. Complete ingress budgets, monitoring, orphan/account cleanup, backup restore and
   deployed security/citation tests before any Vercel/API public deployment.

## Validated commits

- `3e8b5fb` — AI modern/legacy Supabase Storage key compatibility and 6 regression cases.
- `e0d3981` — API modern key handling, validated runtime CORS and regression coverage.
- `66ca865` — credential-safe environment inspection and database verification tooling.
- `93d44cf` — frontend public-key guard, pinned lint tooling and auth regression cases.

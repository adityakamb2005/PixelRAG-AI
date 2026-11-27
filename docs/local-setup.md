# Configure and run the implementation

Use Node 24, Python 3.12 and uv 0.13.6. Native Windows supports the CPU tests/web;
the official Qwen profile targets Linux CUDA. No model is automatically downloaded.
All commands below start at the repository root unless a directory change is shown.

On this Windows checkout initialize **each terminal/tool process** before dependency,
test or build commands:

```powershell
. .\scripts\dev-environment.ps1
```

The bootstrap redirects supported development storage to A:, reuses existing caches
and reports resource warnings. It does not install dependencies or start services.
Read [Windows storage and resource constraints](development-environment.md), especially
the remaining C: interpreter dependencies and memory/commit limits, before proceeding.

## Configuration
The intended existing project has passed live schema verification after migrations
0001/0002. Do not rerun those migrations. Real model/VLM readiness remains separate;
see [current integration evidence](implementation-status.md).

Copy `.env.example` to ignored `.env` for API/worker/AI, then replace placeholders.
Copy `apps/web/.env.example` to `apps/web/.env.local` and supply only its four public
variables. The frontend must be rebuilt after changing NEXT_PUBLIC values.
Never copy server credentials into frontend configuration or Vercel public values.

Run `npm.cmd run check:environment` on Windows (`npm run check:environment` elsewhere)
for a safe offline checklist. This checks configuration only, not service readiness.
Use `npm.cmd`/`npx.cmd` if PowerShell blocks the corresponding `.ps1` shims; no system
execution-policy change is necessary. The inspected host has Node 25.9.0; deployment
must use a supported version such as Node 24 LTS, as required by the web package.

| Component | Required values / dependencies |
| --- | --- |
| Web | NEXT_PUBLIC_SUPABASE_URL, NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY, NEXT_PUBLIC_API_BASE_URL, NEXT_PUBLIC_APP_URL |
| API | DATABASE_URL, SUPABASE_URL, SUPABASE_SECRET_KEY (or legacy SUPABASE_SERVICE_ROLE_KEY), SUPABASE_JWT_ISSUER, SUPABASE_JWKS_URL, AI_SERVICE_URL, AI_SERVICE_TOKEN; issuer/JWKS must belong to the same project |
| Worker | Same API configuration and both migrations, private AI reachable; run one initially |
| AI storage/auth | AI_SERVICE_TOKEN (same random 32+ character secret as API), SUPABASE_URL, SUPABASE_SECRET_KEY (or legacy SUPABASE_SERVICE_ROLE_KEY) |
| AI embeddings | Reviewed local Qwen snapshot, EMBEDDING_MODEL_PATH resolving to a directory named its exact 40-hex EMBEDDING_MODEL_REVISION, CUDA device, GPU dependency profile and pinned official source |
| AI generation | VLM_BASE_URL with version prefix (for example provider /v1), VLM_API_KEY, VLM_MODEL; provider must accept images and JSON-object chat-completions responses |

The three private bucket names are fixed by contract/migration. Optional limits
are listed in `.env.example`; keep AI_BUILD_TIMEOUT_SECONDS identical on API/AI.
`SUPABASE_SECRET_KEY` takes precedence over the legacy variable; remove an unused
placeholder when configuring only the legacy name. Modern secret keys use Storage's
`apikey` header without being sent as a Bearer JWT; legacy service-role JWTs retain
their Bearer authorization. Public variables must never contain either server key.
Native compute may outlive its caller, so active-ingest deletion delays physical
cleanup by that deadline plus 60 seconds, with access denied at tombstoning. Remote
in-flight writes may finish later; this is not a hard physical-erasure guarantee.

Create/configure a disposable Supabase project, apply both migrations in numerical
order using a migration owner, and enable an asymmetric JWT signing key (ES256 or
RS256). The API intentionally has no legacy HS256 fallback. Configure Supabase site
URL and exact `<APP_URL>/auth/callback` redirect. Verify signup confirmation/recovery
email templates use the cookie-bound PKCE flow before treating auth as deployed.
For local services set AI_SERVICE_URL=http://127.0.0.1:8001, not the Compose hostname.
Keep port 8001 private. CORS_ORIGINS must match the actual web origin.
The [deployment runbook](deployment.md) has exact migration commands and a read-only
catalog verification step; SQL/REST credentials are separate.

## Install and start

```powershell
uv sync --project services/api --locked --extra test
uv sync --project services/ai --locked --extra test
```

In separate terminals:

The API requires configured database and server credentials. Start only one worker,
after migrations and the real AI service are ready; an unprovisioned AI service would
consume queued jobs' bounded retry budget. For local inspection the AI health endpoint
can run without a model, but that does not make it ingestion-ready.

```powershell
uv run --project services/api --env-file .env uvicorn pixelrag_api.main:app --host 127.0.0.1 --port 8000 --no-access-log
```

```powershell
uv run --project services/api --env-file .env python -m pixelrag_api.worker
```

```powershell
uv run --project services/ai --env-file .env uvicorn pixelrag_ai.main:app --host 127.0.0.1 --port 8001 --no-access-log
```

The CPU AI installation can validate rendering/FAISS and service behavior in tests;
real indexing fails explicitly until its GPU profile/model are installed. Follow
[AI installation](../services/ai/README.md) or the reviewed GPU container profile.
API startup fails with missing/placeholder credentials; it does not invent a local DB.
AI healthz is liveness only, not a model-readiness guarantee.

```powershell
Set-Location apps/web
npm ci
npm run dev
```

Alternatively `npm run build` then `npm start`. Missing public configuration shows
a setup screen. It does not create an authenticated demo or fabricated documents.

## Verification and external gates
Run the commands in README and [testing strategy](integration-testing.md). Keep
external live tokens in process environment only. GPU/profile installation and
functional Supabase/provider tests are pending until actual infrastructure exists.
Use `npm run evaluate:avl -- .local/evaluation/manifest.json` with a permitted real
handwritten PDF and configured user token; [evaluation protocol](../evaluation/README.md)
explains the remaining human and browser gates. Evaluations create documents and
conversations in that user's account; clean them up explicitly after review.

Before internet deployment add shared ingress/IP limits and provider spend limits,
verify email/CSRF/cookie scope, harden egress, test real PostgreSQL lock races and
run image/GPU smoke tests. The in-process owner limiter is for one API replica.
The worker reclaims expired jobs and interrupted messages; broad orphan-object,
account deletion, retention and failed-cleanup reconciliation remains operational work.

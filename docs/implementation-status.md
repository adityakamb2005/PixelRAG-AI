# First implementation evidence

Date: 2026-10-29 (Asia/Calcutta). Foundation bf3b2b6 preserved.
Frontend, AI and Backend subagents initially worked on disjoint paths while the master
implemented DevOps/QA and integration. A fourth specialist subagent started the
independent DevOps/QA review after capacity became available. Four total concurrent
slots permit at most three children plus the master, so four concurrent child agents
or isolated worktree launches are not claimed.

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

## Local validation
The integrator executed backend tests (31 passed), AI tests (42 passed) and the
actual Python/asyncpg SQL workflow suite (3 passed). Root validation includes OpenAPI,
schema/RLS, deployment and evaluator tests. Frontend test/build/browser results are
recorded in its README and the final integration report after completion.

AI tests use real PDF rasterization and real FAISS, with named fake embedding adapters
and mocked VLM transport. Backend tests include real signed JWT verification; route
transports/storage/AI are isolated test doubles. The SQL wire suite runs both actual
migrations and actual API/repository/worker SQL, with stub Supabase roles/auth/storage/AI.
It exercises one serialized database connection; it cannot prove lock races.

Docker Compose configuration was validated. Docker CLI is present but the Linux
daemon is unavailable, so images were not built/run locally. GitHub workflow files
are configured; no remote CI result or deployment is claimed. GPU profile direct
versions are pinned but a complete Linux CUDA transitive lock remains pending.

## Remaining dependencies and limitations
Real Supabase credentials/project/email configuration, GPU host/driver/model revision,
hosted vision-language model/account and a permitted handwritten AVL PDF are absent.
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

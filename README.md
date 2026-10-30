# PixelRAG AI

An AI visual document assistant: upload PDFs, search actual rendered page images,
ask questions, and open cited pages with their diagrams and handwriting intact.

**Status: live Supabase/API and Colab T4 FP16 smoke verified; semantic retrieval pending.** The Next.js workspace,
FastAPI API/worker, private AI adapters, CPU dependency locks, tests and deployment
configuration are implemented. Live PostgreSQL/schema/RLS, private Storage, real JWTs
and authenticated API requests have passed checks. The user has verified real pinned
Qwen image/query embeddings on a free T4 for one page. Full-document semantic retrieval,
hosted VLM calls and the handwritten AVL milestone remain unrun. See [implementation evidence](docs/implementation-status.md).

## Repository

```text
apps/web/                   Next.js / TypeScript / Tailwind / shadcn/ui workspace
services/api/               FastAPI + Supabase authorization + durable worker
services/ai/                Private PixelRAG / Qwen / FAISS / hosted VLM adapters
contracts/openapi.yaml      Single shared public and private HTTP contract
infrastructure/migrations/  Supabase SQL, ownership constraints and RLS
infrastructure/docker/      API/AI images, worker and private Compose topology
tests/                      Foundation checks and integration test plan
evaluation/                 Real handwritten AVL milestone protocol
docs/                       Architecture, design, database and four agent tasks
```

Start with [architecture](docs/architecture.md), [design system](docs/design-system.md),
[database design](docs/database.md), [upstream verification](docs/pixelrag-verification.md)
and [integration strategy](docs/integration-testing.md). Coding rules and exclusive
ownership are in [AGENTS.md](AGENTS.md).

## Install and validate

Requires Node.js 24 and npm; no Python/GPU/provider account is needed for these checks.

```powershell
npm ci
npm run validate
npm run check:environment
```

The validation checks lint the contract and exercise foundation/database invariants,
deployment configuration and evaluator behavior. They do not prove live Supabase,
GPU compatibility or semantic retrieval. `check:environment` reports configuration
names/status only and exits 1 for missing/invalid configuration; it makes no live
requests and never prints secrets. Service checks:

```powershell
uv sync --project services/api --locked --extra test
uv sync --project services/ai --locked --extra test
uv run --project services/api --locked --extra test pytest services/api/tests -q --asyncio-mode=auto
uv run --project services/ai --locked --extra test pytest services/ai/tests -q
npm run test:runtime
Set-Location apps/web
npm ci
npm run generate:api
npm run typecheck
npm run lint
npm test
npm run build
```

Python services require Python 3.12 and uv. `test:runtime` uses the API virtualenv
and a local PostgreSQL wire bridge to execute real repository/worker SQL; Supabase,
authentication, storage and AI are explicitly stubbed in that harness. See
[testing strategy](docs/integration-testing.md) for exact coverage and limitations.

Copy `.env.example` to a local ignored `.env` when configuring services. All values
are placeholders. Browser sees only the public Supabase configuration and API URL;
service-role, internal AI, database and provider secrets stay on the server. Runtime
configuration is required for API startup. See [local setup](docs/local-setup.md)
for separate web/API/worker/AI commands and [container instructions](infrastructure/docker/README.md).
The [deployment runbook](docs/deployment.md) includes exact migration commands,
a read-only database verifier, hosting requirements and outstanding release gates.

The initial SQL migration targets a **fresh disposable Supabase project**, not a plain
PostgreSQL database or an existing production project. Apply both numbered migrations using a migration owner
after reviewing [database instructions](docs/database.md). Live apply is a separate gate.

## Develop in four workstreams

1. [Frontend Engineer](docs/tasks/01-frontend.md)
2. [PixelRAG Engineer](docs/tasks/02-ai.md)
3. [Backend Engineer](docs/tasks/03-backend.md)
4. [DevOps and QA Engineer](docs/tasks/04-devops-qa.md)

[Workstream instructions](docs/workstreams.md) define disjoint shared-workspace
ownership and optional isolated Git worktrees. Implementation preserves the Day 1
foundation `bf3b2b6`; the integrator reviews cross-boundary changes.

## First functional milestone

Use an actual PDF containing handwritten AVL tree diagrams:

`Upload -> Render -> Qwen visual embeddings -> FAISS rotation retrieval -> image-grounded answer -> clicked PDF citation`

The private PDF and page-level expected answers have not been supplied. Follow
[evaluation instructions](evaluation/README.md); record real evidence and report this
milestone pending until the entire workflow runs. Fixture/UI tests cannot substitute.

For the confirmed free Colab T4 environment, the [FP16 notebook](notebooks/README.md)
now extends the successful one-page smoke to all 20 Advanced Trees pages, actual
top-five FAISS retrieval, previews and separate page-7 LL evaluation. It preserves
production locks and does not deploy API/worker or call a VLM. The new all-page
semantic retrieval remains unrun until the updated notebook is executed there.

## Before deployment

Choose a hosted vision-language provider/model and region/data policy, Supabase
project/auth settings, GPU hosting and measured capacity. The immutable Qwen revision
and full hash-pinned Linux CUDA profile are now prepared; target-host installation
and inference remain unverified. See [cloud GPU staging](docs/cloud-gpu.md).
CPU service/web locks are committed.
Provision secrets outside Git. See architecture
for decisions, limits and the implementation sequence; [testing strategy](docs/integration-testing.md)
defines release gates. Vercel hosts the web; Python API/worker and private GPU AI
service run in containers.

Verified 2026-10-28 against [official PixelRAG source](https://github.com/StarTrail-org/PixelRAG/tree/cf91bd4fc6891a3530627a5304a3ca566e3160c2):
use Python 3.12+ and an explicitly configured embedding backend. The upstream PDF
CLI needs Poppler; this application uses the reviewed bounded PyMuPDF renderer.
Source inspection is not an installation or GPU runtime test.

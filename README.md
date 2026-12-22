# PixelRAG AI

An AI visual document assistant: upload PDFs, search actual rendered page images,
ask questions, and open cited pages with their diagrams and handwriting intact.

**Status: live Supabase/API, real 20-page T4 retrieval and isolated T4 VLM generation verified; application citation milestone pending.** The Next.js workspace,
FastAPI API/worker, private AI adapters, CPU dependency locks, tests and deployment
configuration are implemented. Live PostgreSQL/schema/RLS, private Storage, real JWTs
and authenticated API requests have passed checks. The user has verified real pinned
Qwen visual retrieval on a free T4: 20 pages, 2048 dimensions, LL page 7 at rank 1
(0.412353 similarity). One LL question has the original canonical relevance label;
four other queries now have separate provisional retrospective assistant labels,
with independent human evaluation pending.
The separate Qwen VLM experiments passed structural and experimental citation checks.
Assistant visual review found V1 and V3 1 MP incomplete, and V2, V3 2 MP and
the V3 crop factually incorrect. Independent human review is pending. Hosted application
answers and clickable citations remain untested. The
[latest sprint checkpoint](docs/sprint-2026-11-29.md) records current fixes, tests and
external gates. The [comprehensive sprint checkpoint](docs/sprint-2026-11-01.md)
preserves the earlier implementation and provisional retrospective labels. See
[retrieval evidence](evaluation/colab-results.md), [VLM evidence](evaluation/colab-vlm-results.md)
and [implementation evidence](docs/implementation-status.md).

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
and [integration strategy](docs/integration-testing.md). The
[release readiness review](docs/release-readiness.md) tracks each blueprint requirement
and the evidence needed to release. Coding rules and exclusive
ownership are in [AGENTS.md](AGENTS.md).

## Install and validate

Requires Node.js 24 and npm; no Python/GPU/provider account is needed for these checks.

On Windows, first run `. .\scripts\dev-environment.ps1` in each development terminal
to place supported caches/temp files on A: and inspect resource warnings. See
[development storage](docs/development-environment.md). Do not launch expensive
validation when the host lacks RAM, commit space or system-drive headroom.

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

The permitted Advanced Trees PDF was evaluated in Colab. Its exact source is now
recovered and CPU hash/render verification passed for all 20 pages. The original
FAISS/vector export is still unavailable for local replay of that experiment. Follow
[evaluation instructions](evaluation/README.md); the complete application milestone
remains pending until the entire workflow runs. Fixture/UI tests cannot substitute.
The [application runbook](docs/application-e2e.md) gives the required private PDF
location, offline preflight and exact ingestion-to-citation testing order.

For the confirmed free Colab T4 environment, the [FP16 notebook](notebooks/README.md)
has successfully processed all 20 Advanced Trees pages with real top-five FAISS
retrieval and separate LL evaluation. The downloaded reports were locally verified
and remain ignored. It preserves production locks and does not deploy API/worker or
call a VLM. Colab FP16 artifacts must not be relabelled as production BF16 indexes.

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

# PixelRAG AI

An AI visual document assistant: upload PDFs, search actual rendered page images,
ask questions, and open cited pages with their diagrams and handwriting intact.

**Status: Day 1 foundation only.** Contracts, database migration, design system and
development tasks are established. No running web/API/AI application, successful GPU
retrieval or completed AVL milestone is claimed. The seven-day MVP is the next phase.

## Repository

```text
apps/web/                   Next.js / TypeScript / Tailwind / shadcn/ui boundary
services/api/               FastAPI + Supabase authorization + durable worker boundary
services/ai/                Official PixelRAG / Qwen / FAISS / hosted VLM boundary
contracts/openapi.yaml      Single shared public and private HTTP contract
infrastructure/migrations/  Supabase SQL, ownership constraints and RLS
infrastructure/docker/      Container/deployment plan
tests/                      Foundation checks and integration test plan
evaluation/                 Real handwritten AVL milestone protocol
docs/                       Architecture, design, database and four agent tasks
```

Start with [architecture](docs/architecture.md), [design system](docs/design-system.md),
[database design](docs/database.md), [upstream verification](docs/pixelrag-verification.md)
and [integration strategy](docs/integration-testing.md). Coding rules and exclusive
ownership are in [AGENTS.md](AGENTS.md).

## Validate the foundation

Requires Node.js 24 and npm; no Python/GPU/provider account is needed for these checks.

```powershell
npm ci
npm run validate
```

These checks lint the contract and exercise foundation/database invariants using
embedded PostgreSQL with explicit Supabase schema/role stubs. They do not prove
Supabase Auth/Storage behavior, GPU compatibility or real document retrieval.
See the test files and integration strategy for the exact coverage and limitations.

Copy `.env.example` to a local ignored `.env` when configuring services. All values
are placeholders. Browser sees only the public Supabase configuration and API URL;
service-role, internal AI, database and provider secrets stay on the server. Runtime
startup commands will be added with the first implemented service; no empty service
scaffold is presented as runnable.

The initial SQL migration targets a **fresh disposable Supabase project**, not a plain
PostgreSQL database or an existing production project. Apply using a migration owner
after reviewing [database instructions](docs/database.md). Live apply is a separate gate.

## Develop in four workstreams

1. [Frontend Engineer](docs/tasks/01-frontend.md)
2. [PixelRAG Engineer](docs/tasks/02-ai.md)
3. [Backend Engineer](docs/tasks/03-backend.md)
4. [DevOps and QA Engineer](docs/tasks/04-devops-qa.md)

[Workstream instructions](docs/workstreams.md) define disjoint shared-workspace
ownership and optional isolated Git worktrees. Do not start broad feature work until
the foundation commit is reviewed. The integrator reviews cross-boundary changes.

## First functional milestone

Use an actual PDF containing handwritten AVL tree diagrams:

`Upload -> Render -> Qwen visual embeddings -> FAISS rotation retrieval -> image-grounded answer -> clicked PDF citation`

The private PDF and page-level expected answers have not been supplied. Follow
[evaluation instructions](evaluation/README.md); record real evidence and report this
milestone pending until the entire workflow runs. Fixture/UI tests cannot substitute.

## Before deployment

Choose a hosted vision-language provider/model and region/data policy, Supabase
project/auth settings, GPU hosting and measured capacity, immutable model revision
and compatible dependency locks. Provision secrets outside Git. See architecture
for decisions, limits and the seven-day sequence; [testing strategy](docs/integration-testing.md)
defines release gates. Vercel hosts the web; Python API/worker and private GPU AI
service run in containers.

Verified 2026-10-28 against [official PixelRAG source](https://github.com/StarTrail-org/PixelRAG/tree/cf91bd4fc6891a3530627a5304a3ca566e3160c2):
use Python 3.12+, Poppler for PDFs and an explicitly configured embedding backend.
Source inspection is not an installation or GPU runtime test.

# Container deployment boundary

Day 1 contains deployment requirements, not runnable application images. Add Dockerfiles
after service entrypoints and dependency locks exist; don't use placeholder health services.

| Process | Environment | Public ingress |
| --- | --- | --- |
| API | Python 3.12 CPU; JWT verification, DB/storage credentials | HTTPS public /v1 only |
| worker | Same backend image, independent queue process | None |
| AI | Python 3.12 Linux CUDA, Poppler, official PixelRAG + model cache | Private network only |
| web | Next.js on Vercel | HTTPS web |

The AI image must pin the verified upstream SHA and resolved inference dependencies,
use embed.backend=direct_gpu explicitly, and be tested against the host NVIDIA runtime.
Read docs/pixelrag-verification.md before choosing CUDA/Torch/Transformers versions.
Root training dependencies are not the inference lock. GPU sizing is unmeasured.

All runtime images run as non-root with read-only filesystem where possible, bounded
CPU/memory/temp disk, restricted egress, a writable per-job scratch directory and shared
model cache. Install PDF tooling at build time; never execute uploaded filenames as shell
commands. Set render timeout, pixel/page cap, model/query concurrency and cleanup traps.
FAISS artifacts are immutable trusted server products; verify hashes before loading.

Do not expose upstream PixelRAG ports, /tile, /status or /reconstruct publicly. AI service
requires internal authentication and a private network. API alone receives user requests;
worker owns durable PostgreSQL leases. Restarting a container must not lose queued jobs.

Before deployment add liveness (process alive), readiness (DB/service/model readiness),
structured redacted logs, queue-age/stale-lease metrics and provider timeout alarms.
Inject credentials via hosting secrets; never bake .env into image layers. The web build
receives only NEXT_PUBLIC_ values. Treat signed URLs as secrets and avoid logging them.

CI currently checks contracts and SQL invariants. Image builds, GPU inference, real
Supabase policies/storage, hosted VLM and deployed smoke tests are pending implementation.

# Container deployment boundary

Container definitions now use the implemented service entrypoints and committed CPU
dependency locks. Compose configuration is validated. Local CPU image builds were
attempted on 2026-10-29 after starting Docker Desktop. Registry TLS errors occurred
first; after a successful uv-image retry, both builds failed because Docker's internal
storage reported I/O errors and a read-only BuildKit metadata filesystem. A PostgreSQL
test-image pull also failed. Images/runs remain unverified; no destructive Docker
repair was attempted. Liveness is not GPU readiness.

| Process | Environment | Public ingress |
| --- | --- | --- |
| API | Python 3.12 CPU; JWT verification, DB/storage credentials | HTTPS public /v1 only |
| worker | Same backend image, independent queue process | None |
| AI | Python 3.12 Linux CUDA, bounded PyMuPDF renderer, official PixelRAG + model cache | Private network only |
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

CI definitions check contract/SQL/evaluator invariants, web typecheck/tests/build,
Python tests, actual repository/worker SQL through a wire bridge and CPU image builds.
Remote execution of these workflows has not been claimed. GPU inference, real Supabase,
hosted VLM and deployed smoke tests remain external release gates.

## Validate and run
From the repository root, after replacing `.env` placeholders and applying migrations:

```powershell
docker compose --env-file .env.example -f infrastructure/docker/compose.yaml config --no-env-resolution --quiet
docker compose --env-file .env -f infrastructure/docker/compose.yaml up --build
```

The base AI target is a CPU adapter/service image; model operations fail clearly until
the GPU dependency profile and reviewed model snapshot exist. It is useful for service
inspection, not a CPU substitute for Qwen inference. For a reviewed NVIDIA Linux host:

```powershell
docker compose --env-file .env -f infrastructure/docker/compose.yaml -f infrastructure/docker/compose.gpu.yaml up --build
```

Default startup brings up API and AI for inspection. The worker belongs to the
`processing` profile. After verifying the database, pinned runtime and a real
embedding/query on the configured private AI instance, explicitly start one worker
in a second terminal:

```powershell
docker compose --env-file .env -f infrastructure/docker/compose.yaml -f infrastructure/docker/compose.gpu.yaml up -d --build --scale worker=1 worker
```

Stop that worker before maintenance or changing its inference target. A successful
`/healthz` probe only establishes process liveness.

For AI on a separate cloud host while keeping the existing verified backend local,
use standalone `compose.cloud-gpu.yaml` and the [cloud runbook](../../docs/cloud-gpu.md).
It loads an AI-only secret file, reserves one GPU, mounts the pinned snapshot read-only
and binds port 8001 to loopback for SSH forwarding. Never publish it on all interfaces.

Set PIXELRAG_MODEL_HOST_PATH to the absolute host snapshot directory and
EMBEDDING_MODEL_REVISION to its reviewed commit. The read-only container mount ends in
that commit, matching the adapter's identity check. Configure EMBEDDING_MODEL_PATH
accordingly for non-Compose deployments. The GPU target now installs a hash-pinned
Linux CUDA runtime lock and hashed build constraints for the source-pinned upstream.
Resolution passed; image build, driver compatibility and real inference must still
be exercised on the selected host before deployment.

Only API port 8000 is published, on loopback. Put an HTTPS ingress in front for deployed
access; do not publish 8001. Web deployment uses Vercel with apps/web as root directory,
its committed npm lock, public variables only and the configured auth redirect.
The web contract generator reads ../../contracts/openapi.yaml, so Vercel must include
monorepo files outside the project directory; verify this setting/build before release.

Runtime credentials are injected through the ignored env file, not build arguments.
The base Compose file now interpolates the root `--env-file` into explicit per-process
allowlists instead of passing that complete file into every container. AI receives
Storage/internal/VLM/model settings, with no database/JWT/browser settings; API/worker
receive backend settings, with no VLM or model-download credentials. Legacy
`SUPABASE_SERVICE_ROLE_KEY` still maps to the canonical secret setting when the modern
key is absent/empty. All existing limits/defaults and the private network are retained.
CPU images run as UID10001, drop capabilities, have a read-only root and bounded tmpfs.
The AI model cache volume is writable; snapshot bind mount is read-only. Private index
artifacts remain in Supabase; no local persistent FAISS cache is currently implemented.
Initial Compose memory/CPU values are provisional, not measured throughput promises.

## Operations still requiring configured infrastructure
Monitor job age/retries/lease loss, OOM and provider latency/errors, plus cleanup jobs
stuck deleting. Configure a log formatter/collector to retain safe IDs and durations;
never log content, signed capabilities or credentials. Verify liveness separately from
DB/model/provider readiness. Test backups/restoration and network egress on the actual
host. The durable worker reclaims jobs and stale turns, but orphan-object/account and
failed-cleanup reconciliation still needs an operational schedule/runbook.

Sprint validation (2026-11-01): base, GPU-overlay and standalone cloud Compose
configuration passed, including a fixture-only legacy-key interpolation check. Docker
Desktop briefly exposed engine 29.7.2 after launch, but the CPU AI image build lost its
engine connection with an EOF during dependency download; the engine pipe then became
unavailable. No image/run/GPU success is claimed and no destructive repair was attempted.
Native API/AI wheel builds did pass with hashed build constraints; these do not
establish Linux container behavior, CUDA compatibility or genuine application inference.

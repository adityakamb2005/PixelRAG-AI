# PixelRAG integration evidence

Latest local evidence update: 2026-11-29 (Asia/Calcutta). **Historical evidence covers
live Supabase/API and real free T4 visual retrieval and isolated VLM generation.
The November 27 audit could not reconfirm live DB/JWKS/Storage connectivity.
Hosted application answers and the complete PDF-to-citation milestone remain
untested. No public deployment was performed.** Existing architecture, UI,
migrations and earlier commits were preserved. The current coordinated dependency
remediation and remaining GPU advisories are recorded in [runtime security](runtime-security.md).

## Recovered security, reliability and frontend sprint (2026-11-28–29)

The interrupted lifecycle changes and PDF helper were preserved. Startup resources
now close on partial initialization failure, and private exception details are
suppressed at API/AI/worker boundaries. Worker maintenance remains isolated from
job processing, and bounded idempotency expiration preserves active work and
unresolved upload cleanup. These milestones are committed independently.

The workspace now has persisted keyboard/pointer resizing, a responsive library
Sheet, away-scroll answer notification and actual PDF.js text/link layers. PDF
annotations allow only validated HTTP(S) links and bounded original-page
destinations; forms, scripting and active actions remain disabled. Cancelled
renders own detached nodes and cannot expose old text under a new page label.
Authorization, private source transport and original one-based page mappings are
preserved. Chromium verified fixture page 3 → 2 → cited page 3 navigation; this is
not genuine application inference or an authenticated production citation result.

Final frontend checks passed **89 unit tests, 6 Chromium tests**, strict types,
zero-warning ESLint and the configured Next.js 16.4.5 Turbopack production build.
Unchanged pre-interruption evidence was reviewed rather than repeated: **API 222**,
**AI 589 / 2 Windows permission skips**, **SQL runtime 12 / 1 opt-in skip**, plus
the separately successful original-PDF runtime case. Recorded November 28 web/root
audits and the 43-version CPU advisory scope returned zero findings; existing GPU
advisories remain release blockers. No new GPU/provider/live-service check ran.

See the [recovery checkpoint](sprint-2026-11-29.md) for commit scope, validation
receipts, resource measurements and remaining release gates. Historical sections
below retain their own earlier results and limitations.

## AI Storage transport completion (2026-11-27, base 257bfb9)

Upload acknowledgements/errors now stream with a 64 KiB cap and strict identity,
declared/actual length checks. Uploads and downloads have a 60-second absolute HTTP
budget including cleanup; immutable duplicate verification shares the upload budget
and still requires exact bytes. The synchronous Storage interface and existing
credential, checksum, ownership and publication contracts are preserved.

Ambiguous remote writes fail without returning a publishable build. Recovery after
a committed manifest with a failed acknowledgement requires the existing complete
manifest/index/page verification. Remote commit after cancellation remains possible;
fencing and orphan reconciliation stay mandatory. The bounded resolver is shared
with the VLM; native DNS and cooperative-cancellation limitations remain documented.

Final targeted Storage suites: **143 passed, zero failures/skips**, one existing
FAISS deprecation warning. Tests include actual renderer/FAISS mechanics with
explicit synthetic embeddings, not real inference. Broader AI/API suites were not
repeated; validation focused on affected Storage and engine paths. No infrastructure,
dependency/model pin, architecture or HTTP schema changed. The older Storage
transport gaps below are now historical;
GPU/VLM/application citation and dependency release gates remain open.

## Private AI boundary hardening (2026-11-27, base 88dd7e3)

Existing uncommitted A: development-environment changes were preserved and reviewed.
The bootstrap now handles commit counters above Int32 range and describes its
Docker behavior without asserting an unobserved engine state. No installation,
runtime relocation or Windows system setting was changed.

Hosted VLM replies now stream under a 1 MiB envelope cap and absolute provider HTTP
deadline, with bounded cleanup and a four-slot resolver budget that avoids waiting
on a cancelled DNS thread during per-request loop shutdown. Storage downloads use
identity encoding, strict declared/actual byte checks before growth and bounded
chunks. A pre-JSON ASGI guard limits private build/retrieve/answer requests to
16 KiB / 128 KiB / 4 MiB, retaining service authentication and safe error envelopes.
See [limits, rationale and remaining scope](runtime-security.md).

No OpenAPI/schema/dependency/model pin was changed. Tests use explicit fixtures;
no live Supabase/provider request, GPU inference or improved grounding result was
produced. Source-image preparation is outside the provider HTTP deadline, Storage
GET still uses its existing per-phase timeout, and Storage POST acknowledgement
buffering remains follow-up work. Historical V2 failure and pending V3/production
GPU-to-VLM-to-clicked-citation gates are unchanged. Prior November audit findings
in Next.js, API OpenTelemetry and the GPU lock remain unresolved and their upgrades
are deliberately deferred from this assignment.

Final local checks for this follow-up: **AI 483 passed / 2 Windows permission skips**,
**API 144 passed**, **script/environment tests 14 passed**. The AI/API suites ran
serially with A:-local logs and resource monitoring and did not cross their stop
floors. The final AI run includes resolver, cleanup and event-loop lifecycle
regressions plus maximum-schema wire-bound tests. All inference/provider/Storage
responses in these checks remain explicit fixtures. Full command scope, limits,
warnings and deferred checks are in the runtime-security record above.

The focused final review covered all 19 changed/new files and found no additional
material implementation defect. It added the permanent Git completion policy,
confirmed installed Next.js SWC cache semantics and repeated lightweight integrity
checks; unchanged AI/API suites were not rerun. Storage transport follow-up remains
separate, as described in the runtime-security record.

## Security and local integration follow-up (base 1f8d1df)

AI FastAPI/Starlette/Pillow now use compatible patched pins; CPU and Colab/CUDA
locks were regenerated without changing model/upstream/CUDA selections. Historical
Colab dependencies remain archived for verification; fresh experiments use a separate
security profile. All 20 source-image and upstream-resized RGB comparisons match.
PNG encoder differences are recorded explicitly for derived crops. The genuine V2
grounding failure remains preserved and V3 accuracy remains untested.

Canonical source-key checks and bounded, resumable Storage cleanup strengthen the
existing authenticated pipeline. CPU/test/build lock advisory checks are now a CI
gate. Extended GPU/experiment auditing still finds existing Torch/Transformers
advisories, so this is not production release approval. See the linked security
record for audit scope, Docker memory diagnosis and exact remaining milestones.

The dated sections below retain earlier checkpoints. The latest retrieval evidence
and current handoff are recorded at the end and in [Colab results](../evaluation/colab-results.md).

## Comprehensive sprint recovery (base 7da847f)

The interrupted 45-file working tree was preserved. Current implementation changes,
evidence provenance and external blockers are recorded in the
[sprint checkpoint](sprint-2026-11-01.md). The genuine v2 output is now verified as
structurally valid but factually wrong in assistant visual review. No improved v3
answer or full application GPU/hosted/clickable-citation success is claimed.

The checkpoint covers upload reservation fencing, retryable cleanup and late-write
grace, bounded upstream transports, stricter model/FAISS/page integrity, refreshed
conversation/history/PDF behavior, process-scoped deployment secrets and CI artifact/
dependency guards. Historical sections below describe their own earlier checkpoints.

Final sprint checks: AI **340**, API **131**, SQL runtime **11**, frontend unit **53**,
browser **4**, foundation/integration **31**, evaluator **3** passed. TypeScript,
ESLint, production web build, notebook schemas/empty outputs, CPU package compatibility,
API/AI wheel builds and local embedding snapshot checks passed. Full Chromium replaced
the intermittently stalled Windows headless-shell test mode. Read-only live PostgreSQL,
JWKS and private-bucket probes passed; no ingestion/inference was started. Runtime
dependency npm audit is zero; 7 moderate web development findings remain with no safe
legacy API-compatible patch. A broader Python check found existing Pillow/Starlette
runtime advisories, requiring a coordinated, compatibility-validated upgrade before
release. The AI pytest test extra was updated to 9.2.0 and retested; runtime/GPU
versions and model pins are unchanged. Docker config passed but the image build lost its engine
connection. Genuine v3 quality, production GPU/hosted inference and actual clicked
citations are still pending. See the checkpoint for exact scope and initial failures.

## Genuine VLM report and grounding review (2026-11-01)

The [first real VLM report](../evaluation/colab-vlm-results.md) was recovered from
Downloads, verified and preserved byte-for-byte in ignored local evidence. Its model
revision, manifest hash, original PDF/PNG hashes, actual retrieved page/row, structured
answer, experimental citation, timings, token limits and GPU memory fields passed
local consistency checks. A new bounded CPU render again matched all 20 source pages.
No local GPU inference or hosted provider request was executed.

The user-confirmed free T4 run loaded Qwen3-VL-2B-Instruct FP16 in 8.036826 seconds
and generated 143 tokens in 11.051244 seconds; peak allocation was 4.403 GiB. Assistant
visual review found a generally consistent but incomplete LL explanation: it omits
the visible node labels, explicit right-rotation direction and before/after links.
The raw model's grounded status remains distinct from independent human review,
which is pending. The private raw report is unchanged.

The original prompt is preserved; a versioned grounding revision asks for readable
identifiers, relevant-figure isolation and explicit uncertainty without supplying
expected node values or an answer. New experiment reports record prompt version/hash.
The revised prompt has not run on GPU. Hosted compatibility tests use explicit
OpenAI-protocol fixtures for the validated model name; no endpoint/revision entitlement
is inferred. Stricter JSON parsing rejects ambiguous keys/constants and blank answers.
Citation regressions verify that live source membership and authenticated database
scope, not UUID format, control persistence/signing. No architecture, HTTP contract,
embedding pin, production lock or deployment configuration changed.

### Validation for the generation report and citation boundaries

| Check | Current result and scope |
| --- | --- |
| Root install/validate | `npm ci` and `npm run validate` passed: OpenAPI, 28 foundation/integration checks, 3 evaluator tests. |
| API | 83 tests passed, including experimental UUID replay/source-signing denial and legitimate live UUIDv5 acceptance. |
| AI | 279 tests passed, including 44 generation-evidence parser/import checks and Qwen-shaped protocol/strict JSON regressions. The targeted 28 notebook safety tests also passed after adding prompt-receipt coverage. Two existing third-party deprecation warnings remain. |
| SQL runtime | 5 passed with the original private PDF, real isolated repository/worker SQL and explicit Auth/Storage/AI fixtures. No live model output or publication. |
| Frontend | Strict types, ESLint, 31 unit tests, 3 temporary loopback browser fixture tests and production build passed. Fixture navigation is not a real application citation evaluation. |
| Notebook/packages | Existing/new notebooks validate with empty outputs; new notebook schema passed. API 33 and AI 26 installed CPU packages pass `uv pip check`. |
| Dependency audit | Zero runtime findings; 7 existing moderate development-tool findings, no high/critical findings. No dependency changes or major upgrades. |
| Actual PDF/evidence | Original PDF and all 20 fresh rendered PNGs match earlier hashes; unchanged generation bytes/source mappings/answer contract verified locally. |
| External readiness | Offline configuration inspection still identifies missing production embedding runtime/snapshot and hosted VLM configuration. V2 GPU generation, human review, private production GPU service, hosted inference and genuine clicked citations are pending. |

## Separate free VLM experiment preparation (checkpoint 451338c, 2026-11-01)

The next private-notes experiment is ready in
[pixelrag_colab_vlm.ipynb](../notebooks/pixelrag_colab_vlm.ipynb), with the
[free-resource/privacy decision and run instructions](free-vlm-experiment.md).
Generation has **not** run. The notebook uses a separately pinned, public
Qwen3-VL-2B-Instruct checkpoint inside interactive free Colab; production continues
to use its unchanged hosted-VLM interface and pinned Qwen embedding implementation.
Free Gemini's confidential-input prohibition prevents assuming it is suitable for
these private notes. No paid resources or provider uploads were used.

Preparation validates the genuine report pair, original PDF hash and actual retrieved
rank-one PNG, then builds an ignored private bundle. The actual bundle's notebook
extraction/input-verification path passed locally and selected original page 7 from
the existing ranking. No label selects the generation source. Ten small generation
snapshot files were hashed against immutable upstream data; the single weight digest
was obtained from upstream LFS metadata. Downloading/verifying those weights and real
T4 generation remain pending. FP16/SDPA, memory preflight, visual/token bounds,
nonfinite-logit checks and strict existing answer/citation schema checks are prepared.

Current offline validation: root `npm ci` and `npm run validate` passed (OpenAPI,
28 foundation/integration and 3 evaluator tests); API 78 and AI 218 tests passed,
including 28 new isolated-experiment safety/contract tests. SQL runtime 5 passed with
the original private PDF and explicit fail-only AI. Frontend strict types, ESLint,
31 unit tests, 3 browser fixture tests and production build passed. Browser fixture
servers were temporary loopback-only listeners. Existing and new notebook validation
passed with empty outputs (new notebook: 13 cells / 6 code cells); `nbformat` schema
validation also passed. Installed API/AI CPU packages passed `uv pip check` (33/26
packages). Frontend runtime audit reports zero findings. Existing third-party Python
deprecation warnings remain. No production dependencies or locks changed.

These checks exercise interfaces and failures, not actual generation or diagram
comprehension. Experimental UUIDs are not authenticated application citations.
Human grounding review, real hosted answers, production GPU integration and genuine
clickable citations remain pending. The full application milestone is unchanged.

## Confirmed integration fixes

- Corrected the ignored local DATABASE_URL after the database password was updated.
  An unescaped @ in the password was interpreted by asyncpg as the credential/host
  delimiter. Percent-encoding restored the connection without displaying the password.
- Added startup validation that rejects an ambiguous unescaped credential delimiter,
  with a regression test confirming errors do not echo credentials.
- Added a redacted PostgreSQL error handler. Connection/resource failures and pooler
  authentication circuit breakers return retryable HTTP 503 with Retry-After and
  CORS headers; SQL defects remain HTTP 500. Existing request idempotency is preserved.
- Restarted only the identified PixelRAG API processes with the current root .env.
  No migration was rerun and no real ingestion job was submitted.

The first schema check succeeded, but subsequent connections encountered the pooler
authentication block and then 28P01. After the user updated the database password and
the local URI escaping was corrected, the complete live checks passed again. Those
initial failures are not being reported as successful connection attempts.

## Live verification

| Check | Result and limit |
| --- | --- |
| API GET /healthz | HTTP 200 on 127.0.0.1:8000 after restart. Process liveness only. |
| PostgreSQL | Connected to the intended buqndechebpkatgaqugv project; read-only verification succeeded. |
| Application schema | All eight required tables exist with RLS enabled. scripts/verify-database.sql passed, including grants, ownership FKs, runtime indexes, idempotency uniqueness, enqueue privileges and private Storage guard. |
| Storage buckets | documents, page-images and retrieval-artifacts exist and are private, confirmed through SQL and the actual Storage HTTP API. |
| CORS | Both localhost:3000 and 127.0.0.1:3000 preflights accepted; an unauthorized origin rejected. Authenticated responses carry the allowed origin. |
| Real Auth/JWT | Two temporary email-confirmed accounts signed in with passwords; actual JWTs verified against live JWKS; authenticated document/conversation list requests returned 200; forged signatures returned 401. No emails were sent. |
| Deployed ownership/RLS | Actual deployed policies returned only each owner's temporary document metadata and rejected browser mutation/cross-owner FK linkage. These were explicitly synthetic SQL authorization fixtures in a transaction that was rolled back. |
| Private object access | An actual temporary 1x1 PNG uploaded with the server key. Direct owner, foreign-user and anonymous reads were denied; a foreign delete attempt left its bytes intact. Server cleanup succeeded. This was a Storage security fixture, not retrieval evidence. |
| Missing sources/private routes | Missing source signing returned 404; the public API did not expose the private AI route. |
| Worker | Actual worker loop ran idle for 12 seconds against Supabase without error. Queue was empty; worker was stopped afterward while AI processing is unavailable. No job claiming with real work or live retry/publication is claimed. |
| Private AI listener | Temporary loopback service returned health 200, rejected missing/wrong tokens with 401, and accepted the current token far enough to return expected 422 for an empty invalid body. Stopped after probe. No model/provider operation ran. |

All temporary Auth users were deleted, the PNG was removed, and SQL metadata fixtures
were rolled back. The private cleanup manifest was removed after successful cleanup.
No PDF, processing job, FAISS index or model output was fabricated for these checks.
Real browser signup/callback/recovery and signed-URL expiry still need deployment tests.

## Automated checks executed

| Command/check | Result |
| --- | --- |
| Root npm ci using ignored A-drive cache | Passed; 11 packages, audit reported zero vulnerabilities. |
| Root npm run validate | OpenAPI lint passed; 26 foundation/integration checks and 3 evaluator tests passed. |
| API pytest services/api/tests -q | 41 passed, including the new database outage/CORS and URI-redaction regressions. |
| Root npm run test:runtime | 4 passed, actual asyncpg/repository/worker SQL through a serialized PGlite wire bridge. Auth/Storage/AI remain explicit doubles in this harness. |
| AI pytest services/ai/tests -q | 48 passed; 2 third-party deprecation warnings. Actual rendering and FAISS mechanics; embedding adapters and provider transport are fixtures. |
| Web TypeScript, ESLint, unit tests | Passed under existing temporary Node 24.15.0; zero lint warnings; 26 unit tests passed. |
| Web production build | Passed under bounded Node memory/worker settings. |
| Web fixture browser checks | 3 passed (39 seconds), covering desktop/mobile, fixture PDF page-3 navigation, signed-source refresh, theme and keyboard auth. Screenshots inspected. This does not demonstrate live retrieval. |
| Docker Compose config | Passed using .env.example with no environment resolution. |
| Documentation/whitespace checks | Relative Markdown links and git diff --check passed after final documentation edits. |

Initial AI collection attempts failed with host MemoryError, frontend lint hit native
OOM, and the first browser startup exited before tests. Serialized checks, one test
worker, bounded Node heap and OMP/OPENBLAS/MKL thread limits allowed successful reruns.
No system settings or unrelated processes were changed. Earlier Docker image builds
failed on Docker storage I/O/read-only filesystem errors. In this run Compose syntax
passed, but a Docker engine-info probe stalled and was stopped; images were not
rebuilt. No destructive repair was attempted. CPU/GPU image runtime and remote CI
are not claimed.

## Runtime and AI readiness

API is running on loopback port 8000. Frontend was restored on port 3000 (PID 10980)
with HTTP 200/no-store; fixture listeners on 3101/3199 are stopped. The
worker and temporary AI probe are stopped. Start exactly one worker only after the
real AI service can process documents. Queue/retry/fencing tests above do not establish
multi-connection deployed race correctness.

This host has Intel Iris Xe graphics and no NVIDIA CUDA tooling. The CPU AI environment
has FAISS/PyMuPDF, but lacks torch, transformers and the official PixelRAG distribution.
EMBEDDING_MODEL_PATH/REVISION and VLM_BASE_URL/API_KEY/MODEL are still placeholders;
no pinned local Qwen snapshot is available. The reviewed upstream SHA remains
cf91bd4fc6891a3530627a5304a3ca566e3160c2. See
[AI installation](../services/ai/README.md) and
[source verification](pixelrag-verification.md).

No authorized Advanced Trees/AVL PDF was found in the project, attachments or matching
Trees filenames in Downloads/Documents. No real visual embeddings, semantic retrieval,
VLM answer, citation accuracy or latency benchmark exists from this run.

## Exact next actions

1. Preserve the verified, percent-encoded connection configuration in ignored .env.
   Do not rerun migrations 0001/0002. Never put credentials in chat, Git or public variables.
2. Provision a private Linux NVIDIA host and reviewed Qwen snapshot, install source-
   pinned official PixelRAG and the tested CUDA dependency lock, and set the immutable
   model path/revision. The provisional 16–24 GiB sizing still needs measurement.
3. Configure a reviewed image-capable hosted VLM account/model, data policy and spend
   cap. The current image transport requires an OpenAI-compatible endpoint and JSON
   responses. No provider credentials or paid infrastructure are inferred.
4. Start private AI, verify real model readiness, then one separate durable worker
   with the same root environment/internal token. No automatic model/text fallback.
5. Supply a permitted Advanced Trees/AVL PDF and expected 1-based pages. Run the
   [evaluation protocol](../evaluation/README.md), including the LL-rotation diagram
   question, then click citations in the real browser. Record actual pages, latency
   and grounding; fixture browser page navigation is separate evidence.
6. Complete live lease/delete/restart races, source URL expiry, orphan/account cleanup,
   shared ingress limits, monitoring, backup restore and target CPU/GPU container
   checks before any public deployment. See [deployment runbook](deployment.md).

## Commits

- c3ee05e — database URI validation and redacted, CORS-preserving outage responses.
- Earlier validated integration commits remain intact, including c4f1d47, 07980fe,
  93d44cf, 66ca865, e0d3981 and 3e8b5fb. Final evidence documentation is committed
  separately after listener and cleanup checks.

## Cloud GPU preparation follow-up, 2026-10-29

The interrupted run had left no uncommitted implementation. This follow-up preserves
the verified backend/frontend and introduces deployment preparation only:

- Immutable Qwen model manifest at revision `9f2f7e710d6d81056aa5c0a4f04764fec6bb7bda`,
  explicit bounded artifact download/verification and optional real GPU smoke tooling.
- Hash-pinned Linux CPython 3.12 / CUDA 12.9 runtime and upstream build profiles;
  existing CPU locks unchanged. Source-pinned PixelRAG built/installed in an isolated
  environment and its git metadata checked; service wheel contents checked too.
- Standalone AI cloud profile with one GPU, read-only snapshot, AI-only secrets and
  loopback port for encrypted SSH forwarding. Existing Supabase buckets persist FAISS
  artifacts; no new database/vector store or public HTTP contract was introduced.
- [Cloud staging instructions](cloud-gpu.md) for an L4/8-vCPU/32-GiB/100-GiB starting
  allocation, provider compatibility, persistence, readiness and acceptance tests.

Executed checks: root `npm ci` (zero audit findings), `npm run validate` (OpenAPI,
27 foundation/integration and three evaluator tests), `npm run test:runtime` (four
repository/worker SQL tests with Auth/Storage/AI doubles), and AI pytest (59 passed,
two third-party warnings). Base+GPU and standalone cloud Compose configuration
validation passed with template values; `git diff --check` passed. These are
preparation/CPU checks, not GPU image installation or inference results.

No paid host was provisioned. No full model weights or provider credentials were
obtained, no worker was launched and no real Qwen/VLM/LL-rotation result exists.
Remaining actions: approve provider/region/budget, supply approved host access and
VLM credentials/data policy, follow the host build/readiness and encrypted-tunnel
steps, then start one worker and run the permitted annotated PDF acceptance workflow.

## First-inference readiness audit, 2026-10-30

Starting commit: `15c4e68`. The existing application, model, dependency locks and
deployment configuration were preserved. Documentation now supplies the missing AWS
quota/security setup sequence, bounded PDF/vector probe commands and detailed
Advanced Trees upload-to-citation procedure. The original implementation order is
retained without a fixed completion deadline. No paid resource was provisioned.

Rechecked the immutable Hugging Face revision and all ten non-weight runtime files
against their recorded sizes/SHA-256 values. The weight size/hash also matches the
immutable LFS metadata. Official Torch wheel metadata matches all 16 exact CUDA/Triton
dependency pins, including cuDNN 9.10.2.21. The pinned upstream has an explicit FP32
Conv3d patch-embedding workaround for that cuDNN version; actual L4 performance still
needs measurement. No confirmed source/API compatibility blocker was found.

The complete 11-file runtime snapshot is now present under ignored
`.local/models/embedding/9f2f7e710d6d81056aa5c0a4f04764fec6bb7bda`. The first large
transfer was interrupted before completion. A resumable transfer then completed;
the full 4,255,140,312-byte weight file matched SHA-256
`c73fa9caeddeb3ff831d46c085a7a5708343248ca777e90f2d486964464509c1`, and the committed
snapshot verifier returned `files: 11, verified: true` for all 4,271,028,116 bytes.
No model was loaded and no CUDA package was installed on the Intel host. The snapshot
is excluded from Git; runtime configuration remains a separate host setup step.

Private model mounts, owner/document/version FAISS persistence, image hashes/page
identity, loopback/SSH networking, internal Bearer authentication and AI-only secret
separation were reviewed. The configured template remains an optional compatible
vision provider baseline, not a verified account or live generation result. Its
GPT-4.1 mini snapshot retires on 2027-01-14; no provider/model was replaced.

Fresh checks in this audit:

| Check | Result and scope |
| --- | --- |
| Root npm ci / npm run validate | Passed; zero audit findings, OpenAPI lint, 27 foundation/integration and 3 evaluator tests. |
| API tests | 41 passed. |
| AI tests | 59 passed, two existing third-party deprecation warnings. Real CPU rendering/FAISS with explicit fake embedding/provider boundaries. |
| SQL runtime tests | 4 passed; actual repository/worker SQL, serialized wire bridge and explicit Auth/Storage/AI doubles. |
| Python dependency checks | API 33 and AI 26 installed CPU packages compatible. Does not validate a CUDA installation. |
| Full model snapshot | All 11 files verified, including the complete safetensors SHA-256; weights remain under ignored .local. |
| Local GPU readiness CLI | Expected exit 1 with `embedding_dependencies_missing` after snapshot verification; no fallback/model load attempted. |
| Frontend | Node 24 npm ci, unchanged API generation, TypeScript, ESLint, 26 unit tests, production build and 3 fixture browser checks passed. |
| Compose / documentation | Base+GPU and standalone cloud configuration passed with template values; four Bash blocks syntax-checked, both AI CLI help checks passed, relative links/whitespace checked. |
| Local environment inspector | Expected exit 1: local embedding configuration and hosted VLM configuration remain missing. Other configuration groups classified as configured; no live connection claim. |
| Container execution | Blocked: Linux engine named pipe absent; Docker Desktop start timed out after 30 seconds. No image build/runtime pass claimed; no reset/prune/repair performed. |

The first frontend unit run had one five-second citation-navigation timeout. The
serial rerun with a 15-second deadline passed all 26. The initial web npm command used
system Node 25, so installation/checks were repeated explicitly under Node 24; existing
ESLint peer-range warnings remain. No frontend source/lock changes were needed.

No matching Trees/AVL PDF was found in Downloads, Documents or Codex attachments.
Permission, handwritten page labels, an approved GPU host, provider credentials and
actual runtime evidence remain external requirements. AI/worker and fixture listeners
remain stopped. No model inference, semantic recall, provider answer or LL citation
accuracy is claimed by these CPU/fixture checks.

## Free Colab T4 notebook preparation, 2026-10-30

The user confirmed Tesla T4, 14.56 GiB available GPU memory, Python 3.13.16 and
Torch 2.11.0+cu130/CUDA 13.0. The new [interactive notebook](../notebooks/README.md)
checks that profile, the matching torchvision 0.26.0+cu130 and actual free GPU memory.
It explicitly loads the same pinned Qwen checkpoint in FP16 with SDPA; the existing
PixelRAG image/query methods are inherited unchanged. Only the experimental model
loader is overridden, avoiding the upstream loader's hard-coded BF16 path on T4.

Production Python requirements, application code, CUDA/CPU locks, model/source pins,
architecture and UI remain unchanged. A separate 31-package hash-pinned Python 3.13
profile installs non-CUDA dependencies into an isolated target; the production
service package is not installed with a Python-version bypass. Actual source/input
uploads remain local to the free notebook session. No credentials or service listener
are needed. Reports/vectors remain private and separate from BF16 production indexes.

Offline checks passed: nbformat 5.10.4 schema validation, all seven code cells compiled
with empty outputs, dependency pin/hash/no-CUDA boundary checks, Python 3.13 Linux
wheel resolution/hash metadata audit, 81 AI tests (including 22 new experiment checks),
41 API tests, root npm ci/OpenAPI/27 foundation + 3 evaluator tests, and four SQL runtime
tests. The two existing AI third-party deprecation warnings remain. New tests cover
low-memory and runtime/dtype failures, malformed embeddings, untrusted source archives,
snapshot failure before loading and actual bounded CPU PDF page mapping. Fake CUDA
interfaces in those unit tests are explicitly not real inference evidence.

The notebook contains no recorded GPU outputs. Real Colab native imports, FP16 image/
text vectors, measured memory/latency and numerical stability require running it in
the confirmed free session. A one-image FAISS round trip cannot establish LL recall,
VLM answers or citation accuracy. No paid resource, worker or hosted model was started.

## User-confirmed free T4 smoke and all-page retrieval preparation

The user has now successfully executed notebook commit `8d2a6ef` on the free Tesla T4
(14.56 GiB VRAM) with the same Qwen revision and verified model checksums, in FP16.
Reported measurements: model load 19.65 seconds, image embedding 3.87 seconds and query
embedding 0.68 seconds; image/text vectors both 2048-dimensional; FAISS round trip passed.
The PDF had 20 pages, but only page one was embedded. These are the user's actual
single-page observations, not timings measured by this local CPU test run or evidence
of semantic retrieval/VLM performance.

The updated notebook prepares the next ₹0 experiment: render every original page,
embed all 20 real images sequentially with the existing FP16 PixelRAG implementation,
save/reload an exact normalized FAISS index, search the LL/RR/LR/RL/balance queries and
show actual top-five page numbers/scores/previews. Stable row-to-page mappings, source/
image hashes, indexing/query wall times and per-stage GPU counters are saved as private
portable JSON with relative image paths. No production code, architecture, dependency
lock, authentication or GPU deployment configuration was modified.

Raw `retrieval.json` is persisted before separate labels are accepted. The known LL
page 7 appears only in the notebook's post-search evaluation configuration. Search
accepts no expected-page or answer fields. `evaluation.json` binds raw/PDF hashes and
computes Hit/Recall@1/3/5 and reciprocal rank@5; unannotated other queries remain pending
and excluded from aggregate means. Changing labels cannot change FAISS bytes or hits.
Crop-tile retrieval is not added because the existing application adapter uses whole
PDF pages. No new all-page GPU results, rankings, metrics or VLM answers are claimed.

Offline validation for this extension passed: 119 AI tests (including 36 new retrieval
mechanics/evaluation cases and two dependency-reuse cases), 41 API tests, root npm ci,
OpenAPI lint, 27 foundation/integration + three evaluator tests, and four SQL runtime
tests. Actual CPU rendering of all 20 generated parser-fixture pages and actual FAISS
mechanics ran; GPU/model doubles and synthetic vectors in tests remain explicitly
separate from semantic evidence. Notebook schema validation and all 12 code cells
passed with empty outputs. Production source/locks/configuration stayed unchanged.

## Real all-page retrieval evidence imported, 2026-11-01

Resumed at `7e19729` with a clean working tree. The requested private directory initially
had no JSON reports. Located the user's actual downloads and imported one matching pair
to ignored `.local/evaluation/colab/`. All four evaluation downloads were byte-identical.
The reusable `scripts/import-colab-results.py` preserves original bytes and verifies
raw-report/PDF SHA references, pinned revisions, all 20 page mappings, 2048-dimensional
IndexFlatIP metadata, sorted actual rankings, timing/memory aggregates and exact
recomputed evaluation output. It rejects duplicate JSON keys, nonfinite scores,
altered metrics, unsafe mappings and different existing destination reports.

The user-executed T4 FP16 run retrieved LL page 7 at rank 1 with similarity
0.412353128; remaining top-five pages are 8, 6, 3, 2. Hit/Recall@1/3/5 and reciprocal
rank@5 are 1.0 for **one labelled LL question**. Four other measured queries remain
unlabelled/null. Actual page embedding time is 17.303438 s; indexing including model
load is 43.454356 s; LL embedding + search is 0.311732 s; peak allocated memory is
4.2256 GiB. See [full redacted measurements](../evaluation/colab-results.md).

This work validates the reports locally; it does not claim a new GPU run. Report hashes
prove consistency, not independent provenance or availability of referenced artifact
bytes. The matching original PDF, index.faiss, embeddings.npz and 20 page PNGs are not
available in the checked private locations. A checked academic PDF candidate did not
match the report hash and was not substituted. No document, embedding, weight or raw
evaluation report was added to Git.

The normal application ingestion and answer paths already exist and were reviewed:
authenticated upload → durable claim → private AI build → immutable scoped artifacts
→ lease-fenced publication → scoped retrieval → authorized image-only VLM → validated
citations. UUID5 page identity, one-based original page number and index version survive
the handoff. The new local planning helper can validate prospective canonical Page and
BuildRequest mappings; it always records publication/job scope as unverified. It makes
no network/SQL writes and invents no production fingerprint or ready state.

Colab FP16/Python 3.13 vectors must not be relabelled as production BF16/Python 3.12
indexes. The production fingerprint currently omits explicit dtype/framework versions;
any later FP16 adoption needs deliberate profile identity and compatible live query
embedding validation first. Production model, contracts, auth, locks, UI and deployment
configuration were preserved. No additional production-path defect was confirmed by
the review, and no paid resource, worker, tunnel or persistent listener was started.

Remaining external gates: recover exact private source/artifact bytes; execute the
intended ingestion path on a compliant available GPU service; configure a genuinely
free compatible hosted VLM with approved private-note handling; manually assess the
image-grounded answer and actual browser citation navigation. The existing API evaluator
and detailed commands are in [the handoff procedure](../evaluation/colab-results.md).
The full Colab export is needed for replaying that run; normal ingestion can rebuild
images/vectors from the original PDF and does not require adopting Colab artifacts.

### Offline validation for this checkpoint

| Check | Result and scope |
| --- | --- |
| Root npm ci + npm run validate | Installation and OpenAPI lint passed; 27 foundation/integration and 3 evaluator tests passed. |
| AI suite | 161 passed, including 42 evidence-import tests; two existing third-party deprecation warnings. Synthetic report/vector fixtures are not semantic evidence. |
| API suite | 41 passed, including JWT, ownership, source and citation failures. |
| SQL runtime | 4 passed; actual repository/worker SQL with explicit Auth/Storage/AI doubles and serialized connections. |
| Python dependency compatibility | API 33 and AI 26 installed CPU packages passed uv pip check. No CUDA installation claim. |
| Notebook | nbformat schema valid; 24 cells, 12 compiled code cells, empty outputs; 31 isolated non-CUDA package pins retained. |
| Web | Node 24 npm ci, API type generation, TypeScript, ESLint, 26 unit tests and production build passed using non-secret public build fixtures. |
| Browser fixtures | 3 passed (40.1 s): desktop/mobile citation navigation, signed-source refresh and keyboard auth against explicit fixtures. Temporary listeners stopped; no real document/VLM claim. |
| Private evidence / Git | Canonical reports reverified idempotently; .local report/receipt/plan paths ignored; no tracked PDF, FAISS, NPZ, safetensors, .env or .local files. Whitespace checks passed. |
| Environment inspection | Expected exit 1: application embedding configuration and hosted VLM configuration remain missing/invalid. A locally cached snapshot is not configured GPU inference. |
| npm security audit | Root install: zero findings. Web audit: 17 moderate findings, zero high/critical, in development-tool dependency chains through minimatch (GHSA-g3hv-75wg-m249). Existing ESLint peer warnings remain. No automatic fix/downgrade or lockfile change was applied. Security dependency review remains open. |

These checks do not rerun live Supabase/security probes, GPU inference, VLM calls or
real PDF navigation. Earlier live verification remains separately recorded above.

## Authenticated pipeline hardening, resumed 2026-11-01

Resumed the interrupted work on `main` at `4d11058`: inspected all 11 modified tracked
files and four new files and preserved their implementations. The remote was fetched
and confirmed synchronized before preparing the new commit. No reset, restore,
cleanup, migrations or architecture/contract changes were performed.

Three reproduced integration defects are fixed:

- Worker manifest validation now requires an exact integer vector count equal to the
  mapped page count. Extra FAISS rows previously passed worker validation but produced
  an index rejected by the whole-page AI loader. Regression tests ensure malformed
  coverage fails before object verification, stage advancement or publication.
- Empty/filtered hosted VLM `choices` now produces the safe `invalid_vlm_response`
  error instead of an uncaught `IndexError`. Malformed content and missing fields are
  also tested without logging provider content. Citation allowlist enforcement remains.
- PDF citation navigation now rejects a page absent from the actual original PDF.
  The previous clamp could display its last page under a different cited page number.
  It no longer calls PDF.js for an invalid page; authorization/page-membership checks
  and the existing UI layout remain intact.

The new offline `scripts/verify-evaluation-pdf.py` first checks the exact source hash
against the validated Colab reports, then uses the existing bounded renderer to compare
all 20 page mappings, dimensions and PNG hashes. Its receipts/renders are restricted
to fresh ignored `.local/evaluation/` directories. It performs no upload, model call,
publication or mock inference. Five tests use generated parser PDFs; these are not
Advanced Trees evidence. The actual command currently fails safely with
`original_pdf_missing`, because no candidate matching the evidence hash was found.
Required input: `.local/evaluation/colab/advanced-trees.pdf`.

The frontend dependency fix is deliberately narrow: only minimatch 10.2.6 consumers
that use its named-export/class API move to the minimum patched version 11.0.1.
This is a targeted transitive major update, with consumer-resolution/glob regression
tests; direct dependency versions remain unchanged. Legacy callable CommonJS branches
are preserved rather than forced onto an incompatible API. Audit details and remaining
findings are in [the web package notes](../apps/web/README.md).

The [application runbook](application-e2e.md) records exact CPU preflight and authenticated
upload/worker/retrieval/VLM/browser steps, the current private source requirement and a
documentation-verified free Gemini candidate using the existing hosted HTTP transport.
Actual account entitlement, provider JSON/citation behavior, permitted data handling
and compatible private GPU inference remain external checks. No paid service, public
tunnel, ingestion worker or live VLM call was started. Qwen, FAISS, production GPU
configuration, authentication and API contracts remain unchanged.

### Completed validation after resuming

| Check | Result and limit |
| --- | --- |
| Root npm ci + npm run validate | Passed; OpenAPI lint, 27 foundation/integration checks and 3 evaluator tests. |
| API tests | 46 passed, including exact whole-page vector coverage and rejection before worker publication. |
| AI tests | 170 passed; includes malformed/filtered provider output, private report verification and five new PDF preflight tests. Two existing third-party deprecation warnings remain. |
| SQL runtime | 4 passed; actual repository/worker SQL tests exercise owned upload/enqueue, citations, stale leases, deletion and retry. Auth/Storage/AI are explicit doubles, not live service evidence. |
| Python dependency checks | API 33 and AI 26 installed CPU packages passed uv pip check; no production CUDA validation claim. |
| Frontend | Node 24 npm ci, unchanged API generation, TypeScript, ESLint, 31 unit tests and production build passed. Non-secret public fixtures were used for the build. |
| Browser fixtures | 3 passed, covering desktop/mobile citation navigation, source refresh and keyboard authentication. Temporary fixture listeners stopped. |
| Notebook | Schema validation and all 12 code-cell compilation checks passed with empty outputs; model/source/dependency pins retained. No new notebook/GPU execution. |
| Dependency audits | Root: zero findings. Web full audit: 7 moderate, zero high/critical (down from 17). Web production-only audit: zero findings. Legacy dev-tool minimatch branches and existing ESLint peer warnings remain open; no force fix or broad upgrade was applied. |
| Real PDF preflight | Expected exit 1 with original_pdf_missing. Two scoped local candidates did not match the evidence SHA; no replacement was used. |
| Environment inspection | Expected exit 1 for missing/invalid application embedding and hosted VLM configuration. Existing model cache and old Colab results do not establish service readiness. |
| Private evidence | Original report pair reverified; ranks/metrics unchanged. Private PDF/vector/weight/report paths remain ignored and excluded from the commit. |

Production build regenerated `next-env.d.ts` using production type paths, preserving
the generated form present in the interrupted work. No private document, new inference
result or live VLM response was created. The next milestone remains the exact permitted
PDF through real authenticated ingestion, compatible private Qwen inference, a genuinely
free authorized hosted VLM and manually verified original-page citations; follow
[the application procedure](application-e2e.md).

## Exact source PDF recovered and verified, 2026-11-01

Starting from clean commit `dc09bbf`, hashed 31 PDF candidates in the project,
external private sibling location and Downloads. One exact match was found under
ignored local storage with a doubled `advanced-trees.pdf.pdf` suffix. Its SHA-256
matches both the user-supplied fingerprint and the validated Colab source identity.
Preserved that file and copied it without overwriting to:

`A:\PixelRAG-AI.local\evaluation\colab\advanced-trees.pdf`

The source is 15,297,138 bytes. Actual bounded CPU preflight passed for all 20 pages
at 200 DPI: sequential original-page/FAISS-row mapping, dimensions and each PNG hash
match the genuine Colab report. The external-default-path run passed independently
with a fresh ignored output directory. The private verification receipt now confirms
source-PDF and page-image bytes. No new inference, live upload or VLM call occurred.
No matching original Colab FAISS/NPZ bytes/result archive was found, so local replay
of that specific real vector index is still unverified.

Fixed the offline helper's path mismatch: its PDF default now prefers the requested
external sibling directory while retaining the earlier internal ignored canonical
path when the external source is absent. An invalid external source fails rather
than being masked by a legacy copy. Added four path-selection regressions. The prior
missing-PDF CLI test also depended on the production default output being absent;
it now selects its own unused private output path and leaves real receipts intact.

Added an opt-in SQL-runtime probe for the actual private PDF. It uses the existing
ASGI API/repository/worker code and real isolated PostgreSQL SQL to verify uploaded
hash/size/owner path, missing-session and foreign-owner denials, durable enqueue/claim,
and unavailable-AI retry/backoff without publishing pages or marking ready. The AI
boundary deliberately fails and generates no embedding, index, retrieval or answer.
Test cleanup removes its own isolated records/in-memory objects. Auth/Storage remain
explicit test doubles, so this does not claim live Supabase/JWT/Storage validation.

Ordinary SQL tests explicitly skip this private-input probe; opting in requires both
a local PDF path and SHA-256 from verified evidence. A wrong-hash invocation was
executed separately and failed with the expected private_pdf_checksum_mismatch code
before upload, rather than being counted as a passing ingestion test. See the
[runtime instructions](../tests/integration/README.md) and
[current application procedure](application-e2e.md).

The private PDF and generated images/receipts remain outside Git. Qwen/FAISS, API
contracts, production GPU configuration, architecture and dependency locks are unchanged.
No production ingestion job/service, public tunnel, paid resource or hosted answer
was created. Production GPU inference and a configured permitted free VLM endpoint
remain the next external requirements.

### Validation of the recovered-input checkpoint

| Check | Result and scope |
| --- | --- |
| Real source/preflight | SHA-256 matches user and Colab evidence; all 20 actual page PNG hashes/dimensions/mappings verified at 200 DPI. Original source preserved; verified copy outside Git. |
| Root validation | npm ci and npm run validate passed: OpenAPI lint, 27 foundation/integration checks and 3 evaluator tests. |
| API suite | 46 passed. |
| AI suite | 174 passed, including nine PDF preflight/path/isolation tests; two existing third-party warnings. |
| Ordinary SQL runtime | 4 passed, 1 private-PDF probe explicitly skipped. |
| Opt-in real-PDF SQL runtime | 5 passed, including actual private PDF upload/ownership/queue/failure/backoff/cleanup. Auth/Storage are isolated doubles and AI only fails; no inference success claimed. |
| Wrong-hash opt-in | Expected failed probe with private_pdf_checksum_mismatch, checked separately before upload. |
| Frontend | API generation, TypeScript, ESLint, 31 unit tests, 3 browser fixture checks and production build passed. No UI/dependency source changes were required. |
| Notebook/dependencies | Notebook schema/12 code-cell checks passed with empty outputs; API 33 and AI 26 installed CPU packages compatible. Production CUDA not tested. |
| Security/configuration | Production-only web audit: zero findings. Existing legacy development-tool findings remain as previously recorded; locks unchanged. Environment inspector still reports missing/invalid embedding-service and hosted-VLM configuration. |

Root npm ci passed. These checks add real PDF integrity, rendering and isolated
ingestion/failure evidence; they do not rerun live Supabase, genuine embeddings,
hosted answers or real browser citations. The complete application milestone remains
pending until compatible GPU runtime and authorized free provider access are available.

## Hosted VLM and private transport preparation, 2026-11-01

Resumed clean baseline `2eb2466`. Rechecked Google's official pricing, model, region,
terms, OpenAI-compatible image interface and quota documentation. The existing free
Gemini candidate remains conditional on eligibility, non-sensitive permitted input and
an actual project allowance. Quotas are project/model/tier-specific; no universal free
RPM/TPM/RPD number or account entitlement is claimed. Account inspection was blocked by
browser-host unavailability and native URL-verification policy. No further UI input,
credential creation, terms acceptance, paid provisioning or provider call occurred.
The [runbook](application-e2e.md) records these exact external gates and sources.

Confirmed transport gaps were closed without changing contracts or deployment files:

- API configuration rejects public HTTP AI endpoints, embedded credentials, query or
  fragment, malformed port and control characters. Loopback/Docker `ai`, RFC1918/ULA
  private HTTP and valid HTTPS gateway prefixes remain supported. No DNS lookup is
  used to turn startup validation into a network request.
  The offline environment inspector now recognizes those private literal addresses
  too, instead of falsely reporting valid private-network service configuration as
  missing; it still makes no connectivity/readiness claim.
- API/worker lifecycle clients ignore implicit environment proxies, and AI requests
  independently disable redirects even when an injected client defaults to following
  them. Tests verify the service bearer and canonical internal path/prefix without
  forwarding Supabase credentials to the AI service.
- Hosted VLM requests require a clean HTTPS base before reading images, normalize a
  trailing slash, refuse redirects and ignore implicit environment proxies. AI Storage
  reads/writes apply the same direct transport policy with existing key/immutability
  behavior preserved. Default certificate verification stays enabled; implicit custom
  CA environment configuration is not used.
- Explicit truncated/filtered/tool-completion/refused generations are rejected even
  when their content parses as valid citation JSON. Missing finish metadata remains
  compatible with existing providers. These guards do not establish answer grounding.
  A Gemini-shaped request passes through the existing HTTP transport in tests only;
  all provider responses in those tests are labelled fixtures, not live inference.

Reviewed Colab export and reuse separately. No matching original FAISS/NPZ/results ZIP
was found in scoped local locations. The notebook's optional ZIP export now creates a
fresh UUID directory, preserving previous exports; its real archive-mechanics test
verifies canonical result entries and exclusion of the original PDF. Notebook outputs
remain empty and model/dependency pins are unchanged. See
[artifact reuse](colab-artifact-reuse.md) for exact recovery, integrity and runtime
boundaries. No cached experiment is published as a production index or ready document.

Production GPU readiness, the actual hosted response, diagram explanation and real
clicked citations remain unexecuted. The previous genuine T4 retrieval and real CPU
PDF hash/render evidence remain separately recorded; no new inference is claimed here.

### Validation for transport/export changes

| Check | Result and scope |
| --- | --- |
| Root npm ci / validate | Passed; OpenAPI lint, 28 foundation/integration checks and 3 evaluator tests. Includes private-address classification and safe diagnostics. |
| API suite | 78 passed, including URL rejection, service-only token forwarding, redirect refusal and proxy isolation of actual lifecycle clients. |
| AI suite | 190 passed; includes Gemini-shaped mock transport, invalid endpoints before image access, incomplete/refused output, image/Storage transport flags and repeated ZIP export preservation. Two existing third-party deprecation warnings remain. |
| Real-PDF SQL runtime | 5 passed. Actual private PDF and real isolated repository/worker SQL; Auth/Storage fixtures and fail-only AI remain explicit, with no model output/publication. |
| Frontend | API generation, strict TypeScript, ESLint, 31 unit tests, 3 browser fixture checks and production build passed. Fixture navigation is not a real VLM citation evaluation. |
| Notebook/dependencies | Schema validation and all 12 code cells passed with empty outputs; API 33 and AI 26 installed CPU packages compatible. No GPU installation/inference check. |
| Dependency security | Production-only web audit reports zero findings; existing legacy dev-tool findings remain, with no dependency/lock changes. |
| External readiness | Environment inspection still reports unconfigured application embeddings and hosted VLM. Actual model entitlement, account quota, provider response and private GPU transport remain unverified externally. |

Architecture, HTTP contracts, authentication, model/upstream pins, production locks
and deployment configuration are preserved. Tests and local artifact checks do not
substitute for a genuine website-to-GPU-to-VLM run.

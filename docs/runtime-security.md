# Runtime security and inference release gates

Latest follow-up: 2026-11-28 (Asia/Calcutta); earlier dated measurements below retain
their historical scope. Follows the [completed sprint](sprint-2026-11-01.md).
The embedding/generation model revisions, upstream PixelRAG revision, FAISS, HTTP
contracts, production CUDA/BF16 selections and deployment architecture are unchanged.
No GPU or hosted answer was executed during this remediation.

## CUDA candidates and existing profile advisories (2026-11-30)

The isolated CPython 3.12 and 3.13 CUDA 13 profiles returned zero OSV findings
across 67 and 66 version queries, respectively, in the November 30 recheck.
Their published target-wheel hashes and resolution were checked previously.
The AI CI job audits both candidates. The existing profile audit completed
across 82 version queries and exited 1. It flagged Torch 2.9.1 under both the
public and CUDA versions, and Transformers 4.57.1. Those findings still gate
the current production lock. OSV result scope is the queried dependencies.

The CPython 3.13 candidate passed real T4 FP16 embedding, FAISS and both V3
generation runs with Torch 2.13.0+cu130 and Transformers 5.10.1. The V3 answers
did not meet the grounding gate. Retain CPython 3.12 for production and test its
separate candidate against the intended Linux base image, NVIDIA driver and
container runtime, native L4 BF16 operators, pinned upstream and measured
memory/latency. Verify the artifact identity, rebuild the test document's index
through the worker, and test restart/reload and live query parity. Recheck
advisories for the selected wheel set and image before release. See
[GPU dependency evidence](pixelrag-verification.md) and [VLM results](../evaluation/colab-vlm-results.md).

## API lifecycle failure privacy and cleanup (2026-11-28)

Startup now closes an allocated DB pool even if HTTP client entry or later resource
initialization fails. Ordinary startup, shutdown and cleanup failures reach the
server only as constant exceptions with private causes suppressed and fixed safe
log codes. Cancellation remains authoritative, including simultaneous cleanup
failures; injected test resources and the HTTP contract are unchanged.

Seventeen new no-service lifecycle cases include actual ASGI startup-failure message
redaction. Targeted cases passed **46**; the final complete API suite passed
**222**, zero failures/skips/warnings, exit 0 (4.11 s pytest). The resource monitor
did not abort; receipt `.local/validation/response-security/api-final-lifecycle-full.json`.
These checks do not establish connectivity/readiness of a deployed database.

## API HTTP exception privacy (2026-11-28)

The public API now bounds unexpected HTTP failure propagation outside its CORS/body
middleware. Before headers it returns the existing safe retryable 500 envelope and
retains approved-origin CORS policy through one shared origin predicate. After
headers, or if sending that error fails, only a constant sanitized exception can
reach Uvicorn; private causes are suppressed. Observed disconnects receive no
fallback, cancellation propagates, and expected auth/validation/DB handlers remain.
No HTTP contract, ownership, dependency or schema changed.

Targeted related suites passed **85** tests; the full API suite passed **205**,
zero failures/skips/warnings, exit 0 (5.31 s). An existing worker test used an
ordinary exception as a shutdown fixture; maintenance resilience correctly catches
that now. The fixture uses cancellation instead, preserving its proxy/redirect and
resource-cleanup assertions. This corrected the initial targeted 84-pass/one-failure
run. The final monitor did not abort; receipt
`.local/validation/response-security/api-sprint-final.json`. These are isolated
HTTP/worker tests, not live deployed authorization or inference evidence.

## Worker event and startup privacy (2026-11-28)

The worker entrypoint configures a dedicated JSON handler instead of promoting the
root logger to INFO. Known job/maintenance/fatal events retain canonical job IDs,
allowlisted stages/codes and finite nonnegative durations. Raw message arguments,
exception/stack text, unknown fields and invalid metadata cannot enter the output.
Output-stream failure emits only a constant diagnostic. Root/HTTPX/httpcore logger
levels remain unchanged. Unexpected startup/run failures emit `WORKER_FAILED` and
exit 1 without a raw top-level traceback; interruption/cancellation exits 130.

Final worker logging/maintenance/reliability validation: **56 passed**, zero skips
or warnings, exit 0. Twenty-three cases exercise actual handler output and the
entrypoint without credentials, services or a real worker. One initial hostile
fixture triggered pytest's unrelated message formatter; the test was corrected to
exercise the configured handler, with separate logger/propagation checks retained.
The final monitored run did not abort; receipt
`.local/validation/response-security/worker-safe-logging-final.json`.

## Private HTTP event redaction (2026-11-28)

AI requests now emit one JSON completion event with a generated request ID,
allowlisted operation/method, HTTP status, outcome and duration. Raw paths, query
strings, headers, incoming correlation IDs, documents, prompts and provider replies
are excluded. Error envelopes and body-limit rejections share the generated ID.
Only the dedicated logger is configured; HTTPX/root debug logging is not enabled.

Unhandled exceptions before response start return the existing safe 500 envelope
instead of reaching Uvicorn as a private traceback. Failures after response start,
including failure while sending the fallback error, propagate only a constant
sanitized exception with the original exception chain suppressed. Cancellation
still propagates; disconnects and response completion are distinct outcomes. This
does not change authentication, source provenance, payload limits or model behavior.

The final complete AI run passed **589 tests, two existing Windows symlink skips**,
with two existing Starlette/FAISS deprecation warnings (61.57 s pytest, exit 0).
Twelve new telemetry cases cover real ASGI/error/authorization/limit behavior and
formatted traceback privacy; no inference is claimed. Earlier targeted telemetry
and limit tests passed 49 before the final fallback-send regression; counts overlap.
The monitored complete run had minimum RAM about 3.52 GiB and commit 4.48 GiB,
without a stop. Receipt: `.local/validation/response-security/sprint-ai-observability-full.json`.
Deployment collectors, provider access and genuine application grounding remain
separate gates.

## Next.js security patch (2026-11-28, base b85f224)

The [maintainer security release](https://nextjs.org/blog/november-2026-security-release)
and [16.4.5 release](https://github.com/vercel/next.js/releases/tag/v16.4.5) identify
**16.4.5** as the patched release for the seven outstanding November advisories.
Next.js and matching eslint-config-next changed **16.4.3 -> 16.4.5**. npm
regenerated the lock; only the Next/@next package family changed (12 lock records,
including optional platform bindings). No unrelated pins or auth code changed.
The essential incremental install changed five installed packages, ignored scripts
and reused the existing A: environment; no clean install or forced peer override.
Existing ESLint/legacy-plugin peer-range warnings remain compatibility warnings.

Both web runtime and full `npm audit` returned **zero findings**, exit 0. Sequential
Node 24 checks passed: **56 unit tests**, TypeScript noEmit and ESLint with zero
warnings allowed. Three new SSR transport cases exercise actual NextRequest/Response
cookie refresh, Supabase getUser validation, private/no-store caching and HTTPS
Secure/SameSite policy. These use explicit auth fixtures, not live user sessions.
The monitored unit run stayed above resource stop floors (minimum RAM about
2.25 GiB, commit 4.18 GiB). Receipts are ignored under `.local/validation/next-patch`
and `.local/validation/response-security/next-security-*`. Production/browser checks
are recorded separately when run; these unit/audit results do not establish live
deployment or exploitability of the earlier framework version in this app.

## API OpenTelemetry patch (2026-11-28, base 0bfbc4e)

The maintainer's [GHSA-mf5v-w3w3-f6cg advisory](https://github.com/open-telemetry/opentelemetry-python/security/advisories/GHSA-mf5v-w3w3-f6cg)
lists `opentelemetry-api<=1.45.1` as affected and **1.45.2** as the first patched
version. The [1.45.2 release](https://github.com/open-telemetry/opentelemetry-python/releases/tag/v1.45.2)
adds a 512-character `traceparent` bound and fixes the parser's regex behavior.
This remediates the dependency; it does not establish that a vulnerable carrier
was reachable in a deployed PixelRAG instance.

The API lock and native API virtualenv changed **1.45.1 -> 1.45.2**. FastAPI
0.162.0 requires `opentelemetry-api>=1.44.0`; a scoped uv constraint pins the minimum
patched release without making telemetry an application-level direct dependency.
uv **0.13.6** regenerated `services/api/uv.lock`, including artifact SHA-256 hashes.
All **32 other package records** are identical; only this installed dependency
changed, with no editable-project rebuild, clean installation or unrelated upgrade.
The AI lock already has 1.45.2 and was not changed. Architecture, contracts, model
pins and historical inference evidence remain unchanged.

Executed sequentially after the A: bootstrap:

| Check | Actual result |
| --- | --- |
| `uv lock --project services/api --upgrade-package opentelemetry-api==1.45.2` | Exit 0; exactly one package update. The initial offline attempt lacked cached registry metadata; online resolution succeeded without manual lock edits. |
| `uv sync --project services/api --locked --extra test --no-install-project --inexact` | Exit 0; only OpenTelemetry replaced in the existing environment. |
| `uv lock --project services/api --check --offline` | Exit 0; declaration/lock consistency. |
| `uv pip check --python services/api/.venv/Scripts/python.exe` | Exit 0; all **33 installed packages** compatible. Independent metadata comparison confirms all **32 registry packages** match the lock. |
| `services/api/.venv/Scripts/python.exe -m pytest services/api/tests/test_trace_context.py services/api/tests/test_routes.py services/api/tests/test_auth.py -q` | Exit 0; **32 passed**, zero failures/skips/warnings, 1.64 s. Includes six black-box trace-context cases: normal round trip, 512/513/4096-character future-version boundaries and malformed whitespace/newline carriers. No exploit latency benchmark or live service call. |
| `services/api/.venv/Scripts/python.exe scripts/audit-python-locks.py` | Exit 0; complete OSV CPU/build-lock audit, **43 distinct package/version pairs, zero findings**. Scope: API lock 32, API build backend 1, AI CPU lock 27, AI build tools 5; overlaps deduplicated. GPU locks are excluded. |

API tests ran under resource monitoring with no stop triggered; minimum available
RAM was about **3.44 GiB**, commit **4.75 GiB**, and C: free **8.73 GiB**. Private
consistency/audit receipts are ignored under `.local/validation/opentelemetry-patch`;
the test receipt is `.local/validation/response-security/api-otel-patch.json`.
The broader API/AI, SQL, browser, frontend/Docker build and GPU suites were not run
for this one-package patch. Previously recorded frontend/GPU findings and genuine
application-to-GPU-to-VLM validation remain outside this change. No push occurred.

## Storage transport completion (2026-11-27, base 257bfb9)

This follow-up supersedes the earlier Storage POST-buffering and GET per-phase-only
limitations below. The synchronous `ObjectStore` interface, private Storage URLs,
credential modes, immutable keys, checksums and backend publication gates remain
unchanged. No dependency, contract, schema or model pin changed.

- Upload acknowledgements and error replies stream under a **65,536-byte** cap.
  Requests explicitly accept identity encoding; unexpected response encoding,
  malformed/duplicate/oversized lengths, understated or truncated bodies, actual
  overflow and interrupted reads fail safely before retained-buffer growth.
  Download success limits remain caller-selected; GET error bodies are never read.
- Each public upload/download operation has one **60-second absolute HTTP budget**
  covering send/connect/headers/body and response/client cleanup. Duplicate-object
  verification shares the upload budget rather than receiving a fresh timeout.
  Existing HTTPX phase timeouts remain additional bounds. An internal async exchange
  retains the synchronous public interface and reuses the existing owned loop and
  shared four-slot native DNS resolver. Cancellation propagates after cleanup is
  attempted; cleanup cannot extend the original budget or convert failure to success.
- HTTP 409 and HTTP 400 with the existing decoded `Duplicate` marker still require
  exact stored-object bytes, with `x-upsert: false`. Verification errors, differing
  bytes and oversized existing objects fail closed; existing safe error codes remain.
  A completely received 2xx HTTP acknowledgement retains the existing success
  semantics; this change does not invent a provider JSON acknowledgement schema.
- A timeout, malformed reply or failed cleanup never returns upload success. The
  build therefore cannot return a publishable response after an ambiguous write.
  A remote server can nevertheless commit before the client fails or cancels;
  physical orphan reconciliation and fenced backend publication remain required.
  If the complete manifest reached Storage but its reply failed, a later build
  retry can recover only through existing full manifest/index/page verification.

The deadline governs cooperative HTTP I/O and cleanup, not an OS-level process kill.
Native DNS cannot be forcibly stopped; at most four calls can outlive awaiters,
shared with the hosted VLM, and process shutdown still depends on native completion.
Existing deletion grace/reconciliation requirements are not weakened. No live
Supabase write, hosted inference, real index publication or deployment was tested.

Final targeted command (after the same-shell A: bootstrap):

```powershell
services/ai/.venv/Scripts/python.exe -m pytest services/ai/tests/test_storage_transport.py services/ai/tests/test_storage.py -q
```

Result: **143 passed, zero failures/skips**, exit 0, one existing FAISS/NumPy
deprecation warning; pytest 6.77 s, monitored wrapper 8.01 s. Coverage includes
acknowledgement boundaries, bad headers/encoding, misleading lengths, bounded error
replies, duplicate equality/charset/failures, absolute send/body/cleanup deadlines,
cancellation, blocked native DNS, authentication and source/vector checksum failures.
Final review also guarded the 400-marker decoder against unusable text charsets:
HTTPX recognizes some Python codecs that `bytes.decode` cannot safely use as text.
Declared UTF-16 duplicate replies remain supported; unusable codecs fail safely.
Three actual renderer/FAISS tests use explicit synthetic embeddings and a simulated
remote commit plus truncated reply at index/page/manifest stages; they establish
failure/recovery mechanics, not inference accuracy. Earlier 79-case transport,
52-case Storage and 141-case combined runs also passed before the final additions;
these overlap the final count and must not be added to it.

Runs used installed dependencies sequentially with ignored A:-local logs/receipts
under `.local/validation/response-security/storage-deadlines-*`. The final run's
minimum available RAM/commit was about **3.34 / 1.55 GiB**; no resource stop fired.
Full AI/API, builds, browser/SQL, installations and live/GPU checks were not repeated.
Previously recorded dependency advisories and application/V3 release gates remain.

## Private AI response and request bounds (2026-11-27)

The hosted answer adapter accepts one assistant completion and requires exactly
the three generated answer fields used by the experiment validator. Provider
refusals, tool or function calls, non-assistant messages, and ambiguous choices
fail closed. Model identity still comes from server configuration. An abstention
must have empty citations. These checks validate structure and authorized source
membership. Factual grounding still requires evidence review.

Source inspection confirmed that hosted VLM `client.post()` eagerly buffered its
reply without a size cap; its HTTPX timeout was per phase. AI Storage downloads
decoded chunks and grew the retained buffer before checking the limit. Private AI
requests had no pre-JSON wire cap. These implementation gaps are now addressed
without changing the OpenAPI document, models, ownership checks or dependency locks.

| Boundary | Bound and behavior |
| --- | --- |
| VLM response | **1,048,576 bytes** for the entire provider envelope; identity encoding only. A 16,000-character answer doubly escaped through provider JSON remains below 400 KiB even with supplementary Unicode, leaving room for citation/usage metadata. Output tokens and answer schema stay unchanged. |
| Response reads | Declared sizes are checked before reading. Duplicate, malformed and mismatched lengths fail safely; omitted lengths still enforce actual bytes. Chunks are at most **65,536 bytes** and checked before extending the buffer. Unexpected compression is rejected before decoded iteration. |
| Provider HTTP deadline | Existing `VLM_TIMEOUT_SECONDS` (1–90 s) is an absolute asyncio deadline around connect/send/headers/body. Response/client cleanup gets only the remaining original budget. The synchronous hosted interface is retained with an internal async client; no fire-and-forget provider task is created. |
| Resolver budget | A shared **four-slot/four-thread** resolver avoids waiting for a per-request default-executor DNS thread during event-loop shutdown. Slots remain held until native resolution actually finishes, including after the HTTP awaiter times out. Saturation fails safely instead of growing a queue or spawning unlimited threads. |
| Storage GET | Caller-selected existing artifact size limits remain authoritative. Identity raw bytes, strict headers, bounded chunks, exact-length checks and context cleanup now protect downloads before allocation growth. Existing owner/source hashes remain checked by the engine. |
| Private build request | **16 KiB**: accommodates the 1,024-character source key, identifiers and digest, including escaped Unicode. |
| Private retrieval request | **128 KiB**: accommodates the 8,000-character query, ten canonical 64-hex fingerprints and identifiers. |
| Private answer request | **4 MiB**: accommodates 20 × 16,000 history characters, an 8,000-character question and ten 1,024-character source keys even at 12 escaped wire bytes per supplementary character, plus metadata. |

These request caps are operational wire ceilings, not changes to field schemas.
Unbounded whitespace and noncanonical overlong fingerprint strings cannot bypass
them. ASGI middleware retains no body buffer and checks every event before
downstream JSON parsing can append it. Bad/ambiguous framing returns safe **400**,
oversize **413**, unsupported request encoding **415**; existing schema validation
remains **422**. Valid private requests still require the internal service token.
Disconnects during body receive stop parsing without sending a response; cancellation
propagates. This receive guard does not monitor a client after a complete body has
already dispatched synchronous inference work.
Mounted private URL prefixes preserve the endpoint's effective cap.

Provider status failures, invalid JSON, refusals, truncation, unknown citations and
size/encoding failures retain safe errors. Actual page-image authorization, hashes,
prompt history and citation allowlists are unchanged. These controls establish no
semantic correctness: the genuine V2 grounding failure remains preserved and V3
has no new GPU result.

The HTTP deadline does not include synchronous source-image authorization/loading
before the provider exchange, nor preempt arbitrary native CPU work. Native DNS
calls cannot be forcibly killed; at most four remain, and process shutdown can still
depend on the OS resolver. Cooperative cancellation is required of the trusted HTTP
transport. Storage **GET** retains its existing 60-second per-phase policy rather
than claiming an absolute download deadline. Storage **POST acknowledgements remain
eagerly buffered**; this assignment adds explicit close but does not claim that all
Storage exchanges are bounded. A bounded upload-acknowledgement reader is follow-up
work. No live provider or Supabase operation was used for these tests.

Regression coverage uses deterministic HTTP/ASGI fixtures: normal/exact-limit bodies,
missing/lying/duplicate/malformed lengths, compression, overflow before append,
truncation, interrupted streams, cancellation, response/client closure, stalled
headers/body/cleanup and blocked DNS. Timeout tests advance the deadline through the
event loop rather than relying on sleeps or network timing. Real renderer/FAISS
fixtures also retain image/vector checksum-failure checks. These are implementation
tests, not inference evidence.

The existing A: environment work was reviewed and preserved. Two minimal corrections
use Int64 arithmetic for commit counters above 2 GiB and avoid asserting an unobserved
Docker state in console text. Tests cover the overflow regression. Supported caches,
temp files and test logs stay on A:; Windows/runtime dependencies on C: remain.
See [development storage](development-environment.md).

### Still-open dependency and external gates

The earlier **2026-11-27 audit**, before this assignment, found API
`opentelemetry-api==1.45.1` (AI already uses 1.45.2) and one affected frontend runtime
package, Next.js 16.4.3, with seven moderate advisories. The former seven development
findings were absent from that fresh npm result. See the maintainer
[OpenTelemetry advisory](https://github.com/open-telemetry/opentelemetry-python/security/advisories/GHSA-mf5v-w3w3-f6cg)
and [Next.js cookie advisory](https://github.com/vercel/next.js/security/advisories/GHSA-f3mh-rxg3-f5g2).
Pinned Torch/Transformers findings remain open. No dependency was upgraded and no
online advisory query was rerun in this assignment; do not reuse older clean-audit
claims as current release approval. Security remediation, fresh installs, frontend/
Docker builds, browser/SQL suites and GPU acceptance remain separate work.

### Executed validation for the boundary changes

Every command was preceded in the same PowerShell process by
`. .\scripts\dev-environment.ps1 -Quiet`. Existing installed dependencies were used.
Logs and resource receipts are ignored under `.local/validation/response-security`.
The full AI/API commands ran serially under a private monitoring wrapper: at least
1 GiB free RAM/commit was required to start, with a 512 MiB RAM/commit, 128 MiB C:
and 5 GiB A: stop floor. These are per-run guardrails, not general build guarantees.

| Exact underlying command (repository root) | Exit / actual result |
| --- | --- |
| `services/ai/.venv/Scripts/python.exe -m pytest services/ai/tests/test_vlm_transport.py services/ai/tests/test_request_limits.py -q` | 0; **69 passed** (31 VLM transport and 38 private-body cases), including the final maximum-payload regressions. |
| `services/ai/.venv/Scripts/python.exe -m pytest services/ai/tests/test_storage.py -q` | 0; **49 passed**. |
| `services/ai/.venv/Scripts/python.exe -m pytest services/ai/tests/test_api_vlm.py -q` | 0; **60 passed**. |
| `services/ai/.venv/Scripts/python.exe -m pytest services/ai/tests -q` | 0; final run **483 passed, 2 skipped**, two third-party deprecation warnings. Windows symlink permission skips remain. |
| `services/api/.venv/Scripts/python.exe -m pytest services/api/tests -q` | 0; **144 passed**. |
| `services/api/.venv/Scripts/python.exe -m unittest discover -s scripts/tests -v` | 0; **14 passed**, including the Int64 counter regression. |
| Cached Node 24: `--test tests/foundation/documentation.test.mjs` | 0; **1 passed**. |
| Cached Node 24: `scripts/check-private-artifacts.mjs`; `git diff --check` | Both exit 0. Tracked artifact guard: **183 files, zero blocked**. |

The final full AI run completed in 82.2 s wall time (pytest: 80.59 s); minimum
available physical RAM was about 2.92 GiB and commit about 1.65 GiB. The API run
completed in 14.05 s; neither monitor aborted. The full AI run was repeated after
review found the owned Runner left a closed current loop; that cleanup was corrected
and regression-tested before the final passing result. Targeted results overlap
with full-suite counts and must not be added to them.

A separate Git inventory including untracked, nonignored files checked **191 paths**
with zero blocked private artifacts. A limited private-key/common-token pattern scan
of all **19 changed/new files** found no matches; it is not a comprehensive secret
audit. SHA-256 checks of the original retrieval/evaluation reports and both genuine
generation reports found all **four unchanged**, without printing their contents.

No failed test remains in these executed suites. No clean installation, frontend
build, Docker build/start, browser suite, SQL harness, model download, GPU inference,
live Supabase access or live VLM call was attempted. Those checks remain deferred;
the C: and commit warnings still apply despite the successful bounded CPU runs.

### Focused final review and Git checkpoint (2026-11-27)

All 19 changed/new files were reviewed, including the eight previously untracked
files. No additional material implementation defect was found, so the AI/bootstrap
code and its existing passing test evidence remain unchanged. The permanent Git
completion policy is now in `AGENTS.md`: reviewed, appropriately validated logical
tasks end in scoped local commits; explicit push authorization remains separate.
Reviewed local checkpoints: `21a1ad8` (development environment and Git policy),
`aeb2877` (AI boundary security and regressions). No push was performed.

The installed Next.js 16.4.3 download helper uses `NEXT_SWC_PATH` as the SWC archive
cache directory. A tiny offline probe confirmed the configured A: path without a
download or build. Documentation links, whitespace, the tracked/untracked artifact
inventory and four historical report hashes passed again. A limited credential
pattern scan found no matches; it is not a comprehensive secret audit. The complete
AI/API suites were not repeated because their implementation was unchanged. Logs
and the safe review summary remain ignored under `.local`.

The next Storage milestone starts at `SupabaseObjectStore.put`: replace the eager
upload acknowledgement read with bounded identity streaming and an absolute HTTP
deadline. Preserve success handling, both duplicate forms (409, or 400 containing
`Duplicate`), and exact existing-object comparison before accepting an immutable
retry. Add header/size/deadline/interruption/cleanup regressions, then extend the
deadline policy to GET. This review did not implement that separate milestone.

## Patched CPU and image dependencies

The AI service now uses FastAPI **0.162.0**, explicitly pinned Starlette **1.10.0**
and Pillow **13.0.0**. FastAPI's supported dependency bounds are respected. Only
`annotated-doc` and `opentelemetry-api` were added transitively; other existing
CPU/model runtime selections stay fixed. The API already used the patched web stack.
CPU `uv.lock`, Linux CUDA hash lock and the isolated Colab hash lock were regenerated
using the existing uv 0.13.6 compilers. Build-tool pins remain unchanged.

Pillow 13.0.0 fixes the reviewed
[MIC/TIFF infinite-loop advisory](https://github.com/advisories/GHSA-22hg-r758-rrw9).
The old FastAPI bound prevented taking the necessary Starlette fixes; the coordinated
upgrade avoids overriding unsupported framework constraints. Advisory matching is
package/version evidence, not proof that each vulnerable handler was reachable here.

The new audit command queries OSV with public package names and exact versions only:

```powershell
services/api/.venv/Scripts/python.exe -m unittest discover -s scripts/tests
services/api/.venv/Scripts/python.exe scripts/audit-python-locks.py
services/api/.venv/Scripts/python.exe scripts/audit-python-locks.py --include-gpu
```

The default check covers API CPU/test (32), its build-backend pin (1), AI CPU/test
(27) and AI build-tool (5) lock entries: **44 distinct package/version pairs, zero matching OSV records** at
the recorded check. CI runs it and its offline parser/failure tests. A finding exits
1; unavailable/incomplete audit exits 2. There are no advisory suppressions. This
does not scan OS/base-image packages, the source of the separately pinned upstream
Git dependency, or packages installed by Colab itself. Repeat near release because
advisory databases change. See the [OSV batch API](https://google.github.io/osv.dev/post-v1-querybatch/).

## Existing GPU advisories remain a release blocker

The extended check covers 81 distinct package/version pairs, including the production
59-package CUDA lock and current 33-package non-CUDA Colab lock. It **fails** for
existing Torch **2.9.1+cu129** and Transformers **4.57.1** advisories. GHSA/PYSEC
IDs may alias the same CVE; raw ID counts must not be described as unique flaws.

Transformers matches include custom generation/remote-code and other model-specific
loading/conversion paths. Published fixes span later major 5.x versions, including
the [remote-code advisory](https://github.com/advisories/GHSA-29pf-2h5f-8g72).
Torch matches include model/archive deserialization paths. Reviewed pinned local
safetensors, checksum verification and offline loading reduce exposure; they do
not establish that every advisory is unreachable. The production pinned upstream
loader passes `trust_remote_code=True`; the separate Colab loader explicitly uses
`False`. Neither setting alone fixes all listed advisories. No document-supplied
model, archive, custom generation hook, training or model-conversion input is accepted.
Snapshot verification now rejects additional unreviewed files, directories, symlinks
and Windows junctions before native loading or download reuse. Generation's Hub
cache permits only bounded metadata/lock files for the manifest entries; incomplete
downloads fail closed rather than becoming a valid model snapshot. These controls
do not waive the package advisories.

Do not silently upgrade the reviewed Torch/CUDA/Transformers stack or claim GPU
compatibility from a resolver. Remediation needs a separate compatibility review,
full adapter/processor tests and actual Qwen embedding/generation acceptance on a
permitted GPU. The current production GPU profile is **not release-approved**.
The new Colab profile also retains Transformers 4.57.1 and is a restricted, isolated
experiment, not an advisory-free production environment. Its system Torch 2.11.0
is outside these lock files and also needs separate advisory/runtime review.

## Pixel and historical evidence compatibility

CPU comparison of all 20 genuine original PNGs found identical decoded RGB pixels
and identical RGB pixels after the pinned upstream width-875 LANCZOS transform under
Pillow 11.2.1 and 13.0.0. The original rendered PNG hashes and PDF/page mappings stay
unchanged. This does not prove unchanged GPU vectors or answer quality.

Pillow's encoded PNG bytes can differ even when pixels match. New manual-crop
reports therefore record encoder provenance and raw RGB pixel hashes in addition
to the exact supplied PNG hash. Historical report bytes and hashes are preserved;
an unsupported historical encoder must fail safely rather than rewrite its evidence.
The old 31-package Colab lock is archived for evidence verification only. Fresh runs
use the separate 33-package security profile and a fresh dependency target. This
dependency change is an additional experimental variable when comparing V2 and V3;
the controlled V3 variants share the same new dependency profile.

## Integration and Docker follow-up

Source URL signing now verifies the canonical owner/document/object key immediately
before minting a capability, including when owned database metadata is inconsistent.
Private cleanup batches at most 1,000 objects per remove request, relists offset zero
after deletion, resumes partial failures and stops nonprogressing listings. Neither
change modifies contracts, schemas or source authorization rules. Injected API test
resources no longer trigger an unrelated ambient-credential read during startup;
normal production settings remain mandatory.

Docker Desktop was stopped at inspection. Its 2026-11-01 host monitor recorded
`fatal error: runtime: cannot allocate memory`, immediately followed by backend exit
status 2. This explains an engine process failure; it does not prove that application
code or a Dockerfile caused it. A later host snapshot had about 2.4 GiB free physical
RAM and 3.9 GiB free commit space on a 16 GiB machine. Builds/tests must run serially.
Container memory limits do not constrain the Windows Docker Desktop backend itself.

No data reset, prune, global WSL shutdown or host-wide resource change was performed.
Docker documents that WSL2 resource limits are managed through WSL, and Microsoft
documents that `.wslconfig` applies to all WSL2 distributions; changing it would also
affect the existing Ubuntu environment. See [Docker resource settings](https://docs.docker.com/desktop/settings-and-maintenance/settings/)
and [WSL configuration scope](https://learn.microsoft.com/en-us/windows/wsl/wsl-config).
Successful native wheel builds and Compose parsing do not satisfy the pending image
build/run, restart, base-image audit or production GPU security gates.

A single serialized restart later returned Docker Engine **29.7.2**. Docker also
auto-started 11 pre-existing containers (10 running, one restarting); Windows free
physical RAM fell to about 0.4 GiB. The Desktop instance started for this check was
then stopped normally, preserving container data/configuration and the original
stopped-engine state. No new image build was attempted under that pressure. This
startup establishes engine availability, not a repaired build environment. Existing
CI retains both CPU image build gates; their result must be checked separately.

## Validation of this follow-up

| Check | Result and scope |
| --- | --- |
| Foundation/evaluation | Root `npm ci` and `npm run validate` passed: artifact guard, OpenAPI lint, **31** foundation/integration and **3** evaluator tests. |
| AI | **371 passed, 2 skipped** (Windows file/directory symlink creation unavailable); two third-party deprecation warnings for Starlette's httpx test adapter and FAISS's NumPy import. Includes actual renderer/FAISS with explicit inference fixtures, strict model-file sets and V3 provenance. |
| API | **144 passed**, including 13 new source-signing/cleanup regressions and ambient-credential-independent startup. |
| Repository/worker SQL | **11 passed**, including genuine owned PDF upload plus unavailable-AI retries; isolated SQL and explicit Auth/Storage/AI fixtures, no model output. |
| Web | **53 unit tests and 4 full-Chromium browser cases passed**; TypeScript, ESLint and Next production build passed under Node 24.15.0. Browser citations are fixtures, not genuine application evidence. |
| Security gate | **8 offline tests passed**; current default audit **44 distinct versions / zero findings**. Extended **81-version** check intentionally fails on existing Torch/Transformers records. |
| npm audit | Root and web runtime zero; web full audit **7 moderate development findings**, zero high/critical. Existing legacy minimatch/API compatibility blocker and ESLint peer-range warnings remain; no forced downgrade/major override was applied. |
| Evidence | Fresh bounded CPU preflight matches the original PDF and all **20** rendered 200-DPI PNGs. Historical retrieval and both genuine generation reports reverify unchanged; semantic review status is not promoted. |
| Notebook preparation | Both notebooks compile and pass nbformat with empty outputs. Hash-pinned Linux wheel resolution passes: CUDA **59**, build **5**, Colab **33** packages. This is not installation or GPU compatibility evidence. |
| Packages/model | AI/API native wheels build with hashed build constraints and contain no private artifacts; CPU package compatibility passes (**28** AI / **33** API installed). All **11** files in the real local pinned embedding snapshot pass the strengthened verifier. |
| Deployment | Base/GPU-overlay/cloud Compose config passed. Engine startup succeeded as described above; new image build/run and deployed GPU acceptance remain pending. |

An initial full AI run exposed a missing-directory exception in the new file-set
guard; it was corrected before the passing complete run above. A private V3 bundle
was rebuilt from the final source and verified locally. No improved V3 answer,
provider request, production index publication or clickable live citation is claimed.

Validated implementation commits: `0ce5ff1` (source signing/cleanup/startup) and
`c7b1234` (runtime remediation, strict model snapshots, CI audit and experiment
provenance). Documentation and private artifacts do not grant deployment approval.

Read-only live follow-up passed PostgreSQL connectivity, the complete deployed schema
verifier, RLS on all eight application tables, all three private buckets through SQL
and authenticated server API reads, and bounded JWKS transport. No objects, documents,
users or jobs were created. These checks do not repeat real user JWT verification,
two-user application probes or genuine inference.

## Next evidence and production milestones

1. The manual V3 crop recovered the node relationships but failed on direction.
   Run the [structured observation](free-vlm-experiment.md#run-the-structured-tree-observation)
   in the same interactive Colab environment. Preserve all results and require
   independent review of direction, node relationships and uncertainty before
   accepting grounding.
2. Resolve GPU dependency release blockers with reviewed compatibility evidence.
   Obtain a permitted private GPU runtime and authorized privacy-compatible hosted
   VLM endpoint. No free persistent runtime or provider entitlement is assumed.
3. Execute the [authenticated application runbook](application-e2e.md): owned upload,
   exactly one durable worker, fenced immutable index publication, restart/reload,
   real retrieval, authorized VLM images, persisted answer and clicked PDF citations.
   Keep labels outside indexing and compare measured ranks rather than forcing page 7.

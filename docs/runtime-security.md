# Runtime security and inference release gates

Updated 2026-11-02 (Asia/Calcutta); follows the [completed sprint](sprint-2026-11-01.md).
The embedding/generation model revisions, upstream PixelRAG revision, FAISS, HTTP
contracts, production CUDA/BF16 selections and deployment architecture are unchanged.
No GPU or hosted answer was executed during this remediation.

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

1. Run the prepared V3 full-page 1 MP and 2 MP notebook variants in permitted free
   interactive Colab; optionally choose and record a manual original-page crop.
   Import genuine reports and independently review direction, node relationships
   and uncertainty. Preserve the genuine V2 factual failure. No server/tunnel/worker
   may be started in Colab.
2. Resolve GPU dependency release blockers with reviewed compatibility evidence.
   Obtain a permitted private GPU runtime and authorized privacy-compatible hosted
   VLM endpoint. No free persistent runtime or provider entitlement is assumed.
3. Execute the [authenticated application runbook](application-e2e.md): owned upload,
   exactly one durable worker, fenced immutable index publication, restart/reload,
   real retrieval, authorized VLM images, persisted answer and clicked PDF citations.
   Keep labels outside indexing and compare measured ranks rather than forcing page 7.

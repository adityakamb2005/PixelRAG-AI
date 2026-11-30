# Free interactive VLM experiment

Updated 2026-11-02. **The first genuine generation report is locally verified**;
see [measurements and assistant grounding review](../evaluation/colab-vlm-results.md).
The genuine v2 output failed assistant visual review despite passing its structural
contract. The new v3 prompt remains untested on GPU. The repeat experiment uses
Qwen/Qwen3-VL-2B-Instruct inside the already-authorized free Colab runtime, consuming
the actual LL rank-one retrieved image. This is separate development evidence. The
pinned embedding model, production hosted-VLM interface, private deployment, queue,
authentication and application citation contracts remain unchanged.

Fresh runs now use the separate 33-package `colab-t4-py313-security-v2` dependency
profile with Pillow 13.0.0 and patched FastAPI/Starlette. Historical V1/V2 reports
retain their archived 31-package identity. Models and V3 prompt/variants stay fixed;
dependency changes are an additional variable when comparing old and new runs.
Existing Transformers/Torch advisory gates are described in [runtime security](runtime-security.md);
the experiment profile is not an advisory-free production deployment.

## Privacy and free-resource decision

Free Gemini API/AI Studio is unsuitable for confidential notes: Google's current
[unpaid-service terms](https://ai.google.dev/gemini-api/terms#unpaid-services)
prohibit sensitive, confidential or personal information and describe product-improvement
use and human review. Permission for this PDF in Colab does not establish permission
for a generative API upload. No such request was made. Account eligibility, free quotas
and image/JSON compatibility alone do not resolve that restriction.

Groq's [vision documentation](https://console.groq.com/docs/vision) lists Qwen3.8-27B
with image inputs/JSON mode but only three images per request. This establishes neither
free account entitlement nor acceptable handling of this PDF nor compatibility with
the application's full source count. No provider was configured or input transmitted.

The experiment downloads public weights, with `token=False`, then generates inside
the user's Colab VM using checksum-verified local files, offline Hub/Transformers
settings and `trust_remote_code=False`. Telemetry is disabled. It makes no hosted
generative API request. These controls are not a network sandbox, zero-retention
promise or confidential-computing guarantee. Colab remains cloud processing governed
by Google's [privacy policy](https://policies.google.com/privacy) and
[terms](https://policies.google.com/terms). Use only the already-permitted material;
keep notebook outputs private and do not mount or share Drive.

[Colab's FAQ](https://research.google.com/colaboratory/faq.html) describes variable,
non-guaranteed free resources and restrictions. Use interactive notebook computation
only. No server, tunnel, remote-control service, background worker, billing or quota
bypass is introduced. If free GPU access is exhausted, stop and wait for permitted
access. Download private evidence before the ephemeral VM disappears.

## Compatibility and bounded execution

- Generation model: `Qwen/Qwen3-VL-2B-Instruct`, immutable revision
  `89644892e4d85e24eaac8bacfd4f463576704203`. The
  [official immutable metadata](https://huggingface.co/api/models/Qwen/Qwen3-VL-2B-Instruct/revision/89644892e4d85e24eaac8bacfd4f463576704203?blobs=true)
  declares public, ungated access and Apache-2.0. No LICENSE file exists in the
  snapshot; its README declaration is pinned as licence provenance. Ten small files
  were downloaded/hashed; weight size/SHA comes from official LFS metadata. All 11
  actual files must pass verification in Colab before loading.
- Single weight file: 4,255,140,312 bytes; pinned payload: 4,266,647,442 bytes.
  FP16 parameters alone are approximately 3.96 GiB, not the total runtime requirement.
  Allow 12 GiB free disk, normal Colab host RAM and at least 10 GiB free GPU memory
  immediately before loading. This is a conservative preparation threshold;
  the first real run recorded 4.403 GiB peak allocated memory and 11.051244 seconds
  for generation. Keep the threshold; revised-prompt behavior is unmeasured.
- Use the current 33-package hash-pinned Python 3.13 experiment profile, system
  Torch 2.11.0+cu130 and torchvision 0.26.0+cu130. Changed runtime versions fail
  closed. The target is `/content/pixelrag-colab-deps-v2`; old installed targets are
  not mixed into it. Production Python 3.12/cu129 selections remain separate; their
  CPU web/image security updates are mirrored in the new experiment lock.
- Transformers [4.57.1 native implementation](https://github.com/huggingface/transformers/blob/v4.57.1/src/transformers/models/qwen3_vl/modeling_qwen3_vl.py)
  supplies conditional generation and SDPA. Use explicit FP16 on T4, not checkpoint
  BF16/automatic dtype. No FlashAttention-2, quantization or new inference framework
  is needed. Native [processor support](https://github.com/huggingface/transformers/blob/v4.57.1/src/transformers/processing_utils.py)
  accepts typed text/image blocks and PIL images without `qwen_vl_utils`.
- One full-page image, aspect ratio retained, capped at 1,048,576 processed pixels
  (about 1,024 merged visual tokens). Check the actual image grid; limit input to
  4,096 tokens and output to 512 new tokens with greedy decoding. Small handwriting
  may lose detail. Quality and FP16 numerical stability require actual execution.
- The embedding subprocess must have exited. Prefer a fresh free session. Sequential
  model execution is isolated experiment preparation, not a production redesign or
  permission to expose Colab as the application's private AI service.

## Run with one private upload

### One-upload CUDA 13 validation

The [complete GPU validation notebook](../notebooks/pixelrag_complete_gpu_validation.ipynb)
automates the experimental path from T4 preflight to both controlled V3
reports. Generate its separate input ZIP from the authorized source files.

```powershell
. .\scripts\dev-environment.ps1
services/ai/.venv/Scripts/python.exe scripts/prepare-complete-colab.py
```

Select free **T4 GPU** in a private Python 3.13 Colab session. Use **Runtime → Run
all**, then choose the printed `pixelrag-complete-gpu-input.zip` when prompted.
Save the result ZIP to `.local/evaluation/colab/complete-gpu/` on A:. Each run
uses a new runtime workspace and reuses snapshots only after checksum checks.
The notebook installs the pinned [uv wheel](https://pypi.org/project/uv/0.13.6/#files),
checks the isolated candidate lock, and verifies every input before installing or
running the uploaded source. Its inputs are the original PDF, the matching
page 7 image and report pair, and the reviewed source and locks.

Success produces `run.json`, the private smoke report and vectors, and separate
generation and verification JSON for both variants. A stopped run identifies the
failing stage and preserves available evidence. Keep the ZIPs and their contents
private. Review both actual answers against the diagram after execution.

To resume an interrupted run while its Colab runtime is still connected, paste
the updated notebook **code cell** into that same notebook and set
`RESUME_WORKSPACE` to the earlier `/content/pixelrag-gpu-…` directory. Run
only the new cell. It checks the existing upload, uses the existing install,
and reruns the full GPU preflight before proceeding. A fresh output directory
preserves the previous logs. The new result receipt records whether the earlier
preflight stdout contained one JSON object, mixed output, or unusable output.
It records sizes and error locations without copying raw child logs. If Colab
has replaced the runtime and removed the directory, leave the setting blank and
run the updated notebook with the same input ZIP.

#### Recover the generation snapshot

The locked Hub client creates a `CACHEDIR.TAG` file and a per-revision tree
cache during local-directory downloads. The old snapshot verifier rejected
those entries. The original results archive contains the failure code and GPU
smoke evidence. Its contents do not identify the first rejected cache entry.
The new preparation path keeps the generation snapshot flat. It verifies the
size and SHA-256 of each reused pinned file before publishing it in
`/content/pixelrag-vlm-verified/<revision>`. Missing files come from the exact
pinned HTTPS URLs. The legacy directory remains available for recovery.
[Hub cache markers](https://github.com/huggingface/huggingface_hub/blob/v1.33.0/src/huggingface_hub/_local_folder.py)
[Hub revision trees](https://github.com/huggingface/huggingface_hub/blob/v1.33.0/src/huggingface_hub/_tree_cache.py)

For the stopped run, paste the prepared recovery cell into the original connected
Colab notebook. It uses the initial workspace for the verified upload and installed
candidate, and the second workspace for the checksum-pinned smoke ZIP. It checks
the current T4 environment and the source again, then proceeds to the generation
snapshot and both V3 variants. A fresh Colab session needs the updated input
bundle built by the command above.

### Generation-only notebook

From the repository root, prepare a fresh bundle from the verified original PDF,
report pair and existing CPU preflight PNGs:

```powershell
services/ai/.venv/Scripts/python.exe scripts/prepare-colab-vlm.py --inputs .local/evaluation/colab --pages .local/evaluation/colab/pdf-preflight/pages --pdf A:/PixelRAG-AI.local/evaluation/colab/advanced-trees.pdf
```

The command prints the ignored ZIP path/SHA-256 and writes a private receipt beside
it. It validates report consistency, the raw-report SHA reference, original PDF SHA
and selected PNG bytes/dimensions. Selection follows the actual `ll` rank-one hit,
not relevance labels or an injected page number. The genuine current reports select
row 6 / original page 7. These checks establish consistency with the user-confirmed
experiment, not independent cryptographically signed execution provenance.

The ZIP includes reviewed source, dependency/model pins, both reports and only the
selected PNG. It excludes the PDF, vectors, FAISS bytes, weights, credentials and
previous answers. It is still **private document material**. Each attempt uses a
fresh UUID directory, preserving previous exports.

The builder checks the SHA-256 of the exact report and PNG bytes written to the
archive. It enforces the notebook's 12 MiB upload and 16 MiB expanded limits
before creating the export. Use the default ignored `.local/colab/vlm/` path
for exports inside the checkout, or specify a private destination outside it.

1. Open `notebooks/pixelrag_colab_vlm.ipynb` in the existing Colab account.
2. Select a free T4 runtime and run all cells. Upload the printed private ZIP once
   when prompted; compare its printed hash with the local receipt.
3. The notebook verifies inputs, reuses compatible dependency/model caches, checks
   the immutable checkpoint and runs full-page 1 MP and 2 MP v3 variants sequentially.
   Both use the same model, prompt, query and 512-token output cap. Each subprocess
   has a 600-second limit and exits before the next load. The 1 MP baseline isolates
   the prompt change from v2; the 2 MP variant then changes resolution alone.
4. Optionally select an explicit normalized `CROP` from the source preview and rerun
   the generation cell. This runs only the manual-crop variant. It records full-page
   source hashes, original PDF page, normalized/pixel bounds and derived input hash.
   No region is chosen automatically, and this is not production tile retrieval.
5. Inspect each preview/output and download the private reports ZIP into ignored
   `.local/evaluation/colab/vlm/`. Each variant has a separate `generation.json`.
   Import actual files with `scripts/import-colab-generation.py --generation <path>`;
   v1/v2 histories remain supported and re-verification appends receipts. Keep notebook
   outputs private and clear execution outputs before committing notebook changes.

An operable authenticated Colab browser session has not been established through
the available browser workflow. Interactive execution is the remaining manual step;
no keys, account purchases or hosted-provider configuration are required.

## Evidence and acceptance

The private report records PDF/report/PNG hashes, selected rank/row/page, an
experiment-only citation UUID, both model revisions, runtime, pin hash, FP16/SDPA,
load/generation wall times, GPU counters, processed image grid, tokens and raw output.
New reports record grounding prompt version/SHA-256; these fields are not added
retroactively to the unchanged first report.
V3 adds the exact controlled variant and image-view provenance. The importer
recomputes crop bounds, dimensions and PNG hash from the verified original, rejects
unreviewed caps/views and always records semantic correctness as unverified.
It reuses the production grounding prompt and `AnswerResponse` schema. Unknown or
duplicate citations, invalid citation/status combinations, duplicate JSON keys,
fenced prose, missing EOS/truncation and nonfinite logits fail closed. Raw output is
preserved privately on schema failure; there is no silent repair or expected
explanation in the prompt.

`completed` records generation plus output-contract validation. A model's `grounded`
status does not prove factual accuracy. `human_grounding_review` stays `pending`;
record review separately without altering raw evidence. Check visible nodes,
rotation direction, subtree movement, BST order, unsupported claims and unreadable
handwriting. Insufficient evidence or invalid JSON is an honest measured outcome.

`production_pipeline_verified`, `hosted_vlm_verified` and
`clickable_citations_verified` remain false. The UUID identifies an experiment image,
not an ingested document/page or signed application source. Authenticated upload,
durable worker publication, compatible live query embeddings, persisted FAISS,
hosted answers and viewer navigation still require the existing private deployment
and an authorized compatible VLM provider. Do not publish experimental FP16 vectors
as production BF16 indexes or mark a document ready using these reports.

Offline checks:

```powershell
services/ai/.venv/Scripts/python.exe scripts/validate-colab-vlm.py
services/ai/.venv/Scripts/python.exe -m pytest services/ai/tests/test_colab_vlm.py -q
```

Tests use explicit synthetic interfaces for tampering, alternate rank-one pages,
missing files, citation failures, native message shape, actual-grid/token limits,
nonfinite-logit guards and unsafe archives. They do not run GPU inference or evaluate
handwriting. See [application E2E](application-e2e.md) for the unchanged next
production milestone.

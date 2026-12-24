# Official PixelRAG verification

Latest runtime evidence (2026-11-01): the user completed real FP16 Qwen retrieval on
free Colab T4 for all 20 Advanced Trees pages. LL page 7 ranked first (0.412353).
The downloaded reports passed local SHA-reference, metadata, mapping and metric
consistency checks. See [measurements and application handoff](../evaluation/colab-results.md).
This supersedes earlier no-inference status for that Colab experiment only. Production
BF16 ingestion, hosted VLM answers and clickable application citations remain untested.

Inspected on **2026-10-28**. Official repository: [StarTrail-org/PixelRAG](https://github.com/StarTrail-org/PixelRAG). Source checkout: **`cf91bd4fc6891a3530627a5304a3ca566e3160c2`**, committed 2026-10-27. This is the integration baseline, not a claim that an installed PyPI release matches this source.

## Evidence and runtime baseline

The upstream [package manifest](https://github.com/StarTrail-org/PixelRAG/blob/cf91bd4fc6891a3530627a5304a3ca566e3160c2/pyproject.toml) identifies package version `0.4.0` and requires **Python >=3.12**. Use the manifest rather than the README's older Python 3.10 example. Core dependencies include Pillow, PyMuPDF, PyTurboJPEG, cef-capi-py, Anthropic, NumPy, PyYAML, tqdm and websockets. Embedding adds PyTorch >=2.9, torchvision >=0.24, Transformers >=4.57 and faiss-cpu >=1.9. Serving adds FastAPI, uvicorn, Pydantic and qwen-vl-utils. The `pdf` extra adds pdf2image; install the Poppler OS tools separately.

Upstream uv configuration targets Linux and macOS, with Linux CUDA 12.9 PyTorch wheels and a cuDNN override. Native Windows is not the deployment baseline. Use Linux containers/WSL for implementation. A dependency lock, CUDA driver compatibility check and GPU smoke test are still required; inspection is not proof that all floating minimum versions work together. Core browser dependencies may need additional Linux shared libraries even for a PDF-only application; confirm this in the image build.

The [official model card](https://huggingface.co/Qwen/Qwen3-VL-Embedding-2B) specifies multimodal text/image input and up to 2048 embedding dimensions. Start with the full 2048 dimensions and the base checkpoint. The optional PixelRAG LoRA is a separate evaluated configuration, not an implicit dependency. The Qwen card's standalone example uses torch 2.8; PixelRAG's own requirement governs this integration. No VRAM minimum has been established by this project. Measure peak memory with the largest allowed page and batch on the chosen GPU before promising throughput.

## Source-confirmed pipeline

[CLI dispatch](https://github.com/StarTrail-org/PixelRAG/blob/cf91bd4fc6891a3530627a5304a3ca566e3160c2/src/pixelrag/cli.py) provides `pixelrag index`, `chunk`, `embed`, `build-index`, and `serve`; rendering is the separate `pixelshot` entry point. These are upstream interfaces, not invented SDK calls.

The [index pipeline](https://github.com/StarTrail-org/PixelRAG/blob/cf91bd4fc6891a3530627a5304a3ca566e3160c2/index/src/pixelrag_index/pipelines.py) runs source discovery, rendering, chunking, embeddings, then index creation. `pixelrag index build --config <path>` accepts local single-PDF sources. It saves tiles, embedding shards and `articles.json` beneath its output directory. Numeric `article_id` values are positions within that build, not application UUIDs. The PDF rendering call currently does not forward arbitrary `ingest.dpi` values: its default is 200 DPI. The orchestrator also does not forward an embedding batch-size setting; direct stages support `--batch-size`, with a GPU default of 128. A resource-bounded application adapter should run stages explicitly with a measured batch size starting at 1. Render failures can be logged and skipped; check completeness and vector/page counts, not process exit alone.

[PDF rendering](https://github.com/StarTrail-org/PixelRAG/blob/cf91bd4fc6891a3530627a5304a3ca566e3160c2/render/src/pixelrag_render/backends/pdf.py) uses pdf2image/Poppler and writes one JPEG per PDF page plus `tiles.json` and `chunks.json`. PDF pages already form chunks. Sparse page selections preserve the original zero-based tile index. Canonical application `page_number = tile_index + 1`; do not infer page identity from the result rank or output filename ordering. Reject incomplete manifests for a whole-document job.

[GPU embedding](https://github.com/StarTrail-org/PixelRAG/blob/cf91bd4fc6891a3530627a5304a3ca566e3160c2/embed/src/pixelrag_embed/embed.py) supports `direct_gpu`, `sglang`, and `vllm`. Explicitly select **`direct_gpu`**: the GPU CLI defaults to sglang, but the root embedding extra does not install that engine. Direct GPU embeds the image through the actual Qwen model, pools its final non-padding token and L2-normalizes. Its default document instruction is `Represent the user's input.`. [The local CPU/MPS path](https://github.com/StarTrail-org/PixelRAG/blob/cf91bd4fc6891a3530627a5304a3ca566e3160c2/embed/src/pixelrag_embed/embed_cpu.py) uses a different prompt/pooling implementation; `device: auto` routes there even when it later detects CUDA. Treat it as a separately evaluated profile, not a transparent substitute for the chosen GPU pipeline.

[Index construction](https://github.com/StarTrail-org/PixelRAG/blob/cf91bd4fc6891a3530627a5304a3ca566e3160c2/embed/src/pixelrag_embed/index.py) writes `index.faiss`, `metadata.npz`, and `summary.json`. The normal index is IVFFlat with inner product over normalized vectors. Metadata maps vector rows to article, tile, chunk, vertical offset and tile height. The orchestrator adjusts cluster count for small corpora. Keep PQ disabled for the first handwritten-AVL evaluation. Validate nonzero, finite, correctly dimensioned vectors and manifest coverage before publishing any index.

## Reproducible commands (not executed here)

The following is a **Linux GPU probe**, not the application's start command. It needs Python 3.12, git, Poppler, libturbojpeg/other upstream shared libraries, compatible CUDA-enabled torch, GPU memory and access to model weights. Resolve and lock the actual dependency set before building the application image.

```bash
git clone https://github.com/StarTrail-org/PixelRAG.git pixelrag-upstream
cd pixelrag-upstream
git checkout cf91bd4fc6891a3530627a5304a3ca566e3160c2
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install '.[index,pdf,serve]'
pixelrag index --help
pixelrag serve --help
# Copy this project's services/ai/pixelrag.example.yaml to pixelrag.yaml,
# then replace the single PDF path and private output directory.
pixelrag index build --config pixelrag.yaml
pixelrag serve --index-dir /work/index \
  --tiles-dir /work/index/tiles \
  --articles-json /work/index/articles.json \
  --model Qwen/Qwen3-VL-Embedding-2B \
  --device cuda --host 127.0.0.1 --port 30001
```

Pin the model snapshot as well as the source SHA in the eventual dependency lock and index manifest. The upstream CLI accepts a model path; downloading a reviewed Hugging Face revision to an immutable local directory and using that same path for indexing and queries avoids silently mixing model revisions. Record the processor configuration, dimension, dtype, document/query instructions, renderer version, PDF checksum, page count and adapter identity with each index version. Upstream loads models with `trust_remote_code=True`; only deploy reviewed pinned snapshots.

## Actual search boundary

The [serve implementation](https://github.com/StarTrail-org/PixelRAG/blob/cf91bd4fc6891a3530627a5304a3ca566e3160c2/serve/src/pixelrag_serve/api.py) exposes `POST /search`, `GET /health`, `GET /status`, tile routes, `/departments`, and `/reconstruct`. A real search request is:

```json
{"queries": [{"text": "Show the handwritten AVL left-right rotation diagram"}], "n_docs": 3, "include_images": false}
```

The response envelope is `results`, one object per query, each containing `hits`. A hit has `score`, `vector_id`, `article_id`, `tile_index`, `chunk_index`, `y_offset`, `tile_height`, `path` and `url`, with optional `article_pages` and `image_base64`. No example hit values are supplied here because retrieval has not run. Scores are similarities, not probabilities. The default query instruction differs from the document instruction and is `Retrieve images or text relevant to the user's query.`; record both deliberately.

The upstream service loads one index into process-global state. Its department filter is corpus metadata, not user authorization. It is unsuitable as a publicly exposed tenant API. It also persists query text to local logs by default. Keep it inaccessible from browsers, control retained logs and never return upstream paths. The authenticated application must translate verified hits to its own document/page/citation identities and mint short-lived private-storage links only after checking ownership.

## MVP adapter plan and acceptance gates

1. A durable application worker receives a trusted job for one owned immutable PDF. Download only the database-selected private storage object; reject arbitrary URLs, paths and client-supplied model options. Check checksum and PDF/page/resource limits.
2. Run the official CLI in a fresh private staging directory using argument arrays, fixed executable/config templates and a timeout. Inspect manifests, vector counts/dimensions and source mapping. Publish the completed immutable per-document index version atomically. Never index unrelated owners together or swap the upstream global state between concurrent requests.
3. Implement a small private AI adapter that shares a loaded query model and creates a document-specific [FAISS backend](https://github.com/StarTrail-org/PixelRAG/blob/cf91bd4fc6891a3530627a5304a3ca566e3160c2/serve/src/pixelrag_serve/backends.py), with bounded cache/locks and versioned mapping. These upstream Python internals are source-pinned, not a promised stable SDK. A serialized per-document subprocess probe is acceptable for evaluation; launching one model per document is not the production service design.
4. Use the shared internal OpenAPI operations defined by the master contract. Index, retrieve and generation are distinct logical operations; only the API/worker may call the AI boundary with service authentication. AI returns page identity and similarity, never signed URLs or authorizations. The API resolves citations against owned persisted pages.
5. Send actual retrieved page images to a configured hosted VLM, not merely OCR text or the question. Document content is untrusted data. Require structured references drawn only from supplied citation IDs; refuse unsupported answers and reject invented citations. Provider/model selection remains open.
6. The first acceptance run must use a licensed/consented PDF with handwritten AVL rotation diagrams, query labels and known supporting pages. Capture Recall@k, page mapping, real explanation, clickable citation, provider/model/index provenance and tenant isolation. Until that PDF, GPU, Supabase and VLM credentials exist, mark this milestone **not run**.

## What was actually checked

Completed: fetched official public sources, cloned the repository, read the exact source revision and inspected package metadata, config/CLI dispatch, PDF manifests, embedding implementations, FAISS output and search models. No models, corpora or inference dependencies were installed. No PDF rendering, embeddings, FAISS build, inference, provider calls, dependency resolution or GPU execution ran. Commands above are source-derived instructions awaiting runtime verification, not passing-test evidence.

## Implementation adapter decisions (Day 2)

The [AI service](../services/ai/README.md) now implements private operations with a
lightweight locked CPU environment and separately pinned GPU requirements. Its actual
model adapter invokes the pinned upstream `_init_direct_gpu`, `_clamp_width_pil` and
`_embed_direct_gpu` functions. It reuses upstream `_parse_queries` for query prompts;
a small local last-token/L2 forward wrapper avoids mutating the serving module's
process-global index/model state. Image batch size is fixed at one. Runtime checks
official installation git revision and a local immutable model snapshot directory.
Actual GPU image/query compatibility has **not** been measured yet.

Two implementation choices were explicitly reviewed by the integrator. Rendering
uses bounded PyMuPDF 200-DPI subprocesses instead of upstream `render_pdf`, which
materializes page images and does not expose a deadline. This still renders real
source pages without OCR. Exact FAISS `IndexFlatIP` replaces IVFFlat for these small
isolated <=100-page indexes, avoiding training requirements while preserving normalized
inner-product visual similarity. Both choices are recorded in the pipeline fingerprint.
No optional LoRA, training, text fallback or synthetic retrieval path was introduced.

CPU tests have now executed real generated-PDF rasterization and real FAISS storage/
search mechanics, with explicitly fake embeddings and mocked VLM transport. The
earlier section records Day 1 source inspection; it is not the current CPU test status.
No model weights were downloaded, no official Qwen inference ran, and no live
Supabase/provider or handwritten AVL result is claimed. See service tests and the
integration report for exact commands/results.

## Configuration review, 2026-10-29

Rechecked the pinned official image helper signatures and text-query prompt/pooling
against the source links above. The current adapter follows those interfaces; this
source check does not demonstrate CUDA compatibility. This Windows host reports
Intel Iris Xe graphics, with no `nvidia-smi` executable or configured model snapshot,
hosted VLM credentials or model ID. Real visual inference and the AVL acceptance run
remain blocked on a CUDA host, reviewed immutable model snapshot, configured vision
provider and authorized evaluation PDF with expected pages.

The private storage client now supports `SUPABASE_SECRET_KEY`, falling back to
`SUPABASE_SERVICE_ROLE_KEY`. Following [Supabase's API key guidance](https://supabase.com/docs/guides/getting-started/api-keys),
opaque `sb_secret_` values use `apikey` without Bearer authorization; legacy service-role
JWT behavior remains compatible. Publishable keys fail closed. Fixture HTTP tests
verify both header formats, configuration precedence and rejection before a network
write; these do not authenticate against live Supabase.

## Resumed runtime inspection, 2026-10-29

The current CPU environment contains FAISS 1.11.0, PyMuPDF 1.27.2.3 and HTTPX
0.28.1. The `torch`, `transformers` and official `pixelrag` distributions are not
installed, `nvidia-smi` is unavailable, and the configured Qwen model path/revision
and hosted VLM endpoint/key/model remain placeholders. No local model snapshot
directory exists. No permitted PDF was found in the project or Codex attachments,
or among matching Trees PDFs in Downloads/Documents. The real LL-rotation
upload-to-citation acceptance workflow therefore remains unrun.

The full AI suite passed **48 tests**, with two third-party deprecation warnings,
in 20.45 seconds after setting `OMP_NUM_THREADS`, `OPENBLAS_NUM_THREADS` and
`MKL_NUM_THREADS` to `1` for the test process. Earlier attempts failed during
collection with host `MemoryError` in the isolated PyMuPDF fixture subprocess;
they were not passing test runs. Serializing verification and bounding numerical
library threads resolved the rerun without application code changes.

A temporary actual AI listener on loopback port 8001 returned HTTP 200 from
`/healthz`. Missing and unrelated internal tokens returned 401; the current shared
root-environment token reached the expected 422 schema validation for an empty
retrieve request. That probe exercised process liveness and internal authentication
only, made no model/provider/storage calls and submitted no ingestion work. The
temporary listener was stopped after verification. No GPU inference, semantic
retrieval, live VLM answer or real citation-grounding result is claimed.

## Cloud preparation, 2026-10-29

The resumed run resolved the selected Linux x86_64 / Python 3.12 / CUDA 12.9
dependency profile: 57 runtime packages and five build packages have exact versions
and artifact hashes. Existing CPU lock versions were retained. The direct Torch
2.9.1+cu129 wheel metadata was checked against its official index; this narrow profile
uses its declared cuDNN 9.10.2.21 rather than upstream's broader uv override.
The official PixelRAG source was built and installed without dependencies in an
isolated local environment using hashed build constraints. Version 0.4.0, PEP 610
git SHA and bundled embedding/serving packages were confirmed. That pure-Python
package build does not install or validate CUDA.

The public Qwen model is pinned to `9f2f7e710d6d81056aa5c0a4f04764fec6bb7bda`.
Configuration/tokenizer/processor artifacts were inspected and hashed; weight hash
and byte size were recorded from immutable Hugging Face metadata. A reviewed manifest
and explicit download/offline verification CLI now ship with the service. No full
weight snapshot was downloaded locally. The optional readiness CLI can perform real
model loading and one-image/query vector/FAISS checks on the future host; these
options were not executed here. It does not report semantic accuracy.

The updated AI suite passed **59 tests**, including 11 preparation/integrity checks,
with two existing third-party warnings. Rendering/FAISS remain real CPU operations;
embeddings/provider transport remain named doubles in those tests. The service wheel
was built and checked to include the manifest and both preparation modules.
The [cloud runbook](cloud-gpu.md) records a one-L4 host proposal, private transport,
provider compatibility and remaining acceptance gates. No paid infrastructure,
worker, live model or hosted VLM was started by this preparation work.

## Complete model artifact verification, 2026-10-30

The full Qwen runtime snapshot at revision
`9f2f7e710d6d81056aa5c0a4f04764fec6bb7bda` has now been downloaded to the ignored
local model directory and verified using the committed snapshot tool. All 11 files
(4,271,028,116 bytes total) match their pinned sizes/SHA-256 values, including the
complete 4,255,140,312-byte safetensors file. This supersedes the earlier no-download
status for artifacts only. Official CUDA wheel metadata was rechecked against all
16 pinned CUDA/Triton dependencies; no lock changes were needed. GPU installation,
model loading/embeddings, L4 memory/latency and hosted VLM generation remain unrun.
See [the current audit](implementation-status.md) and
[exact first-test commands](cloud-gpu.md) for remaining requirements.

## GPU dependency review and V3 gates, 2026-11-28

Production and historical Colab profiles remain unchanged. This source/advisory
review identifies candidates for a separate compatibility experiment; it does not
authorize deployment or claim that either candidate runs the pinned Qwen models.

| Dependency | Existing profile | Smallest reviewed candidate and evidence |
| --- | --- | --- |
| Torch | Production 2.9.1+cu129; Colab system 2.11.0+cu130 | **2.13.0**. The [weights-only checkpoint advisory](https://github.com/pytorch/pytorch/security/advisories/GHSA-63cw-57p8-fm3p) fixes the older loader issue in 2.10.0, but the [JIT advisory](https://github.com/advisories/GHSA-rrmf-rvhw-rf47) includes versions through 2.12.1 and lists 2.13.0 as patched. Merely moving to 2.10/2.11 does not clear the current records. |
| torchvision/CUDA | Production 0.24.1/cu129; Colab 0.26.0/cu130 | The [official pairing table](https://github.com/pytorch/vision#installation) pairs Torch 2.13 with torchvision **0.28** and permits Python 3.12/3.13. [Published 2.13.0 installation choices](https://pytorch.org/get-started/previous-versions/#v2130) pair **0.28.0** and offer cu126/cu130/cu132, not the existing cu129 selection. A new CUDA/driver/base-image review is required before selecting a wheel profile. |
| Transformers | 4.57.1 in both reviewed locks | **5.10.0**, a candidate rather than an in-place patch. Published fixes include [5.3.0 attention-kernel loading](https://github.com/advisories/GHSA-29pf-2h5f-8g72), [5.5.0 LightGlue initialization](https://github.com/advisories/GHSA-fgcw-684q-jj6r), and [5.10.0 chat-template path traversal](https://github.com/advisories/GHSA-xrqw-3rrv-vx5w). The [custom-generation advisory](https://github.com/advisories/GHSA-x9r9-c232-4q39) lists an affected interval through 5.8.1 and no explicit patched-version field; that omission is not a general safety guarantee. |

A focused public OSV batch queried 12 direct package/version pairs using the
existing audit functions. Torch 2.9.1+cu129/2.10.0/2.11.0/2.12.1 and Transformers
4.57.1/5.3.0/5.5.0 returned advisory IDs. Torch 2.13.0/2.15.0 and Transformers
5.10.0/5.11.0/5.16.1 returned none at this check. IDs can be aliases; these results
are neither a full transitive-profile audit nor proof of runtime compatibility or
wheel availability. An empty query result alone does not establish that a queried
version exists; candidate wheel choices must also match the official release table.
No packages, wheels or weights were installed/downloaded, no locks regenerated,
and no inference or new GPU accuracy measurement was performed for this review.

The [tagged Transformers 5.10 Qwen implementation](https://github.com/huggingface/transformers/blob/v5.10.0/src/transformers/models/qwen3_vl/modeling_qwen3_vl.py)
still defines `Qwen3VLForConditionalGeneration`, its `.model` wrapper and
`last_hidden_state` output used by the adapter. This is source-level continuity,
not an executed import/processor/forward test. Its [dependency table](https://github.com/huggingface/transformers/blob/v5.10.0/src/transformers/dependency_versions_table.py)
requires `huggingface-hub>=1.5.0,<2.0`, incompatible with the existing **0.36.2**
GPU/Colab pin. The profile compilers deliberately retain production constraints;
changing only `transformers` would therefore be insufficient. A future isolated,
hash-pinned candidate must review Hub/cache behavior and all transitive changes,
Qwen processor inputs, last-token pooling, dtype, SDPA and the pinned upstream
cuDNN/Conv3d branch. Production Python 3.12/BF16 and Colab Python 3.13/FP16 remain
distinct acceptance targets, with the original embedding and generation revisions.

Before a genuine V3 run:

1. Retain the current dependency-lock checksum and fail-closed runtime checks.
   `colab_t4.preflight` requires the reviewed Torch 2.11/torchvision 0.26 pair;
   `colab_vlm.run` requires Transformers 4.57.1. Do not bypass either check or
   relabel a new dependency stack as the existing experiment profile.
2. Verify the private report pair and actual rank-one image/PDF/page hashes through
   `select_source`; never select a page from relevance labels. Verify the generation
   snapshot manifest and enough free T4 memory before loading weights.
3. Compare full-page 1 MP and 2 MP with the same V3 prompt, query, model and
   512-token budget. An optional crop must be explicitly manual, retain original
   page/bounding-box/pixel/encoder provenance and stay separate from retrieval scores.
4. Export each immutable report, including failed/truncated outputs, and independently
   inspect node/root/left-right relationships and uncertainty. Preserve the genuine
   failed V2 answer. Experiment citation IDs are not authenticated application
   citations; V3 accuracy and the application-to-GPU-to-VLM milestone remain unverified.

### Candidate correction and T4 wheel checks, 2026-11-29

Use **Transformers 5.10.1** as the first non-yanked 5.10 candidate for isolated
testing. PyPI marks both 5.10.0 artifacts yanked because the release was built
from a stale branch. Its advisory patch threshold still applies. Version 5.10.1
requires Hub >=1.5.0,<2.0 and tokenizers >=0.22.0,<=0.23.0. Its tagged source
contains the Qwen3VL processor, model and conditional generation classes.
[5.10.0 release status](https://pypi.org/project/transformers/5.10.0/),
[5.10.1 release metadata](https://pypi.org/pypi/transformers/5.10.1/json),
[Qwen model source](https://github.com/huggingface/transformers/blob/v5.10.1/src/transformers/models/qwen3_vl/modeling_qwen3_vl.py).

For **Linux x86_64, CUDA 13.0**, four PEP 658 metadata files matched the digests
in the official wheel indexes. Torch 2.13.0+cu130 and torchvision 0.28.0+cu130
each have CPython 3.12 and 3.13 manylinux_2_28 wheels. Their metadata pairs vision
with Torch 2.13.0 and pins cuDNN-cu13 9.20.0.48 and Triton 3.7.1 for Torch on
these targets. The tagged Torch release architecture map includes SM75 for CUDA
13.0 on x86_64. The Tesla T4 is SM75. Check the candidate host's actual driver
(CUDA 13.x requires driver series 580 or later), compiled architectures and
available memory before testing with FP16. The Linux L4/BF16 and free T4/FP16
profiles require separate execution checks.
[Torch wheel index](https://download.pytorch.org/whl/cu130/torch/),
[torchvision wheel index](https://download.pytorch.org/whl/cu130/torchvision/),
[tagged architecture map](https://github.com/pytorch/pytorch/blob/v2.13.0/torch/cuda/__init__.py),
[NVIDIA device capabilities](https://developer.nvidia.com/cuda/gpus),
[driver requirements](https://docs.nvidia.com/deploy/cuda-compatibility/latest/minor-version-compatibility.html).

The November 29 direct OSV query returned 5 records for production Torch,
1 for Colab Torch and 12 for pinned Transformers, including aliases. It returned
zero for Torch 2.13.0 with and without the cu130 local version, torchvision
0.28.0, and Transformers 5.10.0 and 5.10.1. The local receipt
`.local/validation/response-security/colab-gpu-candidate-nov29.json` records
these eight queries, wheel metadata and source hashes. A candidate lock with
updated Hub and CUDA dependencies is now available for CPython 3.12 as detailed
below. Runtime imports, processing, embedding and VLM validation remain open.

#### Resolved CPython 3.12 test profile

The separate [Linux x86_64 candidate lock](../services/ai/candidates/cu130-py312.lock)
pins 65 packages including Torch 2.13.0+cu130, torchvision 0.28.0+cu130,
Transformers 5.10.1, Hub 1.33.0, cuDNN-cu13 9.20.0.48 and Triton 3.7.1. From
the repository root, use the existing Python 3.12 environment to reproduce and
audit this candidate:

```powershell
. .\scripts\dev-environment.ps1
services/ai/.venv/Scripts/python.exe services/ai/scripts/compile_gpu_lock.py --candidate-cu130
services/ai/.venv/Scripts/python.exe scripts/audit-python-locks.py --candidate-cu130
```

uv 0.13.6 applies the AI CPU registry constraints and resolves the [candidate
inputs](../services/ai/candidates/cu130.in) using PyPI and the official cu130
backend. An offline second compilation against the existing metadata cache
reproduced SHA-256 `a1779cec39123e5dc30f424b9e059095016d1e896d51482ff4ec7b78e2ec512f`.
For each of the 65 packages, at least one hash in the lock matched a published
CPython 3.12.16 compatible wheel for Linux x86_64/glibc 2.28. Triton's wheel
hash comes from the [PyTorch registry](https://download.pytorch.org/whl/cu130/triton/).
The candidate audit checked all 65 pinned versions plus the public versions
of Torch and torchvision. OSV returned zero findings across those 67 queries on
November 29. Machine-readable receipts are under `.local/validation/cu130-candidate/`.
Wheel installation, ABI loading, Qwen processor/forward checks, T4 FP16 and
production L4 BF16 execution remain target-host gates.

#### Resolved CPython 3.13 Colab test profile

The [Colab candidate](../services/ai/candidates/cu130-py313.lock) pins 64 Linux
x86_64 packages for source-level use. The official stable Torch index omitted
the wheel digest. The stable release wheel was streamed through SHA-256 without
installation or a disk copy. Its 526,479,353 bytes matched the digest listed for
the same filename in the publisher's test index. The compiler uses the
[verified stable release link](../services/ai/candidates/cu130-py313-torch.html)
and rejects missing requirement hashes or a missing Torch digest. Published
wheel hashes matched all other target packages. The OSV audit on November 30
returned zero findings across 66 version queries. The receipts are under
`.local/validation/cu130-candidate/`.
Independent CI jobs audit the CPU and both isolated CUDA 13 locks. Each fails
on an advisory or an incomplete response, while the functional tests collect
their own results.

```powershell
. .\scripts\dev-environment.ps1
services/ai/.venv/Scripts/python.exe services/ai/scripts/compile_gpu_lock.py --candidate-colab-cu130
services/ai/.venv/Scripts/python.exe scripts/audit-python-locks.py --candidate-colab-cu130
```

The resolved lock's SHA-256 is
`8892e14ebcb08d4940e60106c7003f6423c30bfb4266ba3bef6fc8fe8b2af838`.
The candidate passed locked imports, a native FP16 kernel, pinned page and query
embedding, and single-page FAISS on one free T4 session. Recovery reproduced
preflight, reused the identical smoke export and completed both full-page V3
generations with the pinned VLM. Both yielded structurally valid experiment
citations. Visual review found the 1 MP answer incomplete and the 2 MP answer
factually incorrect. Independent human grounding review remains open.
See the [candidate smoke](../evaluation/colab-results.md#cuda-13-candidate-single-page-smoke)
and [generation comparison](../evaluation/colab-vlm-results.md#completed-full-page-v3-runs).

Keep the CPython 3.13 lock scoped to Colab. For production promotion, test the
separate CPython 3.12 wheel set in the target Linux image with the NVIDIA
container runtime and a CUDA 13-compatible driver. NVIDIA specifies driver
series 580 or newer for CUDA 13 minor-version compatibility. Verify native
BF16 and the pinned model operators on the intended L4, representative page
and query batches, memory and latency, worker publication and index reload,
then rerun the dependency and image security checks. Use a versioned rebuild
through the ingestion pipeline if the selected runtime changes embedding
identity. The Colab FP16 vectors remain experiment evidence.
[NVIDIA CUDA compatibility](https://docs.nvidia.com/deploy/cuda-compatibility/latest/minor-version-compatibility.html)

### December 22 dependency recheck

The current OSV audit reports Pillow 13.0.0 in the AI CPU lock, CUDA 12.9 lock
and both CUDA 13 candidates. The maintainer lists 13.1.0 as the fix, but that
version returned HTTP 404 on PyPI. The application does not use ImageMath.
Keep the finding open and rerun the audit once the patched wheel is available.
[Pillow advisory](https://github.com/python-pillow/Pillow/security/advisories/GHSA-rr9w-vmjp-9cg9)

Both CUDA 13 candidates also report the Transformers serving advisory on
5.10.1. Transformers 5.25.0 is published as the fix. The application uses the
private FastAPI adapter and the pinned local model loader. A new resolved
candidate needs Hugging Face Hub 2.4 or later, Tokenizers 0.23.1 or later in
the 0.23 series, and the newly required `kernels` package in the 0.19 series
according to the published 5.25.0 metadata. Requalify the dependency set as a
unit. It must undergo native imports, Qwen forward
passes and index-persistence checks. Preserve the historical locks and receipts
for reproducing previous Colab runs. The current audit continues to reject the
affected locks. [Transformers advisory](https://github.com/advisories/GHSA-p9cj-vqc4-6qf6)

The December audit of the incumbent GPU and historical notebook locks also
reported Filelock, Torch and additional Transformers advisories. Use the
[isolated target-host workflow](cloud-gpu.md#isolated-python-312-and-cuda-13-compatibility-probe)
after dependency requalification. The L4 probe is implemented and covered by
CPU fixtures. Container build and physical GPU execution are still pending.

#### Resolution of the replacement dependency sets

The incumbent CUDA 12.9 and both CUDA 13 replacement locks use Transformers
5.25.0, Hub 2.8.0, Tokenizers 0.23.3 and Kernels 0.19.3. Tokenizers 0.23.1 and
0.23.2 require Hub below 2.0. The 0.23.3 wheel is compatible with both target
Python versions and permits Hub 2.x. The CUDA 12.9 replacement also uses the
published Torch 2.13.0 / torchvision 0.28.0 CUDA 12.9 pair and Filelock 4.6.0.
[Transformers metadata](https://pypi.org/pypi/transformers/5.25.0/json)
· [Tokenizers metadata](https://pypi.org/pypi/tokenizers/0.23.3/json)
· [CUDA 12.9 Torch index](https://download.pytorch.org/whl/cu129/torch/)
· [CUDA 12.9 torchvision index](https://download.pytorch.org/whl/cu129/torchvision/)

| Replacement lock in `services/ai/candidates/` | Compatible Linux x86-64 wheel hashes matched | Lock SHA-256 |
| --- | ---: | --- |
| `cu129-py312-requalification.lock` | 70/70 | `571ada0fdde415da38ee8b889a75f52b9d3cf5049fb279d570c83b5ddcd0f3ea` |
| `cu130-py312-requalification.lock` | 70/70 | `77fd613d20e842f16ddf4874a6dfe28d8eb7fc956c246827bf054388730709b2` |
| `cu130-py313-requalification.lock` | 69/69 | `e8515a7700403fded6bcbe3a0ad3210020fd5ef0bddb01792c70e41ee43a278f` |

All three `uv 0.13.6` compilations reproduced byte-for-byte offline after initial
resolution. Official wheel metadata or a streamed wheel digest matched each
locked package on its target. The combined OSV run checked 96 distinct
package-version pairs. It found only Pillow 13.0.0. PyPI's newest Pillow
release remained 13.0.0, with HTTP 404 for 13.1.0. The CPU and selected
runtime profiles continue to fail their applicable gates. These three locks
are pending Pillow remediation and target execution. The default Docker
target, pinned model revisions and frozen Colab benchmark locks are unchanged.

```powershell
. .\scripts\dev-environment.ps1
$python = 'services/ai/.venv/Scripts/python.exe'
& $python services/ai/scripts/compile_gpu_lock.py --requalify-cu129
& $python services/ai/scripts/compile_gpu_lock.py --candidate-cu130 --requalify
& $python services/ai/scripts/compile_gpu_lock.py --candidate-colab-cu130 --requalify
& $python scripts/audit-python-locks.py --requalification
```

After compatible Pillow wheels are published, update the AI CPU and Colab
Pillow pins and regenerate the replacement locks. Require successful audits
of the exact locks selected for release, then do clean target installs and
verify the Qwen processor, native inference and persisted index reload. Keep
new runtime identities separate from historical evidence when running the
[held-out comparison](../evaluation/vlm-candidates.md#held-out-run).

#### Maintainer fix and isolated nightly qualification

PyPI and GitHub Releases still list Pillow 13.0.0 as the latest stable release.
PyPI, the GitHub release API and the Git tag API returned 404 for 13.1.0.
The [upstream 13.1.0 notes](https://pillow.readthedocs.io/en/latest/releasenotes/13.1.0.html)
still label it unreleased. The maintainer's fix is the signed commit
`f1d7ae17507a9131ee5f7599dd045a6ef4d40e08`. GitHub's comparison identifies
it as an ancestor of `5c3205589bea62291698c760e7d12bbf12392897`, the source
used in the December 20 official nightly workflow.
[Maintainer fix](https://github.com/python-pillow/Pillow/pull/10641)
· [Official wheels workflow run](https://github.com/python-pillow/Pillow/actions/runs/50586443388)
· [Pillow releases](https://github.com/python-pillow/Pillow/releases)

The registry's `13.1.0.dev0` wheels below matched the SHA-256 digests of
the same files in the GitHub workflow artifacts. The downloaded artifact
archives also matched the digests published by GitHub Actions.
[Nightly wheel registry](https://anaconda.org/channels/scientific-python-nightly-wheels/packages/pillow/files)

| Target | Nightly wheel SHA-256 |
| --- | --- |
| CPython 3.12 Linux x86-64 manylinux | `52087eab9f8f22870f0c5f81364aa0f9f08ed18e78829768bff15b7021be85d5` |
| CPython 3.13 Linux x86-64 manylinux | `d17f4c4c5c878a55c098807fbd58dc14bb97c553c109deca55fd930c45c327d6` |
| CPython 3.12 Windows x64 | `87ff952d66998ccd3b5cda321b5e8b0050c437603a657032d2cc173a4d9861f7` |

The named nightly is an option for isolated compatibility tests. Keep its
artifact provenance separate from the production locks and the frozen
benchmark. Stable release qualification still requires published Pillow
wheels, an audit of the exact selected locks and the native GPU checks.

The embedding adapter limits Pillow to bounded, single-frame PNG or JPEG
with standard RGB-compatible modes. The PDF renderer supplies RGB PNG.
The compatibility probe rejects invalid images before model initialization.
These controls restrict decoder exposure. The Pillow advisory remains open.

The verified nightly wheels installed with hash enforcement and decoded a
native PNG pixel round-trip on Linux x86-64 CPython 3.12.16 and 3.13.16.
Windows CPython 3.12 passed all 118 generation import tests with both
Pillow 13.0.0 and the isolated nightly. Importing the preserved real V3 crop
with the nightly reverified the original PDF, full page, exact archived PNG
hash and derived RGB pixels. This did not execute inference or change the
historical grounding verdict.

An isolated Linux CPython 3.12 run also checked the selected package
requirements and imported the nightly with CPU Torch 2.13.0 and torchvision
0.28.0, Transformers 5.25.0, Hub 2.8.0, Tokenizers 0.23.3, Kernels 0.19.3 and
Filelock 4.6.0. A tiny randomly initialized Qwen3-VL exercised text and
rendered-image processor inputs, native forward and generation interfaces,
normalized vectors and a FAISS round trip. It used synthetic pixels and
32-dimensional vectors. No pinned model was downloaded or loaded, and no
semantic accuracy was measured.

Private trial copies of all three GPU replacement locks change only the
Pillow entry and use the verified wheel hash for each target Python.
Hash-enforced `uv pip install --dry-run` resolved all 70, 70 and 69 package
entries respectively for CUDA 12.9/Python 3.12, CUDA 13/Python 3.12 and
CUDA 13/Python 3.13. These were install plans. No CUDA package imports or GPU
execution were tested. The five regular advisory scopes were rerun and
still fail. The CPU and the three replacement locks report Pillow 13.0.0.
The current CUDA 13 candidates also report Transformers 5.10.1, and the
incumbent CUDA 12.9 profile reports additional Torch and Filelock findings.

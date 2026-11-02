# Free Colab T4 FP16 visual retrieval

For the next, separate grounded-generation experiment, use
[pixelrag_colab_vlm.ipynb](pixelrag_colab_vlm.ipynb) and the
[free VLM runbook](../docs/free-vlm-experiment.md). It consumes the verified LL
rank-one page image with a pinned open-weight VLM inside interactive Colab. The first
real generation report is [locally verified](../evaluation/colab-vlm-results.md);
the revised grounding prompt remains untested on GPU. Production interfaces are unchanged.

Open [pixelrag_colab_t4.ipynb](pixelrag_colab_t4.ipynb) in Google Colab using
**File → Upload notebook**, select **Runtime → Change runtime type → T4 GPU**,
and run the setup and all-page retrieval cells in order. No paid infrastructure,
Supabase credentials, VLM key, public listener, tunnel or worker is used.

The confirmed experiment environment is Python 3.13.16, Torch 2.11.0+cu130,
CUDA 13.0 and Tesla T4 with 14.56 GiB reported available memory. The notebook
also requires the matching torchvision 0.26.0+cu130. It checks the actual versions,
T4 identity and a tiny real FP16 CUDA kernel before downloading weights. A changed
profile stops instead of silently installing another Torch/CUDA build.

The previous one-page smoke has now succeeded on the user's free T4: model load
19.65 seconds, image embedding 3.87 seconds, query embedding 0.68 seconds, 2048-dimensional
vectors, verified snapshot checksums and FAISS round trip. The PDF has 20 pages but
only page one was embedded in that earlier smoke. The subsequent all-page run succeeded:
20 pages, LL page 7 at rank 1 (0.412353), 17.303 s page embedding time, 43.454 s total
indexing and 4.2256 GiB peak allocated memory. Only the LL query is labelled; the other
four queries and all VLM answers remain unevaluated. See the [locally verified reports
and next steps](../evaluation/colab-results.md); the notebook itself retains empty outputs.

## Supply the reviewed source bundle

From the committed Windows checkout, create a minimal archive:

```powershell
New-Item -ItemType Directory -Force .local/colab | Out-Null
git archive --format=zip --output=.local/colab/pixelrag-colab-retrieval-source.zip HEAD -- services/ai/src/pixelrag_ai services/ai/requirements-build.lock notebooks/colab_t4.py notebooks/colab_retrieval.py notebooks/deps
```

Upload that ZIP when the source cell asks. The source upload validates archive size,
member paths, allowed directories, symlinks and the model revision before using it.
Do not upload the whole working tree, `.env`, uploaded documents or model weights
in this archive. The notebook and all its outputs should remain private when used
with private notes. The notebook is committed with empty outputs.

Use the **new** source ZIP with the updated notebook. Source extracts into
`/content/pixelrag-colab-retrieval-src` so the earlier source directory is preserved.
You may reuse the current verified free T4 session: the setup checks every isolated
dependency version before reuse and still verifies upstream/native imports. The
unchanged model cache is checksum-verified again instead of being downloaded again.
Do not keep another model loaded concurrently. If the new source directory already
exists, skip its upload cell after a successful setup or use a fresh free session;
do not overwrite an earlier run's evidence.

The dedicated dependency profile in [deps](deps/README.md) is installed with hashes
into `/content/pixelrag-colab-deps-v2`; fresh subprocesses put that directory and the
reviewed source on `PYTHONPATH`. The production service package itself is **not**
installed on unsupported Python 3.13, and its Python requirement is not bypassed.
Existing production `uv.lock`/CUDA locks and code are unchanged. The source-pinned
upstream PixelRAG distribution supports Python >=3.12 and is installed without its
optional browser/training dependencies, using hashed build tools without build
isolation. Global Colab Torch/torchvision and other packages are left unchanged.
Actual native/import checks are still required on Colab; wheel resolution alone
cannot establish full runtime compatibility. TF/Flax are disabled for this experiment.

## Model and precision boundaries

The SAME model `Qwen/Qwen3-VL-Embedding-2B` is pinned to
`9f2f7e710d6d81056aa5c0a4f04764fec6bb7bda`. The existing application snapshot tool
downloads and verifies all 11 runtime files, including the full safetensors checksum.
Allow approximately 4.27 GB for the snapshot and at least 12 GiB free local disk for
packages/scratch/headroom. Keep it under `/content`, not a Drive/FUSE mount: the
downloader uses hard-link publication. No HF token is needed for this public snapshot.

T4 has no native BF16 tensor cores, even if the Torch API reports BF16 support.
`ColabFP16Embedder` overrides **loading only**, explicitly selecting `torch.float16`
and SDPA on the native Qwen class. It inherits the existing image/query implementation
unchanged, including official PixelRAG prompts, visual preprocessing, last-token
pooling and normalization. It does not call upstream's hard-coded BF16 loader or
modify its Conv3d patch, production defaults or framework globals. FlashAttention2,
quantization, OCR retrieval and CPU/mock fallback are not introduced.

The process checks at least **10 GiB free GPU memory immediately before loading**.
This is a conservative starting budget, not a measured minimum or a guarantee of fit.
Use one model and one image at a time. On OOM, reconnect/stop and inspect the safe
failure report; no automatic dtype/model substitution is permitted. Non-finite,
zero, non-unit or incorrectly dimensioned outputs fail rather than being reported
as successful embeddings. BF16-trained weights can expose FP16 numerical issues;
the real test must determine whether this source/input combination works.

## Optional original one-page smoke

Upload one permitted PNG/JPEG or PDF. For PDF select its real one-based diagram page;
the existing renderer runs in a 120-second subprocess with the same 100-page,
25-million-pixel, 200-DPI and 512-MiB rendered-byte bounds. Images use the production
width clamp and actual visual model. The notebook never generates a fake notes page.

The smoke produces real image and text vectors, checks finite `(1, 2048)` unit vectors,
and saves actual arrays in `embeddings.npz`. Model computation is FP16; returned arrays
are stored as float32 for inspection/FAISS, as in the existing adapter boundary.
`report.json` records model/upstream/runtime versions, input/page hashes, load/image/
text wall seconds, and GPU free/total/allocated/reserved/peak GiB per stage. CUDA
synchronization bounds each timed call. These are cold-call wall latencies including
preprocessing/transfers; model-load time includes verification. They are not warmed
throughput benchmarks. Allocated/reserved peaks are PyTorch allocator counters;
free/total values come from the CUDA driver. The model subprocess exits and releases
GPU allocations.

A one-image FAISS round trip checks mechanics; the sole possible hit cannot prove
LL recall or citation accuracy. There is no VLM generation or production ingestion.
Do not publish these FP16 experimental vectors into production BF16 indexes. Store
downloaded reports/vectors privately; do not commit them. The existing full
[AVL evaluation](../evaluation/README.md) remains a separate milestone.

## Run all 20 Advanced Trees pages

1. Select the same free T4 runtime and upload the updated notebook/source ZIP.
   Run setup, preflight and snapshot verification; upload the original **20-page PDF**.
   The single-page smoke cells are now optional and can be skipped.
2. In **All-page retrieval**, keep the exact LL question plus the RR/LR/RL/balance
   inspection queries. The query file permits only `id` and `query`; it rejects
   relevant-page labels and expected answers. Independently annotate any additional
   supporting pages from the original PDF before viewing rankings if scoring them.
3. Run the indexing/search cell. It requires all 20 pages, renders at the existing
   200-DPI/resource limits, embeds one actual page image at a time with the existing
   FP16 PixelRAG image method, and loads the model once. Each checked 2048-dimensional
   vector has an explicit zero-based FAISS row and one-based original PDF page.
   Incomplete vectors/pages fail; there is no seeded hit or text/OCR fallback.
4. The same production `checked_vectors` normalization and exact `IndexFlatIP` policy
   produce cosine similarities. The index is written/reloaded before search; all
   actual rows are searched and ties use original page number. Top-five results show
   real pages/scores, indexing time, per-query embedding/search latency and GPU memory.
   See [FAISS's normalized inner-product guidance](https://github.com/facebookresearch/faiss/wiki/MetricType-and-distances).
5. Run previews. The default displays the actual LL top five, verifying each PNG's
   page path and checksum. Add other query IDs to `PREVIEW_QUERY_IDS` if desired.
6. Run the separate evaluation cell. `LABELS["ll"] = [7]` is the user-supplied expected
   diagram page; it is never passed to embedding, index construction or FAISS search.
   Confirm the report's PDF SHA belongs to the same Advanced Trees file. Evaluate
   Hit@1/3/5, Recall@1/3/5 and reciprocal rank@5 from the saved raw ranking. A miss is
   reported honestly. Other rotation queries remain pending/null until independently
   labelled; aggregate means exclude them rather than treating them as failures.
7. Optionally download `retrieval.json`, `evaluation.json` and the results ZIP. Each
   export creates a fresh private UUID directory, preserving earlier archives. The ZIP
   contains relative-path page PNGs, real vectors and FAISS, but not the original PDF.
   Keep these document-derived artifacts private and out of Git.

See [artifact reuse boundaries](../docs/colab-artifact-reuse.md) before using a cached
export. Cache verification/replay is separate from application ingestion and cannot
replace compatible live query embeddings or lease-fenced publication.

`retrieval.json` is saved before labels are read and never overwritten by evaluation.
`evaluation.json` binds the raw report SHA and PDF SHA to the labels/metrics. All page
paths are relative so the JSON and optional ZIP are portable. Timing fields separate
rendering, model loading, all image embeddings, FAISS build/persistence, query embedding
and search; total indexing is reported both including and excluding model load.
GPU counters include per-page/query memory and PyTorch allocator peaks, plus sampled
driver-free memory. These are measured wall times, not fabricated benchmark values.

No additional crop tiles are introduced: the current application adapter implements
whole-page PDF retrieval. Its one-row/one-page mapping is preserved. Adding a separate
crop policy would need its own implementation/profile/evidence. There is no VLM call,
paid service, production deployment or change to authentication, architecture or locks.

## Validation and limits

Run offline from the repository root:

```powershell
services/ai/.venv/Scripts/python.exe scripts/validate-colab-notebook.py
services/ai/.venv/Scripts/python.exe -m pytest services/ai/tests/test_colab_notebook.py -q
services/ai/.venv/Scripts/python.exe -m pytest services/ai/tests/test_colab_retrieval.py -q
```

Offline checks compile notebook cells, require empty outputs and model pins, and
exercise fake-interface memory/dtype/version guards, malicious archive rejection and
actual CPU PDF page rendering. The dependency profile was resolved for Python 3.13
Linux wheels. None of these checks claims a T4 run, embedding latency or GPU memory
measurement for the new 20-page run. Tests additionally exercise actual 20-page CPU
rendering, real FAISS with explicitly synthetic mechanics vectors, strict page mappings,
label separation and post-search metric/JSON behavior. Run the notebook on the actual
free runtime to obtain new semantic retrieval and T4 measurements.

If `torch_or_torchvision_import_failed`, `colab_torchvision_profile_mismatch` or
`transformers_or_faiss_import_failed` occurs, stop and inspect the runtime's package
versions/optional-library compatibility before retrying. Never install the production
cu129 lock over Colab's cu130 stack. On checksum failure, preserve the failure evidence
and correct/re-download only the failed artifact in a fresh trusted session.

Sources: [PyTorch 2.11 supported CUDA architectures](https://github.com/pytorch/pytorch/releases/tag/v2.11.0),
[Torch/torchvision pairing](https://github.com/pytorch/vision#installation),
[Transformers explicit dtype](https://huggingface.co/docs/transformers/v4.57.1/main_classes/model),
and [Colab free-tier limits](https://research.google.com/colaboratory/faq.html).
Use interactive notebook compute only; no SSH/public service or resource-limit bypass.
No fixed free GPU availability or runtime duration is promised.

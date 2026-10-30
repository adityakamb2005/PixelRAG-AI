# Free Colab T4 FP16 smoke

Open [pixelrag_colab_t4.ipynb](pixelrag_colab_t4.ipynb) in Google Colab using
**File → Upload notebook**, select **Runtime → Change runtime type → T4 GPU**,
and run cells from top to bottom in a fresh free session. No paid infrastructure,
Supabase credentials, VLM key, public listener, tunnel or worker is used.

The confirmed experiment environment is Python 3.13.16, Torch 2.11.0+cu130,
CUDA 13.0 and Tesla T4 with 14.56 GiB reported available memory. The notebook
also requires the matching torchvision 0.26.0+cu130. It checks the actual versions,
T4 identity and a tiny real FP16 CUDA kernel before downloading weights. A changed
profile stops instead of silently installing another Torch/CUDA build.

## Supply the reviewed source bundle

From the committed Windows checkout, create a minimal archive:

```powershell
New-Item -ItemType Directory -Force .local/colab | Out-Null
git archive --format=zip --output=.local/colab/pixelrag-colab-source.zip HEAD -- services/ai/src/pixelrag_ai services/ai/requirements-build.lock notebooks/colab_t4.py notebooks/deps
```

Upload that ZIP when the source cell asks. The source upload validates archive size,
member paths, allowed directories, symlinks and the model revision before using it.
Do not upload the whole working tree, `.env`, uploaded documents or model weights
in this archive. The notebook and all its outputs should remain private when used
with private notes. The notebook is committed with empty outputs.

The dedicated dependency profile in [deps](deps/README.md) is installed with hashes
into `/content/pixelrag-colab-deps`; fresh subprocesses put that directory and the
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

## Real input, measurements and evidence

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

## Validation and limits

Run offline from the repository root:

```powershell
services/ai/.venv/Scripts/python.exe scripts/validate-colab-notebook.py
services/ai/.venv/Scripts/python.exe -m pytest services/ai/tests/test_colab_notebook.py -q
```

Offline checks compile notebook cells, require empty outputs and model pins, and
exercise fake-interface memory/dtype/version guards, malicious archive rejection and
actual CPU PDF page rendering. The dependency profile was resolved for Python 3.13
Linux wheels. None of these checks claims a T4 run, embedding latency or GPU memory
measurement. Run the notebook on the actual free runtime to obtain that evidence.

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

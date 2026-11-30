# Isolated Colab dependency profile

`colab-t4-py313.lock` is a hash-pinned CPython 3.13 / Linux x86_64 experiment profile,
not a replacement for the production Python 3.12 CPU or CUDA lock. The current
`colab-t4-py313-security-v2` profile pins 33 packages, including Pillow 13.0.0,
FastAPI 0.162.0 and Starlette 1.10.0. Other selected versions remain unchanged.
The notebook installs it into `/content/pixelrag-colab-deps-v2` and starts a fresh
subprocess with that directory on `PYTHONPATH`; this avoids mixing the old target.
The profile name describes this web/image remediation, not a clean bill for every
package. Existing Transformers and system-Torch advisories remain documented
[GPU release gates](../../docs/runtime-security.md).

The byte-exact 31-package `colab-t4-py313-legacy-v1.lock` and matching `.in`
are archived for historical V1/V2 evidence verification only. They include known
vulnerable versions and are not the installation instructions for new experiments.
Importers select only these explicitly reviewed profiles, check their lock SHA-256,
and preserve historical raw reports unchanged. New reports record the dependency
profile ID and lock hash; relabelled or unreviewed versions are rejected.

- Current lock SHA-256: `b51e1534bb0eba3c9ff48f3c0cede2f1abeb6bb156709032699d694e34a9ffd7`.
- Archived lock SHA-256: `126c6b8c2aa6a2188a8889d50212109ddd8167e5d61564ebde891a49cc2eb26e`.

Original page PNG hashes and full-page report validation remain unchanged. Pillow
11.2.1 and 13.0.0 can encode identical RGB pixels into different PNG bytes. New
manual-crop reports therefore record the original page/bounding box, dimensions,
RGB8 row-major pixel hash, encoded PNG hash and Pillow/zlib encoder identity.
A mismatched crop encoder is reported as unsupported rather than falsely proving
an encoded hash with a different runtime. These checks establish traceability,
not semantic answer correctness or an application citation.

Torch, torchvision, Triton and NVIDIA/CUDA packages are deliberately absent. The
experiment requires the checked Colab system pair Torch 2.11.0+cu130 and torchvision
0.26.0+cu130; it must not install the production cu129 profile into that runtime.
The service package itself is not installed with a Python-version override.

To regenerate deliberately with uv 0.13.6, run from the repository root:

```bash
python notebooks/deps/compile_profile.py --uv uv
uv pip install --dry-run --no-deps --require-hashes --only-binary :all: \
  --python-version 3.13 --python-platform x86_64-manylinux_2_28 \
  --target /tmp/pixelrag-colab-profile-check -r notebooks/deps/colab-t4-py313.lock
```

Review changed versions, update the explicit profile checksum in `colab_t4.py`,
and rerun offline validation before committing a regenerated profile. Never mutate
the archived historical profile. Resolution and wheel availability do not establish successful T4 inference.

## CUDA 13 candidate smoke test

For a single upload and **Run all**, open the
[complete GPU validation notebook](../pixelrag_complete_gpu_validation.ipynb).
The [one-upload guide](../../docs/free-vlm-experiment.md#one-upload-cuda-13-validation)
explains how to build the private input bundle and save the result ZIP. The
commands below remain available for running individual stages.

The candidate uses a separate CPython 3.13 dependency target and the existing
pinned FP16 image/query smoke. The historical notebooks retain their dependency
selection.

1. From the committed Windows checkout, create the source-only archive below.
   Open a private interactive Colab notebook, select the free **T4 GPU** runtime,
   and confirm `python --version` reports 3.13.x. Upload the archive with the
   notebook's file panel and extract it under `/content/pixelrag-cu130-source`.
   Use local runtime disk for package targets and outputs.

```powershell
New-Item -ItemType Directory -Force .local/colab | Out-Null
git archive --format=zip --output=.local/colab/pixelrag-cu130-source.zip HEAD -- services/ai/src/pixelrag_ai services/ai/requirements-build.lock services/ai/candidates/cu130-py313.lock services/ai/candidates/cu130-py313-torch.html notebooks/colab_t4.py notebooks/colab_vlm.py notebooks/vlm-model-pin.json scripts/import-colab-results.py
```

2. Run the following in a Colab `%%bash` cell with uv 0.13.6 available.
   It creates separate candidate and upstream targets and checks the lock digest
   before installation. Allow disk for the wheel cache, installed CUDA packages,
   the existing model snapshots and private outputs. Use fresh targets after an
   interrupted install.

```bash
set -eu
ROOT=/content/pixelrag-cu130-source
TARGET=/content/pixelrag-cu130-deps
UPSTREAM_TARGET=/content/pixelrag-cu130-upstream
LOCK="$ROOT/services/ai/candidates/cu130-py313.lock"
printf '%s  %s\n' 8892e14ebcb08d4940e60106c7003f6423c30bfb4266ba3bef6fc8fe8b2af838 "$LOCK" | sha256sum --check
mkdir -m 700 "$TARGET" "$UPSTREAM_TARGET"
uv pip install --no-config --target "$TARGET" --python "$(command -v python)" \
  --torch-backend cu130 --default-index https://pypi.org/simple \
  --find-links "$ROOT/services/ai/candidates/cu130-py313-torch.html" \
  --no-deps --require-hashes --only-binary=:all: \
  -r "$LOCK"
python -m pip install --target "$UPSTREAM_TARGET" --no-deps --require-hashes \
  --only-binary=:all: -r "$ROOT/services/ai/requirements-build.lock"
PYTHONPATH="$UPSTREAM_TARGET" python -m pip install --target "$UPSTREAM_TARGET" \
  --no-deps --no-build-isolation \
  'pixelrag @ git+https://github.com/StarTrail-org/PixelRAG.git@cf91bd4fc6891a3530627a5304a3ca566e3160c2'
export PYTHONPATH="$TARGET:$UPSTREAM_TARGET:$ROOT/services/ai/src"
export PYTHONNOUSERSITE=1 USE_TF=0 USE_FLAX=0 USE_TORCH=1
python "$ROOT/notebooks/colab_t4.py" --preflight \
  --dependency-profile colab-t4-py313-cu130-candidate
```

   Preflight should report that lock identity, Torch 2.13.0+cu130,
   torchvision 0.28.0+cu130, CUDA 13.0, T4 capability 7.5, FP16 and at least 10 GiB
   free before model load. It runs a small CUDA kernel and checks native imports.
   Stop and preserve the safe failure report if any check fails.

3. Append the smoke command to the same shell setup or re-export its environment
   in a new cell. Set `EMBED_SNAPSHOT` to the existing local revision directory
   ending in `9f2f7e710d6d81056aa5c0a4f04764fec6bb7bda`. Supply the permitted
   original Advanced Trees PDF as `/content/advanced-trees.pdf`.

```bash
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1
printf '%s\n' 'Explain LL rotation using the diagram in my notes.' > /content/pixelrag-smoke-question.txt
python "$ROOT/notebooks/colab_t4.py" \
  --dependency-profile colab-t4-py313-cu130-candidate \
  --model-path "$EMBED_SNAPSHOT" --input /content/advanced-trees.pdf --page 7 \
  --question-file /content/pixelrag-smoke-question.txt --output /content/pixelrag-cu130-smoke
```

   Save `report.json` privately. Expect verified snapshot checksums, the original
   PDF page number, two finite normalized `[1, 2048]` vectors, timings and GPU
   memory for each stage, and `faiss_roundtrip: true`. Keep `embeddings.npz`
   private. This is a single-page compatibility test.

4. After the smoke passes, use the separately prepared private V3 input bundle
   from the [VLM runbook](../../docs/free-vlm-experiment.md). Extract it as
   `/content/pixelrag-v3-input` and set `VLM_SNAPSHOT` to the existing
   `89644892e4d85e24eaac8bacfd4f463576704203` generation snapshot. Use the same
   dependency environment. Each command is a separate process so the T4 only
   holds one model at a time.

```bash
python "$ROOT/notebooks/colab_vlm.py" --verify-inputs --inputs /content/pixelrag-v3-input
for variant in full-page-1mp-v3 full-page-2mp-v3; do
  python "$ROOT/notebooks/colab_vlm.py" --inputs /content/pixelrag-v3-input \
    --snapshot "$VLM_SNAPSHOT" --dependency-profile colab-t4-py313-cu130-candidate \
    --variant "$variant" --output "/content/pixelrag-cu130-$variant"
done
```

   Keep each `generation.json` separately and verify it using the importer in
   the VLM runbook. The importer checks runtime and lock identity, original
   PDF/page and image provenance, and citation scope. The diagram answer still
   requires independent grounding review.

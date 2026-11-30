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

The candidate uses a separate CPython 3.13 dependency target and the existing
pinned FP16 image/query smoke. Prepare its setup on a permitted interactive
Colab T4 with the reviewed upstream PixelRAG installation and checksum-verified
embedding snapshot already available. The historical notebooks keep their
existing dependency selection.

From the committed Windows checkout, create a source-only archive. Extract
it privately as `/content/pixelrag-cu130-source` in Colab.

```powershell
New-Item -ItemType Directory -Force .local/colab | Out-Null
git archive --format=zip --output=.local/colab/pixelrag-cu130-source.zip HEAD -- services/ai/src/pixelrag_ai services/ai/candidates/cu130-py313.lock services/ai/candidates/cu130-py313-torch.html notebooks/colab_t4.py
```

In the Linux session, use uv 0.13.6 and a fresh target. `UPSTREAM_TARGET` is
the reviewed dependency target containing the existing pinned upstream install.
Keep it after the isolated candidate path.

```bash
ROOT=/content/pixelrag-cu130-source
TARGET=/content/pixelrag-cu130-deps
UPSTREAM_TARGET=/content/pixelrag-colab-deps-v2
mkdir -m 700 "$TARGET"
uv pip install --no-config --target "$TARGET" --python "$(command -v python)" \
  --torch-backend cu130 --default-index https://pypi.org/simple \
  --find-links "$ROOT/services/ai/candidates/cu130-py313-torch.html" \
  --no-deps --require-hashes --only-binary=:all: \
  -r "$ROOT/services/ai/candidates/cu130-py313.lock"
export PYTHONPATH="$TARGET:$UPSTREAM_TARGET:$ROOT/services/ai/src"
export PYTHONNOUSERSITE=1 USE_TF=0 USE_FLAX=0 USE_TORCH=1
python "$ROOT/notebooks/colab_t4.py" --preflight \
  --dependency-profile colab-t4-py313-cu130-candidate
```

After preflight passes, run the same CLI without `--preflight`. Supply
`--model-path`, `--input`, `--page`, `--question-file` and a fresh private
`--output` alongside the candidate profile flag. Preserve the report with its
candidate lock identity. Consider candidate selection for the V3 notebook only
after validating the actual FP16 smoke and VLM imports on that GPU.


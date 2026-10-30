# Isolated Colab dependency profile

`colab-t4-py313.lock` is a hash-pinned CPython 3.13 / Linux x86_64 experiment profile,
not a replacement for the production Python 3.12 CPU or CUDA lock. It retains all
selected existing registry versions. The notebook installs it into its own target
directory and starts a fresh subprocess with that directory on `PYTHONPATH`.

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

Review changed versions and rerun offline validation before committing a regenerated
profile. Resolution and wheel availability do not establish successful T4 inference.

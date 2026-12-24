# CPU service/adapter validation image. GPU inference needs the separately reviewed
# gpu image, a pinned local model snapshot and the host NVIDIA Container Toolkit.
FROM python:3.12-slim-bookworm AS service
COPY --from=ghcr.io/astral-sh/uv:0.13.6 /uv /usr/local/bin/uv
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
RUN groupadd --gid 10001 app && useradd --uid 10001 --gid app --create-home app
WORKDIR /app
COPY services/ai/pyproject.toml services/ai/uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
COPY services/ai/src ./src
RUN uv sync --locked --no-dev && mkdir -p /models/huggingface && chown -R app:app /app /models
USER app
EXPOSE 8001
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s CMD ["/app/.venv/bin/python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8001/healthz', timeout=3)"]
CMD ["/app/.venv/bin/uvicorn", "pixelrag_ai.main:app", "--host", "0.0.0.0", "--port", "8001", "--no-access-log"]

# Isolated target for CUDA 13 / Python 3.12 L4 compatibility checks.
FROM service AS gpu-cu130-candidate
USER root
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates && rm -rf /var/lib/apt/lists/*
ARG PIXELRAG_CU130_LOCK=cu130-py312.lock
COPY services/ai/candidates/cu130-py312.lock services/ai/candidates/cu130-py312-requalification.lock services/ai/requirements-build.lock /app/
RUN case "$PIXELRAG_CU130_LOCK" in cu130-py312.lock|cu130-py312-requalification.lock) ;; *) exit 2 ;; esac \
    && uv pip install --python /app/.venv/bin/python --require-hashes --only-binary :all: --no-deps --torch-backend cu130 -r "/app/$PIXELRAG_CU130_LOCK"
RUN uv pip check --python /app/.venv/bin/python
RUN uv pip install --python /app/.venv/bin/python --build-constraints /app/requirements-build.lock --require-build-hashes --no-deps 'pixelrag @ git+https://github.com/StarTrail-org/PixelRAG.git@cf91bd4fc6891a3530627a5304a3ca566e3160c2'
USER app

# Explicit Linux x86_64 / CPython 3.12 / CUDA 12.9 profile.
# Dependency resolution is locked; installation/inference still need the NVIDIA host.
FROM service AS gpu
USER root
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates && rm -rf /var/lib/apt/lists/*
COPY services/ai/requirements-gpu.lock services/ai/requirements-build.lock /app/
RUN uv pip install --python /app/.venv/bin/python --require-hashes --only-binary :all: --torch-backend cu129 -r /app/requirements-gpu.lock
RUN uv pip install --python /app/.venv/bin/python --build-constraints /app/requirements-build.lock --require-build-hashes --no-deps 'pixelrag @ git+https://github.com/StarTrail-org/PixelRAG.git@cf91bd4fc6891a3530627a5304a3ca566e3160c2'
USER app

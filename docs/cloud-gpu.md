# Private cloud GPU staging runbook

Prepared 2026-10-29. No paid resource was purchased or provisioned. The verified
Supabase/API/auth/UI components remain in place. The local Intel Iris Xe has no
NVIDIA CUDA device; this application's official direct-GPU adapter has no CPU fallback.
Cloud image build, GPU execution and hosted answers remain unverified.

## Host proposal requiring approval

Use one Linux x86_64 NVIDIA **L4, nominal 24 GB VRAM**, with **8 vCPUs, 32 GiB RAM
and 100 GiB encrypted persistent SSD**. AWS `g6.2xlarge` is one concrete candidate:
[AWS specifications](https://docs.aws.amazon.com/ec2/latest/instancetypes/ac.html)
report one L4, 8 vCPUs, 32 GiB RAM and about 22 GiB usable GPU memory. An equivalent
24 GB A10/RTX 4090 host is an alternative, subject to the same runtime checks.
This is an engineering starting allocation, not a measured model minimum or latency
promise. Keep image batch size one, one AI process and exactly one processing worker.
Do not add multiple Uvicorn workers: each would allocate another model.

Use Ubuntu 24.04 x86_64, Docker Engine/Compose and the
[NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html).
The lock targets CPython 3.12 and CUDA 12.9. Choose a currently supported NVIDIA
driver compatible with that runtime; **575.57.08 or newer** is the conservative
CUDA 12.9 Update 1 baseline from [NVIDIA's release notes](https://docs.nvidia.com/cuda/archive/12.9.1/cuda-toolkit-release-notes/index.html).
Verify the selected newer driver on the host rather than installing an old driver
solely to match this number. A host CUDA compiler is not required for prebuilt wheels.

The model runtime snapshot is 4,271,028,116 bytes (about 4.27 GB / 3.98 GiB).
Allow additional disk for CUDA wheels, container layers, build cache and updates;
100 GiB is a provisional total disk budget, not a model size. Mount persistent
storage at `/srv/pixelrag`; never rely on instance-local ephemeral disks for it.
The container caps RAM at 24 GiB, CPU at six cores and writable scratch at 2 GiB.
Scratch is RAM-backed and counts against the memory limit. Measure peak GPU/RAM,
rendering and indexing latency with the largest permitted PDF before changing limits.

Before approval obtain a quote for the chosen region: GPU instance hours + persistent
SSD + data transfer + hosted VLM usage + taxes. Specify an hourly budget and maximum
running hours, then configure billing alerts and a shutdown procedure. No price or
region availability has been assumed. Stopping compute can leave disk charges active.

For AWS, the exact setup sequence is below. These are operator instructions for
after approval; no account settings or resources were changed during preparation.

1. Select the approved region and confirm `g6.2xlarge` capacity. In Service Quotas,
   check **Running On-Demand G and VT instances**: at least eight unused vCPUs are
   needed for this host. The default can be zero; quota is regional and does not
   reserve capacity. See [AWS quota instructions](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/ec2-on-demand-instances.html).
2. In EC2's launch wizard choose Ubuntu 24.04 **x86_64**, one `g6.2xlarge` and the
   reviewed SSH key. Use encrypted gp3 EBS totaling at least 100 GiB; record whether
   each volume survives instance termination. Put `/srv/pixelrag` on EBS, not the
   G6 instance-store NVMe disk. Require IMDSv2 in Advanced details and do not attach
   an administrator IAM role or place credentials in user data. See
   [metadata configuration](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/configuring-IMDS-new-instances.html).
3. Use the approved VPC/subnet and an SSH-reachable address or existing private access
   path. Allow inbound TCP 22 only from the operator's current public IP (/32, or
   /128 for IPv6). Leave 8000/8001/80/443 closed inbound. Check every attached
   [security group](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/creating-security-group.html)
   for broader rules. No load balancer, public AI endpoint or database ingress is needed.
4. Permit outbound HTTPS for image/package registries, GitHub, Hugging Face and its
   CDN during preparation; at runtime permit the intended Supabase and VLM hosts.
   Permit required DNS and OS update traffic. Security groups cannot filter by DNS
   hostname; enforce hostname policy with the approved egress mechanism if required.
5. After approval, launch the reviewed specification, verify its SSH fingerprint,
   install a supported NVIDIA driver, Docker and NVIDIA Container Toolkit using
   their official instructions. Configure Docker with
   `sudo nvidia-ctk runtime configure --runtime=docker`, then restart Docker and check
   `nvidia-smi`. This host change is performed only on the new approved GPU host.
   Configure billing alerts and a stop time before beginning tests. Record AMI,
   driver, toolkit and final image digest in the private test receipt.

## Reproducible artifacts

The [model manifest](../services/ai/src/pixelrag_ai/model-pin.json) pins public,
ungated `Qwen/Qwen3-VL-Embedding-2B` at
`9f2f7e710d6d81056aa5c0a4f04764fec6bb7bda`. It records runtime file sizes and SHA-256
hashes, including weights, tokenizer and processor configuration. The inspected
configuration uses `Qwen3VLForConditionalGeneration`, BF16 and 2048 text hidden
dimensions, matching the adapter. No remote Python model code is downloaded.
See the [official model card](https://huggingface.co/Qwen/Qwen3-VL-Embedding-2B).

On 2026-10-30 all 11 runtime files, including the complete weight file, were downloaded
and SHA-256 verified locally at
`A:\PixelRAG-AI\.local\models\embedding\9f2f7e710d6d81056aa5c0a4f04764fec6bb7bda`.
This ignored snapshot can be transferred to the approved host or downloaded there
using the same pinned tool; always verify again on the host. It is not a model-load
or inference result, and weights must not be committed or baked into image layers.

The CPU `uv.lock` is unchanged. `services/ai/requirements-gpu.lock` resolves the
full selected Linux GPU profile with hashes while constraining existing CPU package
versions. Direct versions remain Torch 2.9.1+cu129, torchvision 0.24.1+cu129,
Transformers 4.57.1 and FAISS CPU 1.11.0. The
[official CUDA wheel index](https://download.pytorch.org/whl/cu129/torch/) supplies
the cu129 artifact even though the generic previous-versions guide omits it.
PixelRAG's source remains `cf91bd4fc6891a3530627a5304a3ca566e3160c2`, installed
separately with `--no-deps` and hashed build constraints. This deliberately narrow
profile does not install its browser/training stack or copy its cuDNN override.
Dependency resolution is evidence of a satisfiable package set, not successful GPU
installation. Preserve the built image digest after the target-host build succeeds.
The locked cuDNN 9.10.2.21 selects the pinned PixelRAG source's explicit FP32 Conv3d
patch-embedding workaround for cuDNN below 9.15. This is a reviewed source path, not
proof of its L4 performance; include it when measuring memory and latency.

## Prepare the approved host

The following Linux commands are instructions, not executed deployment evidence.
Check out the validated project commit. Do not copy the existing root `.env`, private
PDFs or local dependency caches wholesale to the host. No database credentials belong
on AI. On the approved host, confirm `nvidia-smi`, Docker and NVIDIA container access
before building. Keep inbound 8000/8001 closed in cloud firewall/security groups;
allow SSH only from the operator's address. Disable provider HTTP endpoint exposure.

Create `/srv/pixelrag/models/embedding` on the persistent disk. With Python 3.12,
run the stdlib-only snapshot preparer from the checkout root as its owning user:

```bash
export PYTHONPATH="$PWD/services/ai/src"
python3.12 -m pixelrag_ai.model_snapshot \
  /srv/pixelrag/models/embedding/9f2f7e710d6d81056aa5c0a4f04764fec6bb7bda --download
python3.12 -m pixelrag_ai.model_snapshot \
  /srv/pixelrag/models/embedding/9f2f7e710d6d81056aa5c0a4f04764fec6bb7bda
```

Download is explicit, pinned and bounded. It verifies files before publication;
existing mismatched files fail instead of being overwritten. An interrupted partial
file must be inspected/removed by its owner before retrying. No HF token is required
for this public snapshot. Grant container UID/GID 10001 read and directory traversal
access to this snapshot, using an ACL or group permissions. Do not make secrets
world-readable. The mount must already exist; Compose will not create an empty one.

Copy [the AI-only environment template](../infrastructure/docker/cloud/.env.example)
to `/srv/pixelrag/secrets/ai.env`, mode 0600 inside a private directory. Populate the
existing internal token, intended Supabase URL/server key, and approved VLM key there.
Keep these values out of commands, chat and logs. The API and worker keep their current
database/Auth configuration locally. Do not rotate existing secrets just for this move.

```bash
export PIXELRAG_AI_ENV_FILE=/srv/pixelrag/secrets/ai.env
export PIXELRAG_MODEL_HOST_PATH=/srv/pixelrag/models/embedding/9f2f7e710d6d81056aa5c0a4f04764fec6bb7bda
docker compose -f infrastructure/docker/compose.cloud-gpu.yaml config --quiet
docker compose -f infrastructure/docker/compose.cloud-gpu.yaml build ai
docker compose -f infrastructure/docker/compose.cloud-gpu.yaml run --rm --no-deps ai \
  /app/.venv/bin/python -m pixelrag_ai.gpu_readiness \
  --model-path /models/embedding/9f2f7e710d6d81056aa5c0a4f04764fec6bb7bda --load-model
```

Do not use plain `compose config` with real secrets: it can expand environment values.
The offline snapshot check verifies hashes/model identity; GPU readiness additionally
checks selected package versions, upstream installation SHA and CUDA/BF16 support.
`--load-model` performs a real model load. For real image/query vectors and a FAISS
serialize/search round trip, add `--image /probe/page.png` and mount a permitted page
directory read-only using `run -v /srv/pixelrag/private:/probe:ro ...`.
A one-page smoke does not measure retrieval quality, page selection or answer grounding.
These probes exit and release their model; the service loads its own model lazily.

After those checks succeed:

```bash
docker compose -f infrastructure/docker/compose.cloud-gpu.yaml up -d --no-deps ai
curl --fail --silent http://127.0.0.1:8001/healthz
```

This standalone profile starts AI only and grants one GPU. It does not start API,
worker or frontend. Snapshot writes and implicit Hugging Face downloads are disabled
at runtime. `/healthz` is liveness only; it must not be recorded as inference success.

## Connect the existing backend securely

For the first staging run, forward from the existing API/worker Windows host:

```powershell
ssh -NT -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 -o ServerAliveCountMax=3 -L 127.0.0.1:8001:127.0.0.1:8001 GPU_HOST_ALIAS
```

Set a reviewed `GPU_HOST_ALIAS` in SSH configuration, verify its host-key fingerprint,
and use an SSH key with restricted access. Keep this session supervised. The AI host
publishes only loopback 8001; SSH encrypts transport. The existing API and worker use
`AI_SERVICE_URL=http://127.0.0.1:8001` and their shared `AI_SERVICE_TOKEN`.
Internal Bearer authentication remains mandatory inside the encrypted tunnel. Do not
put this token into SSH arguments or a public reverse proxy. A production deployment
needs a supervised tunnel or private encrypted network and restart/alert tests.

First verify `/healthz` across the tunnel and internal operations reject absent/wrong
tokens. Then restart the existing API with the URL if changed. Start **one** backend
worker using [local setup](local-setup.md), only after GPU and provider checks succeed.
Check for an existing worker before launching; stop duplicates. Neither this cloud
profile nor readiness tooling starts a worker. Stop the worker if the tunnel/provider
fails, so queued jobs do not exhaust their retry budget during setup.

Do not put the service token in curl arguments. A safe negative probe, which never
uses the real token or submits work, is:

```powershell
curl.exe -s -o NUL -w "%{http_code}" -H "Content-Type: application/json" -d "{}" http://127.0.0.1:8001/internal/v1/retrieve
```

Expect 401. Repeat with `-H "Authorization: Bearer deliberately-invalid-probe"` and
expect 401 again. An authenticated empty request should return 422; supply its token
only through a private in-process client environment. Liveness/401/422 do not load
the model, test Storage access or generate an answer.

## Persistence and FAISS

PostgreSQL already durably owns jobs and published versions. Existing private Supabase
`documents`, `page-images` and `retrieval-artifacts` buckets remain the durable object
store. A document has its own normalized 2048-dimensional FAISS `IndexFlatIP`, immutable
version manifest, checksum and canonical one-based PDF-page mapping. Only authorized
owner/document/version artifacts are loaded. There is no mixed-tenant index or GPU FAISS
dependency and no local persistent index cache to configure. Moving/restarting AI must
preserve access to those existing artifacts. Persistent GPU disk holds the model;
`/tmp` holds disposable render scratch only.

CPU tests exercise real rendering/FAISS with fake embeddings. After GPU smoke, process
a permitted PDF, restart AI, retrieve from its saved Supabase manifest/index, and check
all returned page IDs against the original PDF. Record this restart test separately.

## Hosted vision-language model

The existing adapter sends retrieved PNG bytes to an HTTPS OpenAI-compatible
`/chat/completions` endpoint, requests JSON mode and validates citation IDs against
the retrieved allowlist. It needs image input, `response_format=json_object`,
`temperature=0` and `max_tokens=2048` support. No SDK or transport rewrite is needed.

The template provides an **optional staging configuration**:
`VLM_BASE_URL=https://api.openai.com/v1`,
`VLM_MODEL=gpt-4.1-mini-2025-04-14`, with a separately supplied provider key.
[Official OpenAI documentation](https://developers.openai.com/api/docs/models/gpt-4.1-mini)
lists image input, Chat Completions and structured output support; the
[vision guide](https://developers.openai.com/api/docs/guides/images-vision?api-mode=chat)
supports base64 image input. However this model is deprecated and scheduled to shut
down **2027-01-14**, per [OpenAI's deprecations page](https://developers.openai.com/api/docs/deprecations).
Use it only as a temporary compatibility baseline, with a migration scheduled before
that date. Do not assume a reasoning-model replacement accepts this same payload.
Another provider/model can be selected after checking these exact request fields.

An account, model entitlement, approved document-data policy/region and usage budget
are still required. No provider key, billing access or live response has been verified.
Do not send private notes until those choices are approved. Run a permitted image
smoke before starting ingestion; record actual model, latency and citation validation.

### Opt-in Qwen3-VL-4B staging profile

Use the [4B staging overrides](../infrastructure/docker/cloud/qwen3-vl-4b.env.example)
in a separate copy of the AI-only environment file and point
`PIXELRAG_AI_ENV_FILE` at that copy for staging. Supply the approved private
HTTPS endpoint and a staging-only key privately. The endpoint must map the
revision-qualified `VLM_MODEL` to the SHA-256-verified safetensors snapshot in the
[candidate manifest](../notebooks/vlm-candidate-qwen3-vl-4b.json). The Apache-2.0
release uses native Transformers code in the notebook.
[Publisher's pinned release](https://huggingface.co/Qwen/Qwen3-VL-4B-Instruct/tree/ebb281ec70b05090aa6165b016eac8ec08e71b17)

`VLM_REQUIRE_MODEL_MATCH=true` rejects a missing or different response model
alias. This detects routing and configuration mistakes. Snapshot verification
must happen on the serving host. Keep the endpoint restricted to the AI service,
verify TLS, keep remote model code and arbitrary media fetching disabled, and
configure logs and retention to exclude documents and prompts. The current
provider remains the default. Roll back by restoring the previous AI-only
environment file.

The vLLM documentation lists Qwen3-VL image input and revision-specific served
aliases. Its preprocessing can differ from the notebook's. Before sending
private material, pin and audit the selected serving runtime and test the exact
HTTPS contract with an allowed image, including JSON output, base64 PNG input,
the qualified model alias, and citation rejection. Measure the actual 2,048-token
service budget and runtime memory at concurrency one. Notebook timings cover a
512-token limit. The T4 run reserved 14.2852 GiB for generation alone. A separate
24 GB L4 is a sizing candidate with more room for the serving runtime. Native
Python 3.12 GPU dependencies, memory at that service limit, and the genuine
authenticated upload-to-citation path still require measurement. No host has been
provisioned for this profile.
[vLLM model support](https://docs.vllm.ai/en/stable/models/supported_models/) ·
[vLLM served alias](https://docs.vllm.ai/en/stable/cli/serve/#--served-model-name) ·
[NVIDIA L4 specifications](https://www.nvidia.com/en-us/data-center/l4/)

### Isolated Python 3.12 and CUDA 13 compatibility probe

Use the `gpu-cu130-candidate` build target for an isolated compatibility check
on an authorized Linux x86-64 NVIDIA L4 host. The CUDA 13 driver starts at the
580 series. The probe verifies the complete installed candidate lock, exact
upstream and model pins, CUDA 13.0 and a native BF16 matrix product on the L4. An image probe
also checks real image and query vectors and reloads a FAISS index. The
standard deployment uses its existing GPU build target.
[NVIDIA driver compatibility](https://docs.nvidia.com/deploy/cuda-compatibility/latest/minor-version-compatibility.html)

On the authorized host, use an existing, verified embedding snapshot and a
permitted rendered page in a private directory readable by container UID 10001.
Set `PIXELRAG_MODEL_HOST_PATH` to the snapshot directory and
`PIXELRAG_CANDIDATE_PAGE` to the PNG. Run the dependency audit before using the
image with private data. The replacement lock still has an open Pillow finding.
The image is for isolated compatibility evidence until the audit and native
release gates pass. See the [GPU dependency status](pixelrag-verification.md#resolution-of-the-replacement-dependency-sets).

~~~bash
LOCK=cu130-py312-requalification.lock
docker build --platform linux/amd64 --target gpu-cu130-candidate \
  --build-arg "PIXELRAG_CU130_LOCK=$LOCK" \
  -f infrastructure/docker/ai.Dockerfile -t pixelrag-ai:cu130-candidate .
docker run --rm --gpus device=0 --network none --read-only --cap-drop ALL \
  --security-opt no-new-privileges --tmpfs /tmp:size=2g,mode=1777 \
  --env HF_HOME=/tmp/huggingface --env HF_HUB_OFFLINE=1 --env TRANSFORMERS_OFFLINE=1 \
  --mount "type=bind,src=$PIXELRAG_MODEL_HOST_PATH,dst=/models/9f2f7e710d6d81056aa5c0a4f04764fec6bb7bda,readonly" \
  --mount "type=bind,src=$PIXELRAG_CANDIDATE_PAGE,dst=/probe.png,readonly" \
  pixelrag-ai:cu130-candidate timeout --kill-after=10s 600s \
  /app/.venv/bin/python -m pixelrag_ai.gpu_readiness \
  --candidate-lock "/app/$LOCK" \
  --model-path /models/9f2f7e710d6d81056aa5c0a4f04764fec6bb7bda \
  --image /probe.png
~~~

Retain the private receipt and the host's `nvidia-smi` driver version. Require
`bf16_kernel_verified=true`, `model_loaded=true` and `image_query_smoke=true`.
The receipt identifies the exact installed lock by SHA-256. Use
`LOCK=cu130-py312.lock` only for the earlier compatibility profile.
The receipt records free/total device memory before model load, peak
allocated/reserved bytes and synchronized model, image and query durations.
Application ingestion, source persistence after
restart, hosted generation and the clicked original-page citation are separate
acceptance checks.

## Real acceptance and rollback

Use the Advanced Trees PDF if supplied privately with permission and annotated
one-based supporting pages. Follow [the existing evaluation protocol](../evaluation/README.md)
for upload -> worker -> rendering -> real Qwen vectors -> persisted FAISS retrieval ->
hosted answer -> opened original PDF citation. Ask: "Explain LL rotation using the
diagram in my notes." Check the diagram page, right-rotation explanation, retrieved
image identity and final source navigation manually. Include unsupported and unrelated
owner cases. No semantic result is implied by CPU tests or a single-vector smoke.

### First actual PDF/vector smoke

After the approved host/model setup, place the permitted PDF at
`/srv/pixelrag/private/AdvancedTrees.pdf`, grant UID 10001 read access to that file,
and create `/srv/pixelrag/probe-output` as a private writable directory owned by
UID/GID 10001. Do not transfer a PDF without permission. From the GPU checkout root,
with `PIXELRAG_AI_ENV_FILE` and `PIXELRAG_MODEL_HOST_PATH` exported as above:

```bash
docker compose -f infrastructure/docker/compose.cloud-gpu.yaml run --rm --no-deps \
  -v /srv/pixelrag/private/AdvancedTrees.pdf:/probe/source.pdf:ro \
  -v /srv/pixelrag/probe-output:/probe-output \
  ai timeout --kill-after=10s 120s /app/.venv/bin/python -m pixelrag_ai.render_worker \
  /probe/source.pdf /probe-output/pages 100 25000000 200 536870912
docker compose -f infrastructure/docker/compose.cloud-gpu.yaml run --rm --no-deps \
  -v /srv/pixelrag/probe-output:/probe:ro \
  ai timeout --kill-after=10s 600s /app/.venv/bin/python -m pixelrag_ai.gpu_readiness \
  --model-path /models/embedding/9f2f7e710d6d81056aa5c0a4f04764fec6bb7bda \
  --image /probe/pages/page-1.png
```

Run the second command only if rendering exits zero and `pages/render.json` has
complete one-based page coverage. A repeat uses a fresh private output directory;
do not mix stale pages from a previous PDF. The second command must exit zero with
`model_loaded=true` and `image_query_smoke=true`. It performs real Qwen image/text
inference and a FAISS round trip on page one. It is **not** an LL retrieval test.
These private CLI probes do not upload artifacts, publish DB readiness or call a VLM.
Record GPU utilization/peak memory separately with `nvidia-smi`; do not run another
model-loaded AI process concurrently with the probe. Start the long-running AI only
after the probe exits. Native timeout exit 124 or OOM is a failed check, never a pass.

### Advanced Trees upload-to-citation evaluation

On the existing Windows checkout, keep the PDF and annotation manifest under ignored
paths. The original Advanced Trees PDF was recovered and verified as described
in the [application runbook](application-e2e.md). Use that original with the
existing labels and record permission for the specific private deployment.

1. Open the actual PDF, confirm permission/handwriting and annotate the one-based LL
   diagram page before retrieving. Hash the unchanged input with
   `Get-FileHash -Algorithm SHA256 -LiteralPath '.local/evaluation/AdvancedTrees.pdf'`.
   Create `manifest.json` using [the existing schema](../evaluation/avl-manifest.schema.json),
   `pdf_path: "AdvancedTrees.pdf"`, its lowercase SHA-256 and genuine permission flags.
   Include the exact LL question, its human-labelled `relevant_pages`, and expected
   concepts: left-left imbalance, right rotation, subtree movement, preserved BST
   ordering and corrected heights/balance where shown. Do not assign an invented page.
2. Include an actually unsupported question with `answerable: false` and an empty
   `relevant_pages` array, plus distractors/other rotation questions only if present.
   Ground-truth annotations belong to the evaluator; never seed them into retrieval.
3. Configure the approved vision provider privately and verify image input/JSON mode
   using a permitted image before ingestion. Check model entitlement, data policy,
   timeout and budget. Then start the private AI service, SSH tunnel and existing API.
   Check the actual worker process count and start **one** worker in a separate terminal:

   ```powershell
   .local/tools/uv/uv.exe run --project services/api --locked --env-file .env python -m pixelrag_api.worker
   ```

4. Supply real short-lived tokens from two distinct test accounts as
   `PIXELRAG_EVAL_USER_TOKEN` and `PIXELRAG_EVAL_SECOND_USER_TOKEN` in the process
   environment. Follow the [application acceptance runbook](application-e2e.md). Set
   `$env:PIXELRAG_EVAL_API_URL='http://127.0.0.1:8000'`, then run:

   ```powershell
   npm.cmd run evaluate:avl -- .local/evaluation/manifest.json
   ```

5. Require the actual document job to complete, full page/vector counts to agree,
   all source image hashes/UUIDs/page numbers to match, and the generated LL answer
   to cite a human-labelled relevant page. Click every citation in the real web UI
   and confirm the original PDF page and visible diagram. Check its explanation
   manually and require the unsupported question to abstain without invented sources.
6. Retain the private evaluation report, model/upstream/profile fingerprint, hardware,
   provider model, latency and operator review. The public evaluator measures cited
   relevant-page validity, **not Recall@5**. For Recall@5, separately record the actual
   top-five hits from the authenticated private retrieve operation for the verified
   owned index; compare their page numbers to ground truth. Do not expose that route
   publicly or infer its hits from answer citations.
7. Restart AI and repeat retrieval against the same persisted manifest/index to verify
   FAISS persistence. Run [the configured two-user probes](../tests/integration/README.md)
   against real owned/foreign ready documents. Preserve failed/retry state for diagnosis;
   do not re-upload blindly. Review reports before cleaning up disposable documents,
   conversations and private render files. No result is complete until the human,
   restart and browser checks have actual evidence.

For failure, stop the local worker, stop cloud AI, retain jobs/private objects/model
and revert the application image/config to the previous reviewed version. Do not
rerun migrations or delete persisted indexes to roll back. Preserve redacted evidence;
do not commit documents, generated answers, credentials, signed URLs or model weights.

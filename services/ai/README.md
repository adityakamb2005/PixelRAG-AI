# Private PixelRAG AI engine

Implements the three private operations in [the shared contract](../../contracts/openapi.yaml):
index build, visual retrieval and image-grounded answers. The public API owns user
authorization, durable job leases, DB publication and source signing. This service
accepts only internal Bearer authentication; it has no browser endpoints or live mocks.

## Install and run CPU service/tests

Requires Python 3.12 and uv. From this directory:

```powershell
uv sync --locked --extra test
uv run --locked --extra test pytest -q
uv run --locked uvicorn pixelrag_ai.main:app --host 0.0.0.0 --port 8001 --no-access-log
```

The committed `uv.lock` resolves the CPU service and tests. `/healthz` reports process
liveness only. An unconfigured service starts for inspection, but internal operations
fail closed with safe errors. No model is downloaded implicitly. AI must stay on a
private network; never publish port 8001 to the internet.

## GPU inference installation

The official source baseline and [verified source details](../../docs/pixelrag-verification.md)
remain authoritative. On a reviewed Linux CUDA image, install the exact CPU lock,
then the GPU profile and source-pinned upstream distribution:

```bash
uv sync --locked
uv pip install --require-hashes --only-binary :all: --torch-backend cu129 -r requirements-gpu.lock
uv pip install --build-constraints requirements-build.lock --require-build-hashes --no-deps 'pixelrag @ git+https://github.com/StarTrail-org/PixelRAG.git@cf91bd4fc6891a3530627a5304a3ca566e3160c2'
```

The upstream root wheel bundles `pixelrag_embed` and `pixelrag_serve`; no separate
subproject install is needed. Only the embedding module and pure query prompt helper
are imported; unrelated browser/training dependencies are not installed. The adapter
requires the distribution's PEP 610 git commit metadata to match the reviewed SHA.
The GPU profile now has a full hash-pinned runtime lock for Linux x86_64 / CPython
3.12 / CUDA 12.9, constrained to existing CPU lock versions, plus hashed upstream
build constraints. This narrow embedding profile uses Torch's own cuDNN dependency,
not upstream's broader uv override. Runtime compatibility remains an external
validation gate. Do not treat package resolution or CPU tests as proof of GPU
installation. Do not rerun exact `uv sync` after GPU additions without
reinstalling that profile. CUDA driver/wheel compatibility must be tested on the host.

Mount a reviewed Hugging Face snapshot locally. `EMBEDDING_MODEL_PATH` must resolve
to a directory whose final name is the exact 40-character `EMBEDDING_MODEL_REVISION`
(for example `/models/.../snapshots/<commit>`). Indexing and querying use that same
snapshot; never a floating model identifier. The reviewed revision is
`9f2f7e710d6d81056aa5c0a4f04764fec6bb7bda`; packaged `model-pin.json` records runtime
artifact hashes. No CPU/text retrieval fallback is enabled.

From this directory, prepare and verify a snapshot explicitly:

```bash
.venv/bin/python -m pixelrag_ai.model_snapshot /models/embedding/9f2f7e710d6d81056aa5c0a4f04764fec6bb7bda --download
.venv/bin/python -m pixelrag_ai.model_snapshot /models/embedding/9f2f7e710d6d81056aa5c0a4f04764fec6bb7bda
# After GPU installation, use the venv executable directly; avoid uv sync pruning it.
.venv/bin/python -m pixelrag_ai.gpu_readiness --model-path /models/embedding/9f2f7e710d6d81056aa5c0a4f04764fec6bb7bda --load-model
```

`--download` obtains approximately 4.27 GB of public pinned runtime files. Without it,
the snapshot command verifies local files offline. Readiness checks hashes, selected
package versions, installed upstream SHA and CUDA/BF16. `--load-model` opts into a
real model load; `--image /private/page.png` additionally runs real image/query
embeddings and a FAISS round trip, without claiming semantic retrieval accuracy.
Nothing starts a worker or calls a hosted provider automatically. Follow
[cloud GPU staging](../../docs/cloud-gpu.md) for the AI-only profile, private tunnel,
storage permissions and exact remaining runtime gates.

To deliberately regenerate the dependency profiles, use the pinned uv 0.13.6 resolver:
`python scripts/compile_gpu_lock.py --uv uv`. Review the diff and rerun target-host
validation before accepting any changed package set. This is not a startup command.

## Required configuration

| Variable | Purpose |
| --- | --- |
| `AI_SERVICE_TOKEN` | Distinct internal secret; missing/placeholder values fail closed |
| `SUPABASE_URL`, `SUPABASE_SECRET_KEY` | Private Storage service credentials; legacy `SUPABASE_SERVICE_ROLE_KEY` remains supported |
| `EMBEDDING_MODEL_PATH`, `EMBEDDING_MODEL_REVISION` | Reviewed pinned local Qwen3-VL-Embedding-2B snapshot |
| `EMBEDDING_DEVICE` | Must be `cuda` for this pipeline profile |
| `VLM_BASE_URL`, `VLM_API_KEY`, `VLM_MODEL` | HTTPS OpenAI-compatible chat-completions vision provider; base URL includes its version prefix |
| `VLM_REQUIRE_MODEL_MATCH` | Optional `true` to require the completion's model alias to equal `VLM_MODEL`; defaults to `false` |
| `VLM_VERIFY_CLAIMS` | Optional staging claim review for grounded drafts. Both requests share the configured deadline. Defaults to `false`. |
| `VLM_TIMEOUT_SECONDS` | Provider deadline, at most 90 seconds |
| `AI_BUILD_TIMEOUT_SECONDS` | Absolute build write deadline, default 3600; match API/worker configuration |
| `AI_WORK_DIR` | Private writable scratch, default `/tmp/pixelrag-ai` |
| `MAX_UPLOAD_BYTES`, `MAX_DOCUMENT_PAGES` | Capped at 50 MiB / 100 pages |
| `MAX_PAGE_PIXELS`, `MAX_RENDER_BYTES` | Default 25 million pixels/page, 512 MiB total rendered scratch |
| `RENDER_TIMEOUT_SECONDS` | Bounded rasterization subprocess, default 120 seconds |

Use server-only credentials. The hosted VLM receives actual PNG bytes as data URLs,
not Supabase signed URLs. Confirm the chosen provider supports image inputs and JSON
object responses. Provider error bodies, document content and keys are not logged.
`SUPABASE_SECRET_KEY` takes precedence when nonempty. Opaque `sb_secret_` keys are
sent only through `apikey`; legacy service-role JWTs retain `apikey` and Bearer
authorization. Publishable keys fail the private storage configuration check.

## Actual pipeline and artifact protocol

1. Validate canonical owner/document source path, byte limit, PDF signature and SHA-256.
2. Render every source page at 200 DPI using PyMuPDF in a deadline-limited subprocess;
   reject encrypted/corrupt PDFs, excessive pages/pixels/total bytes. No text extraction.
3. Call the official PixelRAG direct GPU helpers on actual page images, batch size 1,
   fixed document instruction and upstream width clamp. Query prompt uses the official
   helper; a small local forward/pooling wrapper avoids upstream process-global `_state`.
4. Validate complete 2048-dimensional finite nonzero coverage and normalize vectors.
   Store an exact FAISS `IndexFlatIP` per document, never mixed tenants. For <=100-page
   MVP indexes this avoids approximate IVF training failures and keeps true cosine search.
5. Upload immutable PNGs and FAISS bytes, then manifest last. Stable source page IDs are
   `uuid5(document_id, "page:<1-based-number>")`. Rebuilds preserve page identity.
6. API worker verifies/publishes manifest under its own lease fencing. Retrieval loads
   only explicit authorized owner/document/version artifacts, verifies hash/shape and
   pipeline fingerprint, searches, merges and ranks actual hits. No persistent cache.
7. Generation verifies manifest source-page identity and image checksums, sends only
   retrieved images/history, and validates returned citation IDs against supplied IDs.
   No evidence returns an explicit deterministic abstention without a provider call.

Source images: `page-images/{owner}/{document}/{page_id}.png`.
Versioned files: `retrieval-artifacts/{owner}/{document}/{index_version}/index.faiss`
and `manifest.json`. Bucket is separate from object key. Manifest schema version 1:

```text
owner_id, source_sha256, index {document_id,index_version,pipeline_fingerprint},
profile {upstream/model revision,prompts,pooling,renderer,dpi,index,...},
pages [{id,document_id,page_number,width,height,image {bucket,key},image_sha256}],
vectors {count,dimension,key,sha256}
```

Build response remains exactly the shared contract: index, canonical pages with image
references, and manifest reference. Backend reads hashes from the private manifest.
No local filesystem path is returned. Every artifact upload and finalization checks
the absolute build deadline before initiating writes. Native GPU compute may remain
busy after its caller times out. An in-flight remote upload can still complete after
the deadline: HTTPX timeouts are per phase, not an absolute remote commit deadline.
API deletion delays physical cleanup by the maximum build window plus a conservative
grace period; this does not guarantee a hard physical-erasure time. Tombstoning denies
access at once. Late/partial orphan reconciliation remains a production release gate.

## Evidence and limits

CPU tests execute actual PDF rasterization and actual FAISS round trips, while using
explicitly named fake embedding adapters and mocked provider transport to test flow,
integrity, authorization, scope, deadlines and citation validation. Generated parser
PDF fixtures are not handwritten evaluation inputs. They do not prove semantic recall.
No GPU model inference, live Supabase, live hosted VLM or handwritten AVL end-to-end
test has run. The required real milestone remains pending external configuration.

PyMuPDF and FAISS both expose SWIG types which can collide in one native Windows
process. Production always isolates rendering in a subprocess; tests generate their
parser fixtures in a subprocess too. Linux/GPU behavior still requires deployment tests.

# First genuine authenticated PDF-to-citation test

Prepared 2026-11-01 from checkpoint `4d11058`. Budget is ₹0; this procedure does not
authorize provisioning or enable billing. The original Qwen model, API contract,
architecture and production GPU configuration remain unchanged.

For the currently permitted private evaluation notes, the first free generation run
in the [isolated Colab experiment](free-vlm-experiment.md) has a
[verified report and assistant review](../evaluation/colab-vlm-results.md). Free Gemini
is not selected for confidential input. This experiment does not supply a production
GPU service or verify authenticated application answers/clickable citations.

## Input and CPU preflight

The exact permitted 20-page Advanced Trees PDF has been recovered by SHA-256, not by
its filename. The source had a doubled `.pdf.pdf` suffix in ignored local storage.
It was preserved and copied to the requested external private location:

`A:\PixelRAG-AI.local\evaluation\colab\advanced-trees.pdf`

The existing `retrieval.json` and `evaluation.json` remain in the checkout's ignored
`.local/evaluation/colab/` directory. The PDF matches both their source hash and the
user-supplied fingerprint. Actual bounded CPU rendering now verifies all 20 original
page mappings, PNG dimensions and hashes against that Colab evidence. No inference ran.
The helper prefers the external PDF location, retaining the earlier internal ignored
path as a fallback only when the external source is absent. An invalid existing
external source is rejected rather than silently replaced with a different copy.

From the repository root with the existing locked AI CPU environment installed:

```powershell
services/ai/.venv/Scripts/python.exe scripts/import-colab-results.py --retrieval .local/evaluation/colab/retrieval.json --evaluation .local/evaluation/colab/evaluation.json --pdf A:/PixelRAG-AI.local/evaluation/colab/advanced-trees.pdf
services/ai/.venv/Scripts/python.exe scripts/verify-evaluation-pdf.py
```

The second command validates both reports and the source hash **before** using the
existing bounded renderer. It renders every page at 200 DPI, checks all 20 original
page numbers/FAISS-row mappings, PNG dimensions and SHA-256 values against the Colab
report, and saves a private `pdf-preflight/preflight.json`. It makes no network calls,
loads no embedding model and cannot mark a document ready. A hash, parser or rendered
image mismatch fails; do not edit evidence to make it pass. Pin/platform differences
in renderer output need investigation, even when the original PDF hash matches.

Output must be a fresh directory under ignored `.local/evaluation/`. Successful
outputs are already retained locally; the helper never overwrites them. For a repeat
choose a new directory name (the first and external-default runs already passed):

```powershell
services/ai/.venv/Scripts/python.exe scripts/verify-evaluation-pdf.py --output .local/evaluation/colab/pdf-preflight-repeat-1
```

Keep all PDF/PNG/FAISS/NPZ/answer reports private. Full Colab artifacts are optional
for new ingestion, which regenerates its own images/index; they are required to replay
that specific experimental index. Never publish FP16 Colab vectors under the production
BF16 pipeline identity. See [the measured retrieval evidence](../evaluation/colab-results.md).

## Free hosted VLM candidate

The documented no-charge candidate is **Gemini 3.5 Flash-Lite** for answer generation,
using Google's direct OpenAI-compatible endpoint. Its model documentation lists image
input; pricing lists free input/output on the Free tier. It does not replace Qwen
embeddings. See [model](https://ai.google.dev/gemini-api/docs/models/gemini-3.5-flash-lite)
and [pricing](https://ai.google.dev/gemini-api/docs/pricing).

Set these server-only values in the ignored AI environment when an eligible free
project/key is available; enter the key locally, never in chat or a command argument:

```dotenv
VLM_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai
VLM_MODEL=gemini-3.5-flash-lite
VLM_API_KEY=<enter the real free-project key locally>
```

Google documents Bearer authentication, chat completions, base64 image inputs and
structured responses through that endpoint. This fits the existing HTTPX adapter;
no new SDK/proxy or contract is required. The exact application request (`temperature=0`,
`max_tokens=2048`, `response_format={"type":"json_object"}`) and returned citation JSON
still need an actual provider test. Do not silently remove JSON mode or accept fenced
prose/unknown citations to bypass incompatibility. See [compatibility documentation](https://ai.google.dev/gemini-api/docs/openai).

Use an account/project confirmed to be on the **Free** tier with billing unlinked.
RPM, input TPM and daily request quotas are per project, not per key; daily quotas
reset at midnight Pacific time. Actual model/tier limits appear in AI Studio and
capacity is not guaranteed. No universal free RPM/TPM/RPD value is asserted here,
and this account's limits remain unverified. A zero quota is a blocker. Do not enable
a paid tier, add a card, rotate keys to evade quotas or choose a paid fallback. Google lists
2.5-model access as restricted for new users, so old Flash-Lite examples are not a
reliable entitlement. See [rate limits](https://ai.google.dev/gemini-api/docs/rate-limits)
and [model availability](https://ai.google.dev/gemini-api/docs/deprecations).

Free-tier data may be used to improve Google's products and may be human-reviewed;
its terms prohibit sensitive/confidential/personal input. Confirm the notes are
permitted under those terms before transmitting retrieved images. Local private
Storage does not itself establish that permission. If the notes cannot meet those
terms, this candidate is unsuitable; no paid alternative is assumed. See
[unpaid-service terms](https://ai.google.dev/gemini-api/terms#unpaid-services).

Eligibility also requires age 18+, an application not directed at or likely to be
accessed by minors, and the permitted developer/professional purpose. India is in
the supported-region list; this does not prove account eligibility. API clients
serving the EEA, Switzerland or UK require paid services under the current terms,
so this free candidate is unsuitable there under the ₹0 budget. See the
[terms](https://ai.google.dev/gemini-api/terms) and
[available regions](https://ai.google.dev/gemini-api/docs/available-regions).

This is a documentation-verified candidate, not a live provider success. No provider
account, key, entitlement or answer was created/verified during this preparation.
Browser-based account/quota inspection was unavailable: the browser access host was
unavailable and the native fallback was stopped by URL-verification policy. No further
browser input or credential operation was attempted.

For image sizing, the current LL top-five PNGs have 4,880,983 total bytes; base64 alone
occupies 6,507,984 bytes before prompt/history/JSON overhead. Google's image guidance
lists a 20 MB inline request limit. This local size check is not a provider test;
validate the complete request and current quota when service access exists. Do not
silently discard pages or change the retrieval model to fit a provider request. See
[image input guidance](https://ai.google.dev/gemini-api/docs/image-understanding).

## Existing secure API-to-GPU connection

`AI_SERVICE_URL` remains the existing private AI base URL; `AI_SERVICE_TOKEN` is a
server-only shared service credential. API/worker clients now ignore implicit proxy
environment routes and refuse redirects for AI calls. Config validation rejects public
HTTP, credentials, query/fragment, malformed ports and control characters. HTTP remains
available for loopback, Docker `ai`, RFC1918 IPv4 and private IPv6 ULA; HTTPS retains
valid gateway path prefixes. This performs no DNS lookup and does not prove network
isolation: existing firewall/private-ingress requirements still apply. Certificate
verification remains enabled; implicit custom CA/proxy environments are not used.

The hosted VLM uses the same direct/no-redirect transport policy and requires a clean
HTTPS base URL before reading page images. It rejects reported truncation, filtering,
tool completion or refusal even if the content happens to parse as citation JSON.
Missing finish metadata remains compatible with existing providers; real behavior is
still a live acceptance gate. Source authorization, checksum checks and citation UUID
allowlists are unchanged. Offline Gemini-shaped request tests use an explicit mock
transport and do not count as an actual Gemini answer.
AI-to-Storage reads/writes also ignore implicit proxy routes and refuse redirects,
retaining the existing modern/legacy server-key headers and immutable artifact rules.

For prior caches, follow [Colab artifact reuse](colab-artifact-reuse.md). Export can
preserve a private evaluation run, but cannot bypass the owned upload/worker/pipeline
identity required by this application.

## Execution order when free compatible GPU inference is available

The isolated full-page V3 results passed structure and failed to establish
grounding. Complete the [target runtime gates](pixelrag-verification.md#resolved-cpython-313-colab-test-profile)
and obtain a satisfactory diagram review with an authorized VLM before marking
the answer milestone complete. The manual crop did not resolve the direction
error. The [structured observation](free-vlm-experiment.md#run-the-structured-tree-observation)
tests whether the model can transcribe and interpret the diagram consistently.
Application acceptance still
requires a genuine answer using the images the application actually retrieves.

1. Validate the unchanged production Linux/Python 3.12/CUDA/BF16 profile using the
   [existing GPU readiness commands](cloud-gpu.md). Require real finite 2048-dimensional
   image/query vectors and a FAISS round trip. The T4 FP16 experiment validates its
   separate notebook profile; a private production service still needs compatible
   query embeddings. Free Colab remains interactive, not a persistent server/tunnel.
2. Use the existing network-isolated AI listener and internal bearer token, reachable
   only by API/worker over the approved private path. Keep port 8001 off public ingress.
   Configure server Supabase access and the VLM values privately. Health 200 is liveness,
   not model/provider readiness. Do not rerun successful migrations 0001/0002.
3. Start the existing API, and exactly one worker **after** real AI readiness. From
   separate terminals at the root (uv may be invoked as `.local/tools/uv/uv.exe`):

   ```powershell
   uv run --project services/api --locked --env-file .env uvicorn pixelrag_api.main:app --host 127.0.0.1 --port 8000 --no-access-log
   uv run --project services/api --locked --env-file .env python -m pixelrag_api.worker
   ```

   Inspect process count before starting a worker. Do not consume queued jobs' retries
   against missing inference. Never use FastAPI background tasks or direct readiness
   SQL writes as a replacement for durable jobs.
4. Create ignored `.local/evaluation/manifest.json` using the
   [existing schema](../evaluation/avl-manifest.schema.json). Set `pdf_path` to
   `A:/PixelRAG-AI.local/evaluation/colab/advanced-trees.pdf` and SHA-256 from the verified private report. Confirm
   actual permission/handwriting. The known LL query is
   `Explain LL rotation using the diagram in my notes.` with human label `[7]`.
   Add human-checked expected concepts and an actually unsupported question with
   empty relevant pages. Do not invent labels for RR/LR/RL/balance. Labels are read
   only by the evaluator and never passed to indexing/search.
5. Sign in to the disposable test deployment as two distinct Supabase users. In a
   fresh PowerShell terminal, enter user A's short-lived access token at the first
   prompt and user B's at the second. Use the approved deployment's HTTPS origin for
   `PIXELRAG_EVAL_API_URL`, or the loopback origin for the API started in step 3.

   ```powershell
   . .\scripts\dev-environment.ps1
   $env:PIXELRAG_EVAL_API_URL='http://127.0.0.1:8000'
   $env:PIXELRAG_EVAL_USER_TOKEN = [System.Net.NetworkCredential]::new('', (Read-Host 'Owner session token' -AsSecureString)).Password
   $env:PIXELRAG_EVAL_SECOND_USER_TOKEN = [System.Net.NetworkCredential]::new('', (Read-Host 'Second user session token' -AsSecureString)).Password
   try { npm.cmd run evaluate:avl -- .local/evaluation/manifest.json }
   finally { Remove-Item Env:PIXELRAG_EVAL_USER_TOKEN, Env:PIXELRAG_EVAL_SECOND_USER_TOKEN }
   ```

   This performs authenticated multipart upload, durable indexing polling, canonical
   page listing, original-PDF authorization, conversation creation, questions and
   citation-source authorization. The evaluator downloads the signed original
   without the session token and checks its bytes against the uploaded PDF hash.
   The evaluator rereads the conversation and checks
   that persisted turns and citations match the responses returned when each turn finished.
   It requires the original durable ingestion job to complete, and user B to get
   `404` for the document, job, original PDF, images, conversation and saved messages.
   A failed PDF byte or isolation check before the first question stops generation.
   The report records the original completed job, canonical page UUIDs and the single
   version all valid citations must use. It also checks that the completed job did
   not change while answering. Reports store denial statuses without responses,
   credentials or signed URLs. Compare the cited version to the private active
   index manifest during the following steps.
   Signed viewer and page-image URLs must use HTTPS, with HTTP allowed on loopback.
   It creates real resources in that user's account and saves private reports under
   `.local/evaluation/results/`. Its automatic gate is separate from human review;
   `milestone_complete` intentionally stays false.
6. Confirm document transitions `queued → processing → ready` and job transitions
   `queued → rendering → indexing → completed`, or a safe failed state with bounded
   retry. The current synchronous AI build does not report live embedding-stage
   progress to the worker. Check worker lease/version ownership,
   source PDF hash, exactly 20 pages/vectors, immutable manifest/index hashes and
   owner/document/version paths. Publication must be fenced by the current job lease.
   Polling may skip short-lived stages. Inspect the worker's structured events if
   intermediate stages were not observed. On the GPU host capture allocation and
   utilization during ingestion and answering with
   `nvidia-smi --query-gpu=name,memory.used,memory.total,utilization.gpu,temperature.gpu --format=csv -l 2`.
   Retain GPU observations and worker build/retrieval/provider latencies outside Git.
7. At the private AI boundary, record real top-five LL hits from the owned active
   index. FAISS row `N-1` must map to original page `N`; page ID must be
   `uuid5(document_id, "page:N")`. The API rechecks owner/document/version/page and
   source key before calling the VLM. Cached experimental query vectors are not a
   production query implementation. Compare current measured ranks to labels; do
   not force the previous page-7 rank or scores. Public answer citations alone do
   not expose Recall@5.
8. Require the VLM to receive only authorized retrieved page images and return allowed
   citation UUIDs. Inspect the persisted assistant answer/citations after reloading
   the conversation. Manually check LL diagram explanation, subtree movements/BST
   order and unsupported-question abstention; schema-valid JSON is not grounding proof.
9. Restart only the private AI service in disposable staging after recording the
   completed job and active version. Refresh the existing conversation as A, submit
   a new LL turn and confirm genuine query/VLM calls, FAISS reload from Storage and
   the same job, active version and source page IDs. Reopen that conversation after
   restarting the worker too. Evidence of a new build invalidates the reload check.
10. Start the web UI with its existing public-only configuration. Click each
   real citation and confirm the original PDF page/diagram, page label and navigation
   after signed-URL refresh, on desktop and mobile. Out-of-range original pages must
   fail visibly rather than render a different page. Repeat cross-user page/source
   denial with the [existing live probes](../tests/integration/README.md) to cover
   anonymous access and direct Supabase restrictions.
11. Rehearse failure recovery on a separate disposable upload. Stop the private AI
    service, allow one worker attempt to fail, then restore AI before the retry cap.
    Require a safe retry state and no ready/active publication before recovery.
    Verify the new attempt completes with one active index, stable page mappings
    and no unauthorized sources. Use a staging-only failure to test a terminal
    assistant turn and confirm the failed turn has no citations. Restore the provider
    and retry as a new turn. Stop the worker after the run, review evidence and clean
    up only the test users' explicitly created resources.

## What is still unverified

Before any production GPU run, review the current [runtime security gates](runtime-security.md).
The CPU web/image fixes and local contract tests do not waive outstanding pinned
Torch/Transformers advisories. Source signing also rechecks the canonical stored
object key; ownership of an inconsistent metadata row cannot authorize another object.

Real-PDF CPU hash/render preflight has passed for every original page. The opt-in
[real-PDF SQL runtime probe](../tests/integration/README.md) checks owned ingestion
and unavailable-AI retry behavior without generating artifacts or answers. Production
GPU readiness, actual live upload/worker publication with Qwen, hosted VLM responses, answer accuracy,
restart retrieval and actual PDF citation navigation remain pending. Ordinary service,
SQL-runtime and browser-fixture tests exercise implementation/failure behavior; their
test doubles do not count as real inference or end-to-end milestone evidence.

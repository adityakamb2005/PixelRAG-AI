# Verified free T4 retrieval evidence

The later [isolated VLM experiment](colab-vlm-results.md) now has a locally verified
generation report and assistant visual review. The retrieval-only measurements below
are unchanged; application GPU/hosted inference and real clickable citations are pending.

Local report verification: 2026-11-01. The user executed the real experiment on free
Colab; this checkout validated the downloaded evidence, not a new GPU run. The raw
reports remain in ignored `.local/evaluation/colab/`. Four downloaded evaluation
copies were byte-identical; one canonical pair was imported without changing bytes.

## Evidence checks

The importer verifies the raw report SHA-256 referenced by `evaluation.json`, matching
PDF hashes, pinned model/upstream revisions, complete sequential page/FAISS-row/image
mappings, index metadata, ranked scores, timing totals and GPU memory aggregates. It
recomputes all metrics using the existing post-search evaluator and requires the
entire evaluated report to match, including unchanged raw rankings and metadata.
Labels are never supplied to embedding or search. A failed retrieval is valid evidence;
the importer does not require any expected page to win.

These checks establish report consistency, not independent execution attestation.
`snapshot_checksums_verified` records the experiment's successful snapshot check;
importing JSON does not rerun it. The matching original PDF has since been recovered
and copied to `A:\PixelRAG-AI.local\evaluation\colab\advanced-trees.pdf`. Its SHA and all
20 freshly rendered PNG hashes/dimensions/mappings match the report. This is actual CPU
input/render integrity evidence. Original Colab FAISS/NPZ bytes remain unavailable;
their referenced hashes and real search replay are still unverified locally. No
private page content/previews were published or added to Git.

## Actual measurements

| Item | Recorded value |
| --- | --- |
| GPU / runtime | Tesla T4; Python 3.13.16; Torch 2.11.0+cu130; torchvision 0.26.0+cu130 |
| Model | Qwen/Qwen3-VL-Embedding-2B, FP16 |
| Model revision | `9f2f7e710d6d81056aa5c0a4f04764fec6bb7bda` |
| Official PixelRAG source | `cf91bd4fc6891a3530627a5304a3ca566e3160c2` |
| Index | 20 original pages, 2048 dimensions, normalized IndexFlatIP, persisted/reloaded before search |
| Render / all page embeddings | 7.160320 s / 17.303438 s |
| Model load in this all-page run | 18.852513 s |
| Indexing including / excluding model load | 43.454356 s / 24.601843 s |
| FAISS build / persistence | 0.008854 s / 0.009495 s |
| Peak allocated / reserved GPU memory | 4.2256 GiB / 4.4043 GiB |
| Minimum sampled free GPU memory | 9.9256 GiB |

Question: “Explain LL rotation using the diagram in my notes.”

| Rank | Original PDF page | Cosine similarity |
| --- | --- | --- |
| 1 | 7 | 0.412353128 |
| 2 | 8 | 0.359025270 |
| 3 | 6 | 0.311637938 |
| 4 | 3 | 0.266035140 |
| 5 | 2 | 0.265712023 |

LL embedding latency was 0.310090 s; embedding plus search was 0.311732 s. With the
user-supplied page-7 label, Hit@1/3/5, Recall@1/3/5 and reciprocal rank@5 are all 1.0.
This is **one labelled question**, not general rotation accuracy.

| Other query ID | Ranked pages (top five) | Embedding + search |
| --- | --- | --- |
| rr | 7, 8, 6, 5, 3 | 0.063741 s |
| lr | 7, 8, 5, 6, 3 | 0.051228 s |
| rl | 7, 8, 6, 5, 9 | 0.051680 s |
| balance | 6, 5, 7, 4, 8 | 0.062316 s |

These four rankings are measured but unevaluated. Their metrics remain null and are
excluded from aggregate means. No VLM answer, answer correctness, application ingestion
or clicked PDF citation was evaluated. Times are single-run wall measurements, not
steady-state throughput guarantees.

## Repeat local verification

Install the existing locked AI CPU/test environment first. From the repository root:

```powershell
services/ai/.venv/Scripts/python.exe scripts/import-colab-results.py --retrieval .local/evaluation/colab/retrieval.json --evaluation .local/evaluation/colab/evaluation.json
```

For a first import, supply the actual downloaded JSON paths instead. The destination
is restricted to `.local/evaluation/`; different existing reports are never overwritten.
Original bytes/hashes are preserved. Private `verification.json` records the report
hashes, checks, measurements and missing artifacts. `ingestion-plan.json` records why
publication remains blocked. Neither file represents a completed application job.

When the original PDF and extracted notebook results ZIP are available:

```powershell
services/ai/.venv/Scripts/python.exe scripts/import-colab-results.py --retrieval .local/evaluation/colab/retrieval.json --evaluation .local/evaluation/colab/evaluation.json --artifacts .local/evaluation/colab/artifacts --pdf A:/PixelRAG-AI.local/evaluation/colab/advanced-trees.pdf
```

Keep `index.faiss`, `embeddings.npz` and `pages/page-1.png` through `page-20.png` at the
original relative paths under `artifacts`. This optional audit checks byte hashes only;
it does not deserialize external FAISS or claim a local search replay. A supplied PDF
must match the recorded SHA exactly; a similarly named document is not a substitute.
The ZIP contains document-derived private images/vectors, not the original PDF.

## CUDA 13 candidate single-page smoke

A separate free Tesla T4 run used Python 3.13.16, Torch 2.13.0+cu130,
torchvision 0.28.0+cu130, and FP16. The pinned embedding snapshot passed
checksum verification. The original PDF and source-image hashes match the
earlier LL rank-one hit on original page 7. The exported page and query vectors
are finite, normalized, and each has shape `[1, 2048]`. Offline CPU replay
of the exported vectors reproduced the FAISS round-trip score of **0.3968073**.
This single-page score is separate from the earlier 20-page ranking.

| Measurement | Result |
| --- | --- |
| Model load | 22.180 s |
| Page embedding | 9.104 s |
| Query embedding | 1.404 s |
| Peak allocated GPU memory | 4.3443 GiB |
| Peak reserved GPU memory | 4.3809 GiB |

The private archive SHA-256 is
`ea3aadd3175f5405176c78b87f0518071155cf1390c826451af47e9adcb56685`.
The run stopped at VLM snapshot preparation before generation. See
[the recovery procedure](../docs/free-vlm-experiment.md#recover-the-generation-snapshot).

## Next application milestone

1. Use the recovered source PDF at the external path above. Recover the complete private
   Colab export if still available. If the session has expired, rerun the unchanged notebook
   when free compute is available and preserve each run separately when a replay is needed.
   The full export is needed to replay or audit that specific Colab run. Normal
   application ingestion can regenerate images/indexes from the exact original PDF;
   it does not require importing experimental vectors.
2. Validate an executable GPU service with the production Python 3.12/BF16 profile.
   Colab FP16/Python 3.13 results are not interchangeable with that profile. The current
   production fingerprint does not explicitly encode dtype/framework versions: any
   future adoption of FP16 needs explicit profile identity and compatible live query
   embeddings before publishing artifacts. Do not rewrite their identity or use cached
   query vectors as a production embedding substitute. No runtime/deployment change
   is made here. Free interactive Colab is not deployed as a persistent service.
3. Upload the exact PDF through authenticated `POST /v1/documents`; let the existing
   worker claim the durable job and call private `/internal/v1/indexes/build`. The AI
   service persists owner/document/version-scoped artifacts; only the current worker
   lease may publish the manifest/pages and mark ready. Reports alone are not a build
   response, and direct Storage/SQL imports cannot bypass that handoff.
4. Confirm the manifest and retrieved page identities: FAISS row `N-1` maps to original
   one-based page `N`; page UUID is `uuid5(document_id, "page:N")`; PNG key is
   `page-images/{owner}/{document}/{page_uuid}.png`. The versioned FAISS/manifest live in
   `retrieval-artifacts/{owner}/{document}/{index_version}/`. Validate actual bytes and
   retrieval through this existing persistence interface after restart.
5. Configure a genuinely available free hosted vision model using server-only
   `VLM_BASE_URL` (HTTPS OpenAI-compatible chat completions), `VLM_API_KEY`, `VLM_MODEL`.
   It must accept image data URLs and the existing structured JSON response request.
   Confirm no-charge entitlement and permission/data-retention policy before sending
   private notes. No provider entitlement is assumed and no paid service is provisioned.
6. Create a conversation scoped to the ready document and ask the exact LL question.
   The existing API validates owner/document/version/page mappings before passing only
   retrieved page images to `/internal/v1/answers`. The VLM must return supplied citation
   UUIDs; unknown IDs, grounded answers without citations and cited abstentions fail.
   Recheck authorization before signing the original PDF/page image.
7. Manually assess the diagram-grounded explanation, then click its citation in the
   actual UI and verify original PDF page 7. Exercise unsupported-question abstention
   and two-user source denial. Run the existing API evaluator with private human labels
   as described in [README](README.md); record provider/model, actual answer/citation
   evidence and browser navigation separately. Other rotation labels remain required.

Architecture, HTTP contract, model, production locks, authentication and deployment
configuration are unchanged. Budget remains ₹0. GPU/VLM availability are external
requirements, not permission to provision resources.

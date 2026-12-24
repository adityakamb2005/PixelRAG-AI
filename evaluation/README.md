# Handwritten AVL milestone

Status: **real 20-page retrieval verified; full application answer/citation gate pending**.
The free Colab T4 run retrieved LL page 7 at rank 1 (0.412353), with Hit@1/3/5 = 1.0
for one labelled question. Four queries remain unevaluated. Downloaded private reports
passed local consistency/hash/metric checks; see [results and ingestion handoff](colab-results.md).
No hosted VLM answer or actual clickable application citation has been verified.

Use the [authenticated application procedure](../docs/application-e2e.md) for the exact
required PDF location, offline hash/render preflight, free hosted VLM candidate and
ordered genuine ingestion/answer/browser checks.

First real workflow: upload PDF -> render pages -> official PixelRAG visual embeddings
using Qwen3-VL-Embedding-2B -> isolated FAISS retrieval -> image-grounded explanation ->
clickable citation navigating the original PDF page.

Keep private fixtures under ignored `.local/evaluation/`. Before evaluation create a
manifest conforming to `avl-manifest.schema.json`. SHA-256 binds the PDF; ground truth is
human-checked one-based page numbers, optionally normalized bounding boxes. Include a
handwritten AVL rotation diagram, distractor pages, and multiple rotation questions with
human expected concepts. A generated drawing is not a substitute for handwritten input.

Suggested questions cover left-left/right rotation, right-right/left rotation and a
double rotation if present. Only ask rotations actually present in the supplied PDF.
Include one unanswerable query and a second owner's unrelated document for isolation.
Do not seed expected hits into retrieval, substitute OCR/text embeddings, or fabricate
the provider answer. Human labels belong only in the evaluator, never the application.

Record run ID/time, PDF hash, upstream commit, model immutable revision, pipeline
fingerprint, renderer configuration, hardware, retrieval configuration, raw ranked page
IDs/scores, latency, provider/model, answer and validated citation page numbers. Keep
private images/content/results out of Git; commit a redacted summary only with permission.

Acceptance gate for the initial smoke milestone: every declared answerable question
retrieves at least one labeled relevant page in top 5; the final answer cites an actual
retrieved relevant page; all cited IDs exist and source navigation opens the correct
original page. A human checks explanation correctness and unsupported claims. The
unanswerable question abstains without invented evidence; cross-owner sources count zero.
This is a small smoke gate, not a general quality claim. Later report Recall@5, MRR@5,
citation validity, correctness and latency on a larger held-out set separately.

Run this gate on CPU only if the recorded CPU pipeline has been independently validated;
it is not interchangeable with direct_gpu. Never publish simulated results as a GPU run.

## Executable API workflow
After configuring and starting the real application, set `PIXELRAG_EVAL_API_URL`,
`PIXELRAG_EVAL_USER_TOKEN` (owner) and `PIXELRAG_EVAL_SECOND_USER_TOKEN` (a distinct
test user) in the process environment. Run from the repository root:

```powershell
npm run evaluate:avl -- .local/evaluation/manifest.json
```

pdf_path resolves relative to the manifest. Include both answerable and unsupported
human-labelled questions. The runner validates PDF signature/hash/size, uploads it,
waits for the accepted durable ingestion job to complete, creates a conversation,
asks questions and verifies signed original PDF bytes, cited pages and persisted
history. It also requires the second authenticated user to be denied access to the
owner's document, job, original, rendered images, conversation and saved messages.
It creates resources only in the owner's account.
Reports go to ignored .local/evaluation/results and contain private answer content;
they omit access tokens and signed URLs. Clean up test resources after review.
Indexing polling defaults to two hours after the upload is accepted to cover
the supported one-hour build window plus queue time. The deadline also bounds
in-flight status requests. PIXELRAG_EVAL_TIMEOUT_SECONDS may adjust it up to 24 hours.

The public contract exposes cited sources, not every retrieval rank. This runner
therefore reports a cited relevant-page gate and cannot claim Recall@5 or MRR@5.
Record raw retrieval metrics separately at the private AI boundary. Human explanation
review, actual browser PDF navigation, provider/model/hardware provenance and the
separate live Supabase security probes remain necessary. The report deliberately
keeps `milestone_complete` false. Its unit tests use an explicitly mocked transport.

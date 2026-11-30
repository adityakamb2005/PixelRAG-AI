# Computer Networks visual evaluation

The permitted printed notes contain 109 original PDF pages. The two individual
documents for evaluation cover original pages 1–66 (digital-to-digital
conversion) and 67–109 (analog-to-digital conversion and transmission modes).
Part-local pages start at 1. The preparation script checks all 109
original-to-subset page pairs by rendering both at 200 DPI and comparing their
dimensions and RGB hashes. The existing 100-page limit applies to each part.

The private question set has 22 questions. Eleven are development cases and
eleven are held out. Two questions are deliberately unanswerable. The set
includes diagrams, waveform transcription and interpretation, table lookup,
numerical reasoning, and questions that require evidence from multiple pages or
both parts. Reference criteria were written before inference after inspecting the
PDF and requested figures. Held-out labels and the reference answers stay in
`references.private.json` outside the upload bundle. Do not use holdout results
to tune the baseline. Keep the PDF, split documents, questions, page maps, and
reports in ignored `.local/evaluation/computer-networks/`.

Evaluation uses physical PDF page numbers. Printed slide numbers restart in the
middle of the document and cannot identify pages across both parts. Baseline
retrieval receives only questions with opaque IDs. Frozen rankings are later
scored offline against references. Record any-supported-page Hit@1, @3 and @5
alongside support-group recall and complete evidence coverage. Unanswerable
questions count toward abstention review and have no retrieval denominator.
Keep a separate reference-page generation run for questions with missing
retrieved evidence and report it independently of baseline answer accuracy.

Answer review checks each documented fact, unsupported assertions, omissions,
the correctness and completeness of citations, and appropriate abstention.
Preserve unclear or contradictory source content as observed evidence. For
visual transcription questions, use the displayed figure rather than a
recomputed result. Structural JSON and citation checks run independently.

The Advanced Trees V5 experiment is paused. Previous handwritten results and
metrics retain their original scope. See [Advanced Trees grounding evidence](colab-vlm-results.md).

## Free T4 baseline

Create the private notebook and one-upload bundle with
`scripts/prepare-document-colab.py --inputs <prepared-directory> --destination <new-ignored-directory>`.
Open the generated notebook, select free T4, run the code cell once and choose
its matching input ZIP. The same source is also provided as a pasteable cell.
The notebook reuses the known compatible installation and verified snapshots
when present. Model loading happens in separate embedding and generation
processes. A fresh runtime may install the pinned candidate and fetch the exact
pinned weights inside Colab.

If generation stops after retrieval finished, paste
`recover-document-generation.py` into the same connected Colab runtime. Enter
the original private workspace name printed near the start of the first run.
Recovery checks the original upload, ranking receipt and stored vectors/indexes
before running generation. The result is saved in a new workspace.
The initial run freezes and verifies retrieval before preparing the generation
snapshot. If that snapshot or generation fails, add `--retrieval-only` to the
local verifier command below to score the stopped ZIP's frozen rankings. That
mode still replays FAISS and omits answer grading. Keep the private ZIP for
diagnosis or run the recovery cell to obtain the completed answer archive.

The run renders both parts with the normal bounded renderer and merges exact
cosine search across their independent FAISS indexes. It records the top five
and uses up to the top three original page images for the VLM. This keeps the
existing V3 prompt, 1 MP cap per image and 512 generated-token limit with the
same FP16 model. The question, images and opaque citation handles are the
generation inputs. Generation latency and allocated/reserved peak GPU memory
are recorded per question. The result ZIP includes model and lock identities,
scores, raw answers and private vectors. Keep it on A:.

Verify and import the baseline locally, using the original output of the bundle
builder as the expected identity:

```powershell
services/ai/.venv/Scripts/python.exe scripts/verify-document-evaluation.py --archive <results.zip> --prepared <prepared-directory> --bundle-receipt <verification.json> --destination <new-ignored-result-directory>
```

The verifier checks the source mapping, rebuilds each index from bounded
float32 vectors and replays ranks and scores. It verifies every experimental
citation against the images actually sent and creates a review grid for
independent fact-level grading. Citation coverage measures page identity and
evidence-group membership. It does not establish whether the answer is true.
The private reports summarize measured wall times with the median and
nearest-rank p95, plus maximum allocated and reserved GPU memory. Model loads,
page embeddings, query embeddings, FAISS search, and generation keep their
own timings. Baseline and reference-page generation retain separate summaries.

If the review reports missing support at the generation evidence cutoff, run
`run_document_oracle()` in a new cell in the same connected notebook. Upload only
the generated `oracle-selection.json` from the imported results. It contains
question IDs and selected original pages, bound to the baseline ranking digest.
The runner supplies the resulting evidence images and opaque citation handles
without adding reference text or page-number labels to the model prompt. Score
these answers separately from the retrieved baseline.

To import that second ZIP, use the same verifier with
`--oracle-baseline <verified-baseline-directory>` and a new destination. It
rechecks the baseline vectors/rankings and enforces the private selection.
Keep both reports. Comparing paired answers can distinguish missed evidence
from poor performance on the reference pages.

For fact-level review, copy and complete the emitted
`review-annotations.private.json`. Set `reviewer_kind` to `assistant` or
`independent_human`. The reviewer grades each prewritten criterion as
`supported`, `wrong`, `omitted` or `ambiguous`. Record visual grounding
as `supported`, `partial`, `unsupported` or `not_needed`, record whether
the cited pages support the answer, and count unsupported claims. Then run
`evaluation/document_answer_review.py --answers <answers.json> --references <references.private.json> --review <completed-annotations.json> --destination <new-private-summary.json>`.
The scorer binds reviews to exact answer and rubric bytes. It reports separate
development and held-out totals and records reviewer attribution. Any
unsupported claim, omitted criterion, or ungrounded citation blocks a pass on
an answerable case. Unanswerable cases require an appropriate abstention.

## Lessons from the handwritten baseline

The previously verified Advanced Trees retrieval found the intended page at
rank one. The V1 and 1 MP V3 answers omitted visible relationships. The 2 MP
answer read the final tree and misstated a starting edge. A manual crop
isolated the figure and recovered both tree states, but the direction still
disagreed with the legible caption and before/after links. V4 also failed the
raw output contract. These results point to distinct transcription, output
format, and interpretation problems. They do not establish that the
handwritten notes are ambiguous or that higher resolution improves accuracy
across documents. Use the fixed printed baseline before choosing a
development-only intervention.

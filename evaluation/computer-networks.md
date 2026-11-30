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

## Verified free T4 baseline

The completed run used Python 3.13.16, PyTorch 2.13.0+cu130, torchvision
0.28.0+cu130, the pinned embedding and generation revisions, and FP16. Local
verification replayed FAISS across both parts and matched all 109 rendered PNG
checksums against the report. The earlier run stopped before a hardware receipt
with `colab_tools_unavailable` and exported only its stop receipt. Both ZIPs are
preserved privately with their independent checksums.

A later follow-up also stopped with `colab_tools_unavailable` before inspecting
the original workspace. Both stopped runs created and packaged a directory
under `/content`. The remaining checks were whether `git` and `nvidia-smi`
were discoverable on `PATH`. The old receipts did not record which lookup failed.
The corrected bootstrap records host conditions and probe method separately.
Cached recovery checks CUDA from a child process using the isolated install.
For a new run, `nvidia-smi` is optional when the runtime PyTorch probe can verify
one T4 and sufficient memory. Git is required only for a new installation.

| Measure | Overall | Development | Held out |
| --- | ---: | ---: | ---: |
| Hit@1, answerable cases | 18/20 | 8/10 | 10/10 |
| Hit@3 and Hit@5, answerable cases | 20/20 | 10/10 | 10/10 |
| All evidence groups in top three and top five | 19/20 | 10/10 | 9/10 |
| Structurally valid outputs | 19/22 | 9/11 | 10/11 |
| Fully correct and grounded answers, answerable cases | 6/20 | 1/10 | 5/10 |
| Incomplete answers | 3 | 2 | 1 |
| Failed cases, including invalid abstentions | 13 | 8 | 5 |
| Appropriate abstentions | 0/2 | 0/1 | 0/1 |
| Exact annotated pages among valid citation IDs | 23/40 | 10/17 | 13/23 |

The assistant visually reviewed all 22 outputs against the original pages and
the prewritten rubric. Independent human review remains open. Eighteen answers
cited every annotated group, and one cited part of its required evidence. Extra
cited pages sometimes corroborated the answer. Citation overlap with the rubric
and support for an answer's factual claims are distinct measurements. Ten
outputs made 13 distinct unsupported claims. Both unanswerable cases showed
non-answer intent, but neither met the answer contract. One additional contract
failure repeated a source ID. No malformed output was repaired in scoring.

Thirteen answerable cases failed or were incomplete despite complete top-three
evidence. One held-out multi-part case missed a required page at both top three
and top five. Its generation error remains confounded by retrieval and has a
separate provenance-bound reference-page follow-up. The model read direct
printed statements, some numeric examples, and some exact visual sequences.
It also mixed nearby table rows, reversed visually encoded relationships,
substituted a diagram's input for its output, and omitted or contradicted
evidence during multi-page reasoning. Both correct and incorrect examples
exist for waveform reading, numerical reasoning, and multi-page reasoning.
Errors on printed pages show that the pattern also occurs outside handwriting.
This run fixes the baseline resolution and does not establish a resolution effect.

Rendering took 13.472 s across both parts and all 109 embeddings took 47.901 s.
Query embedding median was 55.5 ms and FAISS search median was 1.23 ms. VLM
generation was 15.508 s median and 18.796 s nearest-rank p95 over 22 attempts.
Generation peaked at 6.2814 GiB allocated and 9.1582 GiB reserved. This is isolated
T4 evidence. Production Python 3.12/L4 and application acceptance remain open.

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
If the notebook variables are gone but the original runtime files remain, paste
the generated `recover-document-oracle.py` into a new cell and enter the original
workspace name. It verifies the saved upload and checkpoint, reuses the cached
dependency profile, and runs only the selected reference-page generation. A
missing original workspace or dependency cache produces a private stop receipt.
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
development and held-out totals, a verdict for each case, and reviewer
attribution. For a retrieved baseline, pass `--rankings <rankings.json>` to
bind the frozen rankings and count non-passing cases with and without complete
top-three evidence. Any unsupported claim, omitted criterion, or ungrounded
citation blocks a pass on an answerable case. Unanswerable cases require an
appropriate abstention.

## Bounded contract retry on development cases

The baseline produced duplicate or contradictory citation metadata and an output
missing a required field. This separate experiment gives each rejected development
case one new generation with the original top-three images, source order, model,
resolution and token budget. The only prompt change restates the JSON and citation
rules. It sends no rejected answer or reference criteria to the model. The original
outputs and held-out cases are preserved. A valid retry still needs fact-level review.

Generate the private cell with `scripts/prepare-document-contract-retry.py`.
Supply the original bundle directory as `--bundle`, the verified result directory
as `--baseline`, the rubric directory as `--prepared`, and a new ignored directory
as `--destination`. Paste `run-document-contract-retry.py` into the same connected
Colab runtime and enter the original workspace name. It needs no new upload. It
checks the baseline answers and cached rankings before running. Import the new ZIP
with `scripts/verify-document-evaluation.py --retry-baseline <verified-baseline-directory>`
and the same remaining arguments as the baseline verifier. Review the retry on its
own and compare it with the original cases. No retry score belongs in the baseline.

To run both follow-ups in one cell, pass `--oracle-selection <oracle-selection.json>`
and `--workspace <original-workspace-name>` to the retry builder. Paste its
`run-document-followups.py` into the existing Colab runtime. The cell checks the
original workspace, cached dependencies, snapshots, and rankings before running
reference-page generation and the separate development retry. No picker, restart,
or embedding run is needed. Both experiment archives arrive in one download, with
separate stop receipts if a stage fails. Import it with `--combined-baseline` and
the same remaining verifier arguments. The held-out oracle case is diagnostic and
does not enter the development retry or baseline score.

Also pass `--candidate-4b` to run the [paired model trial](vlm-candidates.md)
after the two 2B stages. Each stage writes its own archive before the next starts.
If the 4B machine or memory checks fail, the combined ZIP retains any completed
2B results, the 4B stop receipt, and any safe partial results. The importer
checks each completed member independently and preserves stopped members without
assigning an accuracy score. Keep the original runtime connected and save the
reported ZIP before disconnecting.

The [generation model comparison](vlm-candidates.md) defines a separate paired
test that keeps the same development questions, images and prompt while changing
the generation model.

### One-upload follow-ups on a fresh T4 runtime

The recovered `oqxrdva8` receipt stopped all three experiments at
`document_resume_workspace_missing_or_invalid` before the GPU probe. The Colab file
bridge and host checks were available. No generation took place.

To prepare for a replacement runtime, run the same builder with
`--portable-pdf <verified-original.pdf>`, `--oracle-selection <oracle-selection.json>`,
`--workspace <original-workspace-name>`, and `--candidate-4b`. The builder
verifies the baseline FAISS results locally and renders only the selected pages
from the original PDF at 200 DPI. It requires every rendered PNG to match the hash
and dimensions recorded during the baseline. The private ZIP contains the frozen
rankings, question and corpus manifests, those PNGs, and the verified source
archive. Keep the PDF, reference answers, raw baseline answers, and embeddings
local.

Open the generated `pixelrag_document_followups.ipynb` privately in Colab, select a
free T4, and run its single code cell. If prompted, select its matching
`pixelrag-document-followups-input.zip` once. The cell verifies the upload, checks or
installs the isolated CUDA 13 profile, and verifies the pinned snapshots before
running the reference-page case, two bounded retries, and paired development
comparison in that order. An intact original workspace or a previously verified
upload in the same notebook session avoids another upload. A new runtime may
need to reinstall packages and download the pinned models. No embeddings are
recomputed.

Save the single download from Colab or its Files pane. Import it with
`scripts/verify-document-evaluation.py --combined-baseline` and the portable builder's
`verification.json` as `--bundle-receipt`. The verifier binds a completed restored
experiment to that input ZIP and checks its evidence against the original baseline.
Review the completed experiments separately. Stopping the code cell can preserve
completed stages and partial case records if the runtime stays connected long
enough to package them. A disconnected VM cannot deliver a ZIP.

### Verified T4 follow-up results

The portable run completed all three stages. The import matched the original
rankings, source-image checksums and model pins. An assistant reviewed every
follow-up answer against the original PDF and the unchanged rubric. Independent
human review remains pending.

| Diagnostic | Verdict | Effect |
| --- | --- | --- |
| q017 reference pages | Passed | Both required facts and citations were supported. Frozen retrieval missed one required page even at rank five. Supplying the two pages resolved the case without changing retrieval. |
| q003 bounded retry | Failed | The retry fixed the citation structure and retained a correct legend reading, but introduced an incorrect level-to-bit mapping for the specific trace. |
| q011 bounded retry | Appropriately abstained | It retained the correct refusal and removed the prohibited citations. |

The oracle took 15.06 s and peaked at 5.2464 GiB allocated. Both retries were
structurally valid, took 7.29–16.44 s and peaked at 6.3339 GiB allocated. These
diagnostics do not update the original retrieval or answer scores. See the
[paired 2B and 4B measurements](vlm-candidates.md#verified-paired-development-results).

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

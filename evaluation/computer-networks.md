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

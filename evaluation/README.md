# Handwritten AVL milestone

Status: **not run**. No handwritten PDF, page ground truth, GPU or hosted VLM credentials
have been supplied. There are no benchmark scores or retrieval results in this repository.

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

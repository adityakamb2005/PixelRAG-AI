# Colab artifact export and reuse boundary

Reviewed 2026-11-01 at baseline `2eb2466`. The experiment's pinned Qwen model,
FP16 T4 profile and genuine reported LL result are unchanged. The original PDF and
all 20 CPU-rendered pages now match that evidence. No matching `index.faiss`,
`embeddings.npz` or results ZIP was found in the scoped project/private/Downloads
locations; actual cached-vector replay remains unexecuted.

## Export from the existing free session

If its `RETRIEVAL_RESULT` directory still exists, use the last **Optional private
export** cell in [the notebook](../notebooks/pixelrag_colab_t4.ipynb). Uncomment the
reviewed download block. It downloads the raw report, evaluation report and a results
ZIP. Each invocation now creates a fresh UUID export directory before archiving, so
it preserves previous exports instead of overwriting `retrieval-results.zip`.

The ZIP includes `index.faiss`, `embeddings.npz`, `retrieval.json`, `evaluation.json`,
page PNGs at `pages/page-N.png`, renderer metadata and progress. It excludes the
original PDF, source bundle, credentials and model weights by archiving only the
retrieval-result directory. It still contains private document-derived images/vectors
and must stay private. No export/download was executed against Colab during this
review; browser session access was unavailable. If the directory has expired, the
same notebook must genuinely rerun when free T4 compute is available; reports cannot
reconstruct missing vectors or the index.

Keep downloads and any extraction under ignored `.local/evaluation/` or the external
`A:\PixelRAG-AI.local\` directory. The existing import receipt destination is restricted
to the checkout's ignored `.local/evaluation/`. Do not extract arbitrary archives into
the repository source tree, overwrite existing evidence, or trust archive member paths.
Reject absolute/traversing/symlink entries and bound both compressed and expanded size
before any future automated extraction. A ZIP filename is not provenance.

## What existing verification can establish

After authorized extraction, preserve the original canonical report bytes and run:

```powershell
services/ai/.venv/Scripts/python.exe scripts/import-colab-results.py --retrieval .local/evaluation/colab/retrieval.json --evaluation .local/evaluation/colab/evaluation.json --artifacts .local/evaluation/colab/artifacts --pdf A:/PixelRAG-AI.local/evaluation/colab/advanced-trees.pdf
```

The importer binds the evaluated report to the previously verified raw bytes/PDF,
recomputes metrics without changing hits, and checks available bounded artifact hashes.
It does not deserialize external FAISS, replay search, contact Storage or publish jobs.
Hash consistency is not independent proof of execution/provenance. A mismatch fails;
never rewrite report hashes or page identities to make a different export pass.

For a later evaluation-only replay, a reviewed helper could load the hash-matched NPZ
with `allow_pickle=False`, bounded uncompressed sizes, exact `(20,2048)` page and
`(5,2048)` query shapes, finite normalized float32 vectors, and complete row mappings.
Rebuilding an exact CPU `IndexFlatIP` avoids native deserialization of an external
FAISS file; compare the measured saved queries/ranks/scores against the raw report.
This helper/replay is not implemented or claimed successful here. The five cached
query vectors cannot implement arbitrary new application questions.

## Application adoption remains a separate gate

Colab uses FP16/Python 3.13/cu130; the existing production profile uses the upstream
BF16 loader/Python 3.12/cu129. A float32 storage dtype does not erase this model-runtime
difference. The current production fingerprint does not explicitly encode every
precision/framework detail, so never relabel Colab artifacts with that fingerprint.
Compatible live query embeddings and explicit profile validation are required before
any future adoption. No production model, profile, lock, schema or contract was changed.

The supported application flow still starts with an authenticated owned PDF upload.
Its worker claims a durable job/version and invokes private `/internal/v1/indexes/build`.
Page IDs are `uuid5(document_id, "page:N")`, mapping row `N-1` to original page `N`.
Images and immutable index/manifest objects use owner/document/version-scoped private
Storage paths; the current lease alone can publish the complete manifest/pages.
Source/image/index checksums, ownership checks and tombstones must all remain intact.

There is no HTTP operation to import an experiment ZIP or set a document ready from
reports. Direct SQL/Storage cache uploads would bypass that handoff and are not added.
Fresh genuine ingestion can regenerate images/vectors from the verified original PDF
without recovering the previous export. The remaining execution gates are in the
[application runbook](application-e2e.md).

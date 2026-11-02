# First real Colab VLM evidence

Recorded 2026-11-01. The user executed Qwen3-VL-2B-Instruct on a free Tesla T4 using
the genuinely retrieved LL rank-one PNG. The downloaded `generation.json` was found
locally and imported unchanged under ignored `.local/evaluation/colab/vlm/`, in a
directory named by its SHA-256. No raw answer, private image or weights are committed.
Local consistency checks support user-confirmed execution, not remote attestation
or a second GPU run.

## Integrity and measurements

| Evidence | SHA-256 |
| --- | --- |
| Generation report | `0bba87e1769fe137ddef782752a5190da3fa668d9d7683c8790d4a7f58c65ba5` |
| Retrieval report | `517e7e0f86160c51a6424466714c657d32d6ee808b6e6e908c95cc60e5a44c55` |
| Retrieval evaluation | `3b030edcc2e357f8a59197879a2325718df29417340c5fe3fd7979e1c6e9ef25` |
| Original PDF | `a5d6149f0449036a70d0d49af63786d2314715dafcd9b1eb2d72a7dfb199689f` |
| Retrieved PNG | `703488a9bec9d615b410c5f67fa13fabadff9c3ea705d0b7372eac9cbd9df551` |
| Generation model manifest as exported (CRLF) | `6f2957d2fa7e5611be0549c0b4b199a490df2356c089a0d559feeb90605fca3d` |

The importer revalidates the report pair, canonical selected source, original PDF
bytes, PNG dimensions/hash, model revision/manifest, runtime/packages, timings, GPU
memory invariants, token/pixel limits, raw-versus-parsed answer and citation UUID.
The genuine source is row 6 / original PDF page 7, rank 1, score
0.41235312819480896. Fresh bounded CPU rendering again matched all 20 original PNG
hashes/mappings. The UUID is recomputed from the experiment PDF/page identity; it
is not an application source or authorization capability.

| Item | Recorded single-run result |
| --- | --- |
| GPU | Tesla T4; 14.5632 GiB reported total |
| VLM | Qwen/Qwen3-VL-2B-Instruct |
| Revision | `89644892e4d85e24eaac8bacfd4f463576704203` |
| Runtime | Python 3.13.16; Torch 2.11.0+cu130; torchvision 0.26.0+cu130; CUDA 13.0 |
| Precision / attention | FP16 / SDPA |
| Model load | 8.036826 seconds |
| Generation, including preprocessing/transfers/guards | 11.051244 seconds |
| Input / generated tokens | 1,194 / 143; EOS reached, 512-token cap |
| Processed image | Grid `[1, 76, 52]`; 1,011,712 pixels; original full page supplied |
| Peak allocated / reserved GPU memory | 4.403 / 4.4355 GiB |
| Output contract | Valid structured answer with the supplied experimental citation UUID |

These are cold single-run wall measurements, not warmed throughput guarantees. The
report records 11 snapshot files verified in Colab; generation weights were not
downloaded/rehashed locally. The importer checks exact LF/CRLF representations of
the reviewed manifest, preserving the historical hash across Git newline conversion.
The [embedding/retrieval experiment](colab-results.md) and its pinned model are unchanged.

## Assistant visual review; independent human review pending

The source image was compared with the genuine explanation. This is an assistant
review, not a completed independent human grounding assessment.

- The LL diagram shows **30 → 20 → 10** down the left edges, followed by a **single
  right rotation**: 20 becomes root, with left child 10 and right child 30.
- The answer's general child-promotion rule is consistent with that correction.
  It omits all three labels, the explicit right-rotation direction and those visible
  before/after links. Its LL-trigger wording is ambiguous about the affected ancestor
  and the two left edges. This is an incomplete diagram explanation.
- Other rotation figures share the page. The answer does not demonstrate isolation
  of the requested figure. No clear contradictory before/after claim was found,
  but generic correctness plus a valid citation does not prove detailed grounding.
  No nonempty transferred subtree is established by this LL sketch.
- The citation maps to the supplied image/original PDF page, not a signed URL,
  persisted application citation or verified viewer click. Use original PDF numbering,
  not handwritten labels, for navigation.

The raw `answer_status="grounded"` remains the model's claim. The raw
`human_grounding_review="pending"` is unchanged. A separate private
`assistant-visual-review.json` binds observations to report/PDF/PNG hashes and does
not rewrite the answer. Other four retrieval queries remain independently unlabelled
and have no evaluated VLM answers.

## Prompt and hosted-interface preparation

The exact original prompt is preserved as `SYSTEM_PROMPT_V1`. This first report did
not record a prompt hash; attribution to `451338c`/v1 is explicitly inferred from
the prepared code, not asserted as an independently recorded run field.

The new `visual-grounding-v2` prompt asks for readable identifiers, before/after
links, rotation direction, relevant-figure isolation and uncertainty/abstention for
unreadable evidence. It includes no expected node values or LL answer. New reports
record prompt version/SHA-256. The separately downloaded v2 report below records a
real run and an observed factual failure. The first report is never relabelled as v2.

The production adapter remains authenticated HTTPS OpenAI-compatible chat completions
with image data URLs, bounded history and structured JSON output. It can request
`VLM_MODEL=Qwen/Qwen3-VL-2B-Instruct` from a genuinely compatible endpoint; offline
protocol fixtures exercise this name without sending private documents. The endpoint
must actually pin the reviewed revision, support all allowed source images/JSON mode,
and satisfy existing privacy, authentication, timeout, proxy and redirect requirements.
A model name does not prove its deployed revision. Native Colab execution does not
verify hosted HTTP templates or JSON mode. No free hosted endpoint was established.

Parsing rejects duplicate JSON keys, nonstandard constants and whitespace-only output.
Citation regressions reject experiment IDs absent from the live source allowlist while
accepting legitimate live UUIDv5 IDs. Owner/document/version/page checks remain the
authority for persistence and signing; UUID format/version alone grants nothing.

## Repeat verification and next milestone

```powershell
services/ai/.venv/Scripts/python.exe scripts/import-colab-generation.py --generation C:/Users/adity/Downloads/generation.json
services/ai/.venv/Scripts/python.exe -m pytest services/ai/tests/test_colab_generation.py -q
```

Supply each actual downloaded report path. Imports preserve bytes and reject
conflicting evidence/public destinations. They never run inference, upload content
or publish database state. See the [interactive runbook](../docs/free-vlm-experiment.md)
to repeat the same image/query with the versioned prompt and keep each result separate.

Next evidence milestone: execute the controlled v3 full-page experiments below,
then review their actual visible relationships independently. No improvement is assumed. The production milestone is still authenticated PDF
upload → durable worker → compatible live Qwen visual retrieval → authorized hosted
VLM → persisted answer → correct clickable original-PDF citation. Production GPU
service, provider entitlement/privacy, hosted inference and real navigation remain
external gates. Architecture, embedding pin, production locks and deployment are unchanged.


## Second genuine run: v2 factual grounding failure

The separate downloaded report `generation (1).json` has SHA-256
`8a56e3cd1ef1766e422d1c064ed8207cf3347d13c1f5de5b791ad9905a404447`.
Its recorded prompt is `visual-grounding-v2`, SHA-256
`0b9bd0c613658154573e77e0d38d95a99d2c992fb384f635e03f7443ecc4c88d`.
The model revision, original PDF hash, selected PNG hash and original page-7/rank-1
mapping match the evidence above. Raw output stays in ignored private evidence storage.

| Item | Recorded v2 single-run result |
| --- | --- |
| Model load / generation | 7.477759 s / 17.539964 s |
| Input / generated tokens | 1,323 / 278; EOS reached |
| Full-page processed image | Grid `[1, 76, 52]`; 1,011,712 pixels; 1 MP cap |
| Peak allocated / reserved GPU memory | 4.4686 / 4.5098 GiB |
| Output contract | Valid JSON and permitted experiment citation |
| Semantic outcome | **Failed assistant visual review; independent human review pending** |

The model called the LL operation a left rotation and described incorrect root/child
relationships. Those assertions contradict the upper LL figure's visible before/after
structure summarized in the first assistant review. The report's `grounded` status is
therefore a model assertion, not a verified outcome. Do not score this answer as correct
because its JSON, EOS or citation checks passed. Preserve the report unchanged.

The page contains several different rotation figures. Figure conflation and loss of
small handwritten detail after downsampling are plausible explanations, not measured
causes. A prompt change alone did not establish better accuracy. The root error and
operation direction need independent visual assessment against the actual supplied image.

## Prepared controlled v3 experiments; no GPU results yet

Security follow-up from `1f8d1df`: fresh runs use the separately identified
33-package dependency profile; genuine V1/V2 reports are verified against the
byte-exact archived 31-package lock. Their bytes, measurements and factual failure
are unchanged. V3 reports record the new lock hash. Crop reports additionally bind
RGB pixels and Pillow/zlib encoder identity to the exact input PNG and original-page
bounds, because the Pillow security update can change PNG encoding without changing
pixels. See [dependency provenance](../notebooks/deps/README.md) and
[remaining GPU advisories](../docs/runtime-security.md). No new inference is recorded.

`visual-grounding-v3` preserves v1/v2 prompt history and asks for figure selection and
visible root/left/right links before interpreting an operation, consistency between
those claims, and explicit uncertainty. No answer labels, expected node values or fixed
rotation direction are supplied. Its SHA-256 is
`c671c58e0a51847f1996a3abf022de8992327a5d301c3af35576dded9a988b7e`.

The notebook prepares three separately identified, isolated development variants:

- `full-page-1mp-v3`: same image-pixel/output limits as v2, isolating the prompt change.
- `full-page-2mp-v3`: same model, source, query, prompt and 512-token output budget,
  with a 2 MP image cap to test resolution separately. It retains the full page.
- `manual-crop-1mp-v3`: optional explicit original-page normalized region chosen by
  the experiment operator. It records original PNG/page/hash, normalized and exact
  floor/ceil pixel bounds, derived PNG hash/dimensions and manual-selection provenance.
  This is not automatic tile retrieval, an unbiased retrieval result or production logic.

Each subprocess exits before the next load; free Colab resource restrictions remain.
The pinned embedding/generation models and production dependencies are unchanged.
No v3, 2 MP or crop inference has been executed by this sprint. A higher resolution or
selected region is not evidence of better grounding until actual results are reviewed.
Use the [grounding review record](grounding-review.md); automated parsing never establishes
image truth or authenticates an annotator's identity.

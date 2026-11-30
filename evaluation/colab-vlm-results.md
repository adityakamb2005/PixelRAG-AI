# Colab VLM evidence and grounding review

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

The production milestone is still authenticated PDF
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

## V3 experiment design

Security follow-up from `1f8d1df`: fresh runs use the separately identified
33-package dependency profile; genuine V1/V2 reports are verified against the
byte-exact archived 31-package lock. Their bytes, measurements and factual failure
are unchanged. V3 reports record the new lock hash. Crop reports additionally bind
RGB pixels and Pillow/zlib encoder identity to the exact input PNG and original-page
bounds, because the Pillow security update can change PNG encoding without changing
pixels. See [dependency provenance](../notebooks/deps/README.md) and
[remaining GPU advisories](../docs/runtime-security.md). The completed V3 run used the
separate CUDA 13 candidate with Transformers 5.10.1.

`visual-grounding-v3` preserves v1/v2 prompt history and asks for figure selection and
visible root/left/right links before interpreting an operation, consistency between
those claims, and explicit uncertainty. No answer labels, expected node values or fixed
rotation direction are supplied. Its SHA-256 is
`c671c58e0a51847f1996a3abf022de8992327a5d301c3af35576dded9a988b7e`.

The notebook prepares three separately identified, isolated development variants:

- `full-page-1mp-v3`: same image-pixel/output limits as v2. The new dependency
  profile means a V2-to-V3 comparison cannot isolate the prompt change.
- `full-page-2mp-v3`: same model, source, query, prompt and 512-token output budget,
  with a 2 MP image cap to test resolution separately. It retains the full page.
- `manual-crop-1mp-v3`: optional explicit original-page normalized region chosen by
  the experiment operator. It records original PNG/page/hash, normalized and exact
  floor/ceil pixel bounds, derived PNG hash/dimensions and manual-selection provenance.
  This is not automatic tile retrieval, an unbiased retrieval result or production logic.

Each subprocess exits before the next load; free Colab resource restrictions remain.
The pinned embedding/generation models and production dependencies are unchanged.
## Completed full-page V3 runs

The original results ZIP was copied unchanged to ignored
`.local/evaluation/colab/complete-gpu/`. SHA-256
`0c45483db5ffff9a92fcc628c015be219c2b83e936d83630a179d197c54dc047`.
The recovery receipt reports that all 11 generation snapshot files were reused
and verified. The prior FP16 page/query smoke report and vectors matched byte for
byte. Both generation reports were imported against the same original PDF and
retrieved PNG. The locally produced verification receipts matched the Colab
receipts. Import verifies provenance and output structure.

| Variant | Generation report SHA-256 | Processed pixels | Load / generation (s) | Input / generated tokens | Peak allocated / reserved (GiB) |
| --- | --- | ---: | ---: | ---: | ---: |
| V1 full page | `0bba87e1769fe137ddef782752a5190da3fa668d9d7683c8790d4a7f58c65ba5` | 1,011,712 | 8.037 / 11.051 | 1,194 / 143 | 4.4030 / 4.4355 |
| V2 full page | `8a56e3cd1ef1766e422d1c064ed8207cf3347d13c1f5de5b791ad9905a404447` | 1,011,712 | 7.478 / 17.540 | 1,323 / 278 | 4.4686 / 4.5098 |
| V3 1 MP full page | `4fd750ba95ae5f1fbf5a15770a68c0a5db88850f602666ed62dbbe33a30e0c80` | 1,011,712 | 9.734 / 13.332 | 1,389 / 142 | 4.5132 / 4.5410 |
| V3 2 MP full page | `d132df79c82129bd69b711074c7dab24dcc31505cdfe5b2d0c563cff5dc8d982` | 2,062,336 | 8.180 / 15.634 | 2,415 / 181 | 5.2671 / 5.3867 |
| V3 manual crop | `939e4b346d20ecc96fa42d453e238b9dd10b680f2d00a989ae9bcb8170520a97` | 606,208 | 10.744 / 13.799 | 1,042 / 188 | 4.3191 / 4.3652 |

The crop archive was preserved with SHA-256
`fee3f76f81f3c4d6b651696414047d566911bf7370c30eefcadfa567582d0ef5`.
Its run receipt links to the completed full-page archive. The exact PNG bytes
were reproduced on Linux and checked against the report. The importer also
checked decoded RGB pixels against the independently derived original-page crop.

### Independent visual comparison of the supplied answers

The assistant inspected the verified original page and separately compared each
unchanged answer with the requested diagram. The independent human review gate
remains open. The table records the types of errors. Specific observations and
raw outputs stay in ignored storage and are bound to the report, PDF and PNG hashes.

| Variant | Direction and relationships | Omissions or unsupported claims | Verdict |
| --- | --- | --- | --- |
| V1 | Generally correct promotion rule. No explicit operation direction or complete before/after links. | No visible identifiers or reliable selection of the requested figure. No definite invented diagram link. | **Incomplete** |
| V2 | Reverses rotation direction and misidentifies the old root and child links. | Omits a required node and attributes unsupported links to the diagram. | **Failed** |
| V3 1 MP | Generally correct promotion rule. No explicit operation direction, pivot or before/after links. | Omits all visible identifiers and gives no figure-specific evidence. No definite invented diagram link. | **Incomplete** |
| V3 2 MP | Correct final tree. Misstates a link in the starting tree and omits the explicit rotation direction and pivot. | Gives conflicting promotion rules, including replacement via a right grandchild. The groundable final tree cannot repair the false starting claim. | **Failed** |
| V3 manual crop | Correct visible labels and both trees. Explicitly calls the operation a left rotation although the caption and links show a right rotation. | No invented node or nonempty subtree transfer. The wrong direction contradicts the correctly described links. | **Failed** |

All five answers claimed `grounded` and returned the single allowed experimental
citation for original PDF page 7. That verifies source identity and citation
shape. The answers themselves remain incomplete or incorrect, and application
ownership, signing and navigation remain unverified. No answer explicitly claimed
a nonempty subtree transfer shown in the figure. Each review was validated with
the [grounding record rubric](grounding-review.md).

Both V3 variants used the same pinned model, GPU, profile, query and prompt. At
2 MP the answer captured the final links but added a wrong starting link and
unsupported mechanics. Generation took 2.302 s longer and used 0.754 GiB more
peak allocated memory than 1 MP in this pair. These are single-run measurements.
V1 and V2 used an older runtime, so the measurements cannot isolate the effect of
prompt revisions across generations.

### Crop outcome and next controlled experiment

The crop isolated the intended figure and recovered both trees exactly. The
direction error persisted, so isolating the figure did not resolve grounding.
Compared with 1 MP full-page V3, the crop used 0.1941 GiB less peak allocated
memory and took 0.466 s longer to generate in these single runs.

Keep the crop, model, query, dependency lock and budgets fixed for the next
experiment. Ask the model to transcribe each tree separately as explicit root
and labelled left/right child links and to state the direction. Check whether
the proposed rotation actually transforms that reported before tree into the
reported after tree. Preserve disagreements and validate the transcription
against the image independently. A formula can detect a contradiction in
transcribed links and direction. It cannot prove the links match the diagram.
The [structured observation runbook](../docs/free-vlm-experiment.md#run-the-structured-tree-observation)
reuses the existing free Colab runtime.

### V4 structured observation failure

The V4 run stopped at generation validation after reaching EOS with 203
generated tokens at the same 606,208 processed pixels as the V3 crop. Model
load took 7.685 s and generation 15.662 s. CRC, archive hash, baseline link
and crop provenance were checked. The private archive SHA-256 is
`e03597e9fcc4ce27882106b1961c13168bbb30cad0c6ee7b203a2cd23812f6cd`.
The unmodified failure report SHA-256 is
`4156127e75b0d44e41abf3f9d26f85e060a0f599ae739e4715c0490fa6dffbcd`.

- The Markdown fence caused the first rejection, so the strict bare-JSON parser never
  reached the schema or topology checks.
- Diagnostic inspection of the enclosed object found two more schema failures,
  an abstention with a citation and non-null observation, and nested tree
  objects in place of flat node tables. The original bytes were kept.
- The reported node labels and visible links
  represented both tree states, but the caption and direction were wrong.
  The nominated pivot was the promoted node. Those observations conflict with
  the rotation implied by the reported links. This was a manual diagnostic
  review, since the malformed output did not reach the topology checker.

The V5 recovery retains the same source/crop and model. It tests whether a
clearer output format and at most one format-only retry yield analyzable evidence.
It does not use a retry to pick a better logical or visual answer. No V5 GPU
run or independent human grounding pass has been recorded.

# Free T4 generation model comparison

The verified Qwen3-VL-2B-Instruct baseline produced six fully grounded answers
across 20 answerable cases. Thirteen non-passing cases had all annotated evidence
in the top three. The first model comparison uses the pinned Qwen3-VL-4B-Instruct
with the same ranked images, order, 1 MP cap, V3 prompt, greedy decoding, and
512-token budget. The embedding model and indexes are reused. Compare all 11
development cases, including the unanswerable control. Keep the reference-page
diagnostic and contract retry separate. See the [baseline](computer-networks.md).

## Candidate selection

| Candidate | License and memory evidence | Integration and comparison |
| --- | --- | --- |
| Qwen3-VL-4B-Instruct | Apache-2.0. The reviewed runtime snapshot is 8.89 GB (8.28 GiB) on disk. FP16 weights, vision activations, the KV cache, and the CUDA allocator all contribute to GPU use. | First choice. It reuses the same native Transformers class, processor and image budgets. The Qwen technical report evaluates this family on document QA, visual text, charts, and multi-image reasoning. [Official files](https://huggingface.co/Qwen/Qwen3-VL-4B-Instruct/tree/ebb281ec70b05090aa6165b016eac8ec08e71b17) · [Technical report](https://arxiv.org/html/2511.21631v2) |
| Qwen3.5-4B | Apache-2.0. The official snapshot is 9.34 GB (8.70 GiB) on disk. | Second candidate. The publisher reports 86.2 on OmniDocBench 1.5 and 54.2 on MMLongBench-Doc. It has a different decoder and uses thinking by default. A comparable direct-answer run needs an explicit non-thinking template, compatible native kernels, and the same input and output caps. The reference kernels can be slower and use more memory. [Model card](https://huggingface.co/Qwen/Qwen3.5-4B) · [Transformers runtime](https://huggingface.co/docs/transformers/en/model_doc/qwen3_5) |
| Qwen3-VL-8B-Instruct | Apache-2.0. The checkpoint is about 17.5 GB before runtime overhead. | Full 16-bit weights exceed the available T4 memory. A separate four-bit run would add a quantization variable and require a pinned Turing-compatible kernel and security review. [Official files](https://huggingface.co/Qwen/Qwen3-VL-8B-Instruct/tree/main) · [Transformers quantization](https://huggingface.co/docs/transformers/quantization/bitsandbytes) |
| Gemma 4 E4B-it | Apache-2.0. Google estimates 17.9 GB to load the BF16 model and 4.5 GB in Q4_0, before context overhead. | A different vision processor and quantized runtime would make this a useful later comparison. Verify that the exact quantized payload and kernel support Turing and multimodal input before sending private evidence. [Model card](https://huggingface.co/google/gemma-4-E4B-it) · [Memory estimates](https://gemma.ai/models/gemma-4/#gemma-4-inference-memory-requirements) |

The T4 supports FP16 tensor-core inference. The 4B trial uses a 13.5 GiB
free-GPU entry check, batch size one and a separate process. It completed the
three-image workload on a T4 with 14.56 GiB total.
[NVIDIA T4 specifications](https://www.nvidia.com/en-gb/data-center/tesla-t4/)

## Execute and score the paired run

1. Finish the pinned 2B follow-ups first. From the original bundle directory,
   verified baseline and rubric, run `scripts/prepare-document-contract-retry.py`
   with its usual four paths, `--candidate-4b`, and
   `--workspace <original-workspace-name>`. Keep the generated cell private.
2. Paste `run-document-candidate-4b.py` into the same connected Colab T4 notebook.
   It verifies the original checkpoint, reuses the locked dependencies, and
   downloads only the 12 allowlisted files at the exact pinned 4B revision if
   needed. All model loads use verified safetensors, native code and local files.
   The download destination is a separate Colab cache. The generation processes
   have no hosted API calls, tool configuration or model-supplied remote code.
3. Verify the downloaded archive using `scripts/verify-document-evaluation.py`
   with `--candidate-baseline <verified-baseline-directory>`. The verifier checks
   dataset, model manifest, prompt, case selection, image hashes, token input
   counts, image grids and selected citations. Score both models on the same
   development cases under the original
   rubric. Record complete grounded passes, incorrect or omitted facts, unsupported
   claims, citation support, the abstention control, median/p95 wall time, and
   peak allocated and reserved GPU memory. Do independent review before moving
   any winning changes to a fresh held-out set.

This benchmark picks an experimental candidate. The application still requires
its own authenticated acceptance run and compatible private production runtime.

## Verified paired development results

The archived portable run used Qwen3-VL-4B-Instruct at
`ebb281ec70b05090aa6165b016eac8ec08e71b17`. Its 11 development inputs match the
2B baseline in question, ordered image bytes, input tokens, image grids, prompt
and decoding settings. Both runs used a T4, FP16, Python 3.13.16, Torch
2.13.0+cu130, torchvision 0.28.0+cu130 and CUDA 13.0. This is candidate-profile
evidence. Native Python 3.12 and the target GPU container still need validation.

| Measure | 2B baseline | 4B candidate |
| --- | ---: | ---: |
| Complete, factually correct and fully grounded answers | 1/10 | 5/10 |
| Citations that substantiate the answer | 3/10 | 6/10 |
| All annotated page groups cited | 9/10 | 10/10 |
| Annotated pages among citations on answerable cases | 10/17 | 11/15 |
| Appropriate abstention | 0/1 | 1/1 |
| Structural compliance | 9/11 | 11/11 |
| Unsupported claims (affected cases) | 8 (6) | 6 (4) |
| Generation wall time, median / max | 16.19 / 23.35 s | 23.79 / 38.20 s |
| Model load wall time | 7.61 s | 40.12 s |
| Peak allocated / reserved GPU memory | 6.2770 / 7.7598 GiB | 12.4448 / 14.2852 GiB |

The 4B candidate gained four grounded passes, retained the existing pass and
fixed the abstention. It correctly read the tested table entries, a named
intermediate signal, and the paired transmission diagrams. Both sizes
misread multiple waveform relationships and omitted a required link in a
diagram. One 4B sampling answer regressed from incomplete to failed because it
added an incorrect figure attribution and left the within-pulse behavior
ambiguous. The case-level answers, ratings and PDF remain in the ignored review
directory. The review was performed by an assistant and awaits independent human
confirmation.

Advance 4B to the frozen held-out comparison. The 50% answerable development pass
rate and the narrow GPU margin are insufficient for production selection.

## Held-out run

Prepare the private one-upload notebook with the verified original PDF using
`scripts/prepare-document-contract-retry.py --candidate-4b --held-out --portable-pdf
<original.pdf>` and the same `--bundle`, `--baseline`, `--prepared` and
`--destination` paths as the development comparison. Use a new ignored
destination. Passing the original `--workspace` is optional. Open
`pixelrag_document_candidate_held_out.ipynb` privately in free Colab with a T4 and
run its code cell. If prompted, select `pixelrag-document-held-out-input.zip`.

Cache selection checks the installed candidate package names and exact versions
in the isolated target directory and the cached upstream Git revision before
reusing them. A stale or incomplete target is left in place, and a fresh
install uses a new workspace. The locked CUDA preflight still runs before
model loading. Local rehearsal passed the fresh, cached and interrupted cases.

The prepared private notebook and input ZIP under
`.local/colab/computer-networks/held-out-4b-cache-checked/` retain the baseline
lock and frozen inputs. Keep this bundle as historical evidence. The
[replacement locks](../docs/pixelrag-verification.md#resolution-of-the-replacement-dependency-sets)
still fail the Pillow audit. Once a fixed stable Pillow wheel is published,
regenerate `services/ai/candidates/cu130-py313-requalification.lock`, verify its
Linux wheel hashes, and update its SHA-256 under `REQUALIFIED_DEPENDENCY_PROFILE`
in `notebooks/colab_t4.py`. Use the reviewed and committed lock and source to
prepare a fresh private bundle from the already verified held-out archive.
The preparation verifies the archived images against the original rankings,
so this path needs no PDF rerendering or embedding run. Run from the repository root.

```powershell
. .\scripts\dev-environment.ps1
$python = 'services/ai/.venv/Scripts/python.exe'
$prepared = '.local/evaluation/computer-networks/prepared-v2'
$baseline = '.local/evaluation/computer-networks/suo399ct'
$releaseBundle = '.local/colab/computer-networks/held-out-4b-release'
& $python scripts/prepare-document-contract-retry.py `
  --bundle .local/colab/computer-networks/baseline-v1 `
  --baseline $baseline --prepared $prepared --destination $releaseBundle `
  --frozen-held-out .local/colab/computer-networks/held-out-4b-cache-checked `
  --candidate-4b --held-out --requalified-pair
```

If the private archive is unavailable, replace `--frozen-held-out` and its path
with `--portable-pdf` and the permitted original Computer Networks PDF path.
Preparation requires an official stable CPython 3.13 Linux wheel whose hash
matches the selected lock and a clean advisory audit of that lock. Open
`pixelrag_document_candidate_held_out.ipynb` from the new directory in private
Colab, connect a free T4 and run the code cell. Upload only its matching
`pixelrag-document-held-out-input.zip`. The notebook checks the locked CUDA FP16
runtime and runs the 2B and 4B models sequentially on the frozen evidence. Keep
the original 2B result and score separately. Download the paired results ZIP
to an ignored directory and set `$resultsZip` to its path.

```powershell
& $python scripts/verify-document-evaluation.py --archive $resultsZip `
  --prepared $prepared --bundle-receipt "$releaseBundle/verification.json" `
  --requalified-held-out-baseline $baseline `
  --destination .local/evaluation/computer-networks/held-out-4b-release
```

A complete paired import reports `paired_inputs_verified: true`. The importer
checks both model pins, lock identity, the source order and hashes, and the
processed input tokens and image grids. A stopped model run retains its private
receipt and any partial reports. Independent grading remains a separate step.
Complete each model's generated `review-annotations.private.json` using the
frozen rubric before comparing the outcomes. Summarize each completed review
with `evaluation/document_answer_review.py --answers <answers.json> --references
<references.private.json> --review <review-annotations.private.json>
--destination <new-ignored-review-summary.json>`.

The study uses all 11 preregistered held-out cases and exactly the original top
three page images for each. It sends no expected answers, rubric criteria, 2B
outputs, oracle pages or retry prompt to generation. The original baseline is the
2B comparator. Report the full split, plus a sensitivity result excluding q017
because its reference-page diagnostic was already reviewed. The q017 oracle
answer cannot substitute for either paired answer.

For an older single-model held-out archive, import using
`scripts/verify-document-evaluation.py --held-out-candidate-baseline
<verified-baseline-directory>` with `--bundle-receipt` set to the new private
`verification.json`. The verifier binds the run to the frozen rubric, archive,
rankings, split, candidate and per-case input processing. A stopped archive is
preserved without producing a semantic score. Use the same rubric, citation
checks and paired measures as in development. Review the results independently
before revisiting model, prompt or evidence selection.

## Staged claim review experiment

The optional `VLM_VERIFY_CLAIMS=true` mode sends a grounded draft and only its
cited images to a second completion. The same bounded conversation history is
available to resolve follow-up references. Support must come from the cited
images. The reviewer must quote the complete draft
in order and extract visible supporting observations for each segment. The adapter
checks quoted coverage, preserving word boundaries while allowing line wrapping,
and verifies source IDs and citation coverage. It abstains when the
review finds a contradiction, uncertainty, missing cited support or an unanswered
question. The same configured deadline covers both requests.

Compare this option on development cases after the frozen held-out model comparison.
Use the same question, retrieved pages, model and provider settings for each pair.
Use both short factual cases and the observed waveform and multi-page failures.
Freeze binary grounding and abstention verdicts before unblinding the on/off
condition. Count transitions between fully grounded, unsupported and abstained,
including false approvals and false abstentions. Record structural failures,
latency and provider request counts. The observed development accuracy and the
possibility of trading bad answers for excessive abstention warrant this
separate experiment. Require fewer unsupported answers without a loss of fully
grounded answers under the same deadline and approved quota before considering
enablement. Independent inspection of the source is required for accuracy
scoring. Preserve the original 2B and 4B scores and leave the default off.

## Waveform observation diagnostic

The q003 retry read the legend correctly and inverted part of the trace when
assigning bits. Freeze the original top-three images and prompts for both model
sizes. Run a separate diagnostic on q003 and any other development examples
with a visible legend that defines each bit by its two half-cell levels. Use
ordinary constant-level or midpoint-transition traces where that rule applies.
Leave differential and history-dependent traces, including the differential part
of q004, in the original evaluation.

1. Give the pinned model the same ordered retrieved images and their citation
   IDs. Ask it to transcribe one trace and the legend printed with that trace.
   The observation is a JSON object with the cited page's `citation_id`,
   `boundaries_visible` (boolean), `legend` (object with keys `"0"` and `"1"`, or
   null if unreadable), and `cells` (left-to-right list of pairs). Each legend
   or trace pair lists the first-half and second-half levels. The vocabulary is
   `high`, `low`, `zero`, and `unreadable` for the trace. Supply no expected
   bit string, reference answers or assumed signal convention. Save the raw
   observation privately. Repeat with the other model on the same inputs.
2. On A:, use the [verified candidate import](#execute-and-score-the-paired-run)
   to constrain the diagnostic to the development split and the original
   retrieved sources. Decode each observation separately using that same case:

   ```powershell
   . .\scripts\dev-environment.ps1
   services/ai/.venv/Scripts/python.exe evaluation/waveform_observation.py --case q003 --candidate .local/evaluation/computer-networks/followups-a64hljts/candidate_4b/answers.json --references .local/evaluation/computer-networks/prepared-v2/references.private.json --observation .local/evaluation/waveform-observation.private.json --destination .local/evaluation/waveform-decode.private.json
   ```

3. Independently assess the cited legend, visible cell boundaries and every
   transcribed pair before looking at the decoder's result. Report separately
   whether the model transcribed the trace accurately, whether decoding
   abstained, and whether the decoded bits matched the figure. Count incorrect
   transcriptions that decode successfully. The decoder checks that a proposed
   trace is compatible with its proposed legend. Visual correctness and full
   answer completeness require independent review. Retain the original 2B/4B
   answers and scores alongside this narrower diagnostic.

The evaluation-only decoder has no model or network calls. It abstains on an
unreadable, off-legend or unaligned trace and rejects a foreign citation or a
mixed held-out export. CPU fixtures verify those controls and both legend
orientations. Genuine visual accuracy for this diagnostic remains unmeasured.

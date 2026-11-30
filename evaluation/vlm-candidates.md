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

The T4 supports FP16 tensor-core inference. Prior Colab evidence had about
14.56 GiB available. The 4B trial uses a provisional 13.5 GiB free-GPU gate,
batch size one and a separate process. This is a conservative entry check. T4 fit,
latency and accuracy still require measurement on the three-image workload.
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

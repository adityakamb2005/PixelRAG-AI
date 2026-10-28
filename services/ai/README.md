# PixelRAG AI service boundary

Owner: PixelRAG Engineer. Day 1 contains integration specifications only; no runnable retrieval service is claimed.

Use the official source-pinned PixelRAG pipeline with `Qwen/Qwen3-VL-Embedding-2B`, real rendered page images and FAISS. See [verified source details](../../docs/pixelrag-verification.md), [architecture](../../docs/architecture.md), and the canonical [OpenAPI contract](../../contracts/openapi.yaml).

The application API/worker owns authentication, storage authorization, durable jobs, document lifecycle and persistence. This private service owns rendering, embeddings, immutable per-document indexes, visual retrieval and hosted vision-language generation. It must not accept browser-selected filesystem paths or mint storage URLs. Only the API/worker may call it with internal service authentication.

Implement the canonical internal contract, retaining upstream search behind an adapter. Return source identities that the API can check against its own pages; never expose upstream numeric article IDs, local file paths, raw model vectors or logs in public responses. Every successful index needs a complete source/page manifest, matching model revision and positive finite vector coverage. Failed/partial indexing is a failed job.

The example [PixelRAG config](pixelrag.example.yaml) is for one private single-PDF GPU evaluation. Replace paths in a fresh sandbox; do not use filenames supplied by a user as executable arguments or output-directory identifiers. The full upstream renderer uses its current default 200 DPI for PDFs; other ingest keys are not promised to be forwarded.

Required tests when implemented: real rendering/page mapping; embedding finiteness/dimension/normalization; index version round trip; retrieval recall on handwritten AVL diagrams; inaccessible cross-owner indexes; timeout/partial-output cleanup; unsupported-answer behavior; invented-citation rejection. Hardware/provider tests must be explicit and report skips separately from passes.

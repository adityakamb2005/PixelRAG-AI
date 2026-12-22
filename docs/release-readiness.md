# Release readiness review

The acceptance requirements come from the Day 1 foundation (`bf3b2b6`), the
[architecture](architecture.md), the [frontend](tasks/01-frontend.md),
[AI](tasks/02-ai.md), [API](tasks/03-backend.md) and [QA](tasks/04-devops-qa.md) assignments,
and the [testing strategy](integration-testing.md). The latest
[sprint checkpoint](sprint-2026-11-29.md) records engineering evidence and supersedes
earlier runbook status notes. Release requires the deployed acceptance checks below.

## Implementation and evidence

**Implemented and verified** means the named requirement ran at the evidence boundary
in its row. **Implemented but awaiting external validation** means the code or
procedure is ready for its target check. **Incomplete** identifies an outstanding
implementation or release control. **Externally blocked** names a prerequisite that
requires external access, a publishable dependency, or independent human review.

| Blueprint requirement | Status | Evidence or remaining work |
| --- | --- | --- |
| One OpenAPI contract, generated frontend client, private API operations on a separate listener | Implemented and verified | Contract lint and parity checks, generated TypeScript compilation, and absence of private routes on the public API. [Test strategy](integration-testing.md#test-layers-when-services-are-implemented) |
| Auth forms, verification and recovery handling, session refresh, logout and private cache clearing | Implemented and verified | Frontend auth and session transport tests exercise the implementation. Real Supabase sign-in returned JWTs accepted by the API. [Live evidence](implementation-status.md#live-verification) |
| Production web callback, email confirmation, recovery and expired session behavior | Implemented but awaiting external validation | Exercise with a disposable account and the final HTTPS web origin and redirect configuration. [Deployment procedure](deployment.md#configure-live-auth-and-start-local-integration) |
| JWT signature, algorithm, issuer, audience and expiry, owner-derived requests and RLS read defense | Implemented and verified | Reject forged JWTs and unauthorized operations. Prior live checks used two real temporary accounts and private Storage fixtures. [Live evidence](implementation-status.md#live-verification) |
| Owner-only access to real ready documents, conversation citations, signed expiry and direct Storage denial in the target release | Implemented but awaiting external validation | Use two independent real sessions and an actual indexed PDF. Confirm signed access expires within five minutes and fresh authorization fails after tombstoning. [Application procedure](application-e2e.md) |
| PDF upload limits and signatures, private owner-prefixed Storage, idempotency and atomic job creation | Implemented and verified | SQL/API integration covers reservation, duplicate and rollback behavior. The exact Advanced Trees PDF was rendered and exercised through a CPU upload/retry probe with Storage and Auth fixtures. [Runtime tests](../tests/integration/README.md) |
| Durable queue, retry/backoff, heartbeat, expired lease recovery, stale publication rejection and deletion races | Implemented and verified | Separate disposable native PostgreSQL sessions exercise races and compare-and-set behavior. Isolated runtime checks cover worker and private AI restart. [Checkpoint](sprint-2026-11-29.md) |
| Bounded page rendering and stable one-based page IDs, immutable manifests, vector checks and per-document FAISS | Implemented and verified | CPU tests exercise corruption and resource limits, authorization, checksum gates and FAISS reload. The permitted 20-page PDF matched the preserved Colab renders. [AI verification](pixelrag-verification.md) |
| Real pinned Qwen image/query embeddings, provenance and real handwritten AVL retrieval | Implemented and verified | The isolated T4 experiment indexed all 20 pages and retrieved LL page 7 at rank 1 with score 0.412353. This row covers the single canonical labelled LL query in Colab. [Retrieval evidence](../evaluation/colab-results.md) |
| Fixed document scope, persisted synchronous turns, deadlines, idempotent retries and crash recovery | Implemented and verified | API and isolated SQL suites cover scoped retrieval, pending/failed turns and replay. [Runtime and concurrency tests](../tests/integration/README.md) |
| Pass only retrieved images to the VLM, constrain citations and support abstention | Implemented and verified | CPU boundary tests cover images, citation allowlists, timeouts and insufficient evidence. Genuine isolated VLM trials produced structured outputs with mixed semantic accuracy. [Generation evidence](../evaluation/colab-vlm-results.md) |
| Reliably grounded AVL explanation and independent assessment | Externally blocked | Genuine isolated tests still contain factual errors or omissions. Independent human review and a genuine application answer from its retrieved images are required. [AVL rubric](../evaluation/README.md) |
| Responsive document library, upload polling, chat recovery, persisted preferences and accessible original-page viewer | Implemented and verified | Unit and Chromium fixture checks cover citation focus and URL refresh. Narrow PDF controls meet the tested 44px size, and the page number input meets text and contrast thresholds in both themes. [Checkpoint](sprint-2026-11-29.md#release-gate-checkpoint) |
| Final composed accessibility and live citation navigation | Implemented but awaiting external validation | Verify keyboard and focus, narrow layouts, 200% zoom and contrast on the release build with a real answer and signed-source refresh. [Frontend acceptance](design-system.md#frontend-acceptance-gate) |
| Authorize then sign originals/pages, preserve historical citation versions, revoke new access on deletion | Implemented and verified | Authorization, exact Storage object signing, document tombstone and history tests passed. Isolated integration persisted a page-two citation after restarting the AI process. [Checkpoint](sprint-2026-11-29.md#december-22-application-and-release-checkpoint) |
| Reconcile abandoned uploads, prune unreferenced index versions and drain/retire frozen accounts | Implemented and verified | Isolated database and Storage tests cover lock, ownership and reference protection. Operator procedures retain a write freeze, reconcile late writes and handle provider identity separately. [Cleanup procedures](operations.md#inspect-unmatched-storage-objects) |
| Reproducible web/API/AI builds and split CPU, security, GPU and provider checks | Implemented and verified | Foundation, Linux API/AI/web and CPU image checks passed at the prior checkpoint. CI now audits the incumbent and replacement GPU locks separately from the two historical CUDA 13 candidates and functional suites. [CI workflow](../.github/workflows/implementation.yml) |
| No private evidence or credentials in Git | Implemented and verified | The artifact guard rejects known private GPU ZIPs, reports and model files. The pre-push review also scans all unpublished commits, including deleted files, for credentials. |
| Release dependency security | Externally blocked | All 209 wheel hashes in the replacement sets matched. The replacement sets clear the incumbent Filelock/Torch and Transformers findings. The official Pillow nightly includes the maintainer fix and has verified build provenance. Stable Pillow 13.1.0 remains unpublished. [Dependency evidence](pixelrag-verification.md#maintainer-fix-and-isolated-nightly-qualification) |
| CUDA 13 T4 evaluation and native Python 3.12/L4 BF16 runtime | Externally blocked | The frozen 11-case held-out bundle was replayed with synthetic generation and verified against all 31 source images. Run once on a free T4 after the release dependency gate. An approved L4 host is needed for the native BF16 kernel, pinned embedding and FAISS probe. [L4 workflow](cloud-gpu.md#isolated-python-312-and-cuda-13-compatibility-probe) · [Held-out protocol](../evaluation/vlm-candidates.md#held-out-run) |
| Vercel web configuration, non-root CPU and AI images, private AI transport and persistent Storage/model cache | Implemented but awaiting external validation | Confirm deployed public HTTPS and exact CORS, private AI-only network and rotating internal bearer secrets, restart behavior and host resource/egress limits. [Deployment configuration](deployment.md#hosting-configuration) |
| Approved hosted VLM identity, data handling, credentials and spend limits | Externally blocked | Confirm compatible image/JSON requests with an authorized model and endpoint, privacy terms and actual account quota within the zero-cost policy. [Provider check](application-e2e.md#free-hosted-vlm-candidate) |
| Owner/IP limits and storage budget on public ingress | Incomplete | The API limits requests per owner and caps original PDF bytes. The private Storage probe checks independent project and generated-byte ceilings and fails on incomplete measurements. Configure shared IP limits and rehearse the admission pause and alerts on the target. [Storage capacity probe](operations.md#check-private-storage-capacity) |
| Queue/lease/maintenance telemetry, verified hosted delivery and provider/AI/source alerts | Implemented but awaiting external validation | A private probe reports threshold breaches and missing measurements. The API and AI report source signing, empty retrieval, provider timeouts and provider latency. Test these signals, GPU OOM and alert delivery/recovery on the host. [Operations](operations.md#liveness-readiness-and-alerts) |
| Encrypted database and Storage backup, signature/hash verification and restore tooling | Implemented and verified | Native PostgreSQL and GnuPG rehearsal passed with synthetic data, including Storage byte and catalog checks. [Restore acceptance](operations.md#restore-acceptance) |
| Migration 0003 and actual target DB-plus-Storage recovery | Implemented but awaiting external validation | Migration and write-gate behavior passed isolated tests; the live project was verified through 0002. Apply only the outstanding migration with authorization and rehearse encrypted restore and object readback in an isolated authorized target. [Database procedure](deployment.md#apply-and-verify-the-intended-supabase-database) |
| Genuine authenticated application upload through clicked original citation | Externally blocked | The evaluator checks exact original bytes, two-user isolation, canonical page IDs and citation versions. The deployed run needs private GPU access, approved hosted VLM access, two real users, a real browser and independent diagram review. [Application acceptance](application-e2e.md) |

## Release acceptance checklist

- [ ] Clear advisories for the exact deployable locks, verify wheel hashes and record target CPU/GPU image and native model smoke results.
- [ ] On free T4, run the frozen 4B held-out comparison with requalified dependencies and retain verified provenance. Score using the same independent rubric and keep development-only claim review separate from that comparison.
- [ ] Review the intended Supabase project and recovery point. With explicit authorization, apply only outstanding migrations and verify effective grants, RLS, bucket privacy and the account write gate.
- [ ] Confirm provider model alias and data policy, credentials, quota and the zero-cost limit. Verify private AI ingress, proxy restrictions, workload identity and log redaction. Check JWT lifecycle and source expiry with independent owner and foreign-user sessions.
- [ ] Run the permitted PDF through authenticated upload, worker lease, genuine Qwen embedding, immutable FAISS publication and retrieval. Verify original PDF bytes, exact page/ID/version mappings and index reload after restarting AI.
- [ ] Confirm genuine VLM generation from retrieved images, compare persisted turns and citations, and independently assess grounding and abstention. In the deployed browser, click each approved citation and confirm the original page, including after URL refresh.
- [ ] Rehearse recoverable interruption and confirm no duplicate turn or index publication. Capture resource use, alert delivery, encrypted restore and readback receipts in the authorized target.

## Execution order after the dependency gate

1. On A: after initializing the development environment, use
   `services/ai/.venv/Scripts/python.exe scripts/audit-python-locks.py --requalification`
   to check the replacement profiles. Require a clean CPU and selected GPU
   runtime audit as well. Follow the [lock recompilation procedure](pixelrag-verification.md#resolution-of-the-replacement-dependency-sets)
   when a fixed Pillow wheel is published. Record the exact lock hashes in the
   notebook and image used for each check.
2. Open the dependency-qualified `pixelrag_document_candidate_held_out.ipynb`
   in a private Colab session. Select **Runtime → Change runtime type → T4 GPU**,
   connect, and run the code cell. Upload the matching one-file
   `pixelrag-document-held-out-input.zip` when prompted. Keep the download
   private and import it with the freshly generated `verification.json` using
   the [held-out procedure](../evaluation/vlm-candidates.md#held-out-run). A new
   runtime keeps the same questions, ranked images, prompts and decoding
   settings. Compare the two models under the same revised environment.
3. On the authorized L4, follow the [network-disabled container commands](cloud-gpu.md#isolated-python-312-and-cuda-13-compatibility-probe)
   for the qualified Linux Python 3.12 lock. Preserve both the CUDA 13 native
   BF16 kernel and pinned image/query embedding results. Keep the model mount
   read-only. Continue with the deployed two-user
   [application acceptance](application-e2e.md) only after these target checks.

Retain private evaluation and recovery receipts outside Git. A release decision
requires evidence for every applicable checkbox.

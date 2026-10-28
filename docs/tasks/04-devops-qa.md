# Agent 4 — DevOps and QA Engineer

Own infrastructure/docker/, .github/workflows/, tests/integration/ and evaluation/.
Root package/tooling and tests/foundation require integrator handoff for later changes.
Read AGENTS.md, architecture, integration strategy and canonical OpenAPI first.

Keep foundation CI green and add service gates only as services become runnable.
Create independent web/API/AI locked builds; CPU checks separate from opt-in GPU and
provider integration. Add non-root API/worker/AI container builds, persistent model
cache/private artifact storage, health/readiness checks and bounded GPU resources.
Vercel hosts web only. Never publish the AI listener or bake secrets in images.

Implement real Supabase two-user and anonymous security tests, direct DB/storage denial,
signed expiry, worker restart/lease/deletion races, malformed/large/encrypted PDF cases,
and browser original-page citation checks. Verify generated API parity and private
internal routes inaccessible publicly. Test actual behavior, not only schema strings.

Own AVL corpus manifest and evaluation runner. Obtain a permitted real handwritten
PDF with annotated expected 1-based pages; separate private inputs/results from Git.
Measure actual top-k retrieval, grounded rotation explanation and source navigation,
record upstream/model/pipeline/hardware provenance. Missing GPU/provider/fixture is
pending, never a fake successful result. Report recall, failures, latency and cost.

Before release supply deployment/secret configuration, queue/AI/provider monitoring,
reconciliation/backup/restore runbooks and performed smoke evidence. Coordinate required
documentation outside owned directories with integrator; don't silently edit it.
Handoff exact executed commands, passing/failing/pending gates and deployment risks.

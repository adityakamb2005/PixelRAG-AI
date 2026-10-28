# Integration checks

`npm run test:foundation` executes `schema.test.mjs` using in-memory PGlite PostgreSQL.
The test bootstrap supplies minimal Supabase roles, auth.uid/auth.users and storage
tables. It executes the actual migration and exercises constraints, permissions and RLS.
It does not implement Supabase Auth JWT validation or Storage's HTTP/signed URL behavior.
No private PDF, model download, provider secret, Docker daemon or GPU is needed.

Later tests must run on a disposable real Supabase project plus API/worker/AI containers:

1. Owner A cannot list/read/mutate B documents, pages, jobs, conversations, messages,
   citations or original/image signed URLs, including guessed UUIDs and mixed scopes.
2. Reject missing/expired/wrong issuer/audience/algorithm JWTs, owner spoofing, malicious
   filename/path, oversized/corrupt/encrypted PDFs and provider/renderer prompt injection.
3. Verify upload transaction recovery, duplicate idempotency, lease expiry, bounded retry,
   stale worker publication, crashes, deleting while processing and object reconciliation.
4. Confirm private buckets and direct client storage writes/read listing are denied;
   signing requires ownership, URLs expire, and internal upstream endpoints are unreachable.
5. Run evaluation/README.md with a real handwritten AVL PDF and actual embeddings/VLM;
   use Playwright to click citations and assert the original PDF's one-based page number.
6. Verify container GPU startup, limits, monitoring, credentials absent from web bundle,
   CORS, rate/quota limits, and logs free of content/signed URLs/secrets.

Mocks may test error handling, but passing mock tests never counts as retrieval evidence.

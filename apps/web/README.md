# Web workspace

Day 1 status: frontend boundary and design specification only. No application
features, package versions, or runnable frontend scaffold are claimed yet.

The frontend agent exclusively owns this directory. Build the client with Next.js,
TypeScript, Tailwind CSS, shadcn/ui, and Supabase Auth after the shared foundation is
approved for implementation. Use [the design system](../../docs/design-system.md)
and [the canonical API contract](../../contracts/openapi.yaml).

## Planned structure

```text
app/                    App Router pages, layouts, auth callback
components/ui/          Shared shadcn/ui primitives
features/auth/          Registration, sign-in, session lifecycle
features/documents/     Library, upload, processing status
features/chat/          Conversations, composer, answer rendering
features/sources/       PDF renderer, source cards, citation navigation
lib/api/                Generated contract types and thin authenticated client
lib/supabase/           Browser/server auth clients
styles/                 Semantic theme variables
```

Keep API transport and Supabase auth helpers centralized. Generate API types from
`contracts/openapi.yaml`; add the generation script with the application scaffold
and do not hand-maintain duplicate DTOs. Bearer access tokens go only to the trusted
API origin over HTTPS in deployment. Use the public Supabase URL and publishable
key for auth; never expose database credentials, service-role credentials, AI
credentials, or internal service tokens in browser code or `NEXT_PUBLIC_*` values.

Supabase Auth handles registration/login/logout; the backend validates identity and
enforces document ownership. The browser does not write application database rows
or choose private storage object paths. Upload a PDF as multipart form data to
`POST /v1/documents` with an `Idempotency-Key`. A `202` response means the processing
job was durably queued; poll `GET /v1/documents/{document_id}/jobs/latest` until a
terminal state, then refresh the document. Upload bytes pass through the API;
only source downloads use signed URLs, refreshed through authorized endpoints.

Plan a reviewed Supabase SSR cookie session strategy with Secure and appropriate
SameSite cookie settings, explicit refresh handling, and CSRF review for cookie-auth
routes. The public FastAPI calls still use Bearer tokens. Do not assume the default
Supabase browser storage configuration satisfies this policy; finalize the SSR/browser
configuration during auth implementation. Do not manually cache tokens or private
content in local storage. No auth package configuration is implemented on Day 1.

## Integration behavior

The library, conversation, and source panes share document and citation selection
state. Use immutable citation `page_id` and 1-based `page_number`; never infer page
numbers from array indexes or store signed URLs as citation identity. Treat server
processing states and limits as canonical. Do not submit questions against documents
that are not ready, or against conversations whose derived `scope_available` flag is
false because a scoped document is unavailable or deleted. Preserve citation page
selection when refreshing source URLs.

Clear private query caches, viewer buffers, and selected documents on logout or
account change. Sanitize Markdown and external links. Render errors without raw
provider responses or private implementation details. Guard against duplicate chat
submissions using the API contract's supported request semantics: retry an uncertain
network result with the same key to recover its persisted outcome. That also replays
a persisted failed response; an explicit new attempt after a confirmed failure uses
a new key. Never create a new attempt for an already completed turn.

Frontend tests should cover stateful UI behavior and API contract integration.
Browser-level tests must verify citation navigation to the exact original PDF page,
keyboard behavior, auth boundaries, and responsive layouts. Label all test fixtures
clearly; live responses must use the actual visual retrieval pipeline.

See the specialized frontend task in `docs/tasks/` for implementation sequencing.

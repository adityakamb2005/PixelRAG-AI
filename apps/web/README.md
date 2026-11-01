# PixelRAG web

Next.js App Router, strict TypeScript, Tailwind CSS, shadcn/ui primitives, Supabase
SSR authentication, and a PDF.js canvas viewer. The frontend agent owns this package.
The [canonical contract](../../contracts/openapi.yaml) remains the only HTTP schema;
[design rules](../../docs/design-system.md) define the visual system.

## Run

Use Node.js 24.15 or newer in the 24 LTS line (or supported Node 26+). From this directory:

```powershell
npm ci
Copy-Item .env.example .env.local
# Configure the four public values in .env.local.
npm run dev
```

The default page shows a configuration screen until all public values are supplied.
It never substitutes sample documents or answers. Build-time NEXT*PUBLIC*\* values
must be set before building for Vercel. This package has its own exact dependency lock.
Postinstall copies the matching locked PDF.js worker to public/; the generated
worker is ignored by Git. API and storage origins need browser CORS access.

```powershell
npm run generate:api
npm run typecheck
npm run lint
npm test
npm run build
npm start
```

The generator reads the monorepo contract, removes private paths and unreachable
private schemas, and writes lib/api/generated.ts with the source SHA256. Commit that
generated file alongside contract changes; never hand-edit it. Build regenerates it.

## Implemented flows

- Email/password registration, sign-in, confirmation callback, password recovery,
  password update, session refresh, and logout through Supabase.
- Responsive library/chat/source workspace, light/dark theme, private account state
  clearing, library search/pagination, document rename/delete, and conversation management.
- Multipart POST /v1/documents with Idempotency-Key; actual 202 enqueue response,
  latest-job polling, visible failures/retry and no invented processing percentages.
- Fixed ready-document conversation scope, synchronous questions, safe Markdown,
  persisted messages, explicit insufficient evidence, and citation navigation.
- Original PDF download and PDF.js page canvas, source-page membership check,
  1-based page navigation, zoom, signed URL refresh and source-unavailable handling.

No fixture data is reachable from the application. Test fixtures live only under
tests/. The browser never writes application database rows or chooses storage paths.

## Authentication and privacy

Configure the Supabase site URL and exact allowed redirect URL
`<NEXT_PUBLIC_APP_URL>/auth/callback`. Registration confirmation and recovery must
use the PKCE code flow supported by @supabase/ssr; verify the project's email
templates and redirect settings against the actual project before release.
The callback accepts only a code and an allowlisted recovery destination, never an
arbitrary redirect URL. It exchanges the code using the cookie-bound verifier.

Browser and server clients use the same SSR cookie strategy: SameSite=Lax, path /,
and Secure for HTTPS app URLs. Cookies are intentionally accessible to the Supabase
browser client for refresh and Bearer API calls; this is not an HttpOnly-only session
architecture. No custom cookie-auth mutation routes exist; callback PKCE and auth
requests use the SDK. Review actual deployment cookie scope, email callback and CSRF
behavior before release. The proxy validates/refreshes with getUser; the public API
independently verifies every Bearer token. The UI gate is not authorization.

Only public Supabase URL/publishable key, public API URL and app URL belong in this
package's environment. Never add service-role, database, provider, internal AI
or storage signing credentials. SSR pages contain no private API data.
The configuration guard accepts publishable keys and legacy `anon` keys; privileged
secret/service-role or malformed keys keep the workspace in its setup state.
API responses and source downloads use no-store. Logout/account changes unmount the
workspace, abort API requests and discard document/chat/viewer buffers. Only theme preference
is stored manually in local storage.

Chat retries preserve a UUID key for uncertain network outcomes; the same key recovers
the persisted result, including a persisted failure. An explicit new attempt
after failure uses a new key. Completed turns are not automatically resubmitted.
A replay after source deletion can return 404 or 409 scope_unavailable/not_ready; the UI blocks the
unavailable scope and guides the user to start a new conversation.

Signed URLs identify no permanent state. Citations use immutable page_id and 1-based
page_number; the viewer checks their correspondence through the authorized page
list before loading the original. Links refresh before expiry while preserving page
selection. Already downloaded pixels and issued signed URLs cannot be recalled from
another browser after a remote deletion; the server enforces subsequent access.
If the original PDF does not contain the requested page, the viewer fails instead of
silently rendering its last page under the citation's page number.

## Development dependency security

The 2026-11-01 audit's 17 moderate findings were transitive effects of
[GHSA-g3hv-75wg-m249](https://github.com/advisories/GHSA-g3hv-75wg-m249), which lists
minimatch versions below 11.0.1 as affected. There is no same-major patched release
for the installed 3.1.5, 5.1.9 or 10.2.6 branches. A narrow override moves only the
10.2.6 consumers (ESLint, its config array and TypeScript ESTree) to **11.0.1**, the
minimum patched version. This is an explicit transitive major update; direct package
versions and application runtime dependencies remain unchanged. Node 24 satisfies
the replacement's engine range. The lock includes the required nonrecursive matcher.

Named-export/class/glob semantics are regression-tested at those consumer resolution
boundaries, alongside actual lint, API generation, TypeScript, tests and build checks.
Legacy 3.x/5.x consumers require a callable CommonJS export; overriding them with the
11.x module object would break ESLint plugins and Redocly. Those branches are retained
and **seven moderate findings remain** pending compatible upstream updates. Do not use
`npm audit fix --force` or a blanket minimatch override. Existing ESLint peer-range
warnings are separate from this advisory. `npm audit --omit=dev` reports zero findings
for the production dependency tree at this checkpoint. Audit results are time-specific and should
be rerun with `npm audit`; no all-clear or production inference claim is made here.

## Verification scope

Conversation selection is recoverable through a UUID-only `conversation` query
parameter. Restoration uses the authorized API, including conversations beyond the
first library page; unavailable/foreign identifiers cannot restore cached content.
Changing accounts or signing out clears that selection while retaining unrelated
URL parameters. No messages, tokens, source URLs or private documents are stored in
browser local storage. Newer authentication events take precedence over an older
initial session lookup.

Pending-answer refresh preserves the history pages the reader has already loaded.
Polling is sequential, stale refreshes cannot replace a newer request, and a failed
initial history load offers an explicit reload before another question can be sent.
Changing conversation scope clears an unrelated source selection; returning from a
mobile/tablet source focuses the question composer.

The viewer rejects page zero/fractional/out-of-range references. PDF downloads are
bounded while streaming, remote HTTP/credential-bearing source URLs and redirects
are rejected, and an expired/denied signed source is reauthorized only once. Clearing
the source cancels its in-flight canvas render and destroys the PDF resource.

Vitest tests isolate transport/auth failures, account-state reset, input boundaries,
upload state, fixed conversation scope, idempotent retry semantics, Markdown safety,
citation-page mapping and PDF source refresh. Their auth/API/PDF fixtures are unit
evidence only, not retrieval or live Supabase evidence.

Real Supabase Auth/Storage, hosted generation, GPU retrieval, and handwritten AVL
end-to-end remain external release gates. The canvas viewer exposes page/document
labels and original-download access; a full PDF text/annotation accessibility layer
is deferred. Desktop panes use fixed library/flexible chat/viewer widths; interactive
pane resizing is also deferred. See tests/browser/ for isolated browser fixture checks.

```powershell
npx playwright install --no-shell chromium
npm run test:browser
```

These browser checks start loopback-only fixture Auth/API services and an independently
configured Next.js development server. They capture ignored .local/browser-evidence
screenshots. Test sessions and fixture answers never enter the application bundle.
They use Playwright's bundled full Chromium in headless mode (`channel: "chromium"`).
This mode passed all four cases after the separate Windows headless-shell binary
intermittently stalled during page creation, before application assertions.

Sources: [Supabase SSR client guide](https://supabase.com/docs/guides/auth/server-side/creating-a-client?queryGroups=framework&framework=nextjs),
[Supabase SSR cookie design](https://github.com/supabase/ssr/blob/main/docs/design.md),
[Next.js proxy](https://nextjs.org/docs/app/api-reference/file-conventions/proxy),
[shadcn/ui](https://ui.shadcn.com/docs),
[PDF.js](https://github.com/mozilla/pdf.js).

# Agent 1 — Frontend Engineer

Own apps/web/ and docs/design-system.md only. Read AGENTS.md, architecture, canonical
OpenAPI and design-system before coding. Request integrator handoff for other paths.

After the foundation commit, initialize Next.js with TypeScript strict, Tailwind,
shadcn/ui and Supabase Auth. Pin supported dependency versions and lock this package.
Generate public API types from contracts/openapi.yaml; keep auth and transport helpers
central. Do not implement a separate backend or add another UI component library.

Implement in slices: auth/verification/recovery and session lifecycle; workspace shell
and library; multipart PDF upload with idempotency and truthful polling states;
fixed-scope conversations and synchronous non-streaming chat; source cards and PDF
viewer navigation using page_id and 1-based page_number. Refresh signed sources via
API, preserve selected page, clear private caches on logout/account change. Honor
scope_available and show deleted evidence unavailable. Use semantic design tokens,
keyboard focus behavior and narrow responsive layouts from the design spec.

Contract fixtures may develop UI while services are built, clearly isolated from live
operation; never display fabricated retrieval as real. Only this agent implements UI.
No OCR retrieval, streaming extension, custom design system or optional analytics.

Acceptance: frontend typecheck/build, auth/state integration tests, meaningful component
behavior tests and browser keyboard/responsive/citation-page test. Coordinate actual
AVL PDF end-to-end after backend/AI readiness. Report exact commands and fixture vs
live evidence separately. Handoff generated client assumptions and changed paths.

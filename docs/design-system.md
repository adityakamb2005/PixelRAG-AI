# PixelRAG AI design system

Status: Day 1 specification. The frontend agent owns UI implementation in `apps/web/`.
This document defines the shared system; it does not claim that screens already exist.

## Product principles

Use a quiet workspace that makes the document, answer, and evidence easy to compare.
Linear informs density and keyboard behavior, Notion informs restrained typography,
and ChatGPT informs the conversation flow. Do not reproduce their branding.

Keep the document library on the left, conversation in the center, and original PDF
with selected evidence on the right. Evidence is part of the answer, not a hidden
debug view. Render charts, handwriting, and diagrams from original page images.
Never substitute fabricated documents, retrieval scores, or citations in live UI.

## Foundations

Use semantic CSS variables in the shadcn/ui theme, consumed through Tailwind.
Raw color values belong only in the theme definition. Charts and page content keep
their original colors. The PDF page canvas remains white in either app theme.

| Token | Light | Dark | Intended use |
| --- | --- | --- | --- |
| `--background` | `#F8FAFC` | `#0F172A` | Workspace background |
| `--foreground` | `#0F172A` | `#F1F5F9` | Main text |
| `--card` / `--popover` | `#FFFFFF` | `#172033` | Panels and menus |
| `--card-foreground` / `--popover-foreground` | `#0F172A` | `#F1F5F9` | Panel text |
| `--muted` / `--secondary` | `#F1F5F9` | `#1E293B` | Subtle surfaces |
| `--muted-foreground` | `#475569` | `#CBD5E1` | Secondary text |
| `--secondary-foreground` | `#0F172A` | `#F1F5F9` | Secondary controls |
| `--primary` / `--ring` | `#4338CA` | `#A5B4FC` | Primary actions and focus |
| `--primary-foreground` | `#FFFFFF` | `#0F172A` | Primary action text |
| `--accent` | `#EEF2FF` | `#312E81` | Selected document or citation |
| `--accent-foreground` | `#3730A3` | `#E0E7FF` | Selected item text |
| `--border` | `#CBD5E1` | `#475569` | Decorative dividers |
| `--input` | `#64748B` | `#94A3B8` | Essential input boundaries |
| `--destructive` | `#B91C1C` | `#FCA5A5` | Errors and destructive actions |
| `--destructive-foreground` | `#FFFFFF` | `#0F172A` | Destructive button text |
| `--success` | `#166534` | `#86EFAC` | Ready state text/icon |
| `--warning` | `#92400E` | `#FDE68A` | Recoverable attention state |

Semantic status colors are text/icon colors on the card surface. Always accompany
them with a readable label; color alone never conveys state. Use `--input`, not the
decorative border token, where the boundary identifies an interactive input.

Typography uses the system sans stack (`ui-sans-serif, system-ui, sans-serif`) for
the MVP; no external font request is needed. Use monospace only for technical IDs
in diagnostics. Body text is 14px/22px, answer prose 15px/25px, captions 12px/18px,
section titles 16px/24px at weight 600, and page titles 24px/32px at weight 600.
Use 400 for prose and 500 for controls; avoid all-caps labels. Respect browser text
scaling and keep the answer column readable at approximately 65–80 characters.

Use the spacing scale `4, 8, 12, 16, 24, 32, 48` CSS pixels. Default panel padding
is 16px, card gaps 12px, and section gaps 24px. Controls are at least 36px tall on
desktop; touch targets are at least 44px. Use 6px radius for inputs, 8px for cards,
and 12px for dialogs. Use subtle elevation only for floating menus and dialogs.

## Layout and responsive behavior

The application fills the dynamic viewport height and has a 56px top bar for
workspace identity, navigation toggle, and account controls. Use independent
scroll containers for the library, message history, and PDF. Keep the composer
visible within the chat panel, with the mobile safe area respected.

| Available viewport | Layout and navigation |
| --- | --- |
| 1280px and wider | Three panes: library defaults to 240px (200–320px), chat flexible with 360px minimum, source viewer defaults to 42% with 400px minimum. Dividers are keyboard operable. |
| 768–1279px | Chat and source tabs share the main area; document library opens in a shadcn/ui Sheet. A citation selects the source tab and announces the target page. |
| Below 768px | Single content column with Library, Chat, and Sources navigation. Library uses a Sheet; source view has a visible back-to-chat action. Composer stays usable with the on-screen keyboard. |

If minimum pane sizes cannot fit, move to the tabbed layout rather than creating
horizontal workspace scrolling. At 200% zoom the same layout rules apply. Persist
pane widths and theme preferences locally. Do not manually cache document contents,
tokens, signed URLs, or chat messages in browser local storage. Plan a reviewed
Supabase SSR cookie session strategy with Secure and appropriate SameSite settings,
explicit refresh behavior, and CSRF review for cookie-auth routes. Public API calls
still use Bearer tokens. Configure the SSR/browser clients deliberately during auth
implementation; do not assume default Supabase browser token storage satisfies this
policy. Day 1 does not implement auth package configuration.

## Component standards

Use shadcn/ui as the only component system, styled with Tailwind. Reuse its Button,
Input, Label, Textarea, Dialog, AlertDialog, Sheet, DropdownMenu, Tooltip, Tabs,
Progress, Skeleton, Alert, and ScrollArea primitives where appropriate. Keep any
additional dependency behind a single component boundary; a PDF renderer is a
specialist renderer, not a second UI library. Use one consistent icon family.

| Component | Required behavior |
| --- | --- |
| Authentication form | Persistent labels, email autocomplete, password manager support, inline validation, pending submit, generic credential error, email verification/recovery states. Supabase Auth owns registration and sign-in. |
| Document row | Filename, upload date, processing state, selected state, contextual actions. Long filenames truncate visually but remain available to assistive technology. No nested buttons. |
| Upload control | Button plus keyboard accessible file input; drag/drop is optional enhancement. Send multipart PDF to `POST /v1/documents` with an idempotency key; after `202`, poll the latest job endpoint. Show actual byte progress only when available; otherwise show an indeterminate upload state. |
| Processing badge | Translate canonical API states into clear labels. Show actionable failure details without stack traces or provider secrets. Poll only while work is pending and stop on terminal states. |
| Message | Distinguish user and assistant through alignment/labels. Render sanitized Markdown with raw HTML disabled and safe external links. Preserve paragraph spacing and display citation buttons inline or immediately below the relevant claim. |
| Composer | Label, multiline question input, selected document scope, Send button, and pending request indication. Enter sends; Shift+Enter inserts a newline; honor IME composition. Disable duplicate submit while pending and disable submission when the conversation's derived `scope_available` flag is false. |
| Citation button | Show document name and 1-based page number; accessible label includes both. Click resolves the authorized source, selects its document/page, highlights the source card, and focuses the viewer heading. |
| PDF viewer | Page counter, previous/next, bounded zoom, fit-to-width, original PDF/page rendering, loading/error states. Provide an accessible download/open-original action where supported. |
| Source card | Document, page number, thumbnail, and selected state. Retrieval score is optional technical metadata and must never be presented as answer confidence. |
| Delete dialog | Name the document or conversation, explain the deletion effect, provide Cancel and explicit Delete. Keep focus and restore it predictably. |
| Feedback | Use inline Alert for persistent failures and a small live region for completion events. Toasts may supplement but never replace actionable errors. |

The frontend does not calculate ownership, trust client-provided storage paths,
invent source IDs, or build storage URLs from document names. All data access goes
through the shared contract, except Supabase Auth. An immutable `page_id` identifies
the evidence record; its 1-based `page_number` navigates the original PDF. A signed
URL is an expiring capability, never a stable identifier. Refresh it through the
authorized API when it expires; preserve the selected page and reading position.

## Loading, empty, failure, and completion states

| Situation | User-facing behavior |
| --- | --- |
| Initial library load | Skeleton rows and one polite loading announcement; do not announce every animation frame. |
| No documents | Explain upload and visual search in one sentence, with the Upload PDF action. |
| Upload rejected | Identify the unsupported type, size limit, or corrupt/encrypted PDF and retain context for retry. Frontend checks supplement server validation. |
| Processing | Show server-reported stage; use indeterminate progress unless a measured fraction exists. Keep unavailable documents out of selectable ready scope. |
| Processing failed | Retain the library row with a concise reason and supported retry/delete action. Do not imply it is searchable. |
| No conversation | Show a short prompt suggestion such as “Explain the AVL rotation diagram” only when relevant to the selected document. Suggestions never imply known document content. |
| Answer pending | Show “Preparing your answer…” for the synchronous request and keep the submitted question visible. The contract does not expose live search/generation phases; do not invent phase progress. |
| Insufficient evidence | Render the explicit API answer status and encourage a more specific question or different document. Never create a citation to make the answer appear complete. |
| Network/provider failure | Resolve uncertain network outcomes with the same idempotency key. A persisted failure is replayed with that key; an explicit new attempt after confirmed failure uses a new key. Never duplicate an already completed turn. |
| Session expired | Preserve in-memory input, request sign-in, and refetch authorized data. Clear private UI caches on logout/account change. |
| Source deleted/unavailable | Keep historical citation text but mark it unavailable. Never show a replacement document under the old citation. |
| Conversation scope unavailable | Show the derived `scope_available` state, disable new questions, and explain that a scoped document is unavailable. Guide the user to create a conversation with ready documents. |
| Signed URL expired | Obtain a new authorized URL and retry once; show an explicit failure if access is no longer allowed. |
| Permission denied | Show a neutral unavailable state; do not disclose another user's document metadata. |

Do not display a fake token stream while a synchronous response is pending. Start
with the response model in `contracts/openapi.yaml`; streaming needs an approved
contract extension before implementation.

## Accessibility and interaction

Target WCAG 2.2 AA. Maintain at least 4.5:1 contrast for normal text, 3:1 for large
text and essential control boundaries, and visible 2px focus rings with offset.
Check the actual composed states, including hover, disabled, dark mode, and selected
backgrounds, before shipping. Use semantic landmarks and heading order, skip to chat
and sources links, native buttons, descriptive accessible names, and focus trapping
only in modal surfaces. Escape closes transient surfaces and restores focus.

Prefer small opacity transitions of 120–180ms and honor `prefers-reduced-motion`.
Do not move focus when background polling updates a status. New answers announce
completion through a polite live region without re-reading the entire history.
Scrolling follows new messages only when the user is already near the bottom;
otherwise offer a new-message affordance.

The PDF remains visual evidence and may itself be inaccessible. Expose page number,
document name, text layer when supplied by the renderer, and the answer/citation
navigation to assistive technology. Do not claim generated descriptions are a
faithful transcription of handwriting.

## Frontend acceptance gate

Before integration, verify auth/verification/recovery, upload and processing states,
chat failure/retry, logout cache clearing, and citation navigation using contract
fixtures explicitly isolated from production. Test keyboard traversal and focus
restoration, narrow viewport and 200% zoom, light/dark contrast, and expired signed
URL handling. Component fixtures are not evidence of real retrieval.

The first real end-to-end milestone uses a supplied PDF with handwritten AVL tree
diagrams: upload, render, embed, retrieve a relevant rotation page, answer from its
image, then click the citation and inspect that exact original PDF page. Record the
actual result; do not treat a screenshot-only UI test as this milestone.

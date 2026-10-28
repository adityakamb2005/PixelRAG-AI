# Shared contract

openapi.yaml is the sole HTTP contract (OpenAPI 3.1). It defines a planned API, not
running endpoints. Auth uses Supabase Auth directly. Internal paths run only on the
private AI listener; never expose them through public FastAPI or Vercel routes.

Run `npm ci` and `npm run validate` at root. Generate frontend types from this file
when the frontend package is implemented; do not hand-maintain competing DTOs. Backend
Pydantic models must be checked against these operations in future integration tests.
Public serialized fields intentionally omit DB owner/storage/lease/provider details.
Map database names (for example original_filename) explicitly in API serializers.

Poll latest job every 2 seconds with backoff and stop on terminal state. Cancel polling
on logout/navigation. Failed messages remain readable; explicit new keys create new
attempts. Pending turns are recovered as failed after crash, rather than invented replies.

Contract changes require integrator review and consumer updates in the same integration.
Version 0.1 is the Day 1 baseline, subject to coordinated review before implementation.

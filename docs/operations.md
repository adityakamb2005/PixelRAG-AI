# Operations and recovery

Prepared 2026-11-28. These procedures are release requirements, not evidence that
backups, a restore, monitoring or a deployed GPU service have run. Keep the INR 0
budget; do not assume a paid backup feature or provision a new project automatically.

## Liveness, readiness and alerts

- API `/healthz` and private AI `/healthz` report process liveness only. They do
  not establish DB, Storage, model, GPU or hosted-provider readiness. Preserve the
  canonical HTTP contract instead of treating a liveness reply as an admission gate.
- On the intended target, separately verify DB/schema/RLS/private buckets with the
  read-only verifier, authenticated two-user operations and the real application
  runbook. Model-file/dependency preflight is necessary but cannot replace a real
  embedding/query/provider call. Do not consume queued jobs against an unready AI.
- Collect queue age, expired leases, attempt/failure counts and deleting-document
  age from trusted monitoring with read-only DB access. Alert on repeated safe
  maintenance failure codes, stalled jobs, 5xx, provider deadlines and GPU OOM.
  Hosting collectors/alert delivery still require target-specific setup and testing.
- Keep AI/worker ingress private, HTTPS at the public proxy, exact CORS/Auth
  redirects, owner/IP rate limits and reviewed outbound DB/JWKS/Storage/VLM hosts.
  Compose's network is not an egress allowlist; configure that boundary at the host.

### Queue snapshot

Use a dedicated operator connection to the intended database with private libpq
credentials and a reviewed read-only role that can see all queue and document
rows. From the repository root, run the [queue snapshot](../scripts/queue-health.sql)
in a fresh psql session. On Windows, use the project bootstrap first.

```powershell
$env:PGCONNECT_TIMEOUT = '5'
psql -X -w -q --csv --set=ON_ERROR_STOP=on --file=scripts/queue-health.sql
if ($LASTEXITCODE -ne 0) { throw 'Queue snapshot unavailable.' }
```

The query takes one snapshot inside a read-only transaction, limits lock waits
to 500 ms and query time to 5 s, and emits one aggregate row. It measures ages
and lease eligibility against one clock reading after acquiring the row snapshot.
It fails if row security would filter the operator's results. After migration 0003, the operator
needs schema usage and unfiltered SELECT on the required columns of
`public.processing_jobs`, `public.documents` and `pixelrag_private.account_write_gates`.
Keep the connection server-side.

- `due_jobs` and `oldest_due_seconds` measure eligible queued work using
  `available_at`. `delayed_jobs` includes backoff and deletion grace.
  `queued_retries` counts queued records with a previous attempt, including due
  retries. These columns overlap.
- `leased_jobs` counts running stages with a current lease. `expired_leases`
  counts running stages eligible for worker recovery. `failed_jobs_24h` counts
  retained failed rows whose finish time falls in the preceding 24 hours. Retries
  and deletions can change that count between samples.
- `frozen_ingest_jobs` counts queued and running ingest jobs blocked by the
  account freeze. These are excluded from due, delayed, retry and lease counts.
  Deletion work for frozen owners remains visible in those counts.
- `deleting_documents` and `oldest_deleting_update_seconds` describe outstanding
  tombstones and the longest time since one was updated. Age fields are NULL
  when the corresponding population is empty.

### Schedule private queue alerts

Run the [queue alert probe](../scripts/queue-alerts.py) every minute from a
private host with Python 3.12+, `psql` on `PATH`, the repository revision being
monitored and the same scoped libpq connection used above. Supply private
credentials through the scheduler's secret configuration or a protected libpq
password file. Keep the probe and its receipts off public ingress.

```powershell
& $python scripts/queue-alerts.py --due-seconds 300 --expired-leases 1 --failed-jobs-24h 3 --deleting-seconds 7200
```

Use the configured Python 3.12+ executable for `$python`. The example thresholds
are inclusive. Set deletion age above the configured AI build timeout plus
deletion grace and normal queue delay. Use a consecutive-sample rule for lease
expiry so ordinary worker restart and reclaim do not cause repeated pages. A
sample emits a single JSON receipt with aggregate metrics and breached fields.
Exit 0 means the sample is healthy, exit 1 reports a threshold breach, and exit 2
means measurement is unavailable. A failed or timed-out query emits a safe code
and omits metrics. Alert separately on repeated exit 2, missing runs and the
breach conditions. The wrapper sets a 12-second subprocess deadline and omits
raw `psql` errors from monitoring output.

Before release, route those conditions to the private on-call destination. On
authorized staging, observe a healthy sample, run with a threshold known to
be breached by a disposable workload, and verify delivery and recovery. Invoke
the probe with an intentionally invalid staging-only DSN and verify the
missing-measurement alert. Also verify API 5xx, private AI answer latency and
errors, worker maintenance failures, and host GPU OOM monitoring without enabling
raw request or URL logging. Record the tested thresholds, delivery times and
collector settings. Hosted delivery remains a separate gate.

### Check private Storage capacity

Run the [Storage capacity probe](../scripts/storage-capacity.py) on the private
operator host using a separate read-only libpq connection with unfiltered
SELECT on `storage.objects(bucket_id, metadata)`. The query fails when row
security would filter the snapshot. The connection needs no access to object
names, document contents or signed URLs.

```powershell
& $python scripts/storage-capacity.py --max-project-bytes 600000000 --max-generated-bytes 400000000
```

The example ceilings are in bytes. Set the project ceiling below its budgeted
share of the organization's Storage quota, with headroom for uploads and
in-flight builds. Set a lower generated-artifact ceiling to reserve capacity
for originals. The project total includes all buckets and retained object
versions. The generated subtotal includes page images and retrieval artifacts,
including stale or orphaned objects. Compare the snapshot with the provider's
organization usage and plan limits. Provider billing and organization sharing
are outside the database snapshot. [Supabase Storage usage](https://supabase.com/docs/guides/platform/manage-your-usage/storage-size)

Exit 0 means both totals are below their ceilings, exit 1 means a ceiling was reached, and
exit 2 means a valid measurement is unavailable. Any missing or invalid object
size makes the measurement unavailable. The receipt contains only aggregate
counts and bytes on measurable samples. Schedule it before public release and
verify breach, failure and recovery delivery on authorized staging. On a breach
or an unavailable sample, keep new uploads and worker claims paused until the
intended project's capacity is confirmed. The probe checks a snapshot. Configure
and rehearse the actual admission pause at the deployment host.

## Private logging

Keep both supplied Uvicorn commands' `--no-access-log`. Never enable raw URI,
request/response body, Authorization, cookie, signed URL, document or provider text
capture at a proxy or collector. Do not enable HTTPX/SDK debug logging globally.

Use `private_http_completed` for operation/method, status, outcome and duration.
Successful authorized retrieval includes `empty_retrieval`. Calculate the empty
retrieval rate across events with that boolean. Failed answer requests can carry
the allowlisted `failure_code` for provider timeout, unavailability, invalid
output or missing configuration. Use `vlm_provider_completed` for per-call
latency and transport outcome, including calls made by optional claim review.
Measure grounding through the separate evaluation rubric.

API event `source_signing_failed` counts failed Storage signing requests for
authorized sources with canonical object keys. Expected authorization denials
are excluded. AI HTTP errors share the server-generated request ID with the
completion event. Retain safe fields only and test failure/disconnect redaction.
Events omit caller-supplied IDs, raw paths, query strings, headers and bodies.

The worker emits allowlisted job, lease, maintenance and fatal events as JSON, with
canonical job IDs, stage, safe code and finite duration when available. Its logger
does not enable root/HTTPX INFO output or render arbitrary message arguments and
tracebacks. `WORKER_FAILED` plus exit 1 indicates an unexpected failure.
Alert on repeated `WORKER_DATABASE_RETRY` events. The running worker retries
transient database connection failures with a delay capped at 30 seconds and
resumes normal claiming when the database is reachable. Any interrupted job
remains subject to its persisted lease and fencing token.
A handled SIGTERM on a supported event loop exits 0 after cancellation and cleanup.
Ctrl-C or other unhandled cancellation exits 130. Check actual signal delivery and
lease reclaim on the target container. Alert on repeated maintenance failures even while jobs
continue to be processed; their recovery work remains outstanding.

## Backup contents and consistency

Supabase [database backups](https://supabase.com/docs/guides/platform/backups)
exclude Storage object bytes. Free projects should use reviewed manual exports;
automatic backups/PITR must not be assumed available. Follow the current official
[CLI backup/restore guide](https://supabase.com/docs/guides/platform/migrating-within-supabase/backup-restore)
for platform-managed roles/schemas and separately exported settings.

For a future authorized rehearsal:

1. Record the Git revision, migration state, model/profile pins and backup time.
   Pause incoming writes and the worker through the intended operational controls;
   preserve durable jobs. A client timeout is not proof that a remote write stopped.
   Retain the result of `SELECT count(*) FROM public.documents WHERE status='ready'`
   with the private inventory. Use an operator role with visibility across all
   owners and `row_security=off` for this count.
2. Export the application DB, required Auth identities/relationships and reviewed
   role/grant/RLS customizations. Export all three private buckets' actual objects:
   `documents`, `page-images`, `retrieval-artifacts`. Preserve exact keys, sizes and
   SHA-256 values; retain index manifests and the original PDF/page mapping.
3. Use an encrypted private A: destination for controllable local writes. Keep
   credential files separate from exports; never put secrets in command arguments,
   logs, Git or this runbook. Retain an authorized encrypted copy outside the host.
4. Reconcile the object inventory against the database/manifest references and
   record missing/late objects. Do not label separately taken DB/object snapshots
   atomic. Do not delete apparent orphans while builds, retries or delayed writes
   can still reference/recreate their shared page keys.

### Pack and verify a portable encrypted backup

Use a reviewed GnuPG keyring on the encrypted private volume. Confirm the
signing key and recipient fingerprints through the operator's trusted records.
Keep the signer and recipient private keys and the backup passphrase or
hardware-token access separate from the export. Record the recipient for
recovery. GnuPG can use a key agent for passphrase entry.

Under a private staging directory, place the reviewed plain SQL export at
`database.sql` and copy object bytes to `objects/<bucket>/<exact-object-key>`.
Create all three bucket directories, including empty buckets. Capture provider
settings and any separate Auth/role export required by the Supabase procedure.
The portable bundle accepts the application's canonical keys. Investigate
unexpected or versioned keys before relying on the staged export. Retain the
ready count from the same maintenance window.

```powershell
. .\scripts\dev-environment.ps1
$python = 'services/api/.venv/Scripts/python.exe'
& $python scripts/portable-backup.py --gpg $gpg --keyring $keyring --signer $signer pack --recipient $recipient --ready-documents $readyCount $stagedExport $ciphertext
if ($LASTEXITCODE -ne 0) { throw 'Backup packaging failed.' }
& $python scripts/portable-backup.py --gpg $gpg --keyring $keyring --signer $signer unpack $ciphertext $freshRestoreDirectory
if ($LASTEXITCODE -ne 0) { throw 'Backup verification failed.' }
```

Use fresh output paths under an existing encrypted private directory. The tool
checks the exact signature, ZIP member layout and every size and SHA-256 before
reporting a verified extraction. Output is aggregate counts. Plan for up to
two copies of the staged data during a run. The bundle accepts up to 20,000 files
and 32 GiB of payload. Keep the unpacked SQL and object tree in private staging.
The archive does not execute SQL or contact Supabase.

## Restore acceptance

Restore only into an explicitly authorized isolated target, with API ingress and
workers disabled until validation completes. Review platform-schema handling and
role grants before applying the export; do not blindly rerun successful migrations
or drop existing data. DB restore does not recreate Auth/provider/network settings
or restore deleted object bytes by itself.

Review and apply the verified SQL according to the official restore procedure.
Restore object bytes using the Storage interface and the exact bucket and keys
in the signed inventory. Run the [restored-source catalog check](../scripts/verify-restored-sources.sql)
on a fresh private operator connection to the isolated restore target. In this
example the backup recorded three ready documents. Substitute the retained count.

```powershell
psql -X -w -q --set=ON_ERROR_STOP=on --command="SET pixelrag.expected_ready_documents = '3'" --file=scripts/verify-restored-sources.sql
if ($LASTEXITCODE -ne 0) { throw 'Restore catalog verification failed.' }
```

The read-only check compares the retained count, verifies one row per original
page of each ready document, and requires catalog entries for each owned original,
rendered page, published index and historically cited index. Missing or misplaced
entries fail with aggregate counts. Provide SELECT access to the required columns
of `public.documents`, `public.document_pages`, `public.citations` and
`storage.objects` under a role with full visibility.

Read the restored objects back from the isolated Storage target into a fresh
private directory with the same three bucket subdirectories used by the backup
tool. Keep the `manifest_sha256` from the successful signature-verified
`unpack` receipt. Compare the exact keys, sizes and streamed bytes against that
manifest:

```powershell
& $python scripts/portable-backup.py verify-readback --manifest-sha256 $verifiedManifestSha $unpackedManifest $readbackObjects
if ($LASTEXITCODE -ne 0) { throw 'Storage readback did not match the signed backup.' }
```

The command is local and read-only. Its receipt contains object and byte counts,
and the manifest digest. Missing, unexpected, redirected or changed objects
fail the gate. Use a fresh export from the restored target for this check,
independent of the unpacked payload tree.

Verify owner relationships, schema/grants/RLS, private bucket permissions and actual
object hashes before allowing reads. Load only trusted generated FAISS artifacts;
verify manifest, vector and page-image checksums and the original page numbers.
Run two-user authorization, source signing/expiry, conversation/citation history and
restart/reclaim/deletion probes. Start exactly one worker only after genuine private
AI readiness. Record observed restore time/data loss and failures; until a rehearsal
passes, RTO/RPO and restore capability are unverified.

## Inspect unmatched Storage objects

From the same private, fresh libpq operator connection described above, run the
[Storage inventory](../scripts/storage-inventory.sql) before investigating
orphaned data or an account deletion.

```powershell
psql -X -w -q --csv --set=ON_ERROR_STOP=on --file=scripts/storage-inventory.sql
if ($LASTEXITCODE -ne 0) { throw 'Storage inventory unavailable.' }
```

The read-only statement groups catalog rows from the three application buckets by
bucket and category. An empty catalog returns zero rows. It uses a 5 s statement
timeout, 500 ms lock timeout and the same fail-closed RLS setting as the queue
snapshot. An operator needs schema usage and cross-owner SELECT visibility for
`storage.objects(bucket_id,name)`, `documents(id,owner_id,storage_path,index_version)`,
`document_pages(owner_id,document_id,image_path)` and
`idempotency_requests(owner_id,operation,resource_ids)`. Only counts and
allowlisted bucket/category labels leave the query.

| Category | Meaning at the instant of the snapshot |
| --- | --- |
| `referenced` | Exact owned original, stored page path, or FAISS/manifest key of the document's published index version. |
| `document_prefix` | Object belongs to a known owner/document prefix. Shared page keys and in-progress or retired build versions can appear here. |
| `upload_reservation` | No document exists yet, but an owned upload reservation still retains this document ID, including failed uploads awaiting cleanup. |
| `owner_mismatch` | The document ID exists under a different owner from the key. Investigate as an ownership discrepancy. |
| `unrecognized_key` | The path differs from an application key layout. Investigate privately. |
| `untracked_prefix` | The canonical key has neither a matching document nor a retained reservation in this snapshot. Late writes can appear here. |

Use these counts for investigation. A zero count cannot establish erasure of a
particular user's bytes, and an unmatched key alone cannot authorize deletion.
Attempts that overlap a snapshot may still publish or commit remotely. Keep the
existing fenced document and reserved-upload cleanup procedures in charge of
mutation. Inspect missing bytes separately through the private checksum and
restore procedures.

Existing page keys are shared across retries, and an in-flight build may commit
late. Before an account drain, the operator must commit the account-write freeze
provided by migration 0003. Physical erasure of unmatched late writes requires
separate reconciliation.

### Prune retired index files for one ready document

Use the API service environment to inspect up to 32 candidate keys for an
operator-selected owner and document. From the bootstrapped repository root:

```powershell
& .\services\api\.venv\Scripts\python.exe -m pixelrag_api.prune_indexes --owner $ownerId --document $documentId
```

To remove a batch, rerun the command with `--apply`. The command rechecks all
conditions under a document lock and retains the lock through the Storage DELETE.
It declines a busy or non-ready document, including a scoped pending assistant
turn. Only exact `index.faiss` and `manifest.json` keys in obsolete canonical UUID
version directories are eligible. The current index and every version cited by a
persisted message are protected. The command reports counts and checks the DB
catalog again after Storage acknowledges the request. For an uncertain outcome
rerun the inspection. Repeat successful batches until the selected count is zero.

Apply mode verifies the managed Supabase project reference in both the DB
connection and the HTTPS Storage origin. It accepts a canonical direct DB host
or a Supavisor pooler with a project-qualified username and verifies the database
TLS certificate and hostname. Configure the trusted database CA in the server
environment. A custom origin whose project identity cannot be established
supports inspection only. This operation covers retired index objects of a ready
document. Absent documents, originals, page images and account erasure still
require their own lifecycle controls.

### Drain documents after an authorized account freeze

Run this private procedure only after migration 0003 has been reviewed and applied
to the intended deployment. In a separate operator transaction commit
`pixelrag_private.freeze_account(owner_uuid)` for the authorized account.
Use a privileged operator DB connection for inspection and scheduling. Holding
the gate row with `FOR SHARE` requires update privilege on the gate in addition
to read access. Keep the service role's existing gate grants.

```powershell
& .\services\api\.venv\Scripts\python.exe -m pixelrag_api.drain_account --owner $ownerId
```

Inspect the counts, then use `--apply` to submit at most 16 normal durable
document deletions. The command holds a share lock on the committed frozen marker
while each deletion commits. It preserves the existing build grace and active
cleanup leases. The scheduler rechecks the document and selected failure under
the document lock before queuing work. Apply mode uses the same managed-project binding and verified
DB TLS as index pruning. A timeout can leave earlier requests committed. Inspect
again before continuing. Use the already configured worker to process queued jobs.
If the latest deletion attempt failed after becoming eligible, inspect its cause,
then run the same command with `--retry-failed` to preview retries and add
`--apply` to submit them. Repeated ordinary runs preserve terminal errors.

Counts include owned documents, active jobs, expired leases, deleting documents
without an active job, retained/pending requests, unresolved and stale upload
reservations, conversations, and object names in the owner's prefix of the three
private buckets. These counts support investigation during the drain. Account
finalization requires separate authorization, completed job/reservation recovery,
review of remaining owned records, and independent object/late-write reconciliation.
The command neither contacts Storage nor deletes Auth identities.

### Reconcile unmatched Storage objects after a drain

Use the same verified owner and operator connection after document and job
cleanup and reservation recovery have finished. Confirm the application buckets
are unversioned in the target project and pause any external writes to the owner's
prefix. Wait at least 61 minutes after the committed freeze and the latest object
update. That covers the configured maximum build deadline and worker grace.
Recheck the private inventory after any unconfirmed remote operation.

```powershell
& .\services\api\.venv\Scripts\python.exe -m pixelrag_api.prune_frozen_orphans --owner $ownerId
```

The command reports up to 32 eligible keys by count. An authorized operator can
add `--apply` to remove that batch through Storage and verify point-in-time
catalog absence. The freeze stays locked throughout the batch. The check rejects
remaining owner documents, jobs or unresolved requests and skips fresh, archived,
duplicate, malformed and foreign-owned entries. Review any remaining objects
and provider/version history separately. Account finalization still requires
session revocation, retained account-record review and reconciliation of any
late writes or retained copies. [Storage deletion and versioning](https://supabase.com/docs/guides/storage/management/delete-objects)

### Finish retiring a frozen account

Use a private operator connection to the verified project. Keep external writes
to the account paused, reconcile late operations and provider version history,
and review the applicable retention requirements before applying this step.

```powershell
& .\services\api\.venv\Scripts\python.exe -m pixelrag_api.finalize_account --owner $ownerId
& .\services\api\.venv\Scripts\python.exe -m pixelrag_api.finalize_account --owner $ownerId --apply --confirm-owner $ownerId
```

Apply mode retires bounded batches of terminal messages, empty conversations and
resolved request records. Check the receipt after each batch. It rejects an
unfrozen or recently frozen account, pending work, unresolved uploads, any
application-bucket object under the owner prefix, and Storage objects owned by that
user in any bucket. A catalog change observed during the batch rolls back the
application changes. Both modes require verified DB TLS, managed-project binding
and full catalog visibility.

After `ready_for_auth_removal`, the authorized project operator can remove that
UUID through Supabase Auth administration. Then rerun inspection and require
`auth_absent`. This result confirms the catalog snapshot. Account for the expiry
of issued JWTs and previously signed URLs, external copies, and backup retention
in the separate offboarding record. [Supabase user deletion and session behavior](https://supabase.com/docs/guides/auth/managing-user-data)

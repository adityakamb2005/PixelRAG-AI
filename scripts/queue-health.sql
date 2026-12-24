-- Run on a fresh private operator connection. Fail if RLS would hide any rows.
begin read only;
set local row_security = off;
set local search_path = pg_catalog;
set local statement_timeout = '5s';
set local lock_timeout = '500ms';

-- Sample once after acquiring the SELECT snapshot. A visible row may have
-- committed after BEGIN or after the SELECT started.
with measurement as materialized (
  select clock_timestamp() as observed_at
), classified as (
  select j.status, j.available_at, j.attempt, j.lease_expires_at, observed_at,
    j.kind = 'ingest' and g.frozen_at is not null as frozen_ingest
  from public.processing_jobs j left join pixelrag_private.account_write_gates g
    on g.owner_id=j.owner_id
  cross join measurement
  where j.status in ('queued', 'rendering', 'embedding', 'indexing')
     or (j.status = 'failed' and j.finished_at between observed_at - interval '24 hours' and observed_at)
), jobs as (
  select
    count(*) filter (where not frozen_ingest and status = 'queued' and available_at <= observed_at) as due_jobs,
    floor(extract(epoch from max(observed_at) - min(available_at)
      filter (where not frozen_ingest and status = 'queued' and available_at <= observed_at)))::bigint as oldest_due_seconds,
    count(*) filter (where not frozen_ingest and status = 'queued' and available_at > observed_at) as delayed_jobs,
    count(*) filter (where not frozen_ingest and status = 'queued' and attempt > 0) as queued_retries,
    count(*) filter (where not frozen_ingest and status in ('rendering', 'embedding', 'indexing')
      and lease_expires_at > observed_at) as leased_jobs,
    count(*) filter (where not frozen_ingest and status in ('rendering', 'embedding', 'indexing')
      and lease_expires_at <= observed_at) as expired_leases,
    count(*) filter (where status = 'failed') as failed_jobs_24h,
    count(*) filter (where frozen_ingest and status <> 'failed') as frozen_ingest_jobs
  from classified
), deletions as (
  select count(*) as deleting_documents,
    floor(extract(epoch from max(observed_at) - min(updated_at)))::bigint as oldest_deleting_update_seconds
  from public.documents cross join measurement
  where status = 'deleting'
)
select jobs.*, deletions.* from jobs cross join deletions;
commit;

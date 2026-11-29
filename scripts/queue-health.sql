-- Run on a fresh private operator connection. Fail if RLS would limit either table.
begin read only;
set local row_security = off;
set local search_path = pg_catalog;
set local statement_timeout = '5s';
set local lock_timeout = '500ms';

with jobs as (
  select
    count(*) filter (where status = 'queued' and available_at <= now()) as due_jobs,
    floor(extract(epoch from now() - min(available_at)
      filter (where status = 'queued' and available_at <= now())))::bigint as oldest_due_seconds,
    count(*) filter (where status = 'queued' and available_at > now()) as delayed_jobs,
    count(*) filter (where status = 'queued' and attempt > 0) as queued_retries,
    count(*) filter (where status in ('rendering', 'embedding', 'indexing')
      and lease_expires_at > now()) as leased_jobs,
    count(*) filter (where status in ('rendering', 'embedding', 'indexing')
      and lease_expires_at <= now()) as expired_leases,
    count(*) filter (where status = 'failed') as failed_jobs_24h
  from public.processing_jobs
  where status in ('queued', 'rendering', 'embedding', 'indexing')
     or (status = 'failed' and finished_at between now() - interval '24 hours' and now())
), deletions as (
  select count(*) as deleting_documents,
    floor(extract(epoch from now() - min(updated_at)))::bigint as oldest_deleting_update_seconds
  from public.documents
  where status = 'deleting'
)
select jobs.*, deletions.* from jobs cross join deletions;
commit;

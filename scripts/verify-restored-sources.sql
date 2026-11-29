-- Check a restored live-document catalog against an independently retained count.
-- Supply the expected number through the documented operator session setting.
begin read only;
set local row_security = off;
set local search_path = pg_catalog;
set local statement_timeout = '5s';
set local lock_timeout = '500ms';

do $$
declare
  expected text := current_setting('pixelrag.expected_ready_documents', true);
  observed bigint;
  broken_maps bigint;
  missing_objects bigint;
begin
  if expected is null or expected !~ '^(0|[1-9][0-9]{0,17})$' then
    raise exception 'A retained count of ready documents is required';
  end if;
  with ready as (
    select id, owner_id, storage_path, index_version, page_count from public.documents where status='ready'
  ), pages as (
    select p.document_id, p.owner_id, p.page_number, p.image_path
    from public.document_pages p join ready d on d.id=p.document_id and d.owner_id=p.owner_id
  ), incomplete as (
    select d.id from ready d left join pages p on p.document_id=d.id and p.owner_id=d.owner_id
    group by d.id, d.page_count
    having count(p.page_number) <> d.page_count or min(p.page_number) <> 1 or max(p.page_number) <> d.page_count
  ), versions as (
    select owner_id, id, index_version from ready
    union
    select c.owner_id, c.document_id, c.index_version from public.citations c
    join ready d on d.id=c.document_id and d.owner_id=c.owner_id
  ), required_objects as (
    select 'documents' as bucket_id, storage_path as name from ready
    union all select 'page-images', image_path from pages
    union all select 'retrieval-artifacts', v.owner_id || '/' || v.id || '/' || v.index_version || '/' || f.name
      from versions v cross join (values ('manifest.json'), ('index.faiss')) f(name)
  )
  select (select count(*) from ready), (select count(*) from incomplete), count(*)
    into observed, broken_maps, missing_objects from required_objects r
    where not exists (select from storage.objects o where o.bucket_id=r.bucket_id and o.name=r.name);

  if observed <> expected::bigint or broken_maps <> 0 or missing_objects <> 0 then
    raise exception 'Restored ready catalog mismatch: documents %, incomplete page maps %, missing objects %',
      observed, broken_maps, missing_objects;
  end if;
end;
$$;
commit;

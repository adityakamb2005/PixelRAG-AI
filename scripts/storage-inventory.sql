-- Private operator inventory. Counts are observations of Storage catalog metadata.
begin read only;
set local row_security = off;
set local search_path = pg_catalog;
set local statement_timeout = '5s';
set local lock_timeout = '500ms';

with pattern as (
  select '[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}' as uuid
), objects as (
  select o.bucket_id, o.name,
    regexp_match(o.name, '^(' || p.uuid || ')/(' || p.uuid || ')/(.+)$') as parts,
    p.uuid
  from storage.objects o cross join pattern p
  where o.bucket_id in ('documents', 'page-images', 'retrieval-artifacts')
), classified as (
  select o.bucket_id,
    case
      when o.parts is null or not (
        (o.bucket_id = 'documents' and o.parts[3] = 'original.pdf') or
        (o.bucket_id = 'page-images' and o.parts[3] ~ ('^' || o.uuid || '[.]png$')) or
        (o.bucket_id = 'retrieval-artifacts' and o.parts[3] ~ ('^' || o.uuid || '/(manifest[.]json|index[.]faiss)$'))
      ) then 'unrecognized_key'
      when d.id is not null and d.owner_id <> o.parts[1]::uuid then 'owner_mismatch'
      when d.storage_path = o.name and o.bucket_id = 'documents' then 'referenced'
      when o.bucket_id = 'page-images' and exists (
        select 1 from public.document_pages p
        where p.owner_id = d.owner_id and p.document_id = d.id and p.image_path = o.name
      ) then 'referenced'
      when o.bucket_id = 'retrieval-artifacts' and
        split_part(o.parts[3], '/', 1) = d.index_version::text then 'referenced'
      when d.id is not null then 'document_prefix'
      when exists (
        select 1 from public.idempotency_requests r
        where r.owner_id = o.parts[1]::uuid and r.operation = 'upload_document'
          and r.resource_ids->>'document_id' = o.parts[2]
      ) then 'upload_reservation'
      else 'untracked_prefix'
    end as category
  from objects o left join public.documents d on d.id = o.parts[2]::uuid
)
select bucket_id, category, count(*) as objects
from classified
group by bucket_id, category
order by bucket_id, category;
commit;

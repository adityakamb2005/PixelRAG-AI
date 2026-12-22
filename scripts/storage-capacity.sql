-- Project-wide logical Storage size. Use a private operator with unfiltered access.
begin read only;
set local row_security = off;
set local search_path = pg_catalog;
set local statement_timeout = '5s';
set local lock_timeout = '500ms';

with measured as (
  select bucket_id, case
    when metadata->>'size' ~ '^[0-9]{1,19}$'
      then (metadata->>'size')::numeric
  end as size_bytes
  from storage.objects
), valid_sizes as (
  select bucket_id, case when size_bytes <= 9223372036854775807 then size_bytes end as size_bytes
  from measured
)
select json_build_object(
  'project_objects', count(*),
  'invalid_size_objects', count(*) filter (where size_bytes is null),
  'project_bytes', coalesce(sum(size_bytes), 0),
  'generated_bytes', coalesce(sum(size_bytes) filter (where bucket_id in ('page-images', 'retrieval-artifacts')), 0)
) as capacity
from valid_sizes;

commit;

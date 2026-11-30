-- Read-only catalog/bucket checks. Run as the migration owner after migration 0003.
-- No application content, credentials, object paths or signed URLs are selected.
do $$
declare
  table_name text;
  tables constant text[] := array['documents','document_pages','processing_jobs',
    'conversations','conversation_documents','messages','citations','idempotency_requests'];
  index_name text;
  role_name text;
begin
  perform pg_catalog.set_config('search_path', 'pg_catalog', true);
  foreach table_name in array tables loop
    if not exists (select 1 from pg_class c join pg_namespace n on n.oid = c.relnamespace
      where n.nspname = 'public' and c.relname = table_name and c.relkind = 'r' and c.relrowsecurity) then
      raise exception 'Missing application table or disabled RLS: %', table_name;
    end if;
    if has_table_privilege('anon', 'public.' || table_name, 'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
      or has_table_privilege('authenticated', 'public.' || table_name, 'INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER') then
      raise exception 'Browser table privileges are too broad: %', table_name;
    end if;
    if not has_table_privilege('service_role', 'public.' || table_name, 'SELECT')
      or not has_table_privilege('service_role', 'public.' || table_name, 'INSERT')
      or not has_table_privilege('service_role', 'public.' || table_name, 'UPDATE')
      or not has_table_privilege('service_role', 'public.' || table_name, 'DELETE') then
      raise exception 'Missing server table privileges: %', table_name;
    end if;
    if table_name = 'idempotency_requests' then
      if has_table_privilege('authenticated', 'public.' || table_name, 'SELECT') then
        raise exception 'Idempotency data is exposed';
      end if;
    elsif not has_table_privilege('authenticated', 'public.' || table_name, 'SELECT')
      or not exists (select 1 from pg_policies where schemaname = 'public' and tablename = table_name
        and policyname = 'owner_select' and cmd = 'SELECT' and 'authenticated' = any(roles)
        and qual like '%auth.uid()%' and qual like '%owner_id%') then
      raise exception 'Missing owner SELECT policy: %', table_name;
    end if;
  end loop;
  foreach role_name in array array['anon','authenticated','service_role'] loop
    if has_function_privilege(role_name, 'pixelrag_private.freeze_account(uuid)', 'EXECUTE')
      or has_function_privilege(role_name, 'pixelrag_private.require_writable_owner()', 'EXECUTE')
      or has_table_privilege(role_name, 'pixelrag_private.account_write_gates',
                             'INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
      or has_schema_privilege(role_name, 'pixelrag_private', 'CREATE') then
      raise exception 'Account write gate grants are too broad for %', role_name;
    end if;
    if has_schema_privilege(role_name, 'pixelrag_private', 'USAGE') <> (role_name='service_role')
      or has_table_privilege(role_name, 'pixelrag_private.account_write_gates', 'SELECT') <> (role_name='service_role')
      or has_function_privilege(role_name, 'pixelrag_private.admit_write(uuid)', 'EXECUTE') <> (role_name='service_role') then
      raise exception 'Account write gate access differs for %', role_name;
    end if;
  end loop;
  if exists (
    select from (values ('pixelrag_private.freeze_account(uuid)'::regprocedure, false),
                        ('pixelrag_private.admit_write(uuid)'::regprocedure, true),
                        ('pixelrag_private.require_writable_owner()'::regprocedure, true))
      as expected(function_oid, runs_as_owner)
    join pg_proc p on p.oid=expected.function_oid
    where p.prosecdef<>expected.runs_as_owner
      or not coalesce(p.proconfig @> array['search_path=""'], false)
      or exists (
        select from aclexplode(coalesce(p.proacl, acldefault('f', p.proowner))) as a
        where a.privilege_type='EXECUTE' and a.grantee<>p.proowner
          and not (p.oid='pixelrag_private.admit_write(uuid)'::regprocedure
                   and a.grantee='service_role'::regrole and not a.is_grantable)
      )
  ) then
    raise exception 'Account write gate function security differs from the reviewed schema';
  end if;
  if not (select relrowsecurity from pg_class where oid='pixelrag_private.account_write_gates'::regclass)
    or exists (
      select 1 from (
        select unnest(tables) as rel, 'account_admission' as trg
        union all select 'documents', 'account_publication'
        union all select unnest(array['processing_jobs','messages','idempotency_requests']), 'account_progress'
      ) expected where not exists (
        select from pg_trigger t where t.tgrelid=('public.' || expected.rel)::regclass
          and t.tgname=expected.trg and t.tgenabled in ('O','A') and not t.tgisinternal
          and t.tgfoid='pixelrag_private.require_writable_owner()'::regprocedure
      )
    ) then
    raise exception 'Account write gate is incomplete or disabled';
  end if;
  -- Eight composite ownership FKs protect pages, jobs, scope, messages and citations.
  if (select count(*) from pg_constraint c
    where c.contype = 'f' and c.connamespace = 'public'::regnamespace
      and c.conrelid in (select ('public.' || unnest(tables))::regclass)
      and c.convalidated and cardinality(c.conkey) > 1
      and exists (select 1 from pg_attribute a where a.attrelid = c.conrelid
        and a.attnum = any(c.conkey) and a.attname = 'owner_id')
      and exists (select 1 from pg_attribute a where a.attrelid = c.confrelid
        and a.attnum = any(c.confkey) and a.attname = 'owner_id')) <> 8 then
    raise exception 'Composite ownership foreign keys differ from the reviewed schema';
  end if;
  foreach index_name in array array['documents_owner_created_idx','document_pages_owner_idx',
    'processing_jobs_one_active_idx','processing_jobs_claim_idx','processing_jobs_expired_idx',
    'processing_jobs_owner_idx','conversations_owner_created_idx','conversation_documents_document_idx',
    'conversation_documents_owner_idx','messages_conversation_created_idx','messages_owner_idx',
    'citations_owner_idx','citations_page_idx','idempotency_requests_expiry_idx',
    'messages_one_pending_turn_idx','messages_pending_recovery_idx','idempotency_requests_active_idx'] loop
    if not exists (select 1 from pg_index i join pg_class c on c.oid = i.indexrelid
      where c.relnamespace = 'public'::regnamespace and c.relname = index_name and i.indisvalid) then
      raise exception 'Missing or invalid runtime index: %', index_name;
    end if;
  end loop;
  if (select count(*) from pg_constraint where conrelid = 'public.idempotency_requests'::regclass
    and contype = 'u' and pg_get_constraintdef(oid) = 'UNIQUE (owner_id, operation, key)') <> 1 then
    raise exception 'Missing idempotency uniqueness';
  end if;
  if has_function_privilege('anon', 'public.enqueue_document(uuid,uuid)', 'EXECUTE')
    or has_function_privilege('authenticated', 'public.enqueue_document(uuid,uuid)', 'EXECUTE')
    or not has_function_privilege('service_role', 'public.enqueue_document(uuid,uuid)', 'EXECUTE') then
    raise exception 'Queue function grants differ from the reviewed schema';
  end if;
  if (select count(*) from storage.buckets where id in ('documents','page-images','retrieval-artifacts')
    and public = false) <> 3 then
    raise exception 'Required private buckets are missing or public';
  end if;
  if not exists (select 1 from pg_policies where schemaname = 'storage' and tablename = 'objects'
    and policyname = 'pixelrag_private_buckets_guard' and permissive = 'RESTRICTIVE'
    and cmd = 'ALL' and 'anon' = any(roles) and 'authenticated' = any(roles)
    and qual is not null and with_check is not null) then
    raise exception 'Missing restrictive private-storage guard';
  end if;
  if not exists (select 1 from pg_class where oid = 'storage.objects'::regclass and relrowsecurity) then
    raise exception 'Storage object RLS is disabled';
  end if;
end;
$$;
select 'PixelRAG schema checks passed; live Auth/Storage and concurrency tests still required.' as result;

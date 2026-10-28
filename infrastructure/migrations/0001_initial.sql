-- Target: a fresh Supabase PostgreSQL project (auth/storage schemas already exist).
-- Apply once with a database migration owner. Never run this against plain Postgres
-- without the test-only Supabase role/schema stubs described in docs/database.md.
begin;

create table public.documents (
  id uuid primary key default gen_random_uuid(),
  owner_id uuid not null references auth.users(id) on delete restrict,
  title text not null check (char_length(title) between 1 and 200),
  filename text not null check (char_length(filename) between 1 and 255),
  content_type text not null default 'application/pdf' check (content_type = 'application/pdf'),
  byte_size bigint not null check (byte_size between 1 and 52428800),
  sha256 text not null check (sha256 ~ '^[0-9a-f]{64}$'),
  storage_path text not null unique,
  status text not null default 'upload_pending'
    check (status in ('upload_pending','queued','processing','ready','failed','deleting')),
  page_count integer check (page_count between 1 and 100),
  index_version uuid,
  pipeline_fingerprint text,
  model_metadata jsonb not null default '{}'::jsonb check (jsonb_typeof(model_metadata) = 'object'),
  error_code text check (error_code ~ '^[A-Z][A-Z0-9_]{0,63}$'),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (id, owner_id),
  check (storage_path = owner_id::text || '/' || id::text || '/original.pdf'),
  check (status <> 'ready' or
    (page_count is not null and index_version is not null and pipeline_fingerprint is not null))
);
create index documents_owner_created_idx on public.documents(owner_id, created_at desc, id);

create table public.document_pages (
  id uuid primary key default gen_random_uuid(),
  document_id uuid not null,
  owner_id uuid not null,
  page_number integer not null check (page_number between 1 and 100),
  image_path text not null unique,
  width integer not null check (width > 0),
  height integer not null check (height > 0),
  image_sha256 text not null check (image_sha256 ~ '^[0-9a-f]{64}$'),
  created_at timestamptz not null default now(),
  foreign key (document_id, owner_id) references public.documents(id, owner_id) on delete cascade,
  unique (document_id, page_number),
  unique (id, document_id, owner_id),
  check (image_path = owner_id::text || '/' || document_id::text || '/' || id::text || '.png')
);
create index document_pages_owner_idx on public.document_pages(owner_id);

create table public.processing_jobs (
  id uuid primary key default gen_random_uuid(),
  document_id uuid not null,
  owner_id uuid not null,
  kind text not null default 'ingest' check (kind in ('ingest','delete')),
  status text not null default 'queued'
    check (status in ('queued','rendering','embedding','indexing','completed','failed')),
  attempt integer not null default 0 check (attempt between 0 and 3),
  max_attempts integer not null default 3 check (max_attempts between 1 and 3),
  available_at timestamptz not null default now(),
  lease_token uuid,
  lease_expires_at timestamptz,
  worker_id text,
  error_code text check (error_code ~ '^[A-Z][A-Z0-9_]{0,63}$'),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  finished_at timestamptz,
  foreign key (document_id, owner_id) references public.documents(id, owner_id) on delete cascade,
  unique (id, document_id, owner_id),
  check (attempt <= max_attempts),
  check ((lease_token is null) = (lease_expires_at is null)),
  check (status not in ('rendering','embedding','indexing') or lease_token is not null),
  check (status not in ('completed','failed') or finished_at is not null)
);
create unique index processing_jobs_one_active_idx on public.processing_jobs(document_id)
  where status in ('queued','rendering','embedding','indexing');
create index processing_jobs_claim_idx on public.processing_jobs(available_at, created_at)
  where status = 'queued';
create index processing_jobs_expired_idx on public.processing_jobs(lease_expires_at)
  where status in ('rendering','embedding','indexing');
create index processing_jobs_owner_idx on public.processing_jobs(owner_id, created_at desc);

create table public.conversations (
  id uuid primary key default gen_random_uuid(),
  owner_id uuid not null references auth.users(id) on delete restrict,
  title text not null default 'New conversation' check (char_length(title) between 1 and 200),
  scope_invalidated_at timestamptz,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (id, owner_id)
);
create index conversations_owner_created_idx on public.conversations(owner_id, created_at desc, id);

create table public.conversation_documents (
  conversation_id uuid not null,
  document_id uuid not null,
  owner_id uuid not null,
  primary key (conversation_id, document_id),
  unique (conversation_id, document_id, owner_id),
  foreign key (conversation_id, owner_id) references public.conversations(id, owner_id) on delete cascade,
  foreign key (document_id, owner_id) references public.documents(id, owner_id) on delete cascade
);
create index conversation_documents_document_idx on public.conversation_documents(document_id, owner_id);
create index conversation_documents_owner_idx on public.conversation_documents(owner_id);

create table public.messages (
  id uuid primary key default gen_random_uuid(),
  conversation_id uuid not null,
  owner_id uuid not null,
  role text not null check (role in ('user','assistant')),
  status text not null check (status in ('pending','completed','failed')),
  answer_status text check (answer_status in ('grounded','insufficient_evidence')),
  content text not null default '' check (char_length(content) <= 32000),
  error_code text check (error_code ~ '^[A-Z][A-Z0-9_]{0,63}$'),
  generation_metadata jsonb not null default '{}'::jsonb
    check (jsonb_typeof(generation_metadata) = 'object'),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  foreign key (conversation_id, owner_id) references public.conversations(id, owner_id) on delete cascade,
  unique (id, conversation_id, owner_id, role),
  check (role <> 'user' or (status = 'completed' and answer_status is null and char_length(content) between 1 and 8000)),
  check (role <> 'assistant' or status <> 'completed' or answer_status is not null),
  check (status = 'completed' or answer_status is null),
  check (status <> 'completed' or char_length(content) > 0)
);
create index messages_conversation_created_idx on public.messages(conversation_id, created_at, id);
create index messages_owner_idx on public.messages(owner_id);

create table public.citations (
  id uuid primary key default gen_random_uuid(),
  message_id uuid not null,
  conversation_id uuid not null,
  owner_id uuid not null,
  message_role text not null default 'assistant' check (message_role = 'assistant'),
  document_id uuid not null,
  page_id uuid not null,
  label integer not null check (label between 1 and 10),
  score double precision not null check (score between -1 and 1),
  index_version uuid not null,
  created_at timestamptz not null default now(),
  unique (message_id, label),
  foreign key (message_id, conversation_id, owner_id, message_role)
    references public.messages(id, conversation_id, owner_id, role) on delete cascade,
  foreign key (conversation_id, document_id, owner_id)
    references public.conversation_documents(conversation_id, document_id, owner_id) on delete cascade,
  foreign key (page_id, document_id, owner_id)
    references public.document_pages(id, document_id, owner_id) on delete cascade
);
create index citations_owner_idx on public.citations(owner_id);
create index citations_page_idx on public.citations(page_id, document_id, owner_id);

create table public.idempotency_requests (
  id uuid primary key default gen_random_uuid(),
  owner_id uuid not null references auth.users(id) on delete restrict,
  key uuid not null,
  operation text not null check (operation in ('upload_document','create_message')),
  request_sha256 text not null check (request_sha256 ~ '^[0-9a-f]{64}$'),
  status text not null default 'in_progress' check (status in ('in_progress','completed','failed')),
  resource_ids jsonb not null default '{}'::jsonb check (jsonb_typeof(resource_ids) = 'object'),
  response_status integer check (response_status between 200 and 599),
  -- Persist IDs + safe response only. Never store signed URLs, JWTs, keys, PDF bytes.
  response_body jsonb check (jsonb_typeof(response_body) = 'object'),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  expires_at timestamptz not null default (now() + interval '24 hours'),
  unique (owner_id, operation, key),
  check (status = 'in_progress' or response_status is not null)
);
create index idempotency_requests_expiry_idx on public.idempotency_requests(expires_at);

-- IDs/ownership/source-page mappings cannot change underneath persisted citations.
create function public.reject_page_mutation() returns trigger
language plpgsql set search_path = '' as $$
begin
  raise exception 'Document pages are immutable; create a new document to replace source content';
end;
$$;
create trigger document_pages_immutable before update on public.document_pages
  for each row execute function public.reject_page_mutation();

-- Removing a source must never silently narrow an existing conversation scope.
-- Parent conversation deletion is harmless: no surviving row remains to update.
create function public.invalidate_conversation_scope() returns trigger
language plpgsql set search_path = '' as $$
begin
  update public.conversations
    set scope_invalidated_at = coalesce(scope_invalidated_at, now())
    where id = old.conversation_id and owner_id = old.owner_id;
  return old;
end;
$$;
create trigger conversation_documents_removed after delete on public.conversation_documents
  for each row execute function public.invalidate_conversation_scope();

create function public.touch_updated_at() returns trigger
language plpgsql set search_path = '' as $$
begin
  new.updated_at = now();
  return new;
end;
$$;
create trigger documents_updated_at before update on public.documents
  for each row execute function public.touch_updated_at();
create trigger processing_jobs_updated_at before update on public.processing_jobs
  for each row execute function public.touch_updated_at();
create trigger conversations_updated_at before update on public.conversations
  for each row execute function public.touch_updated_at();
create trigger messages_updated_at before update on public.messages
  for each row execute function public.touch_updated_at();
create trigger idempotency_requests_updated_at before update on public.idempotency_requests
  for each row execute function public.touch_updated_at();

-- Called only after API verifies ownership, stored bytes, PDF header and limits.
-- Retry preserves old terminal jobs; active-job uniqueness prevents duplicate work.
create function public.enqueue_document(p_document_id uuid, p_owner_id uuid)
returns public.processing_jobs language plpgsql security invoker set search_path = '' as $$
declare
  v_document public.documents;
  v_job public.processing_jobs;
begin
  select * into v_document from public.documents
    where id = p_document_id and owner_id = p_owner_id for update;
  if not found then
    raise exception 'Document not found' using errcode = 'P0002';
  end if;
  if v_document.status not in ('upload_pending','failed') then
    raise exception 'Document cannot be queued from its current state' using errcode = '55000';
  end if;
  insert into public.processing_jobs(document_id, owner_id)
    values (p_document_id, p_owner_id) returning * into v_job;
  update public.documents set status = 'queued', error_code = null
    where id = p_document_id and owner_id = p_owner_id;
  return v_job;
end;
$$;

-- Explicit grants defeat permissive Supabase default privileges.
do $$
declare v_table text;
begin
  foreach v_table in array array['documents','document_pages','processing_jobs',
    'conversations','conversation_documents','messages','citations','idempotency_requests']
  loop
    execute format('alter table public.%I enable row level security', v_table);
    execute format('revoke all on table public.%I from public, anon, authenticated', v_table);
    execute format('grant all on table public.%I to service_role', v_table);
    -- Idempotency hashes/cache and provider metadata are internal to the API.
    if v_table <> 'idempotency_requests' then
      execute format('grant select on table public.%I to authenticated', v_table);
      execute format('create policy owner_select on public.%I for select to authenticated using ((select auth.uid()) = owner_id)', v_table);
    end if;
  end loop;
end;
$$;
revoke all on function public.enqueue_document(uuid, uuid) from public, anon, authenticated;
grant execute on function public.enqueue_document(uuid, uuid) to service_role;
revoke all on function public.reject_page_mutation() from public, anon, authenticated;
revoke all on function public.invalidate_conversation_scope() from public, anon, authenticated;
revoke all on function public.touch_updated_at() from public, anon, authenticated;

insert into storage.buckets(id, name, public, file_size_limit, allowed_mime_types) values
  ('documents','documents',false,52428800,array['application/pdf']),
  ('page-images','page-images',false,20971520,array['image/png']),
  ('retrieval-artifacts','retrieval-artifacts',false,null,null);

-- Restrictive guard also wins over unrelated permissive storage policies.
-- Signed capabilities minted by the trusted Storage service remain valid.
create policy pixelrag_private_buckets_guard on storage.objects as restrictive
  for all to anon, authenticated
  using (bucket_id not in ('documents','page-images','retrieval-artifacts'))
  with check (bucket_id not in ('documents','page-images','retrieval-artifacts'));

commit;

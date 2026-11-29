-- Private account offboarding control. Apply once, after 0002_runtime_guards.
begin;

create schema pixelrag_private;
revoke all on schema pixelrag_private from public, anon, authenticated, service_role;
grant usage on schema pixelrag_private to service_role;

create table pixelrag_private.account_write_gates (
  owner_id uuid primary key references auth.users(id) on delete cascade,
  frozen_at timestamptz
);
alter table pixelrag_private.account_write_gates enable row level security;
revoke all on pixelrag_private.account_write_gates from public, anon, authenticated, service_role;
grant select on pixelrag_private.account_write_gates to service_role;

-- The row lock is held until commit, so an operator freezing the owner must
-- wait for an admitted write to finish. Concurrent ordinary admissions share it.
create function pixelrag_private.admit_write(p_owner uuid) returns boolean
language plpgsql security definer set search_path = '' as $$
declare writable boolean;
begin
  select frozen_at is null into writable from pixelrag_private.account_write_gates
    where owner_id=p_owner for share;
  if not found then
    insert into pixelrag_private.account_write_gates(owner_id) values(p_owner)
      on conflict(owner_id) do nothing;
    select frozen_at is null into strict writable from pixelrag_private.account_write_gates
      where owner_id=p_owner for share;
  end if;
  return writable;
end;
$$;
revoke all on function pixelrag_private.admit_write(uuid) from public, anon, authenticated, service_role;
grant execute on function pixelrag_private.admit_write(uuid) to service_role;

-- Execute as a standalone operator transaction before draining documents and
-- jobs. The migration owner alone has execute privilege on this entry point.
create function pixelrag_private.freeze_account(p_owner uuid) returns timestamptz
language sql security invoker set search_path = '' as $$
  insert into pixelrag_private.account_write_gates as g(owner_id,frozen_at)
    values(p_owner,clock_timestamp()) on conflict(owner_id) do update
    set frozen_at=coalesce(g.frozen_at,excluded.frozen_at) returning frozen_at;
$$;
revoke all on function pixelrag_private.freeze_account(uuid) from public, anon, authenticated, service_role;

create function pixelrag_private.require_writable_owner() returns trigger
language plpgsql security definer set search_path = '' as $$
begin
  if not pixelrag_private.admit_write(new.owner_id) then
    raise exception using errcode='PR001', message='Account writes are unavailable.';
  end if;
  return new;
end;
$$;
revoke all on function pixelrag_private.require_writable_owner() from public, anon, authenticated, service_role;

-- Gate every new content object (including uploads before external writes).
-- The existing immutable-page, ownership, RLS and grant rules still apply.
create trigger account_admission before insert or update of title on public.documents
  for each row execute function pixelrag_private.require_writable_owner();
create trigger account_publication before update of status on public.documents
  for each row when (new.status not in ('deleting','failed'))
  execute function pixelrag_private.require_writable_owner();
create trigger account_admission before insert on public.document_pages
  for each row execute function pixelrag_private.require_writable_owner();
create trigger account_admission before insert or update of title on public.conversations
  for each row execute function pixelrag_private.require_writable_owner();
create trigger account_admission before insert on public.conversation_documents
  for each row execute function pixelrag_private.require_writable_owner();
create trigger account_admission before insert on public.processing_jobs
  for each row when (new.kind='ingest') execute function pixelrag_private.require_writable_owner();
create trigger account_progress before update on public.processing_jobs
  for each row when (new.kind='ingest' and new.status<>'failed')
  execute function pixelrag_private.require_writable_owner();
create trigger account_admission before insert on public.messages
  for each row execute function pixelrag_private.require_writable_owner();
create trigger account_progress before update on public.messages
  for each row when (new.status<>'failed') execute function pixelrag_private.require_writable_owner();
create trigger account_admission before insert on public.citations
  for each row execute function pixelrag_private.require_writable_owner();
create trigger account_admission before insert on public.idempotency_requests
  for each row execute function pixelrag_private.require_writable_owner();
create trigger account_progress before update on public.idempotency_requests
  for each row when (new.status<>'failed') execute function pixelrag_private.require_writable_owner();

commit;

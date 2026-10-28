begin;
alter table public.messages alter column created_at set default clock_timestamp();
create unique index messages_one_pending_turn_idx on public.messages(conversation_id)
  where role = 'assistant' and status = 'pending';
create index messages_pending_recovery_idx on public.messages(updated_at)
  where status = 'pending';
-- Efficient owner-scoped lease/state checks and pending request reconciliation.
create index idempotency_requests_active_idx on public.idempotency_requests(updated_at)
  where status = 'in_progress';
commit;

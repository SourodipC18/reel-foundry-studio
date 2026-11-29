begin;

create table public.source_analyses (
  job_id uuid primary key references public.render_jobs(id) on delete cascade,
  status text not null default 'queued' check (status in
    ('queued','restoring','scanning','transcribing','ranking','ready','failed')),
  progress smallint not null default 0 check (progress between 0 and 100),
  updated_at timestamptz not null default now(),
  attempts int not null default 0,
  lease uuid,
  lease_until timestamptz,
  detail text,
  duration_ms integer,
  coverage jsonb,
  candidates jsonb,
  wider_candidates jsonb,
  transcript jsonb,
  checkpoint jsonb
);

create index source_analyses_claim_idx
  on public.source_analyses(status, lease_until, updated_at);

alter table public.source_analyses enable row level security;
revoke all on public.source_analyses from public, anon, authenticated;
grant select (job_id, status, progress, detail, duration_ms, coverage, candidates, wider_candidates)
  on public.source_analyses to authenticated;
grant all on public.source_analyses to service_role;

create policy analysis_owner on public.source_analyses for select to authenticated
  using (exists (select 1 from public.render_jobs where id = job_id));

create function public.queue_analysis(p_job_id uuid) returns void
language plpgsql security definer set search_path = '' as $$
declare
  caller uuid := auth.uid();
begin
  if not public.has_studio_access() then raise exception 'This account needs a studio invitation.'; end if;
  if not exists (select 1 from public.render_jobs
    where id=p_job_id and user_id=caller and status='ready' and source->>'sha256' is not null)
  then raise exception 'Wait for a ready source before analyzing.'; end if;
  perform pg_advisory_xact_lock(hashtextextended(caller::text, 2));
  if exists (select 1 from public.source_analyses a join public.render_jobs j on j.id=a.job_id
    where j.user_id=caller and a.job_id<>p_job_id and a.status not in ('ready','failed'))
  then raise exception 'Finish the active analysis before starting another.'; end if;
  insert into public.source_analyses(job_id) values (p_job_id)
  on conflict (job_id) do update set status='queued', progress=0, detail=null,
    attempts=0, updated_at=now()
  where source_analyses.status='failed';
end $$;

revoke all on function public.queue_analysis(uuid) from public, anon;
grant execute on function public.queue_analysis(uuid) to authenticated;

create function public.claim_analysis() returns table (job_id uuid, lease uuid, source jsonb, checkpoint jsonb)
language plpgsql security definer set search_path = '' as $$
begin
  update public.source_analyses a set status='failed',
    detail='Worker interrupted repeatedly. Retry the analysis.',
    lease=null, lease_until=null, updated_at=now()
  where a.status not in ('queued','ready','failed') and a.lease_until < now() and a.attempts >= 3;
  return query
  with next_job as (
    select a.job_id from public.source_analyses a
    where a.status='queued' or (
      a.status not in ('ready','failed') and a.lease_until < now() and a.attempts < 3
    )
    order by a.updated_at for update skip locked limit 1
  ),
  claimed as (
    update public.source_analyses a set status='restoring', progress=0,
      attempts=a.attempts+1, lease=gen_random_uuid(),
      lease_until=now()+interval '3 minutes', updated_at=now(), detail=null
    from next_job n where a.job_id=n.job_id returning a.job_id, a.lease, a.checkpoint
  )
  select c.job_id,c.lease,j.source,c.checkpoint from claimed c join public.render_jobs j on j.id=c.job_id;
end $$;

revoke all on function public.claim_analysis() from public, anon, authenticated;
grant execute on function public.claim_analysis() to service_role;

notify pgrst, 'reload schema';
commit;

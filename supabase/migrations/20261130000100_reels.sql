begin;
alter table public.render_jobs add column reel_count smallint check(reel_count between 5 and 10);
grant select(reel_count) on public.render_jobs to authenticated;

create table public.reels (
  reel_id uuid primary key default gen_random_uuid(),
  job_id uuid not null references public.render_jobs on delete cascade,
  position smallint not null check(position between 1 and 10),
  candidate jsonb not null,
  status text not null default 'queued' check(status in ('queued','rendering','ready','failed')),
  export_key text, subtitle_key text, lease uuid, lease_until timestamptz,
  updated_at timestamptz not null default now(), attempts smallint not null default 0,
  unique(job_id,position)
);
alter table public.reels enable row level security;
revoke all on public.reels from public, anon, authenticated;
grant select(reel_id,job_id,position,candidate,status,export_key,subtitle_key) on public.reels to authenticated;
grant all on public.reels to service_role;
create policy owner_reels on public.reels for select to authenticated
using(exists(select 1 from public.render_jobs j where j.id=job_id));
create policy owner_reel_download on storage.objects for select to authenticated
using(bucket_id='foundry-media' and exists(select 1 from public.reels r
  where r.status='ready' and storage.objects.name in (r.export_key,r.subtitle_key)));

create function public.prepare_reels(p_job uuid) returns void
language plpgsql security definer set search_path='' as $$
declare wanted integer;
begin
  select reel_count into wanted from public.render_jobs where id=p_job and status='ready';
  if wanted is null then return; end if;
  insert into public.source_analyses(job_id) values(p_job) on conflict do nothing;
  insert into public.reels(job_id,position,candidate)
    select p_job, pick.n, pick.c from public.source_analyses a,
      lateral jsonb_array_elements(a.candidates) with ordinality pick(c,n)
    where a.job_id=p_job and a.status='ready' and pick.n<=wanted
    on conflict(job_id,position) do nothing;
end $$;
create function public.on_reels_input_ready() returns trigger
language plpgsql security definer set search_path='' as $$
begin
  if tg_table_name='render_jobs' then perform public.prepare_reels(new.id);
  else perform public.prepare_reels(new.job_id); end if;
  return new;
end $$;
create trigger source_for_reels after update of status,reel_count on public.render_jobs
for each row when(new.status='ready' and new.reel_count is not null)
execute function public.on_reels_input_ready();
create trigger picks_for_reels after update of status on public.source_analyses
for each row when(new.status='ready') execute function public.on_reels_input_ready();

create function public.generate_reels(p_video_id text,p_count integer default 8) returns uuid
language plpgsql security definer set search_path='' as $$
declare project uuid;
begin
  if p_count is null or p_count not between 5 and 10 then raise exception 'Choose 5 to 10 Reels.'; end if;
  project := public.queue_source(p_video_id);
  update public.render_jobs set reel_count=p_count where id=project;
  update public.source_analyses set status='queued',progress=0,attempts=0,detail=null
    where job_id=project and status='failed';
  update public.reels set status='queued',attempts=0 where job_id=project and position<=p_count and status='failed';
  return project;
end $$;

create function public.claim_reel() returns table(reel_id uuid,lease uuid,source jsonb,words jsonb,candidate jsonb,job_id uuid)
language plpgsql security definer set search_path='' as $$
begin
  update public.reels r set status='failed',lease=null,lease_until=null
    where r.status='rendering' and r.lease_until<now() and r.attempts>=3;
  return query
    with next as (select r.reel_id from public.reels r join public.render_jobs j on j.id=r.job_id
      where r.position<=j.reel_count and (r.status='queued' or (r.status='rendering' and r.lease_until<now()))
      order by j.created_at,r.position for update of r skip locked limit 1),
    claimed as (update public.reels r set status='rendering',lease=gen_random_uuid(),
       attempts=r.attempts+1,lease_until=now()+interval '3 minutes',updated_at=now() from next n
       where r.reel_id=n.reel_id returning r.*)
    select c.reel_id,c.lease,j.source,a.transcript->'words',c.candidate,c.job_id
      from claimed c join public.render_jobs j on j.id=c.job_id join public.source_analyses a on a.job_id=c.job_id;
end $$;
revoke all on function public.prepare_reels(uuid),public.on_reels_input_ready(),public.claim_reel(),public.generate_reels(text,integer) from public,anon,authenticated;
grant execute on function public.claim_reel() to service_role;
grant execute on function public.generate_reels(text,integer) to authenticated;
notify pgrst,'reload schema';
commit;

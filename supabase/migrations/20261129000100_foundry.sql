begin;
create table public.studio_members (
  user_id uuid primary key references auth.users(id) on delete cascade
);
alter table public.studio_members enable row level security;
revoke all on public.studio_members from public, anon, authenticated;
grant all on public.studio_members to service_role;

create table public.render_jobs (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references auth.users(id) on delete cascade,
  video_id text not null check (video_id ~ '^[A-Za-z0-9_-]{11}$'),
  status text not null default 'queued' check (status in ('queued','acquiring','rendering','saving','ready','unavailable','failed')),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  lease uuid,
  lease_until timestamptz,
  attempts int not null default 0,
  title text,
  creator text,
  detail text,
  source jsonb,
  export_key text,
  unique(user_id, video_id)
);
create index render_jobs_claim_idx on public.render_jobs(status, lease_until, created_at);
alter table public.render_jobs enable row level security;
revoke all on public.render_jobs from public, anon, authenticated;
grant select (id,video_id,status,created_at,updated_at,title,creator,detail,export_key) on public.render_jobs to authenticated;
grant all on public.render_jobs to service_role;
create policy jobs_owner on public.render_jobs for select to authenticated using(user_id = (select auth.uid()));

create function public.queue_source(p_video_id text) returns uuid
language plpgsql security definer set search_path = '' as $$
declare
  caller uuid := auth.uid();
  existing public.render_jobs;
  result uuid;
begin
  if caller is null or not exists (select 1 from public.studio_members where user_id = caller) then
    raise exception 'This account needs a studio invitation.';
  end if;
  if p_video_id is null or p_video_id !~ '^[A-Za-z0-9_-]{11}$' then raise exception 'Invalid YouTube ID.'; end if;
  perform pg_advisory_xact_lock(hashtextextended(caller::text, 1));
  select * into existing from public.render_jobs where user_id=caller and video_id=p_video_id for update;
  if existing.id is not null and existing.status not in ('failed','unavailable') then return existing.id; end if;
  if (select count(*) from public.render_jobs where user_id=caller and status in ('queued','acquiring','rendering','saving')) >= 2 then
    raise exception 'Two jobs are already active in this workspace.';
  end if;
  if existing.id is not null then
    update public.render_jobs set status='queued', attempts=0, detail=null, updated_at=now() where id=existing.id;
    return existing.id;
  end if;
  insert into public.render_jobs(user_id,video_id) values(caller,p_video_id) returning id into result;
  return result;
end $$;
revoke all on function public.queue_source(text) from public, anon;
grant execute on function public.queue_source(text) to authenticated;

create function public.claim_render() returns setof public.render_jobs
language plpgsql security definer set search_path = '' as $$
begin
  update public.render_jobs set status='failed',detail='Worker interrupted repeatedly. Retry this source.',lease=null,lease_until=null,updated_at=now()
  where status in ('acquiring','rendering','saving') and lease_until < now() and attempts >= 3;
  return query
  with next_job as (
    select id from public.render_jobs
    where status='queued' or (status in ('acquiring','rendering','saving') and lease_until < now() and attempts < 3)
    order by created_at for update skip locked limit 1
  )
  update public.render_jobs j set status='acquiring', attempts=j.attempts+1, lease=gen_random_uuid(),
    lease_until=now()+interval '3 minutes',updated_at=now(),detail=null
  from next_job where j.id=next_job.id returning j.*;
end $$;
revoke all on function public.claim_render() from public, anon, authenticated;
grant execute on function public.claim_render() to service_role;

insert into storage.buckets(id,name,public,file_size_limit)
values ('foundry-media','foundry-media',false,50331648);
-- Readers can mint expiring links only for their own published export.
create policy foundry_export_read on storage.objects for select to authenticated
using(bucket_id='foundry-media' and exists(
  select 1 from public.render_jobs j where j.status='ready' and j.export_key=storage.objects.name
));
commit;

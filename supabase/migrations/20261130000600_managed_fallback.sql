begin;
alter table public.render_jobs add column allow_vizard boolean not null default false;
create table public.managed_batches(
  job_id uuid primary key references public.render_jobs on delete cascade,
  created_at timestamptz not null default now(), reserved_minutes integer not null check(reserved_minutes between 1 and 120),
  project_id text check(project_id ~ '^[0-9]{1,24}$'), detail text
);
alter table public.managed_batches enable row level security;
revoke all on public.managed_batches from public,anon,authenticated;
grant all on public.managed_batches to service_role;
grant select(job_id,project_id,detail) on public.managed_batches to authenticated;
create policy read_managed on public.managed_batches for select to authenticated using
  (public.has_studio_access() and exists(select from public.render_jobs j where j.id=job_id));

create function public.generate_with_fallback(p_video_id text,p_count integer,p_style text,p_frame text,p_game uuid,p_allow boolean)
returns uuid language plpgsql security definer set search_path='' as $$
declare project uuid;
begin
  project:=public.generate_styled_reels(p_video_id,p_count,p_style,p_frame,p_game);
  update public.render_jobs set allow_vizard=coalesce(p_allow,false) where id=project;
  return project;
end $$;

-- Record the spend before the external POST. A missing receipt is reconciled manually.
create function public.reserve_managed_batch(p_job uuid,p_lease uuid,p_minutes int,p_daily_limit int) returns boolean
language plpgsql security definer set search_path='' as $$
begin
  perform pg_advisory_xact_lock(847293);
  if p_minutes is null or p_minutes not between 1 and 120 or p_daily_limit is null or p_daily_limit < p_minutes
    or not exists(select from public.render_jobs where id=p_job and lease=p_lease and allow_vizard and status='acquiring' for update)
    or exists(select from public.managed_batches where job_id=p_job) then return false; end if;
  if (select coalesce(sum(reserved_minutes),0) from public.managed_batches where created_at >=
     (date_trunc('day',now() at time zone 'UTC') at time zone 'UTC'))+p_minutes > p_daily_limit then return false; end if;
  insert into public.managed_batches(job_id,reserved_minutes) values(p_job,p_minutes);
  return true;
end $$;
revoke all on function public.generate_with_fallback(text,int,text,text,uuid,boolean),public.reserve_managed_batch(uuid,uuid,int,int) from public,anon,authenticated;
grant execute on function public.generate_with_fallback(text,int,text,text,uuid,boolean) to authenticated;
grant execute on function public.reserve_managed_batch(uuid,uuid,int,int) to service_role;
notify pgrst,'reload schema';
commit;

begin;
alter table public.render_jobs drop constraint render_jobs_status_check,
  add constraint render_jobs_status_check check(status in ('queued','acquiring','rendering','saving','ready','unavailable','failed','cancelled'));
alter table public.source_analyses drop constraint source_analyses_status_check,
  add constraint source_analyses_status_check check(status in ('queued','restoring','scanning','transcribing','ranking','ready','failed','cancelled'));
alter table public.reels drop constraint reels_status_check,
  add constraint reels_status_check check(status in ('queued','rendering','ready','failed','cancelled'));
create or replace function public.queue_source(p_video_id text) returns uuid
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
  if existing.id is not null and existing.status not in ('failed','unavailable','cancelled') then return existing.id; end if;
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
create or replace function public.generate_reels(p_video_id text,p_count integer default 8) returns uuid
language plpgsql security definer set search_path='' as $$
declare project uuid;
begin
  if p_count is null or p_count not between 5 and 10 then raise exception 'Choose 5 to 10 Reels.'; end if;
  project := public.queue_source(p_video_id);
  update public.render_jobs set reel_count=p_count where id=project;
  update public.source_analyses set status='queued',progress=0,attempts=0,detail=null
    where job_id=project and status in ('failed','cancelled');
  update public.reels set status='queued',attempts=0 where job_id=project and position<=p_count and status in ('failed','cancelled');
  return project;
end $$;
create or replace function public.queue_analysis(p_job_id uuid) returns void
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
    where j.user_id=caller and a.job_id<>p_job_id and a.status not in ('ready','failed','cancelled'))
  then raise exception 'Finish the active analysis before starting another.'; end if;
  insert into public.source_analyses(job_id) values (p_job_id)
  on conflict (job_id) do update set status='queued', progress=0, detail=null,
    attempts=0, updated_at=now()
  where source_analyses.status in ('failed','cancelled');
end $$;

create function public.control_batch(p_job uuid, p_resume boolean) returns void
language plpgsql security definer set search_path='' as $$
declare project public.render_jobs;
begin
  if not public.has_studio_access() then raise exception 'Owner access required.'; end if;
  perform pg_advisory_xact_lock(hashtextextended(auth.uid()::text,1));
  select * into project from public.render_jobs
    where id=p_job and user_id=auth.uid() and reel_count is not null for update;
  if not found then raise exception 'Batch unavailable.'; end if;
  if p_resume then
    if project.status='cancelled' or exists(select from public.source_analyses where job_id=p_job and status='cancelled')
      or exists(select from public.reels where job_id=p_job and position<=project.reel_count and status='cancelled') then
      perform public.generate_reels(project.video_id, project.reel_count);
    end if;
  else
    update public.render_jobs set status='cancelled',lease=null,lease_until=null,updated_at=now()
      where id=p_job and status in ('queued','acquiring','rendering','saving');
    update public.source_analyses set status='cancelled',lease=null,lease_until=null,updated_at=now()
      where job_id=p_job and status not in ('ready','failed','cancelled');
    update public.reels set status='cancelled',lease=null,lease_until=null,updated_at=now()
      where job_id=p_job and status in ('queued','rendering');
  end if;
end $$;

-- Every new worker claim (including a recovery) consumes one unit. Heartbeats do not.
create table public.worker_usage(day date primary key, starts integer not null);
revoke all on public.worker_usage from public,anon,authenticated;
create function public.limit_worker_starts() returns trigger
language plpgsql security definer set search_path='' as $$
begin
  insert into public.worker_usage values ((now() at time zone 'UTC')::date,1)
    on conflict(day) do update set starts=public.worker_usage.starts+1
    where public.worker_usage.starts<100;
  if not found then return null; end if;
  return new;
end $$;
create trigger guard_source_start before update of lease on public.render_jobs for each row
  when (new.lease is not null and new.lease is distinct from old.lease) execute function public.limit_worker_starts();
create trigger guard_analysis_start before update of lease on public.source_analyses for each row
  when (new.lease is not null and new.lease is distinct from old.lease) execute function public.limit_worker_starts();
create trigger guard_reel_start before update of lease on public.reels for each row
  when (new.lease is not null and new.lease is distinct from old.lease) execute function public.limit_worker_starts();
create trigger guard_edit_start before update of lease on public.edit_renders for each row
  when (new.lease is not null and new.lease is distinct from old.lease) execute function public.limit_worker_starts();

create table public.media_reservations(bucket text, object_key text, bytes bigint not null, expires_at timestamptz not null,
  primary key(bucket,object_key));
revoke all on public.media_reservations from public,anon,authenticated;
create function public.media_usage() returns bigint language sql stable security definer set search_path='' as $$
  select coalesce(sum(greatest(s.bytes,r.bytes)),0)::bigint from
    (select bucket_id,name,coalesce((metadata->>'size')::bigint,0) bytes from storage.objects
      where bucket_id in ('foundry-media','foundry-gameplay')) s
    full join (select * from public.media_reservations where expires_at>now()) r
      on s.bucket_id=r.bucket and s.name=r.object_key
$$;
create function public.reserve_media(p_bucket text,p_key text,p_bytes bigint) returns void
language plpgsql security definer set search_path='' as $$
begin
  if p_bytes is null or p_bytes not between 1 and 50331648 or p_bucket not in ('foundry-media','foundry-gameplay')
    then raise exception 'Media object exceeds the file limit.'; end if;
  perform pg_advisory_xact_lock(9338255);
  delete from public.media_reservations where expires_at<=now();
  insert into public.media_reservations values(p_bucket,p_key,p_bytes,now()+interval '1 hour')
    on conflict(bucket,object_key) do update set bytes=excluded.bytes,expires_at=excluded.expires_at;
  if public.media_usage()>943718400 then raise exception 'The 900 MiB studio storage limit has been reached.'; end if;
end $$;
create function public.reserve_gameplay(p_key text) returns void language plpgsql security definer set search_path='' as $$
begin
  if not public.has_studio_access() or p_key !~ ('^'||auth.uid()::text||'/[a-f0-9-]{36}\.(mp4|webm)$')
    then raise exception 'Invalid gameplay upload.'; end if;
  -- Cover the entire bucket object limit, even for a client that understates file size.
  perform public.reserve_media('foundry-gameplay',p_key,50331648);
end $$;
create function public.gameplay_reserved(p_key text) returns boolean language sql stable security definer set search_path='' as $$
  select exists(select from public.media_reservations where bucket='foundry-gameplay' and object_key=p_key and expires_at>now())
$$;
alter policy upload_own_gameplay on storage.objects with check(bucket_id='foundry-gameplay' and public.has_studio_access()
  and name ~ ('^'||auth.uid()::text||'/[a-f0-9-]{36}\.(mp4|webm)$') and public.gameplay_reserved(name));
create function public.studio_usage() returns jsonb language sql stable security definer set search_path='' as $$
  select case when public.has_studio_access() then jsonb_build_object('starts',coalesce(
    (select starts from public.worker_usage where day=(now() at time zone 'UTC')::date),0),
    'limit',100,'reserved_bytes',public.media_usage(),'limit_bytes',943718400) end
$$;
revoke all on function public.limit_worker_starts(),public.media_usage(),public.reserve_media(text,text,bigint),
  public.control_batch(uuid,boolean),public.reserve_gameplay(text),public.gameplay_reserved(text),public.studio_usage() from public,anon,authenticated;
grant execute on function public.reserve_media(text,text,bigint) to service_role;
grant execute on function public.control_batch(uuid,boolean),public.reserve_gameplay(text),public.gameplay_reserved(text),
  public.studio_usage() to authenticated;
create function public.reserve_outputs(p_objects jsonb) returns void language plpgsql security definer set search_path='' as $$
declare obj record;
begin
  for obj in select * from jsonb_each_text(p_objects) loop
    perform public.reserve_media('foundry-media',obj.key,obj.value::bigint);
  end loop;
end $$;
revoke all on function public.reserve_outputs(jsonb) from public,anon,authenticated;
grant execute on function public.reserve_outputs(jsonb) to service_role;
notify pgrst,'reload schema';
commit;

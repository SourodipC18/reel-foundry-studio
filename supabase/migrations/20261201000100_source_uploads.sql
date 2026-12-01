begin;
alter table public.render_jobs alter column video_id drop not null;
alter table public.render_jobs add column upload_bytes bigint,
  add constraint source_kind_check check (
    (video_id is not null and upload_bytes is null) or
    (video_id is null and upload_bytes is not null and upload_bytes between 1 and 268435456)
  );
alter table public.render_jobs drop constraint render_jobs_status_check,
  add constraint render_jobs_status_check check(status in
    ('uploading','queued','acquiring','rendering','saving','ready','unavailable','failed','cancelled'));

create function public.upload_parts(p_job public.render_jobs)
returns table(object_key text, bytes bigint)
language sql immutable set search_path='' as $$
  select p_job.user_id||'/'||p_job.id||'/upload/source-'||lpad(i::text,4,'0'),
    least(16777216,p_job.upload_bytes-i*16777216)
  from generate_series(0, ((p_job.upload_bytes-1)/16777216)::int) i
$$;

create function public.begin_source_upload(p_id uuid,p_title text,p_bytes bigint,p_count int)
returns uuid language plpgsql security definer set search_path='' as $$
declare project public.render_jobs;
declare part record;
begin
  if not public.has_studio_access() then raise exception 'Owner access required.'; end if;
  if p_id is null or nullif(btrim(p_title),'') is null or length(p_title)>150
    or p_bytes is null or p_bytes not between 1 and 268435456 or p_count is null or p_count not between 5 and 10
    then raise exception 'Choose an MP4 up to 256 MiB and 5 to 10 Reels.'; end if;
  perform pg_advisory_xact_lock(hashtextextended(auth.uid()::text,1));
  select * into project from public.render_jobs where id=p_id and user_id=auth.uid();
  if found then
    if project.status='uploading' and project.upload_bytes=p_bytes then return project.id; end if;
    raise exception 'Upload ID is already in use.';
  end if;
  if (select count(*) from public.render_jobs where user_id=auth.uid() and
       (status in ('queued','acquiring','rendering','saving') or
        (status='uploading' and created_at > now()-interval '1 hour')))>=2 then
    raise exception 'Two source jobs are already active in this workspace.';
  end if;
  insert into public.render_jobs(id,user_id,status,title,creator,upload_bytes,reel_count)
    values(p_id,auth.uid(),'uploading',btrim(p_title),'MP4 upload',p_bytes,p_count) returning * into project;
  for part in select * from public.upload_parts(project) loop
    perform public.reserve_media('foundry-media',part.object_key,part.bytes);
  end loop;
  return project.id;
end $$;

create function public.accept_source_part(p_name text)
returns boolean language sql stable security definer set search_path='' as $$
  select exists(select from public.render_jobs j join public.media_reservations m
       on m.object_key=p_name and m.bucket='foundry-media' and m.expires_at>now()
       where j.user_id=auth.uid() and j.status='uploading'
       and p_name like j.user_id||'/'||j.id||'/upload/source-%')
$$;
create policy insert_source_part on storage.objects for insert to authenticated
with check(bucket_id='foundry-media' and public.has_studio_access() and public.accept_source_part(name));

create function public.finish_source_upload(p_id uuid,p_style text,p_frame text,p_game uuid)
returns void language plpgsql security definer set search_path='' as $$
declare project public.render_jobs;
declare game public.gameplay_presets;
begin
  if not public.has_studio_access() then raise exception 'Owner access required.'; end if;
  perform pg_advisory_xact_lock(hashtextextended(auth.uid()::text,1));
  select * into project from public.render_jobs where id=p_id and user_id=auth.uid() and upload_bytes is not null for update;
  if not found then raise exception 'Upload is unavailable.'; end if;
  if project.status not in ('uploading','failed','cancelled') then return; end if;
  if (project.status='uploading' and project.created_at < now()-interval '1 hour')
    or project.detail like 'MP4 upload expired%' then raise exception 'MP4 upload expired. Select the file and upload it again.'; end if;
  if coalesce(p_style,'') not in ('clean','bold') or coalesce(p_frame,'') not in ('fit','auto')
    then raise exception 'Invalid export settings.'; end if;
  if p_game is not null then
    select * into game from public.gameplay_presets where id=p_game and user_id=auth.uid();
    if not found then raise exception 'Gameplay preset is unavailable.'; end if;
  end if;
  if exists(select from public.upload_parts(project) part
      left join storage.objects obj on obj.bucket_id='foundry-media' and obj.name=part.object_key
      where (obj.metadata->>'size')::bigint is distinct from part.bytes)
    then raise exception 'The MP4 upload is incomplete. Select the file and upload it again.'; end if;
  if (select count(*) from public.render_jobs where user_id=auth.uid() and id<>p_id
       and status in ('queued','acquiring','rendering','saving'))>=2 then
    raise exception 'Two source jobs are already active in this workspace.';
  end if;
  update public.render_jobs set status='queued',updated_at=now(),attempts=0,detail=null,
    export_settings=case when project.status='uploading' then
      jsonb_strip_nulls(jsonb_build_object('style',p_style,'frame',p_frame,'game_key',game.object_key,'loop',game.allow_loop))
      else project.export_settings end where id=p_id;
end $$;

create or replace function public.control_batch(p_job uuid, p_resume boolean) returns void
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
      if project.video_id is not null then
        perform public.generate_reels(project.video_id, project.reel_count);
      elsif project.status='cancelled' then
        perform public.finish_source_upload(project.id,'clean','auto',null);
      else
        update public.source_analyses set status='queued',progress=0,attempts=0,detail=null
          where job_id=p_job and status in ('cancelled','failed');
        update public.reels set status='queued',attempts=0
          where job_id=p_job and position<=project.reel_count and status in ('cancelled','failed');
      end if;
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

create function public.abandon_source_upload(p_id uuid) returns void
language sql security definer set search_path='' as $$
  update public.render_jobs set status='cancelled',updated_at=now(),detail='MP4 upload expired.'
    where id=p_id and user_id=auth.uid() and public.has_studio_access() and status='uploading'
$$;

-- The worker removes abandoned staging parts using the Storage API, never SQL deletes of the objects.
create function public.expired_source_uploads()
returns table(id uuid,parts text[]) language sql security definer set search_path='' as $$
  with retired as (
    update public.render_jobs set status='cancelled',updated_at=now(),detail='MP4 upload expired.'
    where status='uploading' and created_at < now()-interval '1 hour'
  )
  select j.id,array(select object_key from public.upload_parts(j))
  from public.render_jobs j where j.status='cancelled' and j.detail='MP4 upload expired.'
  order by j.created_at limit 10
$$;
revoke all on function public.upload_parts(public.render_jobs),public.accept_source_part(text),
  public.begin_source_upload(uuid,text,bigint,int),public.finish_source_upload(uuid,text,text,uuid),
  public.expired_source_uploads(),public.abandon_source_upload(uuid) from public,anon,authenticated;
grant execute on function public.begin_source_upload(uuid,text,bigint,int),public.finish_source_upload(uuid,text,text,uuid),
  public.accept_source_part(text),public.abandon_source_upload(uuid) to authenticated;
grant execute on function public.expired_source_uploads() to service_role;
notify pgrst,'reload schema';
commit;

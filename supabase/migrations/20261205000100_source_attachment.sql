begin;
-- Stage parts under their own attempt prefix. The existing cleanup worker reclaims
-- incomplete attempts after an hour, including files left by a closed browser.
create function public.begin_source_attachment(p_job uuid, p_bytes bigint) returns uuid
language plpgsql security definer set search_path='' as $$
declare project public.render_jobs;
declare attempt uuid := gen_random_uuid();
declare prefix text;
declare part integer;
begin
  if not public.has_studio_access() or p_bytes is null or p_bytes not between 1 and 268435456
    then raise exception 'Choose a video up to 256 MiB.'; end if;
  select * into project from public.render_jobs where id=p_job and user_id=auth.uid()
    and video_id is not null and status in ('unavailable','failed') for update;
  if not found or exists(select from public.managed_batches where job_id=p_job)
    then raise exception 'This project cannot receive a source attachment.'; end if;
  prefix := auth.uid()||'/'||p_job||'/attachments/'||attempt||'/';
  insert into public.project_cleanup(project_id,object_prefix,process_after)
    values(attempt,prefix,now()+interval '1 hour');
  for part in 0..((p_bytes-1)/16777216)::int loop
    perform public.reserve_media('foundry-media',prefix||'source-'||lpad(part::text,4,'0'),
      least(16777216,p_bytes-16777216::bigint*part));
  end loop;
  return attempt;
end $$;

create function public.accept_attachment_part(p_key text) returns boolean
language sql stable security definer set search_path='' as $$
  select exists(select from public.project_cleanup c join public.media_reservations r
    on starts_with(r.object_key,c.object_prefix)
    where starts_with(c.object_prefix,auth.uid()||'/') and c.process_after>now()
      and r.bucket='foundry-media' and r.object_key=p_key and r.expires_at>now()
      and c.object_prefix like ('%/attachments/'||c.project_id||'/'))
$$;
create policy insert_attachment_part on storage.objects for insert to authenticated
with check(bucket_id='foundry-media' and public.has_studio_access() and public.accept_attachment_part(name));

create function public.finish_source_attachment(p_job uuid, p_attempt uuid) returns void
language plpgsql security definer set search_path='' as $$
declare project public.render_jobs;
declare prefix text := auth.uid()||'/'||p_job||'/attachments/'||p_attempt||'/';
declare total bigint;
begin
  if not public.has_studio_access() then raise exception 'Owner access required.'; end if;
  perform pg_advisory_xact_lock(hashtextextended(auth.uid()::text,1));
  select * into project from public.render_jobs where id=p_job and user_id=auth.uid() for update;
  if not found or project.video_id is null then raise exception 'Project unavailable.'; end if;
  if project.source->>'attachment_prefix'=prefix and project.status not in ('failed','unavailable') then return; end if;
  if project.status not in ('unavailable','failed') or exists(select from public.managed_batches where job_id=p_job)
    or not exists(select from public.project_cleanup where project_id=p_attempt and object_prefix=prefix
      and process_after>now() for update) then raise exception 'Attachment expired or project already processing.'; end if;
  select sum(r.bytes) into total from public.media_reservations r
    where r.bucket='foundry-media' and starts_with(r.object_key,prefix) and r.expires_at>now();
  if total is null or exists(select from public.media_reservations r left join storage.objects o
    on o.bucket_id=r.bucket and o.name=r.object_key where r.bucket='foundry-media'
    and starts_with(r.object_key,prefix) and (o.metadata->>'size')::bigint is distinct from r.bytes)
    then raise exception 'The video upload is incomplete.'; end if;
  perform public.queue_source(project.video_id);
  update public.render_jobs set reel_count=coalesce(reel_count,8),source=jsonb_build_object('attachment_prefix',prefix,'attachment_bytes',total)
    where id=p_job;
  delete from public.project_cleanup where project_id=p_attempt;
end $$;
revoke all on function public.begin_source_attachment(uuid,bigint),public.accept_attachment_part(text),
  public.finish_source_attachment(uuid,uuid) from public,anon,authenticated;
grant execute on function public.begin_source_attachment(uuid,bigint),public.accept_attachment_part(text),
  public.finish_source_attachment(uuid,uuid) to authenticated;
notify pgrst,'reload schema';
commit;

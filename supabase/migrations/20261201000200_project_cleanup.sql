begin;
create table public.project_cleanup (
  project_id uuid primary key,
  object_prefix text not null,
  process_after timestamptz not null default now() + interval '2 minutes'
);
alter table public.project_cleanup enable row level security;
revoke all on public.project_cleanup from public,anon,authenticated;

create function public.remove_project(p_job uuid) returns void
language plpgsql security definer set search_path='' as $$
declare project public.render_jobs;
begin
  if not public.has_studio_access() then raise exception 'Owner access required.'; end if;
  select * into project from public.render_jobs where user_id=auth.uid() and id=p_job for update;
  if not found then return; end if;
  if project.status in ('uploading','queued','acquiring','rendering','saving') or
    exists(select from public.source_analyses where job_id=p_job and status not in ('ready','failed','cancelled')) or
    exists(select from public.reels where job_id=p_job and status in ('queued','rendering')) or
    exists(select from public.edit_renders e join public.reels r using(reel_id)
      where r.job_id=p_job and e.status in ('queued','rendering'))
    then raise exception 'Wait for active work to finish or cancel the batch before removing it.'; end if;
  if exists(select from public.managed_batches where job_id=p_job) then
    raise exception 'This project has an active Vizard association.';
  end if;
  insert into public.project_cleanup(project_id,object_prefix)
    values(project.id, project.user_id||'/'||project.id||'/');
  delete from public.render_jobs where id=p_job;
end $$;

create function public.next_project_cleanup() returns table(id uuid,parts text[])
language sql security definer set search_path='' as $$
  select c.project_id,array(
    select o.name from storage.objects o where o.bucket_id='foundry-media'
      and starts_with(o.name,c.object_prefix) order by o.name limit 100
  ) from public.project_cleanup c where c.process_after<=now() order by c.process_after limit 1
$$;

create function public.complete_project_cleanup(p_job uuid) returns void
language plpgsql security definer set search_path='' as $$
declare prefix text;
begin
  select object_prefix into prefix from public.project_cleanup where project_id=p_job for update;
  if not found or exists(select from storage.objects where bucket_id='foundry-media' and starts_with(name,prefix))
    then return; end if;
  delete from public.media_reservations where bucket='foundry-media' and starts_with(object_key,prefix);
  delete from public.project_cleanup where project_id=p_job;
end $$;

revoke all on function public.remove_project(uuid),public.next_project_cleanup(),public.complete_project_cleanup(uuid)
  from public,anon,authenticated;
grant execute on function public.remove_project(uuid) to authenticated;
grant execute on function public.next_project_cleanup(),public.complete_project_cleanup(uuid) to service_role;
notify pgrst,'reload schema';
commit;

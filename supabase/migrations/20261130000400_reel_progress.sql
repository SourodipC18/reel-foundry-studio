begin;
alter table public.reels add column progress smallint not null default 0 check (progress between 0 and 100);
alter table public.edit_renders add column progress smallint not null default 0 check (progress between 0 and 100);
grant select(progress) on public.reels, public.edit_renders to authenticated;
create function public.reel_status_progress() returns trigger language plpgsql set search_path='' as $$
begin
 if new.status='ready' then new.progress:=100;
 elsif new.status in ('queued','rendering') and old.status is distinct from new.status then new.progress:=0; end if;
 return new;
end $$;
create trigger set_reel_progress before update of status on public.reels for each row execute function public.reel_status_progress();
create trigger set_edit_progress before update of status on public.edit_renders for each row execute function public.reel_status_progress();
update public.reels set progress=100 where status='ready';
update public.edit_renders set progress=100 where status='ready';
create function public.retry_reel(p_reel uuid) returns void language plpgsql security definer set search_path='' as $$
begin
 update public.reels r set status='queued',attempts=0,lease=null,lease_until=null
 from public.render_jobs j where r.reel_id=p_reel and r.job_id=j.id and r.status='failed'
 and j.user_id=auth.uid() and public.has_studio_access();
end $$;
revoke all on function public.retry_reel(uuid),public.reel_status_progress() from public,anon,authenticated;
grant execute on function public.retry_reel(uuid) to authenticated;
notify pgrst,'reload schema';
commit;

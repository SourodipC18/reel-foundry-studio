begin;
insert into storage.buckets(id,name,public,file_size_limit)
values('foundry-gameplay','foundry-gameplay',false,50331648);
create policy upload_own_gameplay on storage.objects for insert to authenticated
with check(bucket_id='foundry-gameplay' and public.has_studio_access()
  and name ~ ('^'||auth.uid()::text||'/[a-f0-9-]{36}\.(mp4|webm)$'));
create table public.gameplay_presets(
  id uuid primary key default gen_random_uuid(), user_id uuid not null references auth.users on delete cascade,
  name text not null, object_key text not null unique, allow_loop boolean not null default false
);
alter table public.gameplay_presets enable row level security;
revoke all on public.gameplay_presets from public,anon,authenticated;
grant select(id,name,allow_loop) on public.gameplay_presets to authenticated;
grant all on public.gameplay_presets to service_role;
create policy own_gameplay on public.gameplay_presets for select to authenticated using(user_id=auth.uid() and public.has_studio_access());
create function public.save_gameplay(p_key text,p_name text,p_loop boolean) returns uuid
language plpgsql security definer set search_path='' as $$
declare saved uuid;
begin
  if not public.has_studio_access() or p_key is null or p_key !~ ('^'||auth.uid()::text||'/[a-f0-9-]{36}\.(mp4|webm)$')
    or nullif(btrim(p_name),'') is null or length(p_name)>100 or not exists
    (select 1 from storage.objects where bucket_id='foundry-gameplay' and name=p_key)
    then raise exception 'Upload your gameplay file first.'; end if;
  insert into public.gameplay_presets(user_id,name,object_key,allow_loop) values(auth.uid(),btrim(p_name),p_key,coalesce(p_loop,false))
    on conflict(object_key) do update set name=excluded.name,allow_loop=excluded.allow_loop returning id into saved;
  return saved;
end $$;
alter table public.render_jobs add column export_settings jsonb not null default '{}';

create function public.apply_reel_settings() returns trigger language plpgsql security definer set search_path='' as $$
declare settings jsonb;
begin
  select j.export_settings into settings from public.render_jobs j where j.id=new.job_id;
  new.candidate := new.candidate || jsonb_build_object('render_settings',settings);
  return new;
end $$;
create trigger new_reel_settings before insert on public.reels for each row execute function public.apply_reel_settings();

create function public.generate_styled_reels(p_video_id text,p_count integer,p_style text,p_frame text,p_game uuid default null) returns uuid
language plpgsql security definer set search_path='' as $$
declare project uuid; settings jsonb; game public.gameplay_presets;
begin
  if not public.has_studio_access() or p_style is null or p_style not in ('clean','bold')
    or p_frame is null or p_frame not in ('fit','auto') then raise exception 'Invalid export settings.'; end if;
  if p_game is not null then
    select * into game from public.gameplay_presets where id=p_game and user_id=auth.uid();
    if not found then raise exception 'Gameplay preset is unavailable.'; end if;
  end if;
  project := public.generate_reels(p_video_id,p_count);
  settings := jsonb_strip_nulls(jsonb_build_object('style',p_style,'frame',p_frame,'game_key',game.object_key,'loop',game.allow_loop));
  update public.render_jobs set export_settings=settings where id=project;
  update public.reels set candidate=candidate||jsonb_build_object('render_settings',settings),
    status='queued',lease=null,lease_until=null,attempts=0
    where job_id=project and position<=p_count and
      (coalesce(candidate->'render_settings'->>'style','clean')<>p_style
      or coalesce(candidate->'render_settings'->>'frame','fit')<>p_frame
      or candidate->'render_settings'->>'game_key' is distinct from game.object_key
      or candidate->'render_settings'->'loop' is distinct from to_jsonb(game.allow_loop));
  return project;
end $$;
revoke all on function public.apply_reel_settings(),public.save_gameplay(text,text,boolean),public.generate_styled_reels(text,integer,text,text,uuid) from public,anon,authenticated;
grant execute on function public.save_gameplay(text,text,boolean),public.generate_styled_reels(text,integer,text,text,uuid) to authenticated;
notify pgrst,'reload schema';
commit;

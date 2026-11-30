begin;
create table public.reel_drafts(
 reel_id uuid primary key references public.reels on delete cascade,
 revision integer not null default 1, document jsonb not null
);
create table public.editor_waves(job_id uuid primary key references public.render_jobs on delete cascade, peaks jsonb not null);
create table public.edit_renders(
 edit_id uuid primary key default gen_random_uuid(), reel_id uuid not null references public.reels on delete cascade,
 revision integer not null, document jsonb, status text not null default 'queued' check(status in ('queued','rendering','ready','failed')),
 lease uuid,lease_until timestamptz,attempts smallint not null default 0,updated_at timestamptz not null default now(),
 export_key text,subtitle_key text,unique(reel_id,revision)
);
alter table public.reel_drafts enable row level security;
alter table public.edit_renders enable row level security;
alter table public.editor_waves enable row level security;
revoke all on public.reel_drafts,public.editor_waves,public.edit_renders from public,anon,authenticated;
grant all on public.reel_drafts,public.editor_waves,public.edit_renders to service_role;
grant select(reel_id,revision,status,export_key,subtitle_key) on public.edit_renders to authenticated;
create policy own_edit_render on public.edit_renders for select to authenticated using(exists(select 1 from public.reels r where r.reel_id=edit_renders.reel_id));
create policy edit_export_read on storage.objects for select to authenticated using(bucket_id='foundry-media' and exists(
 select 1 from public.edit_renders e where e.status='ready' and name in(e.export_key,e.subtitle_key)));
create function public.owns_source_part(p_name text) returns boolean language sql stable security definer set search_path='' as $$
 select public.has_studio_access() and exists(select 1 from public.render_jobs j where j.user_id=auth.uid() and j.status='ready' and j.source->'parts' ? p_name);
$$;
create policy edit_source_read on storage.objects for select to authenticated using(bucket_id='foundry-media' and public.owns_source_part(name));

create function public.editor_context(p_reel uuid) returns jsonb language plpgsql security definer set search_path='' as $$
declare result jsonb;
begin
 if not public.has_studio_access() then raise exception 'Owner access required.'; end if;
 select jsonb_build_object('duration',a.duration_ms,'words',a.transcript->'words','parts',j.source->'parts',
   'source_bytes',j.source->'bytes','public_media',case when j.source->>'catalog'='Wikimedia Commons' then j.source->>'media_url' end,
   'start_ms',r.candidate->'start_ms','end_ms',r.candidate->'end_ms','settings',coalesce(r.candidate->'render_settings','{}'),
   'game_id',g.id,'peaks',w.peaks,'document',d.document,'revision',coalesce(d.revision,0))
 into result from public.reels r join public.render_jobs j on j.id=r.job_id join public.source_analyses a on a.job_id=j.id
 left join public.reel_drafts d using(reel_id) left join public.editor_waves w on w.job_id=j.id
 left join public.gameplay_presets g on g.user_id=j.user_id and g.object_key=r.candidate->'render_settings'->>'game_key'
 where r.reel_id=p_reel and j.user_id=auth.uid() and r.export_key is not null;
 if result is null then raise exception 'Reel unavailable.';end if;
 if result->'peaks'='null' then
   insert into public.edit_renders(reel_id,revision) values(p_reel,0) on conflict(reel_id,revision) do update
    set status='queued',attempts=0 where edit_renders.status='failed';
 end if;
 return result;
end $$;
create function public.save_reel_draft(p_reel uuid,p_expected int,p_doc jsonb) returns integer
language plpgsql security definer set search_path='' as $$
declare duration int; segment jsonb; term jsonb; last_rev int; run_ms int:=0; word_count int;
begin
 select a.duration_ms,(a.coverage->>'word_count')::int into duration,word_count from public.reels r
 join public.render_jobs j on j.id=r.job_id join public.source_analyses a on a.job_id=j.id
 where r.reel_id=p_reel and j.user_id=auth.uid() and public.has_studio_access() for update of r;
 if duration is null then raise exception 'Reel unavailable.';end if;
 if p_doc is null or length(p_doc::text)>1000000 or not(p_doc ?& array['sections','changes','style','frame','crop','caption_y','volume','game_volume'])
  or jsonb_typeof(p_doc->'sections')<>'array' or jsonb_array_length(p_doc->'sections') not between 1 and 24
  or jsonb_typeof(p_doc->'changes')<>'array' or jsonb_array_length(p_doc->'changes')>2048
  or coalesce(p_doc->>'style','') not in ('clean','bold') or coalesce(p_doc->>'frame','') not in ('auto','fit','crop')
  or coalesce((p_doc->>'crop')::numeric,-1) not between 0 and 1 or coalesce((p_doc->>'caption_y')::numeric,-1) not between 10 and 90
  or coalesce((p_doc->>'volume')::numeric,-1) not between 0 and 2 or coalesce((p_doc->>'game_volume')::numeric,-1) not between 0 and 2
  then raise exception 'Invalid editor settings.';end if;
 for segment in select value from jsonb_array_elements(p_doc->'sections') loop
  if jsonb_typeof(segment)<>'array' or jsonb_array_length(segment)<>2 or coalesce((segment->>0)::int,-1)<0
    or coalesce((segment->>1)::int,duration+1)>duration or (segment->>1)::int-(segment->>0)::int<250 then raise exception 'Each cut needs at least 0.25 seconds inside the source.';end if;
  run_ms:=run_ms+(segment->>1)::int-(segment->>0)::int;
 end loop;
 if run_ms>90000 then raise exception 'The edited Reel must fit within 90 seconds.';end if;
 for term in select value from jsonb_array_elements(p_doc->'changes') loop
  if jsonb_typeof(term)<>'array' or jsonb_array_length(term)<>4 or coalesce((term->>0)::int,-1) not between 0 and word_count-1
    or coalesce((term->>1)::int,-1)<0 or coalesce((term->>2)::int,duration+1)>duration or (term->>2)::int<=(term->>1)::int
    or jsonb_typeof(term->3)<>'string' or length(term->>3)>200 then raise exception 'Invalid caption correction.'; end if;
 end loop;
 if nullif(p_doc->>'game','') is not null and not exists(select 1 from public.gameplay_presets where user_id=auth.uid() and id=(p_doc->>'game')::uuid)
  then raise exception 'Gameplay preset unavailable.';end if;
 select revision into last_rev from public.reel_drafts where reel_id=p_reel;
 if p_expected is distinct from coalesce(last_rev,0) then raise exception 'Draft changed in another tab. Reopen the editor.';end if;
 insert into public.reel_drafts values(p_reel,p_expected+1,p_doc) on conflict(reel_id) do update set revision=excluded.revision,document=excluded.document;
 return p_expected+1;
end $$;
create function public.queue_edit(p_reel uuid,p_revision int) returns void language plpgsql security definer set search_path='' as $$
declare doc jsonb; game public.gameplay_presets;
begin
 select d.document into doc from public.reel_drafts d join public.reels r using(reel_id) join public.render_jobs j on r.job_id=j.id
 where j.user_id=auth.uid() and public.has_studio_access() and d.reel_id=p_reel and d.revision=p_revision;
 if doc is null then raise exception 'Save the current draft first.';end if;
 select * into game from public.gameplay_presets where user_id=auth.uid() and id=nullif(doc->>'game','')::uuid;
 insert into public.edit_renders(reel_id,revision,document) values(p_reel,p_revision,doc||jsonb_build_object('game_key',game.object_key,'loop',game.allow_loop))
 on conflict(reel_id,revision) do update set status='queued',attempts=0 where edit_renders.status='failed';
end $$;
create function public.claim_edit() returns table(edit_id uuid,reel_id uuid,job_id uuid,lease uuid,source jsonb,words jsonb,candidate jsonb,document jsonb,needs_wave boolean)
language plpgsql security definer set search_path='' as $$
begin
 update public.edit_renders e set status='failed',lease=null,lease_until=null where e.status='rendering' and e.lease_until<now() and e.attempts>=3;
 return query with pending as(select e.edit_id from public.edit_renders e where e.status='queued' or(e.status='rendering' and e.lease_until<now())
  order by e.updated_at for update skip locked limit 1),
 c as(update public.edit_renders e set status='rendering',lease=gen_random_uuid(),lease_until=now()+interval '3 minutes',updated_at=now(),attempts=e.attempts+1
 from pending p where p.edit_id=e.edit_id returning e.*)
 select c.edit_id,r.reel_id,j.id,c.lease,j.source,a.transcript->'words',r.candidate,c.document,w.job_id is null
 from c join public.reels r on r.reel_id=c.reel_id join public.render_jobs j on j.id=r.job_id join public.source_analyses a on a.job_id=j.id left join public.editor_waves w on w.job_id=j.id;
end $$;
revoke all on function public.owns_source_part(text),public.editor_context(uuid),public.save_reel_draft(uuid,int,jsonb),public.queue_edit(uuid,int),public.claim_edit() from public,anon,authenticated;
grant execute on function public.owns_source_part(text),public.editor_context(uuid),public.save_reel_draft(uuid,int,jsonb),public.queue_edit(uuid,int) to authenticated;
grant execute on function public.claim_edit() to service_role;
notify pgrst,'reload schema';
commit;

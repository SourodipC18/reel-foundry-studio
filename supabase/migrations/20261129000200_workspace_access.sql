begin;

create function public.has_studio_access() returns boolean
language sql stable security definer set search_path = '' as $$
  select exists (
    select 1 from public.studio_members
    where user_id = (select auth.uid())
  );
$$;

revoke all on function public.has_studio_access() from public, anon;
grant execute on function public.has_studio_access() to authenticated;

alter policy jobs_owner on public.render_jobs using (
  user_id = (select auth.uid()) and (select public.has_studio_access())
);

commit;

-- Apply after verifying the owner can sign in.
-- To provision another account, drop the trigger foundry_block_auth_signup,
-- then configure Auth signup and studio membership for the deployment.
begin;

lock table auth.users in share row exclusive mode;

do $$
begin
  if (select count(*) from auth.users) <> 1
    or (select count(*) from public.studio_members) <> 1 then
    raise exception 'Provision and verify one owner account before locking signups.';
  end if;
end;
$$;

create or replace function public.foundry_reject_new_account()
returns trigger language plpgsql set search_path = '' as $$
begin
  raise exception 'This deployment only accepts its existing owner account.';
end;
$$;

revoke all on function public.foundry_reject_new_account() from public, anon, authenticated;

create or replace trigger foundry_block_auth_signup
  before insert on auth.users
  for each row execute function public.foundry_reject_new_account();

commit;

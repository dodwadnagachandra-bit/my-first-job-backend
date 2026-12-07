-- My First Job: step 10 ("Delete my account" in the app; Google Play requires in-app account deletion)
-- Run in the Supabase SQL editor. Safe to run twice.
--
-- The app only has the publishable key, so it cannot delete users itself. This function runs with
-- the rights of its owner (`security definer`; the owner is `postgres` when it is created in the SQL
-- editor or as a migration) and deletes ONLY the user who calls it: the id comes from the caller's
-- sign-in token (auth.uid()), never from the app. Deleting the user also removes, through
-- "on delete cascade", their `user_companies` rows and their sign-in sessions and identities.
-- Nothing else in the database refers to users.
--
-- Calling it again after the account is gone does nothing and is not an error, so the app can
-- simply retry when the answer got lost on a bad network.
-- The person can sign up again later with the same email; that makes a new, empty account.

-- 1. The function. `set search_path = ''` stops anyone from slipping in their own tables or
--    functions with the same names; every name inside is written with its schema.
create or replace function public.delete_my_account()
returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  me uuid := auth.uid();
begin
  if me is null then
    -- Signed-out callers (no token) must never reach the delete. 28000 = "not authorised".
    raise exception 'Not signed in.' using errcode = '28000';
  end if;
  delete from auth.users where id = me;
end;
$$;

comment on function public.delete_my_account() is
  'Deletes the signed-in caller''s own account (auth.users row; user_companies, sessions and identities cascade). App: Profile > Delete my account.';

-- 2. Who may call it: only signed-in users. New functions can be called by everyone by default,
--    so take that away from `public` (every role) and from signed-out visitors (`anon`).
revoke execute on function public.delete_my_account() from public, anon;
grant execute on function public.delete_my_account() to authenticated;

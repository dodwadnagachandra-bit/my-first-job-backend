-- My First Job: step 11 (push notifications: the phones of signed-in app users)
-- Run in the Supabase SQL editor. Safe to run twice.
--
-- One row per phone (Expo push token, e.g. "ExponentPushToken[xxxx]"). The app adds its token after
-- sign-in through the function register_push_token() below, and removes it on sign-out. The backend
-- (secret key = service_role) reads user_companies + push_tokens to know which phones to alert when a
-- company has a new job, and deletes tokens that Expo says no longer exist (app uninstalled).
-- Deleting a user (Profile > Delete my account) removes their tokens through "on delete cascade".
--
-- Why a function for adding: the same phone can be signed out and then signed in with ANOTHER
-- account. Its token then already belongs to the first user, and row-level security (rightly) does
-- not let the second user change that row. The function runs with the owner's rights, but only ever
-- writes a row for the caller (auth.uid() from the sign-in token), so the phone moves to the new user.
-- Known, low risk: a signed-in user who somehow knew ANOTHER phone's token could move that phone to
-- their own account (that phone would stop getting its owner's alerts). Tokens are not public.

-- 1. The table. The check constraints repeat the function's checks (a second guard).
create table if not exists public.push_tokens (
  token      text        primary key
                         check (token ~ '^Expo(nent)?PushToken\[[A-Za-z0-9_-]{1,190}\]$'),
  user_id    uuid        not null default auth.uid() references auth.users (id) on delete cascade,
  platform   text        check (platform is null or platform in ('android', 'ios')),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

-- "Tokens of these users" (the backend, per run) and "my tokens" (the app).
create index if not exists push_tokens_user_id_idx on public.push_tokens (user_id);

-- 2. Row Level Security: no one can see rows unless a policy allows it.
alter table public.push_tokens enable row level security;

-- 3. Grants: take away everything Supabase's default privileges may have given, then allow
--    signed-in users to READ and REMOVE their own rows only (policies below). Adding and changing go
--    only through register_push_token() (step 5), which checks the token and the 10-phone limit.
--    Signed-out visitors get nothing.
revoke all on public.push_tokens from anon;
revoke all on public.push_tokens from authenticated;
grant select, delete on public.push_tokens to authenticated;
-- The backend (service_role, bypasses RLS) reads the tokens and removes dead ones.
grant select, insert, update, delete on public.push_tokens to service_role;

-- 4. Policies: only your own rows. (select auth.uid()) is evaluated once per query, not per row.
drop policy if exists "Users can read their own push tokens" on public.push_tokens;
create policy "Users can read their own push tokens"
  on public.push_tokens for select to authenticated
  using (user_id = (select auth.uid()));

-- No insert/update policies (an earlier draft had them): writing goes through the function.
drop policy if exists "Users can add their own push tokens" on public.push_tokens;
drop policy if exists "Users can change their own push tokens" on public.push_tokens;

drop policy if exists "Users can remove their own push tokens" on public.push_tokens;
create policy "Users can remove their own push tokens"
  on public.push_tokens for delete to authenticated
  using (user_id = (select auth.uid()));

-- 5. register_push_token: stores this phone's token for the CALLER, also when the token belonged
--    to another account before (that row moves). Keeps at most 10 phones per user (the oldest go),
--    so nobody can make the backend send thousands of messages for one account.
--    `set search_path = ''`: every name inside is written with its schema.
create or replace function public.register_push_token(p_token text, p_platform text default null)
returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  me uuid := auth.uid();
  clean_token text := btrim(coalesce(p_token, ''));
  clean_platform text := nullif(lower(btrim(coalesce(p_platform, ''))), '');
begin
  if me is null then
    -- Signed-out callers (no token) must never write. 28000 = "not authorised".
    raise exception 'Not signed in.' using errcode = '28000';
  end if;
  if length(clean_token) > 200 or clean_token !~ '^Expo(nent)?PushToken\[[A-Za-z0-9_-]{1,190}\]$' then
    -- 22023 = "invalid parameter value".
    raise exception 'Not an Expo push token.' using errcode = '22023';
  end if;
  if clean_platform is not null and clean_platform not in ('android', 'ios') then
    clean_platform := null;
  end if;

  insert into public.push_tokens as t (token, user_id, platform)
  values (clean_token, me, clean_platform)
  on conflict (token) do update
    set user_id    = excluded.user_id,
        platform   = excluded.platform,
        -- A phone that moves to another account counts as new.
        created_at = case when t.user_id = excluded.user_id then t.created_at else now() end,
        updated_at = now();

  -- At most 10 phones per user: remove the ones not seen for the longest time.
  delete from public.push_tokens
  where user_id = me
    and token in (
      select token from public.push_tokens
      where user_id = me
      order by updated_at desc, token
      offset 10
    );
end;
$$;

comment on function public.register_push_token(text, text) is
  'Stores the caller''s Expo push token (moves it from another account if needed; max 10 per user). App: after sign-in.';

-- 6. Who may call it: only signed-in users. New functions can be called by everyone by default,
--    so take that away from `public` (every role) and from signed-out visitors (`anon`).
revoke execute on function public.register_push_token(text, text) from public, anon;
grant execute on function public.register_push_token(text, text) to authenticated;

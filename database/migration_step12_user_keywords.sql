-- My First Job: step 12 ("My roles": position keywords a user follows across ALL companies)
-- Run in the Supabase SQL editor AFTER step 11. Safe to run twice.
--
-- One row per (user, keyword), e.g. "SDE", "RTL Design", "HR". The app shows open jobs whose title
-- matches any of the user's keywords (chip "My roles"), and the backend sends a push alert for a new
-- job whose title matches. The matching rule is written down in App/src/lib/keywords.ts and
-- code/watcher/keywords.py: every word of the keyword must be a WHOLE word of the job title, any case,
-- any order; a word ending in a letter may also carry "s", "es" or "ship" ("Intern" finds "Interns" and
-- "Internship", not "International"; "SDE" finds "SDE-1", not "SDET").
-- Row-level security: each signed-in user sees, adds and removes ONLY their own rows; signed-out
-- visitors (`anon`) get nothing. Changing a keyword means removing it and adding the new one.
-- Deleting a user removes their rows ("on delete cascade").

-- 1. The table. A keyword is 2-40 characters of letters A-Z, digits, spaces and + # . / & -
--    (the same rule as the app), without spaces at the ends or doubled spaces.
create table if not exists public.user_keywords (
  user_id    uuid        not null default auth.uid() references auth.users (id) on delete cascade,
  keyword    text        not null
                         check (char_length(keyword) between 2 and 40
                                and keyword ~ '^[A-Za-z0-9 +#./&-]+$'
                                and keyword = btrim(keyword)
                                and position('  ' in keyword) = 0),
  created_at timestamptz not null default now(),
  primary key (user_id, keyword)
);

-- "SDE" and "sde" are the same keyword for one user.
create unique index if not exists user_keywords_user_lower_idx on public.user_keywords (user_id, lower(keyword));

-- 2. At most 20 keywords per user. The trigger runs with the caller's rights, so under row-level
--    security it counts exactly the caller's own rows. (The backend never adds keywords.)
--    The advisory lock (per user, until the end of the transaction) stops two saves at the same time
--    from both passing the count. A keyword the user already has (any case) is not counted as new:
--    that insert is ignored or refused by the unique index anyway, so it must not hit the limit message.
create or replace function public.user_keywords_limit()
returns trigger
language plpgsql
set search_path = ''
as $$
begin
  perform pg_advisory_xact_lock(hashtext(new.user_id::text));
  if exists (
    select 1 from public.user_keywords
    where user_id = new.user_id and lower(keyword) = lower(new.keyword)
  ) then
    return new;
  end if;
  if (select count(*) from public.user_keywords where user_id = new.user_id) >= 20 then
    -- 54000 = "program limit exceeded".
    raise exception 'You can follow up to 20 roles.' using errcode = '54000';
  end if;
  return new;
end;
$$;

drop trigger if exists user_keywords_limit on public.user_keywords;
create trigger user_keywords_limit
  before insert on public.user_keywords
  for each row execute function public.user_keywords_limit();

-- 3. Row Level Security: no one can see rows unless a policy allows it.
alter table public.user_keywords enable row level security;

-- 4. Grants: take away everything Supabase's default privileges may have given, then allow
--    signed-in users to read, add and remove (rows still limited by the policies below).
revoke all on public.user_keywords from anon;
revoke all on public.user_keywords from authenticated;
grant select, insert, delete on public.user_keywords to authenticated;
-- The backend (secret key = service_role, bypasses RLS) reads all keywords to send alerts.
grant select, insert, update, delete on public.user_keywords to service_role;

-- 5. Policies: only your own rows. (select auth.uid()) is evaluated once per query, not per row.
drop policy if exists "Users can read their own keywords" on public.user_keywords;
create policy "Users can read their own keywords"
  on public.user_keywords for select to authenticated
  using (user_id = (select auth.uid()));

drop policy if exists "Users can add their own keywords" on public.user_keywords;
create policy "Users can add their own keywords"
  on public.user_keywords for insert to authenticated
  with check (user_id = (select auth.uid()));

drop policy if exists "Users can remove their own keywords" on public.user_keywords;
create policy "Users can remove their own keywords"
  on public.user_keywords for delete to authenticated
  using (user_id = (select auth.uid()));

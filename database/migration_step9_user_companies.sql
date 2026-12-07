-- My First Job: step 9 (each signed-in app user's list of chosen companies, "My companies")
-- Run in the Supabase SQL editor. Safe to run twice.
--
-- One row per (user, company). The app signs users in with an email code (Supabase Auth), so it
-- acts as the database role `authenticated`. Row-level security lets each user see, add and remove
-- ONLY their own rows; signed-out visitors (`anon`) get no access at all. There is no update:
-- changing the list means adding and removing rows. Deleting a user or a company removes the rows.

-- 1. The table.
create table if not exists public.user_companies (
  user_id    uuid        not null default auth.uid() references auth.users (id) on delete cascade,
  company_id uuid        not null references public.companies (id) on delete cascade,
  created_at timestamptz not null default now(),
  primary key (user_id, company_id)
);

-- The primary key already serves "rows of one user"; this index serves "users of one company"
-- (deleting a company, and later: whom to alert about a company's new job).
create index if not exists user_companies_company_id_idx on public.user_companies (company_id);

-- 2. Row Level Security: no one can see rows unless a policy allows it.
alter table public.user_companies enable row level security;

-- 3. Grants: take away everything Supabase's default privileges may have given, then allow
--    signed-in users to read, add and remove (rows still limited by the policies below).
revoke all on public.user_companies from anon;
revoke all on public.user_companies from authenticated;
grant select, insert, delete on public.user_companies to authenticated;
-- The backend (secret key = service_role, bypasses RLS) will read the lists later to send alerts.
grant select, insert, update, delete on public.user_companies to service_role;

-- 4. Policies: only your own rows. (select auth.uid()) is evaluated once per query, not per row.
drop policy if exists "Users can read their own companies" on public.user_companies;
create policy "Users can read their own companies"
  on public.user_companies for select to authenticated
  using (user_id = (select auth.uid()));

drop policy if exists "Users can add their own companies" on public.user_companies;
create policy "Users can add their own companies"
  on public.user_companies for insert to authenticated
  with check (user_id = (select auth.uid()));

drop policy if exists "Users can remove their own companies" on public.user_companies;
create policy "Users can remove their own companies"
  on public.user_companies for delete to authenticated
  using (user_id = (select auth.uid()));

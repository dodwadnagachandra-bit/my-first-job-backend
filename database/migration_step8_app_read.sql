-- My First Job: step 8 (let the Android app read jobs without signing in)
-- Run in the Supabase SQL editor. Safe to run twice.
--
-- The app uses the PUBLISHABLE key, which acts as the database role `anon`.
-- After this step `anon` may only READ: active companies, and open jobs of active companies.
-- Any write rights Supabase may have given `anon` by default are taken away (step 1), and there
-- is no insert, update or delete policy, so the app can never change data.

-- 1. Remove every table right except reading (Supabase's default privileges may have granted them).
revoke insert, update, delete, truncate, references, trigger on public.jobs, public.companies from anon;

-- 2. Grants: `anon` may read the two tables at all (rows are still limited by the policies below).
grant select on public.companies to anon;
grant select on public.jobs      to anon;

-- 3. Policies: which rows `anon` may see.
drop policy if exists "App can read active companies" on public.companies;
create policy "App can read active companies"
  on public.companies for select to anon using (active = true);

drop policy if exists "App can read open jobs" on public.jobs;
create policy "App can read open jobs"
  on public.jobs for select to anon
  using (
    is_open
    and exists (select 1 from public.companies c where c.id = company_id and c.active)
  );

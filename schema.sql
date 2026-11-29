-- My First Job: database schema, step 1 (run in the Supabase SQL editor)

create table companies (
  id              uuid primary key default gen_random_uuid(),
  name            text not null,
  ats_type        text not null check (ats_type in ('greenhouse', 'lever', 'workday', 'eightfold', 'webpage')),
  ats_slug        text not null,
  careers_url     text,
  fetch_filter    text,
  active          boolean not null default true,
  last_checked_at timestamptz,
  unique (ats_type, ats_slug)
);

create table jobs (
  id            uuid primary key default gen_random_uuid(),
  company_id    uuid not null references companies(id) on delete cascade,
  external_id   text not null,
  title         text not null,
  location      text,
  apply_url     text not null,
  posted_at     timestamptz,
  first_seen_at timestamptz not null default now(),
  is_open       boolean not null default true,
  unique (company_id, external_id)
);

create index jobs_company_open_idx on jobs (company_id, is_open);

-- ---------------------------------------------------------------
-- Security (needed because new tables are NOT exposed automatically)
-- ---------------------------------------------------------------

-- 1. Row Level Security: no one can see rows unless a policy allows it.
alter table companies enable row level security;
alter table jobs      enable row level security;

-- 2. Grants: which database roles may touch the tables at all.
--    'authenticated' = a signed-in app user. 'service_role' = our server.
grant select on public.companies to authenticated;
grant select on public.jobs      to authenticated;
grant select, insert, update, delete on public.companies to service_role;
grant select, insert, update, delete on public.jobs      to service_role;

-- 3. Policies: signed-in users may read every company and job.
--    There is no write policy, so app users cannot change them.
create policy "Signed-in users can read companies"
  on companies for select to authenticated using (true);
create policy "Signed-in users can read jobs"
  on jobs for select to authenticated using (true);

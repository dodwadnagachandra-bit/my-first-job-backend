-- Run this ONLY if you already ran the earlier schema.sql.
-- (A fresh project can just run the updated schema.sql instead.)
alter table companies drop constraint companies_ats_type_check;
alter table companies add constraint companies_ats_type_check
  check (ats_type in ('greenhouse', 'lever', 'workday', 'eightfold', 'webpage'));
alter table companies add column fetch_filter text;

// Edge Function `psu-checker`: checks the government companies' notice pages (ats_type 'psu') from Supabase, 24/7.
// Started every 2 minutes by pg_cron (database/migration_step25_more_psus.sql) with the secret header
// x-checker-secret; deploy it with JWT verification OFF (the secret header is the protection).
// Each call checks the most overdue companies within a time and computing budget and answers with a JSON summary.
// It never sends emails or push alerts: notices to announce are stored with notified_at = NULL and the next Python
// run (GitHub or the PC) sends one digest for them. Logic: checker.ts; reader: psu.ts (port of code/watcher/psu.py).
import { handleRequest } from "./checker.ts";
import { RestDb } from "./db.ts";
import { realClock } from "./download.ts";

Deno.serve((request) => handleRequest(request, Deno.env, (url, key) => new RestDb(url, key), realClock));

// Edge Function `workday-checker`: checks the Workday career sites (ats_type 'workday') from Supabase, 24/7.
// Started every 2 minutes by pg_cron (database/migration_step15_workday_timer.sql) with the secret header
// x-checker-secret; deploy it with JWT verification OFF (the secret header is the protection).
// Each call checks the most overdue companies for about 70-90 seconds and answers with a JSON summary.
// It never sends emails or push alerts: new jobs are stored with notified_at = NULL and the next Python run
// (GitHub or the PC) sends one digest for them. Logic: checker.ts; Workday reader: workday.ts.
import { handleRequest } from "./checker.ts";
import { RestDb } from "./db.ts";
import { realClock } from "./http.ts";

Deno.serve((request) => handleRequest(request, Deno.env, (url, key) => new RestDb(url, key), realClock));

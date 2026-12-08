// Database access for the Edge checker through Supabase's REST API (PostgREST), with the service-role key the
// Edge runtime provides. Mirrors the parts of code/watcher/repository.py the Workday check needs, plus the
// functions of database/migration_step14_workday_edge.sql and migration_step16_workday_big.sql (multi-call passes).
// No extra library, so nothing to download at deploy.
import type { Job } from "./workday.ts";

export const PAGE_SIZE = 1000;
export const CHUNK_SIZE = 25; // ids travel inside the web address, as in repository.py
const TIMEOUT_MS = 15_000;

export interface Company {
  id: string;
  name: string;
  ats_slug: string;
  fetch_filter: string | null;
  last_checked_at: string | null;
  edge_resume_offset: number | null;
  edge_too_big?: boolean;
  // set by the picker to "now" when it hands out the company; the pass functions use it as a ticket, so a call
  // that lost the company to a later call cannot change its pass (migration step 16)
  edge_tried_at?: string | null;
  // when the running multi-call pass began; null = no pass (migration step 16)
  edge_pass_started_at?: string | null;
}

/** The Edge checker's own company columns that checker.ts may change directly. */
export interface CompanyEdgeFields {
  edge_tried_at?: null; // only cleared, to free a cut-short company for the next call
}

/** Answer of workday_edge_pass_finish (migration step 16). */
export interface PassFinish {
  ok: boolean; // false: another call took the company since this call started it; nothing was changed
  status?: "checked" | "suspicious_empty";
  closed?: number; // jobs closed (missing in this pass and the one before)
  missing_once?: number; // open jobs missing in this pass only; closed if the next pass misses them too
}

export interface CheckerDb {
  secretOk(secret: string): Promise<boolean>;
  /** workday_edge_next_company: live passes first, else the most overdue company; marks it started. */
  nextCompany(minAgeMinutes: number, passGapSeconds: number, passMaxMinutes: number): Promise<Company | null>;
  openJobIds(companyId: string): Promise<Set<string>>;
  /** alert=true: notified_at = NULL (the next Python run sends the alert); false: already announced. */
  saveJobs(companyId: string, jobs: Job[], alert: boolean): Promise<void>;
  markClosed(companyId: string, externalIds: Iterable<string>): Promise<void>;
  /** A one-call full check: last_checked_at and edge_checked_at = now, no pass, no longer "too big". */
  markChecked(companyId: string): Promise<void>;
  updateCompany(companyId: string, fields: CompanyEdgeFields): Promise<void>;
  /** workday_edge_pass_save: one call's part of a pass; false when another call took the company since. */
  savePass(companyId: string, triedAt: string | null, newPass: boolean, seenIds: string[], rawJobs: number,
    nextOffset: number): Promise<boolean>;
  /** workday_edge_pass_finish: the pass reached the end of the list; closes jobs missing in two passes in a row. */
  finishPass(companyId: string, triedAt: string | null, seenIds: string[], rawJobs: number): Promise<PassFinish>;
}

/** PostgREST in.(...) list: every value in double quotes, with " and \ escaped. */
export function inList(values: string[]): string {
  return `(${values.map((v) => `"${v.replaceAll("\\", "\\\\").replaceAll('"', '\\"')}"`).join(",")})`;
}

export class RestDb implements CheckerDb {
  private headers: Record<string, string>;

  constructor(private url: string, key: string, private fetchFn: typeof fetch = fetch) {
    this.url = url.replace(/\/+$/, "");
    // New secret keys (sb_secret_...) go in `apikey` only; the older service_role JWT also as a Bearer token.
    this.headers = { "apikey": key, "Content-Type": "application/json" };
    if (!key.startsWith("sb_")) this.headers["Authorization"] = `Bearer ${key}`;
  }

  private async request(method: string, path: string, body?: unknown, prefer?: string): Promise<unknown> {
    const headers = { ...this.headers };
    if (prefer) headers["Prefer"] = prefer;
    const response = await this.fetchFn(`${this.url}/rest/v1/${path}`, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
      signal: AbortSignal.timeout(TIMEOUT_MS),
    });
    const text = await response.text();
    if (!response.ok) throw new Error(`database ${method} ${path.split("?")[0]}: HTTP ${response.status} ${text.slice(0, 200)}`);
    return text ? JSON.parse(text) : null;
  }

  async secretOk(secret: string): Promise<boolean> {
    return (await this.request("POST", "rpc/workday_checker_secret_ok", { p_secret: secret })) === true;
  }

  async nextCompany(minAgeMinutes: number, passGapSeconds: number, passMaxMinutes: number): Promise<Company | null> {
    const rows = await this.request("POST", "rpc/workday_edge_next_company", {
      p_min_age_minutes: minAgeMinutes,
      p_pass_gap_seconds: passGapSeconds,
      p_pass_max_minutes: passMaxMinutes,
    });
    return Array.isArray(rows) && rows.length > 0 ? rows[0] as Company : null;
  }

  async openJobIds(companyId: string): Promise<Set<string>> {
    const ids = new Set<string>();
    for (let offset = 0;; offset += PAGE_SIZE) {
      const query = `jobs?select=external_id&company_id=eq.${encodeURIComponent(companyId)}&is_open=is.true` +
        `&order=id.asc&offset=${offset}&limit=${PAGE_SIZE}`;
      const rows = await this.request("GET", query) as { external_id: string }[];
      for (const row of rows) ids.add(row.external_id);
      if (rows.length < PAGE_SIZE) return ids;
    }
  }

  async saveJobs(companyId: string, jobs: Job[], alert: boolean): Promise<void> {
    // One row per job id (a job seen twice while pages moved would make the upsert fail).
    const unique = new Map<string, Job>();
    for (const job of jobs) if (!unique.has(job.external_id)) unique.set(job.external_id, job);
    if (unique.size === 0) return;
    const rows = [...unique.values()].map((job) => {
      const row: Record<string, unknown> = {
        company_id: companyId,
        external_id: job.external_id,
        title: job.title,
        location: job.location,
        apply_url: job.url,
        posted_at: job.posted_at,
        is_open: true,
      };
      // Without notified_at the column default (now()) marks a new row as announced and leaves an existing
      // row unchanged; NULL puts the job in the alert queue (claim_job_alerts).
      if (alert) row.notified_at = null;
      return row;
    });
    await this.request("POST", "jobs?on_conflict=company_id,external_id", rows,
      "resolution=merge-duplicates,return=minimal");
  }

  async markClosed(companyId: string, externalIds: Iterable<string>): Promise<void> {
    const ids = [...externalIds];
    for (let i = 0; i < ids.length; i += CHUNK_SIZE) {
      const chunk = ids.slice(i, i + CHUNK_SIZE);
      await this.request(
        "PATCH",
        `jobs?company_id=eq.${encodeURIComponent(companyId)}&external_id=in.${encodeURIComponent(inList(chunk))}`,
        { is_open: false },
        "return=minimal",
      );
    }
  }

  async markChecked(companyId: string): Promise<void> {
    await this.request("POST", "rpc/workday_edge_mark_checked", { p_company_id: companyId });
  }

  async updateCompany(companyId: string, fields: CompanyEdgeFields): Promise<void> {
    if (Object.keys(fields).length === 0) return;
    await this.request("PATCH", `companies?id=eq.${encodeURIComponent(companyId)}`, fields, "return=minimal");
  }

  async savePass(companyId: string, triedAt: string | null, newPass: boolean, seenIds: string[], rawJobs: number,
    nextOffset: number): Promise<boolean> {
    // The ids travel in the request body (not the address), so a few hundred at once are fine.
    const answer = await this.request("POST", "rpc/workday_edge_pass_save", {
      p_company_id: companyId, p_tried_at: triedAt, p_new_pass: newPass, p_seen: [...new Set(seenIds)],
      p_raw_jobs: rawJobs, p_next_offset: nextOffset,
    });
    return answer === true;
  }

  async finishPass(companyId: string, triedAt: string | null, seenIds: string[], rawJobs: number): Promise<PassFinish> {
    const answer = await this.request("POST", "rpc/workday_edge_pass_finish", {
      p_company_id: companyId, p_tried_at: triedAt, p_seen: [...new Set(seenIds)], p_raw_jobs: rawJobs,
    });
    if (typeof answer !== "object" || answer === null || typeof (answer as PassFinish).ok !== "boolean") {
      throw new Error(`database rpc/workday_edge_pass_finish: odd answer ${JSON.stringify(answer).slice(0, 200)}`);
    }
    return answer as PassFinish;
  }
}

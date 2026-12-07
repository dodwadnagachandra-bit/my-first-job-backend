// Database access for the Edge checker through Supabase's REST API (PostgREST), with the service-role key the
// Edge runtime provides. Mirrors the parts of code/watcher/repository.py the Workday check needs, plus the
// functions of database/migration_step14_workday_edge.sql. No extra library, so nothing to download at deploy.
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
}

/** The Edge checker's own company columns (migration step 14) that checker.ts may change. */
export interface CompanyEdgeFields {
  edge_resume_offset?: number | null;
  edge_too_big?: boolean;
  edge_tried_at?: null; // only cleared, to free a cut-short company for the next call
}

export interface CheckerDb {
  secretOk(secret: string): Promise<boolean>;
  /** workday_edge_next_company: takes the most overdue company and marks it started; null when none is due. */
  nextCompany(minAgeMinutes: number, pcWaitMinutes: number): Promise<Company | null>;
  openJobIds(companyId: string): Promise<Set<string>>;
  /** alert=true: notified_at = NULL (the next Python run sends the alert); false: already announced. */
  saveJobs(companyId: string, jobs: Job[], alert: boolean): Promise<void>;
  markClosed(companyId: string, externalIds: Iterable<string>): Promise<void>;
  /** A full check: last_checked_at and edge_checked_at = now, from the top next time, no longer "too big". */
  markChecked(companyId: string): Promise<void>;
  updateCompany(companyId: string, fields: CompanyEdgeFields): Promise<void>;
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

  async nextCompany(minAgeMinutes: number, pcWaitMinutes: number): Promise<Company | null> {
    const rows = await this.request("POST", "rpc/workday_edge_next_company",
      { p_min_age_minutes: minAgeMinutes, p_pc_wait_minutes: pcWaitMinutes });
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
    const now = new Date().toISOString();
    await this.request("PATCH", `companies?id=eq.${encodeURIComponent(companyId)}`,
      { last_checked_at: now, edge_checked_at: now, edge_resume_offset: null, edge_too_big: false },
      "return=minimal");
  }

  async updateCompany(companyId: string, fields: CompanyEdgeFields): Promise<void> {
    if (Object.keys(fields).length === 0) return;
    await this.request("PATCH", `companies?id=eq.${encodeURIComponent(companyId)}`, fields, "return=minimal");
  }
}

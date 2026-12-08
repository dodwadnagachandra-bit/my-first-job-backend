// Database access for the PSU Edge checker through Supabase's REST API (PostgREST), with the service-role key the
// Edge runtime provides. Mirrors the parts of code/watcher/repository.py a government company's check needs
// (get_notices, save_jobs with details, mark_closed, mark_checked), plus the functions of
// database/migration_step17_psu_edge.sql. No extra library, so nothing to download at deploy.
import type { Job, StoredNotice } from "./psu.ts";

export const PAGE_SIZE = 1000;
export const CHUNK_SIZE = 25; // ids travel inside the web address (and PSU ids are long links), as in repository.py
const TIMEOUT_MS = 15_000;

export interface Company {
  id: string;
  name: string;
  ats_slug: string;
  fetch_filter: string | null;
  last_checked_at: string | null;
}

export interface CheckerDb {
  secretOk(secret: string): Promise<boolean>;
  /** psu_edge_next_company: the most overdue active PSU company; marks it tried (edge_tried_at = now). */
  nextCompany(minAgeMinutes: number): Promise<Company | null>;
  /** Every stored notice of the company, also closed ones (repository.get_notices). */
  getNotices(companyId: string): Promise<Map<string, StoredNotice>>;
  /** Saves notices with details and last_date; alert=true: notified_at = NULL (waits in the alert queue). */
  saveNotices(companyId: string, jobs: Job[], alert: boolean): Promise<void>;
  markClosed(companyId: string, externalIds: Iterable<string>): Promise<void>;
  /** last_checked_at = now; edgeChecked also sets edge_checked_at = now (then the PC leaves the company alone). */
  markChecked(companyId: string, edgeChecked: boolean): Promise<void>;
  /** edge_tried_at = NULL: the company is due again at once (the next call goes on with it). */
  freeCompany(companyId: string): Promise<void>;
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
    if (!response.ok) {
      throw new Error(`database ${method} ${path.split("?")[0]}: HTTP ${response.status} ${text.slice(0, 200)}`);
    }
    return text ? JSON.parse(text) : null;
  }

  async secretOk(secret: string): Promise<boolean> {
    return (await this.request("POST", "rpc/psu_checker_secret_ok", { p_secret: secret })) === true;
  }

  async nextCompany(minAgeMinutes: number): Promise<Company | null> {
    const rows = await this.request("POST", "rpc/psu_edge_next_company", { p_min_age_minutes: minAgeMinutes });
    return Array.isArray(rows) && rows.length > 0 ? rows[0] as Company : null;
  }

  async getNotices(companyId: string): Promise<Map<string, StoredNotice>> {
    const notices = new Map<string, StoredNotice>();
    for (let offset = 0;; offset += PAGE_SIZE) {
      const query = `jobs?select=external_id,is_open,details,last_date&company_id=eq.${encodeURIComponent(companyId)}` +
        `&order=external_id.asc&offset=${offset}&limit=${PAGE_SIZE}`;
      const rows = await this.request("GET", query) as (StoredNotice & { external_id: string })[];
      for (const row of rows) {
        notices.set(row.external_id, { is_open: row.is_open, details: row.details, last_date: row.last_date });
      }
      if (rows.length < PAGE_SIZE) return notices;
    }
  }

  async saveNotices(companyId: string, jobs: Job[], alert: boolean): Promise<void> {
    // One row per notice id (two rows with the same id would make the upsert fail).
    const unique = new Map<string, Job>();
    for (const job of jobs) if (!unique.has(job.external_id)) unique.set(job.external_id, job);
    if (unique.size === 0) return;
    const rows = [...unique.values()].map((job) => {
      // the same columns as repository.save_jobs(with_details=True)
      const row: Record<string, unknown> = {
        company_id: companyId,
        external_id: job.external_id,
        title: job.title,
        location: job.location,
        apply_url: job.url,
        posted_at: job.posted_at,
        is_open: true,
        details: job.details || null,
        last_date: job.last_date || null,
      };
      // Without notified_at the column default (now()) marks a new row as announced and leaves an existing
      // row unchanged; NULL puts the notice in the alert queue (claim_job_alerts).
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

  async markChecked(companyId: string, edgeChecked: boolean): Promise<void> {
    const now = new Date().toISOString();
    const fields: Record<string, string> = { last_checked_at: now };
    if (edgeChecked) fields.edge_checked_at = now;
    await this.request("PATCH", `companies?id=eq.${encodeURIComponent(companyId)}`, fields, "return=minimal");
  }

  async freeCompany(companyId: string): Promise<void> {
    await this.request("PATCH", `companies?id=eq.${encodeURIComponent(companyId)}`, { edge_tried_at: null },
      "return=minimal");
  }
}

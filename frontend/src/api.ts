export type Status = "QUEUED" | "SEND_FAILED" | "PENDING" | "CONFIRMED" | "DECLINED" | "NO_RESPONSE" | "ESCALATED";

export interface Counts {
  total_invitations: number;
  total_creators: number;
  confirmed: number;
  declined: number;
  no_response: number;
  escalated: number;
  pending: number;
  send_failed: number;
  total_negotiated_fees: number;
  standard_value_confirmed: number;
  budget_saved_vs_max: number;
  premium_over_standard: number;
}

export interface Campaign {
  campaign_id: string;
  campaign_name: string;
  workbook_name: string;
  created_at: string;
  launched_at: string | null;
  deadline_at: string | null;
  status: string;
  summary_sent_at: string | null;
  deadline_exception_sent_at: string | null;
  completed_at: string | null;
  counts: Counts;
  invitations?: Invitation[];
}

export interface Invitation {
  invite_id: string;
  campaign_id: string;
  creator_id: string;
  creator_name: string;
  creator_email: string;
  campaign_name: string;
  deliverables: string;
  post_deadline: string;
  manager_email: string;
  standard_fee: number;
  max_fee: number;
  current_offer: number | null;
  agreed_fee: number | null;
  status: Status;
  stage: string;
  reminder_count: number;
  clarification_count: number;
  max_counter_sent: number;
  escalation_sent: number;
  escalation_reason: string | null;
  decline_reason: string | null;
  thread_id: string | null;
  last_response: string | null;
  last_activity: string | null;
}

export interface HistoryRow {
  history_id: number;
  creator_message: string | null;
  classified_intent: string | null;
  requested_fee: number | null;
  offer_made: number | null;
  decision: string;
  status_after: string | null;
  timestamp: string;
  ai: { confidence: number; reason: string } | null;
}

export interface EmailRow {
  id: number;
  message_id: string | null;
  thread_id: string | null;
  invite_id: string | null;
  sender: string | null;
  recipient: string | null;
  subject: string | null;
  body: string | null;
  direction: "INBOUND" | "OUTBOUND";
  kind: string;
  delivery_status: string;
  error: string | null;
  attempts: number;
  timestamp: string;
  gmail_link?: string | null;
}

export interface Issue { sheet: string; row: number | null; field: string | null; issue: string; severity: string }

export interface ValidationResult {
  ok: boolean;
  errors: Issue[];
  warnings: Issue[];
  preview: { creators: Record<string, unknown>[]; invitations: Record<string, unknown>[] };
  invitations: { invite_id: string; manager_email: string }[];
}

export interface AppStatus {
  gmail_configured: boolean;
  gmail_connected: boolean;
  gmail_email: string | null;
  anthropic_configured: boolean;
  claude_model: string;
  poll_interval_seconds: number;
  reminder_interval_minutes: number;
  campaign_deadline_minutes: number;
  scheduler_enabled: boolean;
  serverless: boolean;
  last_tick: { at: string; errors: string[]; inbound_processed?: number } | null;
  last_classifier_error: string | null;
}

export class AuthError extends Error {}

async function handle<T>(res: Response): Promise<T> {
  const text = await res.text();
  let data: any = null;
  try { data = text ? JSON.parse(text) : null; } catch { data = { detail: text.slice(0, 200) }; }
  if (res.status === 401) throw new AuthError((data && data.detail) || "Login required");
  if (!res.ok && res.status !== 422) {
    throw new Error((data && (data.detail || data.message)) || `Request failed (${res.status})`);
  }
  return data as T;
}

export const api = {
  get: <T,>(path: string) => fetch(path, { credentials: "same-origin" }).then((r) => handle<T>(r)),
  post: <T,>(path: string, body?: unknown) =>
    fetch(path, {
      method: "POST",
      credentials: "same-origin",
      headers: body ? { "Content-Type": "application/json" } : undefined,
      body: body ? JSON.stringify(body) : undefined,
    }).then((r) => handle<T>(r)),
  upload: <T,>(path: string, file: File, extra: Record<string, string> = {}) => {
    const fd = new FormData();
    fd.append("file", file);
    Object.entries(extra).forEach(([k, v]) => fd.append(k, v));
    return fetch(path, { method: "POST", body: fd, credentials: "same-origin" }).then((r) => handle<T>(r));
  },
};

export function inr(n: number | null | undefined): string {
  if (n === null || n === undefined) return "–";
  return "₹" + n.toLocaleString("en-IN");
}

export function when(ts: string | null | undefined): string {
  if (!ts) return "–";
  const d = new Date(ts);
  return d.toLocaleString("en-IN", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
}

export function ago(ts: string | null | undefined): string {
  if (!ts) return "–";
  const s = Math.round((Date.now() - new Date(ts).getTime()) / 1000);
  if (s < 60) return `${Math.max(s, 0)}s ago`;
  if (s < 3600) return `${Math.round(s / 60)}m ago`;
  if (s < 86400) return `${Math.round(s / 3600)}h ago`;
  return when(ts);
}

import type { ReactNode } from "react";

const STATUS_STYLE: Record<string, string> = {
  CONFIRMED: "bg-leaf-100 text-leaf-800 ring-leaf-300",
  DECLINED: "bg-rose-50 text-rose-700 ring-rose-200",
  NO_RESPONSE: "bg-stone-100 text-stone-600 ring-stone-300",
  ESCALATED: "bg-amber-50 text-amber-800 ring-amber-300",
  PENDING: "bg-sky-50 text-sky-700 ring-sky-200",
  QUEUED: "bg-stone-50 text-stone-500 ring-stone-200",
  SEND_FAILED: "bg-red-100 text-red-800 ring-red-300",
  SENT_API_ACCEPTED: "bg-sky-50 text-sky-700 ring-sky-200",
  DELIVERED_REPLY_RECEIVED: "bg-leaf-100 text-leaf-800 ring-leaf-300",
  RECEIVED: "bg-leaf-50 text-leaf-700 ring-leaf-200",
  FAILED_TEMPORARY: "bg-orange-50 text-orange-700 ring-orange-200",
  FAILED_PERMANENT: "bg-red-100 text-red-800 ring-red-300",
  BOUNCED: "bg-red-100 text-red-800 ring-red-300",
  UNVERIFIED_SENDER: "bg-amber-50 text-amber-800 ring-amber-300",
  UNMATCHED: "bg-stone-100 text-stone-600 ring-stone-300",
};

const LABEL: Record<string, string> = {
  SENT_API_ACCEPTED: "Sent (API accepted)",
  DELIVERED_REPLY_RECEIVED: "Delivered (reply seen)",
  NO_RESPONSE: "No response",
  SEND_FAILED: "Send failed",
  FAILED_TEMPORARY: "Failed – retrying",
  FAILED_PERMANENT: "Failed",
  UNVERIFIED_SENDER: "Unverified sender",
};

export function Badge({ value }: { value: string }) {
  const cls = STATUS_STYLE[value] || "bg-stone-50 text-stone-600 ring-stone-200";
  return (
    <span className={`inline-flex items-center whitespace-nowrap rounded-full px-2 py-0.5 text-[11px] font-semibold tracking-wide ring-1 ring-inset ${cls}`}>
      {LABEL[value] || value.replace(/_/g, " ")}
    </span>
  );
}

export function Card({ title, action, children, className = "" }: { title?: ReactNode; action?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <section className={`rounded-xl border border-cream-200 bg-white shadow-card ${className}`}>
      {(title || action) && (
        <header className="flex items-center justify-between gap-3 border-b border-cream-200 px-5 py-3.5">
          <h2 className="text-sm font-semibold text-ink-900">{title}</h2>
          {action}
        </header>
      )}
      <div className="p-5">{children}</div>
    </section>
  );
}

export function Stat({ label, value, hint, tone = "default" }: { label: string; value: ReactNode; hint?: string; tone?: "default" | "good" | "warn" | "bad" | "muted" }) {
  const toneCls = { default: "text-ink-900", good: "text-leaf-700", warn: "text-amber-700", bad: "text-rose-700", muted: "text-ink-500" }[tone];
  return (
    <div className="rounded-xl border border-cream-200 bg-white px-4 py-3.5 shadow-card">
      <div className="text-[11px] font-medium uppercase tracking-wider text-ink-400">{label}</div>
      <div className={`mt-1 text-2xl font-semibold tabular-nums ${toneCls}`}>{value}</div>
      {hint && <div className="mt-0.5 text-xs text-ink-400">{hint}</div>}
    </div>
  );
}

export function Button({ children, onClick, variant = "primary", disabled, type = "button" }: { children: ReactNode; onClick?: () => void; variant?: "primary" | "ghost" | "danger"; disabled?: boolean; type?: "button" | "submit" }) {
  const v = {
    primary: "bg-leaf-600 text-white hover:bg-leaf-700 disabled:bg-leaf-300",
    ghost: "bg-white text-ink-700 ring-1 ring-inset ring-cream-200 hover:bg-cream-100 disabled:text-ink-400",
    danger: "bg-rose-600 text-white hover:bg-rose-700 disabled:bg-rose-300",
  }[variant];
  return (
    <button type={type} onClick={onClick} disabled={disabled} className={`inline-flex items-center gap-2 rounded-lg px-3.5 py-2 text-sm font-medium transition disabled:cursor-not-allowed ${v}`}>
      {children}
    </button>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="rounded-lg border border-dashed border-cream-200 bg-cream-50 px-4 py-10 text-center text-sm text-ink-400">{children}</div>;
}

export function Table({ head, children }: { head: string[]; children: ReactNode }) {
  return (
    <div className="-mx-5 overflow-x-auto">
      <table className="min-w-full text-left text-sm">
        <thead>
          <tr className="border-b border-cream-200 text-[11px] uppercase tracking-wider text-ink-400">
            {head.map((h) => (
              <th key={h} className="whitespace-nowrap px-5 py-2 font-medium">{h}</th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-cream-100">{children}</tbody>
      </table>
    </div>
  );
}

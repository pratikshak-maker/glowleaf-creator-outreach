import { useEffect, useState, type ReactNode } from "react";
import { ago, api, inr, when, type EmailRow, type HistoryRow, type Invitation } from "../api";
import { Badge, Card, Empty, Table } from "./ui";

export function TrackingTable({ invitations, onOpen }: { invitations: Invitation[]; onOpen: (id: string) => void }) {
  const [filter, setFilter] = useState("ALL");
  const statuses = ["ALL", "PENDING", "CONFIRMED", "DECLINED", "ESCALATED", "NO_RESPONSE", "SEND_FAILED"];
  const rows = filter === "ALL" ? invitations : invitations.filter((i) => i.status === filter);
  return (
    <Card
      title="Creator tracking"
      action={
        <select value={filter} onChange={(e) => setFilter(e.target.value)} className="rounded-lg border border-cream-200 bg-white px-2 py-1 text-xs text-ink-700">
          {statuses.map((s) => <option key={s} value={s}>{s === "ALL" ? "All statuses" : s.replace("_", " ")}</option>)}
        </select>
      }
    >
      {rows.length === 0 ? <Empty>No invitations yet. Upload a roster to start a campaign.</Empty> : (
        <Table head={["Invite", "Creator", "Email", "Campaign", "Standard", "Max", "Current offer", "Agreed", "Status", "Last response", "Last activity"]}>
          {rows.map((i) => (
            <tr key={i.invite_id} onClick={() => onOpen(i.invite_id)} className="cursor-pointer hover:bg-cream-50">
              <td className="whitespace-nowrap px-5 py-2.5 font-mono text-xs font-semibold text-leaf-700">{i.invite_id}</td>
              <td className="whitespace-nowrap px-5 py-2.5 font-medium">{i.creator_name}</td>
              <td className="whitespace-nowrap px-5 py-2.5 text-ink-500">{i.creator_email}</td>
              <td className="whitespace-nowrap px-5 py-2.5">{i.campaign_name}</td>
              <td className="whitespace-nowrap px-5 py-2.5 tabular-nums">{inr(i.standard_fee)}</td>
              <td className="whitespace-nowrap px-5 py-2.5 tabular-nums text-ink-500">{inr(i.max_fee)}</td>
              <td className="whitespace-nowrap px-5 py-2.5 tabular-nums">{inr(i.current_offer)}</td>
              <td className="whitespace-nowrap px-5 py-2.5 font-semibold tabular-nums">{inr(i.agreed_fee)}</td>
              <td className="px-5 py-2.5"><Badge value={i.status} /></td>
              <td className="max-w-[16rem] truncate px-5 py-2.5 text-ink-500" title={i.last_response || ""}>{i.last_response || "–"}</td>
              <td className="whitespace-nowrap px-5 py-2.5 text-ink-500">{ago(i.last_activity)}</td>
            </tr>
          ))}
        </Table>
      )}
    </Card>
  );
}

type Detail = Invitation & { history: HistoryRow[]; emails: EmailRow[] };

export function InvitationDrawer({ inviteId, onClose, refreshKey }: { inviteId: string | null; onClose: () => void; refreshKey: number }) {
  const [d, setD] = useState<Detail | null>(null);
  useEffect(() => {
    if (!inviteId) { setD(null); return; }
    api.get<Detail>(`/api/invitations/${encodeURIComponent(inviteId)}`).then(setD).catch(() => setD(null));
  }, [inviteId, refreshKey]);
  if (!inviteId) return null;

  // Merge emails + decisions into one timeline
  const timeline = d ? [
    ...d.emails.map((e) => ({ t: e.timestamp, kind: "email" as const, e })),
    ...d.history.map((h) => ({ t: h.timestamp, kind: "decision" as const, h })),
  ].sort((a, b) => a.t.localeCompare(b.t) || (a.kind === "email" ? -1 : 1)) : [];

  return (
    <div className="fixed inset-0 z-40 flex justify-end bg-ink-900/20" onClick={onClose}>
      <aside className="h-full w-full max-w-2xl overflow-y-auto bg-cream-50 shadow-2xl" onClick={(e) => e.stopPropagation()}>
        <header className="sticky top-0 z-10 flex items-start justify-between border-b border-cream-200 bg-white px-6 py-4">
          <div>
            <div className="font-mono text-xs font-semibold text-leaf-700">{inviteId}</div>
            <h3 className="text-lg font-semibold text-ink-900">{d?.creator_name || "…"}</h3>
            <div className="text-xs text-ink-500">{d?.creator_email}</div>
          </div>
          <button onClick={onClose} className="rounded-lg p-1.5 text-ink-400 hover:bg-cream-100" aria-label="Close">✕</button>
        </header>
        {d && (
          <div className="space-y-5 p-6">
            <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
              <Mini label="Status"><Badge value={d.status} /></Mini>
              <Mini label="Initial offer">{inr(d.standard_fee)}</Mini>
              <Mini label="Approved max">{inr(d.max_fee)}</Mini>
              <Mini label="Final agreed">{inr(d.agreed_fee)}</Mini>
            </div>
            <div className="rounded-xl border border-cream-200 bg-white p-4 text-sm">
              <dl className="grid grid-cols-[8rem_1fr] gap-y-1.5">
                <dt className="text-ink-400">Campaign</dt><dd>{d.campaign_name}</dd>
                <dt className="text-ink-400">Deliverables</dt><dd>{d.deliverables}</dd>
                <dt className="text-ink-400">Post deadline</dt><dd>{d.post_deadline}</dd>
                <dt className="text-ink-400">Stage</dt><dd className="font-mono text-xs">{d.stage}</dd>
                <dt className="text-ink-400">Reminders</dt><dd>{d.reminder_count} / 1</dd>
                <dt className="text-ink-400">Clarifications</dt><dd>{d.clarification_count} / 1</dd>
                {d.escalation_reason && (<><dt className="text-ink-400">Escalation</dt><dd className="text-amber-800">{d.escalation_reason}</dd></>)}
                {d.decline_reason && (<><dt className="text-ink-400">Decline reason</dt><dd>{d.decline_reason}</dd></>)}
                {d.thread_id && (<><dt className="text-ink-400">Gmail thread</dt><dd><a className="text-leaf-700 underline" target="_blank" rel="noreferrer" href={`https://mail.google.com/mail/u/0/#all/${d.thread_id}`}>Open in Gmail ↗</a></dd></>)}
              </dl>
            </div>
            <div>
              <h4 className="mb-2 text-xs font-semibold uppercase tracking-wider text-ink-400">Negotiation history</h4>
              {timeline.length === 0 ? <Empty>No activity yet.</Empty> : (
                <ol className="relative space-y-3 border-l border-leaf-200 pl-5">
                  {timeline.map((item, idx) => item.kind === "email" ? (
                    <li key={`e${idx}`} className="relative">
                      <span className={`absolute -left-[1.6rem] top-3 h-2.5 w-2.5 rounded-full ${item.e.direction === "INBOUND" ? "bg-sky-500" : "bg-leaf-500"}`} />
                      <div className="rounded-lg border border-cream-200 bg-white p-3">
                        <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                          <span className="font-semibold text-ink-700">{item.e.direction === "INBOUND" ? "Creator → Glowleaf" : `Glowleaf → ${item.e.kind === "ESCALATION" ? "Manager" : "Creator"}`} · {item.e.kind}</span>
                          <span className="flex items-center gap-2 text-ink-400">{when(item.e.timestamp)} <Badge value={item.e.delivery_status} /></span>
                        </div>
                        <div className="mt-1 text-sm font-medium">{item.e.subject}</div>
                        <pre className="mt-1 max-h-40 overflow-y-auto whitespace-pre-wrap font-sans text-xs text-ink-500">{item.e.body}</pre>
                        {item.e.error && <div className="mt-1 text-xs text-rose-700">Error: {item.e.error}</div>}
                      </div>
                    </li>
                  ) : (
                    <li key={`h${idx}`} className="relative">
                      <span className="absolute -left-[1.6rem] top-3 h-2.5 w-2.5 rounded-full bg-amber-400" />
                      <div className="rounded-lg border border-amber-200 bg-amber-50/50 p-3 text-sm">
                        <div className="flex items-center justify-between text-xs text-ink-400"><span className="font-semibold text-amber-800">Decision engine</span><span>{when(item.h.timestamp)}</span></div>
                        {item.h.classified_intent && (
                          <div className="mt-1 text-xs">AI interpretation: <b>{item.h.classified_intent}</b>{item.h.requested_fee !== null && <> · fee asked {inr(item.h.requested_fee)}</>}{item.h.ai && <> · confidence {(item.h.ai.confidence * 100).toFixed(0)}%</>}</div>
                        )}
                        {item.h.ai?.reason && <div className="mt-0.5 text-xs italic text-ink-500">“{item.h.ai.reason}”</div>}
                        <div className="mt-1 font-medium text-ink-900">{item.h.decision}</div>
                        {item.h.offer_made !== null && <div className="text-xs text-ink-500">Offer made: {inr(item.h.offer_made)}</div>}
                      </div>
                    </li>
                  ))}
                </ol>
              )}
            </div>
          </div>
        )}
      </aside>
    </div>
  );
}

function Mini({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="rounded-lg border border-cream-200 bg-white px-3 py-2">
      <div className="text-[10px] uppercase tracking-wider text-ink-400">{label}</div>
      <div className="mt-0.5 text-sm font-semibold tabular-nums">{children}</div>
    </div>
  );
}

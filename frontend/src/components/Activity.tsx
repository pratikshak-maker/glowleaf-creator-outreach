import { useState } from "react";
import { inr, when, type Campaign, type EmailRow, type Invitation } from "../api";
import { Badge, Card, Empty, Table } from "./ui";

export function EmailActivity({ emails, onOpen }: { emails: EmailRow[]; onOpen: (id: string) => void }) {
  const [filter, setFilter] = useState("ALL");
  const rows = emails.filter((e) =>
    filter === "ALL" ? true :
    filter === "IN" ? e.direction === "INBOUND" :
    filter === "OUT" ? e.direction === "OUTBOUND" :
    filter === "ERR" ? /FAILED|BOUNCED|UNVERIFIED|UNMATCHED/.test(e.delivery_status) :
    filter === "ESC" ? e.kind === "ESCALATION" : true);
  const tabs: [string, string][] = [["ALL", "All"], ["OUT", "Outgoing"], ["IN", "Incoming"], ["ESC", "Escalations"], ["ERR", "Errors"]];
  return (
    <Card
      title="Email activity"
      action={
        <div className="flex rounded-lg bg-cream-100 p-0.5 text-xs">
          {tabs.map(([k, l]) => (
            <button key={k} onClick={() => setFilter(k)} className={`rounded-md px-2.5 py-1 font-medium ${filter === k ? "bg-white text-ink-900 shadow-sm" : "text-ink-500"}`}>{l}</button>
          ))}
        </div>
      }
    >
      {rows.length === 0 ? <Empty>No emails yet.</Empty> : (
        <Table head={["Time", "Dir", "Invite", "Kind", "From / To", "Subject", "Status", "Thread"]}>
          {rows.map((e) => (
            <tr key={e.id} className="align-top hover:bg-cream-50">
              <td className="whitespace-nowrap px-5 py-2.5 text-ink-500">{when(e.timestamp)}</td>
              <td className="px-5 py-2.5">{e.direction === "INBOUND" ? <span className="text-sky-600">← in</span> : <span className="text-leaf-600">→ out</span>}</td>
              <td className="whitespace-nowrap px-5 py-2.5 font-mono text-xs">
                {e.invite_id ? <button className="font-semibold text-leaf-700 hover:underline" onClick={() => onOpen(e.invite_id!)}>{e.invite_id}</button> : "–"}
              </td>
              <td className="whitespace-nowrap px-5 py-2.5 text-xs font-medium text-ink-500">{e.kind}</td>
              <td className="max-w-[14rem] truncate px-5 py-2.5 text-ink-500" title={e.direction === "INBOUND" ? e.sender || "" : e.recipient || ""}>{e.direction === "INBOUND" ? e.sender : e.recipient}</td>
              <td className="max-w-[22rem] px-5 py-2.5">
                <div className="truncate font-medium" title={e.subject || ""}>{e.subject}</div>
                {e.error && <div className="text-xs text-rose-700">{e.error} {e.attempts > 1 && `(attempt ${e.attempts})`}</div>}
              </td>
              <td className="px-5 py-2.5"><Badge value={e.delivery_status} /></td>
              <td className="whitespace-nowrap px-5 py-2.5">{e.gmail_link ? <a className="text-xs text-leaf-700 underline" href={e.gmail_link} target="_blank" rel="noreferrer">Gmail ↗</a> : "–"}</td>
            </tr>
          ))}
        </Table>
      )}
    </Card>
  );
}

export function CampaignSummary({ campaign, invitations }: { campaign: Campaign | null; invitations: Invitation[] }) {
  if (!campaign) return <Card title="Campaign summary"><Empty>Select or launch a campaign.</Empty></Card>;
  const c = campaign.counts;
  const unresolved = invitations.filter((i) => !["CONFIRMED", "DECLINED", "NO_RESPONSE", "ESCALATED"].includes(i.status));
  return (
    <Card
      title={`Campaign summary — ${campaign.campaign_name}`}
      action={campaign.summary_sent_at
        ? <span className="text-xs text-leaf-700">✓ Summary emailed {when(campaign.summary_sent_at)}</span>
        : <span className="text-xs text-ink-400">Summary sends automatically once all {c.total_invitations} invitations are accounted for</span>}
    >
      <pre className="overflow-x-auto rounded-lg bg-ink-900 p-4 font-mono text-[13px] leading-6 text-leaf-100">
{`Glowleaf – Creator Outreach Summary
Campaign: ${campaign.campaign_name}

${[...invitations].sort((a, b) => a.invite_id.localeCompare(b.invite_id)).map((i) => `${i.invite_id} | ${i.status} | ${i.status === "CONFIRMED" ? i.agreed_fee : "-"}`).join("\n")}

Total invitations: ${c.total_invitations}
Confirmed: ${c.confirmed}   Declined: ${c.declined}   No response: ${c.no_response}   Escalated: ${c.escalated}
Total confirmed commercial value: ${inr(c.total_negotiated_fees)}
Completed: ${campaign.completed_at ? when(campaign.completed_at) : "in progress"}`}
      </pre>
      {unresolved.length > 0 && (
        <p className="mt-3 text-sm text-amber-800">{unresolved.length} invitation{unresolved.length === 1 ? " is" : "s are"} still in progress: {unresolved.map((u) => u.invite_id).join(", ")}.</p>
      )}
      <div className="mt-4 grid gap-2 text-xs text-ink-500 sm:grid-cols-3">
        <div>Launched: <b className="text-ink-700">{when(campaign.launched_at)}</b></div>
        <div>2-hour deadline: <b className="text-ink-700">{when(campaign.deadline_at)}</b></div>
        <div>Deadline exception: <b className="text-ink-700">{campaign.deadline_exception_sent_at ? when(campaign.deadline_exception_sent_at) : "none"}</b></div>
      </div>
      <div className="mt-4 flex flex-wrap gap-2">
        {(["CONFIRMED", "DECLINED", "NO_RESPONSE", "ESCALATED"] as const).map((s) => (
          <span key={s} className="flex items-center gap-1.5"><Badge value={s} /><span className="text-xs tabular-nums text-ink-500">{invitations.filter((i) => i.status === s).length}</span></span>
        ))}
      </div>
    </Card>
  );
}

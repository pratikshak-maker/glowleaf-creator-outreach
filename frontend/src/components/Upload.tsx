import { useRef, useState } from "react";
import { api, type ValidationResult } from "../api";
import { Badge, Button, Card, Empty, Table } from "./ui";

interface Props {
  gmailConnected: boolean;
  onLaunched: (campaignId: string) => void;
}

export default function Upload({ gmailConnected, onLaunched }: Props) {
  const [file, setFile] = useState<File | null>(null);
  const [result, setResult] = useState<ValidationResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [confirming, setConfirming] = useState(false);
  const [reportMsg, setReportMsg] = useState<string | null>(null);
  const [sheet, setSheet] = useState<"creators" | "invitations">("creators");
  const launched = useRef(false);
  const inputRef = useRef<HTMLInputElement>(null);

  async function choose(f: File | null) {
    setFile(f);
    setResult(null);
    setError(null);
    setConfirming(false);
    setReportMsg(null);
    launched.current = false;
    if (!f) return;
    setBusy(true);
    try {
      setResult(await api.upload<ValidationResult>("/api/campaigns/validate", f));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function launch() {
    if (!file || launched.current) return;
    launched.current = true; // guards against double-clicks
    setBusy(true);
    setError(null);
    try {
      const res = await api.upload<{ ok: boolean; campaign_id: string; validation: ValidationResult }>(
        "/api/campaigns/launch", file, { confirm: "LAUNCH" });
      if (!res.ok) {
        setResult(res.validation);
        launched.current = false;
      } else {
        onLaunched(res.campaign_id);
        setFile(null);
        setResult(null);
        if (inputRef.current) inputRef.current.value = "";
      }
    } catch (e) {
      setError((e as Error).message);
      launched.current = false;
    } finally {
      setBusy(false);
      setConfirming(false);
    }
  }

  async function emailReport() {
    if (!result || !file) return;
    const recipients = Array.from(new Set(result.invitations.map((i) => i.manager_email).filter(Boolean)));
    try {
      const r = await api.post<{ sent_to: string[] }>("/api/campaigns/validation-report",
        { filename: file.name, errors: result.errors, recipients });
      setReportMsg(`Validation report emailed to ${r.sent_to.join(", ")}.`);
    } catch (e) {
      setReportMsg((e as Error).message);
    }
  }

  const rows = result?.preview?.[sheet] || [];
  const cols = rows.length ? Object.keys(rows[0]).filter((c) => c !== "_row") : [];
  const invCount = result?.preview?.invitations?.length || 0;

  return (
    <div className="space-y-5">
      <Card title="Upload creator roster">
        <label
          className="flex cursor-pointer flex-col items-center justify-center rounded-xl border-2 border-dashed border-leaf-200 bg-leaf-50/40 px-6 py-10 text-center transition hover:border-leaf-400 hover:bg-leaf-50"
          onDragOver={(e) => e.preventDefault()}
          onDrop={(e) => { e.preventDefault(); choose(e.dataTransfer.files?.[0] || null); }}
        >
          <svg className="mb-3 h-9 w-9 text-leaf-500" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={1.5}>
            <path strokeLinecap="round" strokeLinejoin="round" d="M12 16.5V3m0 0L7.5 7.5M12 3l4.5 4.5M3 15v3.75A2.25 2.25 0 005.25 21h13.5A2.25 2.25 0 0021 18.75V15" />
          </svg>
          <span className="text-sm font-medium text-ink-900">{file ? file.name : "Drop Glowleaf_Input_Template.xlsx here, or click to browse"}</span>
          <span className="mt-1 text-xs text-ink-400">Two sheets required: Creators and Invitations. The whole workbook is validated before anything is sent.</span>
          <input ref={inputRef} type="file" accept=".xlsx,.xlsm" className="hidden" onChange={(e) => choose(e.target.files?.[0] || null)} />
        </label>
        {busy && <p className="mt-3 text-sm text-ink-500">Working…</p>}
        {error && <p className="mt-3 rounded-lg bg-rose-50 px-3 py-2 text-sm text-rose-700">{error}</p>}
      </Card>

      {result && (
        <Card
          title={
            <span className="flex items-center gap-2">
              Validation report
              {result.ok ? <Badge value="CONFIRMED" /> : <span className="rounded-full bg-rose-50 px-2 py-0.5 text-[11px] font-semibold text-rose-700 ring-1 ring-rose-200">{result.errors.length} ERROR{result.errors.length === 1 ? "" : "S"}</span>}
            </span>
          }
        >
          {result.ok ? (
            <p className="text-sm text-leaf-800">All checks passed. {invCount} invitation{invCount === 1 ? "" : "s"} ready to send.</p>
          ) : (
            <>
              <p className="mb-3 text-sm text-rose-700">The campaign is stopped. <b>No emails have been sent.</b> Fix the issues below and upload the corrected workbook.</p>
              <Table head={["Sheet", "Row", "Field", "Issue"]}>
                {result.errors.map((e, i) => (
                  <tr key={i}>
                    <td className="px-5 py-2 font-medium">{e.sheet}</td>
                    <td className="px-5 py-2 tabular-nums">{e.row ?? "–"}</td>
                    <td className="px-5 py-2 font-mono text-xs">{e.field ?? "–"}</td>
                    <td className="px-5 py-2 text-rose-700">{e.issue}</td>
                  </tr>
                ))}
              </Table>
              <div className="mt-4 flex items-center gap-3">
                <Button variant="ghost" onClick={emailReport} disabled={!gmailConnected}>Email this report to the manager</Button>
                {reportMsg && <span className="text-xs text-ink-500">{reportMsg}</span>}
              </div>
            </>
          )}
          {result.warnings.length > 0 && (
            <ul className="mt-4 space-y-1 rounded-lg bg-amber-50 px-4 py-3 text-sm text-amber-800">
              {result.warnings.map((w, i) => <li key={i}>⚠ {w.sheet} row {w.row}: {w.issue}</li>)}
            </ul>
          )}
        </Card>
      )}

      {result && (
        <Card
          title="Workbook preview"
          action={
            <div className="flex rounded-lg bg-cream-100 p-0.5 text-xs">
              {(["creators", "invitations"] as const).map((s) => (
                <button key={s} onClick={() => setSheet(s)} className={`rounded-md px-3 py-1 font-medium capitalize ${sheet === s ? "bg-white text-ink-900 shadow-sm" : "text-ink-500"}`}>
                  {s} ({result.preview?.[s]?.length || 0})
                </button>
              ))}
            </div>
          }
        >
          {rows.length === 0 ? <Empty>No rows found on this sheet.</Empty> : (
            <Table head={["Row", ...cols]}>
              {rows.map((r, i) => {
                const rowErr = result.errors.some((e) => e.row === r._row && e.sheet.toLowerCase() === sheet);
                return (
                  <tr key={i} className={rowErr ? "bg-rose-50/60" : ""}>
                    <td className="px-5 py-2 text-ink-400 tabular-nums">{String(r._row)}</td>
                    {cols.map((c) => <td key={c} className="whitespace-nowrap px-5 py-2">{r[c] === null || r[c] === undefined ? <span className="text-ink-400">–</span> : String(r[c])}</td>)}
                  </tr>
                );
              })}
            </Table>
          )}
        </Card>
      )}

      {result?.ok && (
        <Card title="Launch campaign">
          {!gmailConnected && <p className="mb-3 rounded-lg bg-amber-50 px-3 py-2 text-sm text-amber-800">Connect Gmail before launching.</p>}
          {!confirming ? (
            <Button onClick={() => setConfirming(true)} disabled={!gmailConnected || busy}>Review & launch</Button>
          ) : (
            <div className="rounded-lg border border-leaf-200 bg-leaf-50 p-4">
              <p className="text-sm text-ink-900">
                This will send <b>{invCount} real email{invCount === 1 ? "" : "s"}</b> from the connected Gmail account and start automated negotiation, reminders and escalations. This cannot be undone.
              </p>
              <div className="mt-3 flex gap-2">
                <Button onClick={launch} disabled={busy}>{busy ? "Launching…" : `Send ${invCount} invitation${invCount === 1 ? "" : "s"}`}</Button>
                <Button variant="ghost" onClick={() => setConfirming(false)} disabled={busy}>Cancel</Button>
              </div>
            </div>
          )}
        </Card>
      )}
    </div>
  );
}

import { useCallback, useEffect, useState } from "react";
import { AuthError, ago, api, inr, when, type AppStatus, type Campaign, type Counts, type EmailRow, type Invitation } from "./api";
import Upload from "./components/Upload";
import Login from "./components/Login";
import { InvitationDrawer, TrackingTable } from "./components/Tracking";
import { CampaignSummary, EmailActivity } from "./components/Activity";
import { Button, Card, Stat } from "./components/ui";

type Tab = "overview" | "upload" | "creators" | "emails" | "summary";
const TABS: [Tab, string][] = [["overview", "Overview"], ["upload", "New campaign"], ["creators", "Creators"], ["emails", "Email activity"], ["summary", "Summary"]];

interface Session { auth_required: boolean; logged_in: boolean; misconfigured: boolean }

export default function App() {
  const [session, setSession] = useState<Session | null>(null);
  const loadSession = useCallback(() => {
    api.get<Session>("/api/session").then(setSession).catch(() => setSession({ auth_required: false, logged_in: true, misconfigured: false }));
  }, []);
  useEffect(loadSession, [loadSession]);
  if (!session) return null;
  if (!session.logged_in) return <Login onDone={loadSession} misconfigured={session.misconfigured} />;
  return <Dashboard authRequired={session.auth_required} onLoggedOut={loadSession} />;
}

function Dashboard({ authRequired, onLoggedOut }: { authRequired: boolean; onLoggedOut: () => void }) {
  const [tab, setTab] = useState<Tab>("overview");
  const [status, setStatus] = useState<AppStatus | null>(null);
  const [campaigns, setCampaigns] = useState<Campaign[]>([]);
  const [campaignId, setCampaignId] = useState<string>("");
  const [counts, setCounts] = useState<Counts | null>(null);
  const [invitations, setInvitations] = useState<Invitation[]>([]);
  const [emails, setEmails] = useState<EmailRow[]>([]);
  const [openInvite, setOpenInvite] = useState<string | null>(null);
  const [refreshKey, setRefreshKey] = useState(0);
  const [banner, setBanner] = useState<string | null>(null);
  const [checking, setChecking] = useState(false);
  const [testTo, setTestTo] = useState("");
  const [testMsg, setTestMsg] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      const q = campaignId ? `?campaign_id=${encodeURIComponent(campaignId)}` : "";
      const [s, c, d, inv, em] = await Promise.all([
        api.get<AppStatus>("/api/status"),
        api.get<Campaign[]>("/api/campaigns"),
        api.get<Counts>(`/api/dashboard${q}`),
        api.get<Invitation[]>(`/api/invitations${q}`),
        api.get<EmailRow[]>(`/api/emails${q}`),
      ]);
      setStatus(s); setCampaigns(c); setCounts(d); setInvitations(inv); setEmails(em);
      setRefreshKey((k) => k + 1);
    } catch (e) {
      if (e instanceof AuthError) { onLoggedOut(); return; }
      setBanner(`Backend unreachable: ${(e as Error).message}`);
    }
  }, [campaignId, onLoggedOut]);

  useEffect(() => { refresh(); const t = setInterval(refresh, 5000); return () => clearInterval(t); }, [refresh]);

  // Serverless hosting (Vercel) has no background poller: while the dashboard is open it
  // drives the monitoring cycle itself. The server-side lease prevents overlapping cycles.
  const serverless = !!status?.serverless;
  const pollEvery = (status?.poll_interval_seconds || 30) * 1000;
  useEffect(() => {
    if (!serverless) return;
    const run = () => api.post("/api/tick").catch(() => undefined);
    run();
    const t = setInterval(run, pollEvery);
    return () => clearInterval(t);
  }, [serverless, pollEvery]);

  async function logout() {
    await api.post("/api/logout").catch(() => undefined);
    onLoggedOut();
  }

  useEffect(() => {
    const p = new URLSearchParams(window.location.search);
    if (p.get("gmail") === "connected") setBanner("Gmail connected successfully.");
    if (p.get("gmail_error")) setBanner(`Gmail connection failed: ${p.get("gmail_error")}`);
    if (p.toString()) window.history.replaceState({}, "", "/");
  }, []);

  const campaign = campaigns.find((c) => c.campaign_id === campaignId) || null;

  async function checkNow() {
    setChecking(true);
    try { await api.post("/api/tick"); await refresh(); } catch (e) { setBanner((e as Error).message); } finally { setChecking(false); }
  }

  async function sendTest() {
    setTestMsg("Sending…");
    try {
      const r = await api.post<{ message_id: string; delivery_status: string }>("/api/gmail/test", { to: testTo });
      setTestMsg(`Sent via Gmail (id ${r.message_id}, ${r.delivery_status}).`);
      refresh();
    } catch (e) { setTestMsg((e as Error).message); }
  }

  return (
    <div className="min-h-screen">
      {/* Top bar */}
      <header className="border-b border-cream-200 bg-white">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-3 px-4 py-3 sm:px-6">
          <div className="flex items-center gap-2.5">
            <svg viewBox="0 0 32 32" className="h-7 w-7"><path d="M6 26C6 13 15 6 27 5c-1 12-8 21-21 21z" fill="#55864f" /><path d="M8 24C13 18 18 13 24 8" stroke="#e1ecdf" strokeWidth="1.6" fill="none" /></svg>
            <div>
              <div className="text-[15px] font-semibold leading-tight text-ink-900">Glowleaf</div>
              <div className="text-[11px] leading-tight text-ink-400">Creator Outreach & Negotiation</div>
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <Pill ok={!!status?.gmail_connected} label={status?.gmail_connected ? `Gmail: ${status.gmail_email || "connected"}` : status?.gmail_configured ? "Gmail not connected" : "Gmail OAuth not configured"} />
            <Pill ok={!!status?.anthropic_configured} label={status?.anthropic_configured ? `Claude: ${status.claude_model}` : "Claude API key missing"} />
            <span className="hidden text-ink-400 sm:inline">Last check {ago(status?.last_tick?.at)}</span>
            {status?.gmail_connected
              ? <Button variant="ghost" onClick={checkNow} disabled={checking}>{checking ? "Checking…" : "Check inbox now"}</Button>
              : status?.gmail_configured && <a href="/api/auth/google/start" className="rounded-lg bg-leaf-600 px-3.5 py-2 text-sm font-medium text-white hover:bg-leaf-700">Connect Gmail</a>}
            {authRequired && <Button variant="ghost" onClick={logout}>Sign out</Button>}
          </div>
        </div>
        <nav className="mx-auto flex max-w-7xl gap-1 overflow-x-auto px-4 sm:px-6">
          {TABS.map(([k, l]) => (
            <button key={k} onClick={() => setTab(k)} className={`whitespace-nowrap border-b-2 px-3 py-2.5 text-sm font-medium transition ${tab === k ? "border-leaf-600 text-leaf-700" : "border-transparent text-ink-500 hover:text-ink-900"}`}>{l}</button>
          ))}
        </nav>
      </header>

      <main className="mx-auto max-w-7xl space-y-5 px-4 py-6 sm:px-6">
        {banner && (
          <div className="flex items-center justify-between rounded-lg border border-leaf-200 bg-leaf-50 px-4 py-2.5 text-sm text-leaf-800">
            {banner}<button onClick={() => setBanner(null)} className="text-leaf-600">✕</button>
          </div>
        )}
        {status?.last_tick?.errors?.length ? (
          <div className="rounded-lg border border-amber-200 bg-amber-50 px-4 py-2.5 text-sm text-amber-800">
            Monitor: {status.last_tick.errors.join(" · ")}
          </div>
        ) : null}

        {tab !== "upload" && (
          <div className="flex flex-wrap items-center gap-3">
            <label className="text-xs font-medium uppercase tracking-wider text-ink-400">Campaign</label>
            <select value={campaignId} onChange={(e) => setCampaignId(e.target.value)} className="rounded-lg border border-cream-200 bg-white px-3 py-1.5 text-sm">
              <option value="">All campaigns</option>
              {campaigns.map((c) => <option key={c.campaign_id} value={c.campaign_id}>{c.campaign_name} · {c.campaign_id} · {c.status}</option>)}
            </select>
          </div>
        )}

        {tab === "overview" && (
          <>
            <div className="grid grid-cols-2 gap-3 md:grid-cols-4 xl:grid-cols-5">
              <Stat label="Creators" value={counts?.total_creators ?? 0} />
              <Stat label="Invitations" value={counts?.total_invitations ?? 0} />
              <Stat label="Confirmed" value={counts?.confirmed ?? 0} tone="good" />
              <Stat label="Pending" value={counts?.pending ?? 0} hint={counts?.send_failed ? `${counts.send_failed} send failed` : undefined} />
              <Stat label="Escalated" value={counts?.escalated ?? 0} tone="warn" />
              <Stat label="Declined" value={counts?.declined ?? 0} tone="bad" />
              <Stat label="No response" value={counts?.no_response ?? 0} tone="muted" />
              <Stat label="Negotiated fees" value={inr(counts?.total_negotiated_fees ?? 0)} hint={`Standard: ${inr(counts?.standard_value_confirmed ?? 0)}`} />
              <Stat label="Saved vs approved max" value={inr(counts?.budget_saved_vs_max ?? 0)} tone="good" hint="On confirmed deals" />
              <Stat label="Over standard" value={inr(counts?.premium_over_standard ?? 0)} hint="Premium paid above standard" />
            </div>
            <div className="grid gap-5 lg:grid-cols-3">
              <div className="lg:col-span-2"><TrackingTable invitations={invitations.slice(0, 15)} onOpen={setOpenInvite} /></div>
              <div className="space-y-5">
                <Card title="Campaigns">
                  {campaigns.length === 0 ? <p className="text-sm text-ink-400">No campaigns yet.</p> : (
                    <ul className="divide-y divide-cream-100 text-sm">
                      {campaigns.slice(0, 6).map((c) => (
                        <li key={c.campaign_id} className="flex items-center justify-between py-2">
                          <button className="text-left" onClick={() => { setCampaignId(c.campaign_id); setTab("summary"); }}>
                            <div className="font-medium text-ink-900 hover:text-leaf-700">{c.campaign_name}</div>
                            <div className="text-xs text-ink-400">{c.campaign_id} · {when(c.created_at)}</div>
                          </button>
                          <span className={`text-xs font-semibold ${c.status === "COMPLETED" ? "text-leaf-700" : "text-sky-700"}`}>{c.status}</span>
                        </li>
                      ))}
                    </ul>
                  )}
                </Card>
                <Card title="System">
                  <dl className="grid grid-cols-[1fr_auto] gap-y-1.5 text-sm">
                    <dt className="text-ink-500">Inbox polling</dt><dd>every {status?.poll_interval_seconds}s{status?.serverless ? " (while open)" : ""}</dd>
                    <dt className="text-ink-500">Reminder after</dt><dd>{status?.reminder_interval_minutes} min</dd>
                    <dt className="text-ink-500">Processing window</dt><dd>{status?.campaign_deadline_minutes} min</dd>
                    <dt className="text-ink-500">Last monitor run</dt><dd>{ago(status?.last_tick?.at)}</dd>
                  </dl>
                  {status?.last_classifier_error && <p className="mt-2 text-xs text-amber-700">Classifier: {status.last_classifier_error}</p>}
                  {status?.gmail_connected && (
                    <div className="mt-4 border-t border-cream-100 pt-3">
                      <div className="mb-1.5 text-xs font-medium text-ink-500">Send a real Gmail test email</div>
                      <div className="flex gap-2">
                        <input value={testTo} onChange={(e) => setTestTo(e.target.value)} placeholder="you@yourdomain.com" className="min-w-0 flex-1 rounded-lg border border-cream-200 px-2.5 py-1.5 text-sm" />
                        <Button variant="ghost" onClick={sendTest} disabled={!testTo}>Send</Button>
                      </div>
                      {testMsg && <p className="mt-1.5 text-xs text-ink-500">{testMsg}</p>}
                    </div>
                  )}
                </Card>
              </div>
            </div>
          </>
        )}

        {tab === "upload" && (
          <Upload gmailConnected={!!status?.gmail_connected} onLaunched={(id) => { setCampaignId(id); setTab("creators"); setBanner(`Campaign ${id} launched — invitations are being sent.`); refresh(); }} />
        )}
        {tab === "creators" && <TrackingTable invitations={invitations} onOpen={setOpenInvite} />}
        {tab === "emails" && <EmailActivity emails={emails} onOpen={setOpenInvite} />}
        {tab === "summary" && <CampaignSummary campaign={campaign} invitations={campaign ? invitations : []} />}
      </main>

      <InvitationDrawer inviteId={openInvite} onClose={() => setOpenInvite(null)} refreshKey={refreshKey} />
    </div>
  );
}

function Pill({ ok, label }: { ok: boolean; label: string }) {
  return (
    <span className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 font-medium ring-1 ring-inset ${ok ? "bg-leaf-50 text-leaf-800 ring-leaf-200" : "bg-amber-50 text-amber-800 ring-amber-200"}`}>
      <span className={`h-1.5 w-1.5 rounded-full ${ok ? "bg-leaf-500" : "bg-amber-500"}`} />{label}
    </span>
  );
}

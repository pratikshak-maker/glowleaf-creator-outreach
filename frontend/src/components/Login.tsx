import { useState } from "react";
import { api } from "../api";

export default function Login({ onDone, misconfigured }: { onDone: () => void; misconfigured: boolean }) {
  const [pw, setPw] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setErr(null);
    try {
      await api.post("/api/login", { password: pw });
      onDone();
    } catch (e2) {
      setErr((e2 as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="flex min-h-screen items-center justify-center bg-cream-50 px-4">
      <form onSubmit={submit} className="w-full max-w-sm rounded-2xl border border-cream-200 bg-white p-7 shadow-card">
        <div className="mb-5 flex items-center gap-2.5">
          <svg viewBox="0 0 32 32" className="h-8 w-8"><path d="M6 26C6 13 15 6 27 5c-1 12-8 21-21 21z" fill="#55864f" /></svg>
          <div>
            <div className="text-base font-semibold text-ink-900">Glowleaf</div>
            <div className="text-xs text-ink-400">Creator Outreach & Negotiation</div>
          </div>
        </div>
        {misconfigured ? (
          <p className="rounded-lg bg-amber-50 px-3 py-2 text-sm text-amber-800">
            This deployment has no DASHBOARD_PASSWORD set, so it is locked. Add it in the Vercel project settings and redeploy.
          </p>
        ) : (
          <>
            <label className="text-xs font-medium uppercase tracking-wider text-ink-400">Dashboard password</label>
            <input type="password" autoFocus value={pw} onChange={(e) => setPw(e.target.value)}
              className="mt-1.5 w-full rounded-lg border border-cream-200 px-3 py-2 text-sm outline-none focus:border-leaf-400" />
            {err && <p className="mt-2 text-sm text-rose-700">{err}</p>}
            <button type="submit" disabled={busy || !pw}
              className="mt-4 w-full rounded-lg bg-leaf-600 px-3.5 py-2 text-sm font-medium text-white hover:bg-leaf-700 disabled:bg-leaf-300">
              {busy ? "Signing in…" : "Sign in"}
            </button>
          </>
        )}
      </form>
    </div>
  );
}

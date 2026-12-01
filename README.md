# Glowleaf – AI-Powered Creator Outreach & Negotiation

Upload one Excel roster. The system validates it, emails every creator from a real Gmail account, reads their
replies, negotiates fees within the approved limits, escalates special requests to the brand manager, and sends
**one** consolidated `Creator outreach summary` email once every invitation is accounted for (target: within two hours).

- **Backend:** Python 3.12 · FastAPI · SQLite (stdlib `sqlite3`, explicit transactions)
- **Frontend:** React 18 · TypeScript · Tailwind CSS (Vite)
- **Integrations:** Gmail API (OAuth 2.0, send/read/modify), Anthropic Claude API (reply classification), openpyxl

---

## How it works

```
 Excel upload ──► strict validation ──(any error)──► report, nothing sent
                        │ ok + explicit "Launch" confirmation
                        ▼
              initial invites via Gmail  ([INV-001] Glowleaf Creator Collaboration – …)
                        │
   every 30 s:  poll Gmail inbox ─► match invite (thread id → [INV-ID] in subject → sender)
                        │            verify sender == rostered creator
                        ▼
              Claude classifies the reply → JSON (schema-validated; invalid ⇒ UNCLEAR)
                        ▼
              Deterministic negotiation engine (rules A–J, never above max_fee)
                        ▼
      threaded reply to creator  /  ESCALATION [INV-xxx] to manager  /  status update
                        ▼
   reminders (1 per creator) → NO_RESPONSE → 2-hour deadline handling → ONE summary email
```

### Who decides what

| Concern | Decided by |
|---|---|
| What the creator *meant* (intent, fee mentioned, special requests, opt-out) | Claude (structured JSON) |
| Whether a fee is acceptable, what to offer, when to confirm/decline/escalate | `app/negotiation.py` (pure code) |
| Every number in every email | Templates in `app/emails.py`, filled by code |

Claude never sees the approved maximum fee, so it cannot leak it or be argued into it.

### Negotiation rules (implemented in `app/negotiation.py`)

| Rule | Situation | Action |
|---|---|---|
| A | Clear yes to the standard fee | `CONFIRMED` at standard fee, confirmation email |
| B | Asks `standard < fee ≤ max` | Offer that fee, **await explicit "yes"** (stage `OFFER_PENDING`), then `CONFIRMED` |
| C | Asks `fee > max` | Counter **once** with max ("maximum approved budget"). Accepts → `CONFIRMED` at max; still wants more → `DECLINED` + polite no |
| D | Declines | `DECLINED`, reason stored |
| E / F / G | Exclusivity / paid-ad usage / any other condition not in the brief | `ESCALATED`, one `ESCALATION [INV-xxx]` email to the manager, neutral "checking with the team" note to creator. Never agreed or rejected. |
| H | Unclear (or classifier confidence < 0.6) | Ask for clarification **once**; second unclear → `DECLINED` |
| I | No reply | **One** reminder after `REMINDER_INTERVAL_MINUTES`; still silent → `NO_RESPONSE`, never emailed again |
| J | Opt-out ("stop emailing me", "unsubscribe") | Overrides everything: `DECLINED` (reason `OPT_OUT`), address added to a permanent suppression list, no further email ever (also blocks future campaigns) |

Priority when a reply contains several things: opt-out → special request → decline → fee logic → unclear.
A hard invariant check (`check_invariants`) refuses to persist any offer or agreed fee above `max_fee`.

### Final statuses & summary

`CONFIRMED · DECLINED · NO_RESPONSE · ESCALATED`. An escalated invitation counts as accounted for only after the
escalation email was successfully sent. When all invitations are accounted for, exactly one email with subject
`Creator outreach summary` goes to the manager:

```
Glowleaf – Creator Outreach Summary
Campaign: Glow Serum Launch

INV-001 | CONFIRMED | 12000
INV-002 | DECLINED | -
INV-003 | NO_RESPONSE | -
INV-004 | ESCALATED | -

Total invitations: 4 … Total confirmed commercial value … Campaign completion timestamp …
```

**Two-hour window:** at the deadline, invitations that already had their reminder become `NO_RESPONSE`; others get
their single reminder immediately, and the manager receives a `[INV-…] Outreach deadline exception` email listing
what is still open. If anything is still open one further window later (2 × reminder interval), the summary is
sent anyway with an explicit **EXCEPTION** section. It never claims an open invitation is complete.

---

## 1. Prerequisites

- Python 3.12, Node.js 18+ (tested with Node 24)
- A Google account you control for sending (Gmail or Google Workspace)
- An Anthropic API key (https://console.anthropic.com)
- Real, authorised test email addresses for creators and the manager (the validator rejects `example.com` etc.)

## 2. Google Cloud / Gmail OAuth setup (one-time, ~10 minutes)

1. Open https://console.cloud.google.com/ and create a project (e.g. "Glowleaf Outreach").
2. **APIs & Services → Library →** search **Gmail API** → **Enable**.
3. **APIs & Services → OAuth consent screen** (Google Auth Platform → Branding/Audience):
   - User type **External** (or Internal for Workspace), app name "Glowleaf Outreach", your support email.
   - **Scopes:** add `gmail.send`, `gmail.readonly`, `gmail.modify`.
   - **Test users:** add the Gmail address you will send from. (While the app is in *Testing* mode, Google expires
     refresh tokens after 7 days. Reconnect if that happens.)
4. **APIs & Services → Credentials → Create credentials → OAuth client ID**
   - Application type: **Web application**
   - Authorised redirect URI: `http://localhost:8000/api/auth/google/callback`
   - Copy the **Client ID** and **Client secret**.

## 3. Configure

```powershell
cd glowleaf
copy .env.example .env
```

Edit `.env`:

```
ANTHROPIC_API_KEY=sk-ant-...
GOOGLE_CLIENT_ID=....apps.googleusercontent.com
GOOGLE_CLIENT_SECRET=...
GOOGLE_REDIRECT_URI=http://localhost:8000/api/auth/google/callback
SENDER_EMAIL=the-gmail-you-authorise@gmail.com
SESSION_SECRET=any-long-random-string
REMINDER_INTERVAL_MINUTES=30
```

`.env` is git-ignored. Never commit it.

## 4. Install & run locally

Backend (terminal 1):

```powershell
cd glowleaf\backend
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python -m uvicorn app.main:app --port 8000
```

Frontend (terminal 2):

```powershell
cd glowleaf\frontend
npm install
npm run dev
```

Open **http://localhost:3000**. (Alternatively `npm run build`; the backend then serves the built dashboard at
http://localhost:8000.)

## 5. Connect Gmail

1. In the dashboard header click **Connect Gmail** → sign in with the sender account → allow the three Gmail scopes.
2. You are redirected back; the header shows `Gmail: you@…`. The refresh token is stored in the local SQLite DB
   (table `kv`) and refreshed automatically. (Alternatively paste a refresh token into `GOOGLE_REFRESH_TOKEN`.)
3. **Overview → System → "Send a real Gmail test email"** sends a real message and shows the Gmail message id.

## 6. Run a campaign

1. Copy `Glowleaf_Input_Template.xlsx`, replace the placeholder emails with real, authorised addresses.
2. **New campaign** → drop the workbook → review the validation report and preview of both sheets.
3. **Review & launch → Send N invitations.** Re-uploading the same workbook or reusing an invite ID is blocked.
4. Reply from the creator inboxes in the same thread, e.g.:
   - `Yes, happy to do it for 10,000` → CONFIRMED
   - `I'd do it for 12k` → revised offer ₹12,000 → reply `Yes I confirm 12000` → CONFIRMED
   - `My rate is 25000, I have 400k followers` → final offer at max → `No` → DECLINED
   - `Fine at 10k but I want 3 months exclusivity` → ESCALATION email to manager
   - `Can you run my reel as a paid ad?` → ESCALATION
   - `hmm maybe` → clarification → `idk` → DECLINED
   - `Please stop emailing me` → DECLINED + do-not-contact
   - (no reply) → reminder after 30 min → NO_RESPONSE 30 min later
5. Watch **Creators** (click a row for the full negotiation timeline), **Email activity** (Gmail thread links,
   errors, escalations) and **Summary**. "Check inbox now" runs a monitoring cycle immediately.

## 7. Tests

```powershell
cd glowleaf\backend
.venv\Scripts\python -m pytest tests -q
```

51 unit/flow tests run with mocked Gmail and Claude, covering all 20 required scenarios plus prompt-injection,
hallucinated-fee guard, unverified sender, idempotent sends and deadline handling:

| # | Scenario | Test |
|---|---|---|
| 1–5 | Missing sheets, invalid creator/manager email, unknown creator | `test_validation.py::test_01…test_05` |
| 6–10 | Accept standard, counter within max, above max, accept max, reject max | `test_outreach_flow.py::test_06…test_10` |
| 11–12 | Exclusivity, paid-ad usage → escalation | `test_11…test_12` |
| 13–14 | Unclear → clarification; second unclear → declined | `test_13…test_14` |
| 15 | No response → one reminder → NO_RESPONSE | `test_15…` |
| 16 | Opt-out | `test_16…` |
| 17 | Duplicate incoming email | `test_17…` |
| 18 | Duplicate campaign launch | `test_18…` |
| 19 | Gmail API failure (temporary → retry; permanent → escalate) | `test_19…`, `test_19b…` |
| 20 | Exactly one consolidated summary | `test_20…` |

**Real Gmail integration test** (sends actual email, opt-in):

```powershell
$env:GLOWLEAF_LIVE_TEST_TO="your-test-inbox@gmail.com"
.venv\Scripts\python -m pytest tests/integration -s
```

It sends a message and a threaded follow-up, confirms both share a Gmail thread, finds the message by its
RFC Message-ID, and reads the inbox.

---

## Reliability & safety

| Requirement | Implementation |
|---|---|
| OAuth token refresh | `google.oauth2.credentials.Credentials` with refresh token; refresh failure → `GmailAuthError` shown in the dashboard |
| Retries | Exponential backoff (1s, 2s, 4s) for 429/5xx/rate-limit/network errors; 4xx are permanent and never retried |
| Idempotency / no duplicate emails | Every outbound email has a unique idempotency key (`INV-001:INITIAL`, `INV-001:REMINDER`, `INV-001:ESCALATION`, `CMP-…:SUMMARY` …). We set our own RFC `Message-ID`; after a crash mid-send the system searches Gmail `rfc822msgid:` before resending |
| Delivery honesty | Status `SENT_API_ACCEPTED` when Gmail returns an id. Upgraded to `DELIVERED_REPLY_RECEIVED` only when the creator replies; `BOUNCED` when a mailer-daemon notice arrives (the invitation is then escalated). Invitations are only marked contacted after Gmail accepted the send |
| Failure handling | Failures stored with the error text, shown in Email activity; temporary ones retried up to 5 times; a failed initial invite → `SEND_FAILED` → escalated if it can't be sent |
| Incoming dedupe | `processed_inbound` table keyed by Gmail message id, checked inside the decision transaction |
| Sender verification | Only the rostered creator address can move a negotiation; anything else is logged as `UNVERIFIED_SENDER` |
| Transactions | `BEGIN IMMEDIATE` write transactions; state change + history + dedupe marker commit atomically before any email is sent |
| Persistent state | Everything in SQLite; interrupted launches resume on the next monitor cycle |
| Rate limiting | Minimum gap between sends (`SEND_MIN_INTERVAL_SECONDS`) |
| Audit log | `audit_log` table (`GET /api/audit`) |
| Prompt injection | Reply text wrapped in delimited, escaped `<creator_email>` block; system prompt treats it as untrusted data; output constrained by JSON schema and validated with Pydantic; fees not present in the email text are rejected as hallucinations; decisions made by code, with a final invariant check |
| Auto-replies | Out-of-office / `Auto-Submitted` messages are logged but not treated as a response |

## Project layout

```
glowleaf/
├── .env.example
├── backend/
│   ├── app/
│   │   ├── main.py            FastAPI routes, Gmail OAuth, background poller
│   │   ├── outreach.py        orchestration: launch, sending, inbox, reminders, deadline, summary
│   │   ├── negotiation.py     deterministic rules A–J (pure)
│   │   ├── classifier.py      Claude classification + schema + guards
│   │   ├── gmail_client.py    Gmail API wrapper (retry, threading, parsing)
│   │   ├── excel_validator.py strict workbook validation (pure)
│   │   ├── emails.py          all email templates
│   │   ├── db.py              SQLite schema & helpers
│   │   └── config.py          environment configuration
│   ├── tests/                 unit + flow tests; tests/integration = live Gmail
│   └── requirements.txt
└── frontend/                  React + TS + Tailwind dashboard
```

## API reference (selected)

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/status` | Gmail/Claude connection, timings, last monitor run |
| GET | `/api/auth/google/start` | Begin Gmail OAuth |
| POST | `/api/campaigns/validate` | Validate an uploaded workbook (sends nothing) |
| POST | `/api/campaigns/launch` | Re-validate and launch (`confirm=LAUNCH` required) |
| POST | `/api/campaigns/validation-report` | Email a failed validation report to the manager |
| GET | `/api/campaigns`, `/api/campaigns/{id}` | Campaigns with counts |
| GET | `/api/invitations/{id}` | Invitation with negotiation history and emails |
| GET | `/api/emails` | Email activity with Gmail thread links |
| POST | `/api/tick` | Run one monitoring cycle now |
| POST | `/api/gmail/test` | Send a real test email |

## Known limitations

- Gmail does not expose read receipts, so "delivered" is inferred from replies and bounce notices.
- Outgoing emails use fixed, reviewed templates rather than AI-written text, so every commercial number is exact.
  Claude is used only to understand replies.
- Single-user local MVP: the dashboard has no login. Run it on localhost only.

# Mis Finanzas 💸

Personal finance management app with an AI-powered transaction pipeline. Bank notification emails are automatically parsed, analyzed by Gemini, and registered into a Firebase database — no manual data entry.

![Stack](https://img.shields.io/badge/React_19-Vite-blue) ![Firebase](https://img.shields.io/badge/Firebase-Firestore-orange) ![Gemini](https://img.shields.io/badge/AI-Gemini_Flash-green) ![Python](https://img.shields.io/badge/Python-3.12-blue)

---

## How It Works

```text
Gmail (bank email tagged PendingBot)
  -> Gmail watch -> Pub/Sub (change notification)
  -> Cloud Run (Python importer) -> Gemini (classification when needed)
  -> Firestore (transaction + processed marker) -> React dashboard

Cloud Scheduler -> the same Cloud Run importer (15-minute catch-up)
```

1. **Gmail notifies** Pub/Sub that the watched mailbox changed. The notification is not the email body and does not contain the transaction.
2. **Pub/Sub calls** the private Cloud Run service. The importer reads emails with the configured label (default: `Bancos/PendingBot`, editable in Settings → Finanzas).
3. **The importer applies the mail rules first.** It skips statement notices and bank-only Uber ride alerts; when classification is needed, Gemini proposes structured transaction fields.
4. **Firestore saves the transaction and its processed marker together.** Repeated deliveries do not create another transaction for the same email. The importer removes the pending label only after a terminal outcome; retryable failures remain pending.
5. **The dashboard shows the result.** Imported transactions can be reviewed and corrected; the initial classification is a suggestion, not a source of truth.

The deployed instance uses Cloud Run as its primary importer. A scheduled catch-up covers missed or delayed notifications, and a separate daily job renews Gmail watch. Neither depends on a laptop. **Gmail Finance Sync** in GitHub Actions is disabled in this instance and retained as a rollback option. Firebase Hosting CI/CD is unchanged.

See [Cloud Run import and recovery](./docs/cloud-run-import.md) for responsibilities, verification, and rollback. The deployed Cloud Run code is currently on the [cutover branch](https://github.com/mrjunos/mis-finanzas/tree/apolo/finance-cloud-run-cutover), separate from this documentation change.

---

## Stack

| Layer | Technology |
|-------|-----------|
| Frontend | React 19, Vite, Tailwind CSS |
| Auth & DB | Firebase Auth + Firestore |
| AI / LLM | Google Gemini API (`gemini-3.1-flash-lite`) |
| Email pipeline | Python 3.12, Gmail API, BeautifulSoup |
| Import automation | Gmail watch, Pub/Sub, Cloud Run, Cloud Scheduler |
| CI/CD | GitHub Actions (deploy to Firebase Hosting on merge to `main`) |

---

## Features

- **Automatic transaction import** from labeled Gmail messages
- **Multi-context view** — personal, business, and unified finance tracking
- **Budgets (Presupuestos)** — set and track spending limits by category
- **Insights** — spending patterns and cash flow overview
- **Serverless pipeline** — runs on Google Cloud, no laptop required
- **Cross-run deduplication** — processed email IDs stored in Firestore

---

## Setup

> **Live importer and runbook:** see [Cloud Run import and recovery](./docs/cloud-run-import.md). [`SETUP_CRON.md`](./SETUP_CRON.md) describes the legacy GitHub runner and its fallback setup.

### Frontend — quick start

**Prerequisites:** Node.js

```bash
npm install
cp .env.example .env   # populate with your Firebase web config
npm run dev
```

`npm run dev` / `npm run build` generate `public/firebase-messaging-sw.js` from
`sw/firebase-messaging-sw.template.js` using your `.env` values (the service
worker can't read Vite env vars, so it's templated at build time).

### Install your own instance

> Already running an instance cloned **before July 2026** (pre `.env` refactor)?
> Follow [`UPGRADING.md`](./UPGRADING.md) to pull the latest changes without
> losing your Firebase config or data.

The app is self-hostable — each instance runs against its own Firebase project:

1. **Create a Firebase project** (free Spark plan works) with:
   - **Authentication** → sign-in method **Google** enabled
   - **Cloud Firestore** enabled (deploy the rules: `firebase deploy --only firestore`)
2. **Register a Web App** in the project settings and copy its config into `.env`
   (see `.env.example` for the variable names).
3. **Push notifications (optional):** Firebase Console → Cloud Messaging → Web Push
   certificates → generate a key pair, and set `VITE_FCM_VAPID_KEY` in `.env`.
4. **Point hosting at your site:** edit `.firebaserc` — set your project ID as
   `default` and your Hosting site under the `finanzas` target.
5. **CI/CD (optional):** in your GitHub repo, set
   - **Variables:** the six `VITE_FIREBASE_*` values from `.env` (they are not secret)
   - **Secrets:** `VITE_FCM_VAPID_KEY`, plus a Firebase Hosting service account under
     the name referenced by `.github/workflows/deploy.yml`
     (`firebase init hosting:github` can generate it)
6. **First login = admin:** the first Google account that signs in bootstraps the
   `finance_settings/users` whitelist automatically; add more allowed emails from there.
7. **Gmail sync pipeline (optional):** follow [the Cloud Run operational guide](./docs/cloud-run-import.md). If you choose the legacy GitHub runner instead, use [`SETUP_CRON.md`](./SETUP_CRON.md).

### Email pipeline

For isolated testing, run the Python tests without production credentials. The legacy CLI is still available for self-hosted setup and recovery. The CLI is a **writer unless invoked with `--dry-run`**; do not run it against a live mailbox just to test connectivity.

```bash
# With the Cloud Run cutover code checked out
python3 -m unittest discover -p 'test_finance*.py'
```

---

## CI/CD

GitHub Actions runs the checks on pull requests to `main` and on pushes to `main`. It only publishes to Firebase Hosting when the changed files include more than the standalone documentation or the deploy workflow itself. Docs-only changes run the same checks without publishing a preview or updating the live site.

```
PR or push to main → GitHub Actions checks
                         └─ publish only when the change can affect the site
```

All significant changes must go through a PR — no direct pushes to `main`.

---

## Project Structure

```
├── src/                      # React frontend
│   ├── components/           # Header, Sidebar, Transactions, Presupuestos, Insights
│   ├── context/              # AuthContext, FinanceContext
│   └── firebase.js           # Firebase config
├── sw/                       # Service worker template (config injected at build)
├── gmail_finanzas_sync.py    # AI pipeline (Gmail → Gemini → Firestore)
├── utils.py                  # Shared Firestore connection helper
├── bootstrap_token.py        # One-time: seed/refresh the Gmail OAuth token in Firestore
├── requirements.txt          # Python dependencies
├── .github/workflows/        # gmail_sync.yml (fallback) + deploy.yml (hosting)
├── docs/cloud-run-import.md # Live importer architecture and recovery
└── SETUP_CRON.md             # Legacy GitHub runner setup
```

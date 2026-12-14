# Mis Finanzas: review-only API

This is an isolated staging artifact. It does not change the importer,
frontend, existing Firestore rules, GitHub Actions, billing or live data.

## Contract

Both POST endpoints require an authenticated, allowlisted service identity,
return no-store JSON, and avoid transaction IDs in URL paths or query strings.

- `/v1/transactions:lookup`: `{"gmailMessageId":"synthetic-test-message"}`.
  Returns a limited existing-transaction projection and a version, or 404. The
  path is derived as `finance_transactions/gmail_<messageId>` and is checked
  against the existing source metadata. The importer remains the only writer
  that creates ledger rows. Historical non-deterministic IDs are not searched.
- `/v1/transactions:review`:
  `{"gmailMessageId":"synthetic-test-message","version":"<lookup version>","review":{"title":"Socks","category":"Compras","subcategory":"Ropa","status":"reviewed"}}`.
  Send only fields that need correction. Mark-as-reviewed alone is supported.
  Only title, category, subcategory and reviewed status can change; the
  service checks current categories/accounts, does not mark unresolved
  accounts or transfers reviewed, and never adjusts amount/date/card. A
  Firestore transaction checks the latest snapshot version and appends a
  before/after entry atomically. 412 means reread and reassess; never
  blindly reapply an old correction. A same-version no-op does not append
  another audit record. A successful PATCH-equivalent does not return a
  replacement version; do a new lookup before a subsequent correction.
- 401/403: missing/invalid or unauthorized identity; 404: existing row not
  found; 409: manual review or unsupported status; 412: version conflict;
  422: invalid category/subcategory; 503: retry only transient failures.

## Deployment constraints

1. Deploy as a *separate*, auth-required Cloud Run service, not as a route
   on the Pub/Sub importer or the public Vercel fixture. No unauthenticated
   invocation or public IAM principals. Use a separate dedicated runtime
   service account and grant only the needed datastore entity permissions;
   do not place a Firebase admin key in the caller. Application enforcement
   scopes operations, since server SDKs do not enforce client Firestore rules.
2. Provide `REVIEW_FIRESTORE_PROJECT`, `REVIEW_TOKEN_AUDIENCE`,
   `REVIEW_ACTOR_EMAIL`, and `REVIEW_ACTOR_SUBJECT` as runtime configuration.
   The audience must be the exact expected audience of this Cloud Run
   service; the subject is the designated invoker service account's stable
   numeric unique ID. The app validates the Google signature, issuer,
   expiration, audience, and identity. Its actor is not client-selected.
3. Give the designated connector invoker identity Cloud Run Invoker on this
   service only. Have the connector mint a short-lived Google ID token for
   that audience, e.g. via Workload Identity Federation and service-account
   impersonation, without a JSON key. The connector must send the token in
   `Authorization: Bearer ...`; if Cloud Run requires a separate
   `X-Serverless-Authorization` header to preserve the full app JWT, put
   the same minted token in both headers. An existing Vercel GET tool is not
   sufficient; the Dot needs an authorized connector supporting POST and
   signed requests in scheduled runs. Do not claim that is available until
   the authenticated cold scheduled call actually passes.
4. Before live use, protect `apolo_finance_review_audit` from client writes
   under the existing wildcard Firestore rule (an overlapping deny does not
   override an allow). If read access through the app is later desired, grant
   explicitly without making the client a writer. No audit browsing route.
   Disable any request-body logging. Existing repo code and IAM policies are
   not changed by this artifact.
5. In a non-production project verify unauthenticated access is denied by
   Cloud Run, other Google principals are rejected, a signed lookup and
   review actually work, Firestore version conflicts do not overwrite
   user edits, and disabling the connector invoker revokes access without
   affecting the importer. Only then run the authorized one-row live trial.

## Write-pilot switch

Writes are disabled by default. Scope the first rollout to one existing Gmail
record by setting `REVIEW_PILOT_RECORD_SHA256` and `REVIEW_WRITE_RECORD_SHA256`
to matching SHA-256 digests. Do not add real identifiers to the repository.
Remove the write setting to disable corrections without turning off lookup.
Only enable the switch after the audit rules are deployed and the private
POST-capable connector is ready for an end-to-end trial.

## Local verification

Run `PYTHONDONTWRITEBYTECODE=1 python -m unittest discover -v`.
The tests use the WSGI HTTP entry point and an in-memory store; they do not
create credentials, call Google, or access any existing account. Cloud Run
IAM, actual Firestore transaction semantics, production account config and
Dot connector invocation remain unverified until the staged integration.

## Private MCP connector pilot

Build with `Dockerfile.mcp`. Keep Cloud Run invocation authenticated; the app
also pins the token audience, verified email and immutable subject. Set
`REVIEW_MCP_HOSTS` to exact serving hostnames and `REVIEW_PILOT_RECORD_SHA256`
to the one allowed record. Leave the write scope and owner approval public key
unset in the first deployment. This yields lookup and advanced preview only.
No anonymous endpoint or lock bypass is needed.

The ordinary tool writes the existing title, category/subcategory or reviewed
status under the matching single-record write switch. The separate advanced
tool initially supports date or an integer COP amount for an existing
credit/debit, not transfer repair, deletion, or moving money. It needs the
same exact record scope and an Ed25519 grant from a distinct owner approval
service. The connector only has the public key. Grants bind operation, actor,
audience, record, version, exact fields/values and expiry (up to 10 minutes).
A Firestore transaction enforces version and one-time approval ID and writes
the audit entry atomically. The owner signer is not exposed as an MCP tool;
deploy an independently authenticated approval UI before enabling it.
Production OAuth registration and the owner signer are not provided by the
Cloud Run identity-only staging transport.

To test both paths locally with synthetic data:

```sh
python -m pip install -r requirements-mcp.txt
PYTHONDONTWRITEBYTECODE=1 python -m unittest discover -v
```

### Installing the OAuth development demo

`oauth_demo:create_app` serves protected-resource metadata and requires a
signed Clerk OAuth access token for the MCP endpoint. It pins the issuer,
audience and access-token type and optionally pins the owner subject. The
demo has no Firestore client, no database grants, no mutation tools, and
only returns the fixture for identifier `connector-demo-2026`. Do not use
this demo service identity as a finance writer. A client that can discover
and authorize this demo still needs a separately owner-bound MCP
deployment before any real finance data is available.

The OAuth resource can optionally run a time-boxed real-read pilot. Set
`MCP_OWNER_SUBJECT` to the verified owner's stable OAuth subject, and set
`MCP_REAL_READ_URL`, `MCP_REAL_READ_AUDIENCE`, `MCP_REAL_READ_SHA256` and
`MCP_REAL_READ_UNTIL` (Unix seconds) together. The public-facing runtime
has no database role or private key. Give its service identity Cloud Run
Invoker only on the private MCP service; that service must pin the caller
and allow only the same record. The relay checks scope and expiration
before minting an ID token, does not follow redirects, calls the fixed
lookup tool, and returns only the limited read projection. Synthetic
lookup and preview continue to work; no real preview or write is exposed.
Remove `MCP_REAL_READ_URL` to close the route immediately, or revoke
the private service invoker binding. No changes to the importer.

### Standing owner-authorized Gmail ledger mode

The same owner-bound OAuth resource can be configured for imported rows with
`MCP_REAL_IMPORTED=1` and backend `REVIEW_IMPORTED_READS=1`. Only Gmail IDs
with the provider's hexadecimal message ID shape are accepted, and the private
backend still rechecks source and exact ID against the existing record.
`MCP_REAL_REVIEW_WRITES=1` and `REVIEW_IMPORTED_WRITES=1` activate the
separate normal correction tool. The dedicated Firestore runtime should get
only transaction, read, create (audit), and update permission at the database
resource. Keep Firebase clients excluded from the audit collection in the
published rules and do not run rules deployments that remove the exclusion.
Turn a gate off or remove private invoker access to disable immediately.

`MCP_REAL_ADVANCED_WRITES=1` and `REVIEW_IMPORTED_ADVANCED=1` are a separate
owner-authorized capability. They allow only an existing COP entry's amount
or date, with an exact lookup version, validated values and atomic before/after
audit. This changes ledger records only, never payment, account, currency,
transfers, or deletion. The standing owner authorization mode does not use the
separate grant signer from the older single-record pilot. Platform approval
requirements remain independent of connector switches.

# Finance event-driven pilot

This change does not deploy or enable anything. Existing GitHub Actions, Hosting, and legacy Firebase clients remain in place. The new service defaults to shadow. No real email text, transactions, refresh tokens, app credentials, or HTTP response bodies containing financial data should appear in build or request logs.

## Ingestion path

1. Configure Gmail `users.watch` for the existing import label. The Pub/Sub topic must live in the Google developer project that owns the OAuth client executing that call. Give Gmail's publisher service account publish permission only on that topic.
2. Create an authenticated push subscription. Grant its dedicated identity `roles/run.invoker` on **only the private ingestion service**. Validate the expected subscription and mailbox. Never expose the service with unauthenticated invocations.
3. Set `FINANCE_WATCH_TOPIC`, `FINANCE_PUSH_SUBSCRIPTION` (full subscription path), `FINANCE_GMAIL_MAILBOX`, and `FINANCE_IMPORT_MODE=shadow`. Use a dedicated runtime service identity and application default credentials, targeting the existing Firestore project. Do not use a downloadable service-account key. Check billing, quotas, region, and the OAuth client project before creating Cloud resources. The application uses the existing Gmail credential in Firestore without displaying or copying it; shadow does not persist a token refresh.
4. Build using `Dockerfile.finance-ingest`, deploy at min instances 0, and one instance/one concurrent request during the pilot. Use a request timeout and Pub/Sub acknowledgement deadline aligned to the processing budget; configure bounded retries and a dead-letter topic. Restrict access to deployment logs.
5. Invoke `POST /renew-watch` using a dedicated, authenticated scheduler identity. Renew daily, alert on expiry or renewal failures. The initial Gmail watch generates a push and can be used to verify the channel. Use a slower watchdog to call `POST /reconcile` through the same single writer after cutover. This prototype scans the pending label in response to a push instead of advancing a Gmail history cursor; the pending label is the backlog and a scheduled sweep handles dropped notifications. The watch is not a complete transaction feed and cannot detect events never delivered to that mailbox.
6. Take measurements in shadow: Gmail arrival, webhook delivery, and processing/lookup completion in controlled pilot runs. Shadow lists the pending label only, never calls Gemini, never writes any transaction and never removes a pending label. Use a fake message first. Do not set write mode until there is a successful real shadow event, the recovery sweep is healthy, and duplicate safeguards have been exercised.
7. At writer cutover stop the **scheduled** legacy import before enabling write mode; do not have both services calling Gemini in steady state. The processor preserves deterministic Gmail document IDs and the atomic processed-message marker, which prevent multiple records for a repeated email ID. Separate bank and merchant emails are different IDs and still need merchant-level matching; the atomic marker is not proof of that kind of deduplication.
8. Optionally set `FINANCE_REVIEW_OUTBOX=on` only after deploying the accompanying rule that blocks access from ordinary Firebase clients and wiring an authenticated consumer. The normal new transaction and its ID-only outbox event are committed together. The review relay and Dot registration are separate from the push receiver; the presence of an outbox event is not proof that Dot was notified. The separate special withdrawal branch is not included in the pilot relay.

## Rollback

Set the Cloud Run service back to `shadow` and verify it cannot write. Disable the new push subscription/scheduler if needed and restore the existing GitHub schedule. Leave the transactions and processed-message markers intact; do not replay emails or add labels in bulk. No backfill is required.

## Local verification

`python -m unittest -v test_finance_ingest_wsgi`

Keep the first production fixture to one authorized movement. Confirm one row across replay, correct amount/currency/source mapping, and one authorized review update without an account session. Target a normal Gmail-to-row delay under two minutes for the pilot, not an SLA.

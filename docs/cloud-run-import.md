# Cloud Run import and recovery

This guide describes the deployed import path. The repository retains the legacy CLI and scheduled workflow for recovery. The Cloud Run entry point and Dockerfile are on the [cutover branch](https://github.com/mrjunos/mis-finanzas/tree/apolo/finance-cloud-run-cutover). The app's frontend, authentication, and database did not move.

## What starts what?

| Component | Job |
| --- | --- |
| Gmail API watch | Publishes a mailbox change signal to a Pub/Sub topic when the watched mailbox changes. The message is not the email body. |
| Pub/Sub push subscription | Sends an authenticated HTTPS request to the importer. A non-success response or timeout can result in redelivery. |
| Cloud Run import service | Checks the configured Gmail label, reads the pending messages, applies mail rules, and calls Gemini when classification is needed. It acknowledges completed work and returns a retryable error for unfinished work. |
| Cloud Scheduler catch-up | Calls the same private importer every 15 minutes to scan labeled messages that did not get processed. It does not call Gemini when there is no work. |
| Cloud Scheduler watch renewal | Starts a short Cloud Run job once a day to renew Gmail watch before it expires. The job does not write transactions. |
| Firestore | Holds the ledger and the durable per-message processed marker. The React app reads the ledger, not Pub/Sub. |
| Review connector | Looks up an existing movement and applies permitted corrections. It does not create imported movements. |

The watch notification is a **wake-up signal**, not a one-notification-to-one-transaction contract. The importer reads the pending label and processes a bounded page. If more work remains, delivery retries and the scheduled catch-up give the importer another chance. A message that never receives the configured label is not recovered simply by running the catch-up.

## Save once; safely handle retries

- For an ordinary imported movement, the document ID is derived from the Gmail message ID (`finance_transactions/gmail_<messageId>`). The transaction and its `processed_gmail_ids/<messageId>` marker are created in one Firestore transaction. A replay does not replace a record the owner has already corrected.
- An intentionally ignored email (such as a bank-only provisional Uber ride notification) receives a processed marker **without** a ledger row. A failed import remains labeled as pending. Some transactions, such as unresolved withdrawals, are held rather than forced into a category.
- Gmail receipt time and ledger creation time are different things. The ledger's transaction date or `timestamp` is intended for the movement, not for measuring insert latency. Use the Gmail message's `internalDate` and Firestore document `createTime` or marker `processedAt`; `updateTime` can change when someone corrects the record.

## Configuration and access

- The default importer label is `Bancos/PendingBot`; it is read from the app's finance settings. The renewal job uses the configured label in its Gmail watch.
- The Pub/Sub publisher must be authorized on the topic associated with the project used by Gmail's OAuth client. The push subscription and Scheduler use separate invoker identities to reach Cloud Run. The service does not accept anonymous requests.
- Run the importer with a dedicated service identity. The deployed importer can read and create the Firestore documents needed by the pipeline; it cannot edit or delete existing ledger records. The correction connector is separate.
- Supply Gemini's existing credential through Secret Manager. Do not place tokens, API keys, bank emails, or account details in this repository, environment examples, or logs. Keep job logs to statuses, timing, and counters.
- Unauthenticated visitors and the review connector do not participate in the import trigger path. Standard app authentication and ledger review remain separate.

## Verify or troubleshoot

1. Pick an actual eligible bank email that arrived after the current service revision went live. Verify its Gmail ID, receipt time, and pending-label status; do not use a provisional Uber bank alert as proof of a missing expense.
2. Check whether the importer got a successful authenticated push or a catch-up request. A successful HTTP response proves the route responded, not by itself that a transaction was created.
3. Check the exact ledger document and processed marker; match amount, date, and source against the email. Record which writer inserted it; a legacy runner win is not proof of a Cloud Run insert. Verify one record per source and that a replay leaves it unchanged.
4. If a labeled message remains pending, check the current service revision and aggregate errors, the delivery status of Pub/Sub, the last Scheduler attempt, and whether Gmail watch is still valid. Correct the cause before changing permissions or retrying a broad batch. If a review API is temporarily unavailable, do not infer that the ledger is empty or create a manual duplicate.

## Documentation and Hosting

Hosting CI continues to validate documentation pull requests. If the change is limited to the root README, the setup or upgrade guides, files in `docs/`, or the Hosting workflow definition itself (or any combination of them), the final publish step skips both preview and live deploys. Files outside that set are treated as potentially affecting the site; for example, a documentation change bundled with a React edit or a dependency lockfile still deploys normally after checks. If the workflow cannot determine the comparison base, it fails without publishing.

When the live writer is healthy, keep the legacy **Gmail Finance Sync** workflow disabled; do not disable the repository's unrelated workflows or Firebase Hosting deployment.

## Roll back the writer if needed

1. Re-enable **only** `gmail_sync.yml` and verify that it can process pending labels.
2. Then pause the live import push subscription and its catch-up schedule. Keep Gmail watch and existing ledger documents and markers intact. Do not delete or replay the whole mailbox.
3. Fix and verify Cloud Run in isolation before switching writers again. See [legacy runner setup](../SETUP_CRON.md) for required legacy configuration.

References: [Gmail push and watch renewal](https://developers.google.com/workspace/gmail/api/guides/push), [Pub/Sub push acknowledgement and retry](https://docs.cloud.google.com/pubsub/docs/push), and [Cloud Run scaling](https://docs.cloud.google.com/run/docs/about-instance-autoscaling).

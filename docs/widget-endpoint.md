# Monthly totals for a phone widget

The widget reads an unlisted HTTPS link without an interactive login. Anyone
with the complete URL can read the summary. Monthly totals are still private
financial information even though no identity or ledger rows are returned.
Treat the link like a sharing link: do not commit it or paste it in issue
trackers, analytics, or shared logs.

## Response contract

The response contains the current Bogotá calendar month and two prior months,
newest first. It includes personal expenses in COP only. Transfers, income,
business entries, and other currencies are excluded. Categories come from a
fixed public list; custom labels are grouped into `Otros` so they cannot expose
a custom name. No transaction, account, name, memo, amount per movement, day,
or source ID is returned. A month with no eligible data has zero total and an
empty category map.

```json
{
  "currency": "COP",
  "months": [
    {"month": "2026-12", "total": 12500, "categories": {"Transporte": 12500}},
    {"month": "2026-11", "total": 0, "categories": {}},
    {"month": "2026-10", "total": 0, "categories": {}}
  ]
}
```

Fetch once and point the arrows at the adjacent entries in `months`. There are
no URL parameters for expanding the window or requesting detail. GET returns
JSON and HEAD returns headers; unsupported methods cannot write.

## Data isolation

A private Cloud Run job reads only the Firestore fields used to compute the
summary and replaces one JSON object in a private Cloud Storage bucket. The
public Cloud Run service uses a different service account: it has **no
Firestore role**, cannot list the bucket, and can read only that exact object.
It opens the latest object version on each request and validates and projects the returned JSON into the public schema instead
of passing the file through unchanged. Neither service requires a change to
Firestore client security rules.

The public route uses an unlisted random path from Secret Manager. That path is
not an authentication requirement, and is not a substitute for one if you need
stronger confidentiality. The service returns no-store and no-index headers.
Google Cloud request logs may capture the URL; restrict access to those logs.

## Tests and rollout

Run `cd widget_endpoint && python3 -m unittest -v test_widget`. Before bundling
each service, copy `summary.py` into its respective source folder
(`public/` and `refresh/`). Deploy the job and the service with their own
service accounts and the same private snapshot bucket. Give the refresh job
read-only Firestore access and access to replace only the summary object. Give
the service read access to that object and to its route secret, nothing else.
Run the job and verify the sanitized response before enabling unauthenticated
HTTPS. Schedule the private job only; no scheduler needs the public URL.
Set a small instance cap and keep the public route out of repo and deployment
examples. To revoke the link, remove unauthenticated invocation or rotate the
route secret and deploy a fresh revision.

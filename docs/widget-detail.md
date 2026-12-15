# Personal expense detail for the phone widget

Keep the current aggregate URL unchanged. Fetch the detail on demand for the
selected month with GET /widget/<separate-token>/detalle?month=YYYY-MM. HEAD is
supported. Only the three months used by the aggregate widget are eligible.
The currency is COP. Each category contains name, total, and expenses; each
expense contains date (Bogotá), amount, and a safe description. A closed set
of shared labels is used; other descriptions are generalized. Raw titles,
notes, identifiers, and account/card fields are never returned. Sort is newest
date first. All expense filters and rounding are shared with the totals.

## Staged deployment

1. Test the detail module by staging summary.py, detail/detail.py,
   detail/detail_reader.py, detail/test_detail.py, events/events.py and
   refresh/main.py in the same directory. Run python3 -m unittest test_detail.
   Keep the existing total-only reader and its service account unchanged.
2. Grant the existing private event writer its existing object read/replace
   permissions on the exact new object monthly-details-v1.json in the private
   bucket. Do not broaden the binding to the whole bucket. Keep Firebase rules,
   public-access prevention and uniform bucket-level access unchanged.
3. Bundle events/Dockerfile, events/requirements.txt, events/events.py,
   refresh/main.py, summary.py and detail/detail.py together. Deploy a staged
   revision of the authenticated existing event service with
   WIDGET_DETAIL_ENABLED=1, preserving its current identity and settings.
   Switch traffic only after the revision is ready. Invoke the authenticated
   /reconcile once, then confirm both objects were produced and compare totals
   for each month. Do not print the contents in shared logs.
4. Create a separate service identity for the detail reader, with no
   Firestore role, object listing, object writes, or access to the totals
   object. Grant read on the exact detail object using a conditional binding,
   plus access only to its own Secret Manager secret. Generate the token from
   at least 32 bytes of secure randomness, save it in Secret Manager, and bind
   an explicit version as WIDGET_DETAIL_TOKEN. Do not reuse the totals token.
   Bundle detail/Dockerfile, public/requirements.txt, detail/detail_reader.py,
   detail/detail.py and summary.py in one source directory and deploy a
   separate Cloud Run service with minimum instances zero and a small cap.
5. Start with invocation restricted. Verify a valid month and safe fields
   through authenticated HTTPS, exact cents parity with the existing widget,
   wrong path/token/month rejection, POST rejection, and no-store. Confirm
   reader IAM is restricted to only the intended object and secret. Then
   enable unauthenticated invocation for the explicitly approved URL access
   model and repeat the checks. Deliver only in the owner's private chat.
   The bearer link may appear in private request logs; limit log access and
   do not put the link in source, notes, analytics, or screenshots.

To disable immediately, remove unauthenticated invocation from the detail
service. To rotate, generate a fresh token, deploy a revision pinned to the
new secret version, then send traffic only to it and confirm the old URL
fails. The totals URL and scheduler do not need to change. If the writer
revision fails, roll traffic back to the previous private revision and
temporarily disable the detail reader so it cannot serve stale data.

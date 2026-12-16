# Stored display name pilot

For the reviewed Transport rows, Firestore stores a vetted `displayName`.
It is the display value for both Mis Finanzas and the detail widget, while
the existing private title and notes stay untouched. The pilot does not
change the importer, accounting rules, totals or eligibility.

Both readers reject an invalid stored label rather than serving private
text. The link-accessible reader only receives the familiar detail schema;
it has no access to Firestore or original source fields. The widget writer
copies a valid stored name exactly; it does not infer a payment method or
destination. Unseeded rows continue using their existing presentation.

Roll out the app renderer and the backward-compatible widget reader before
backfilling. Verify the reviewed source rows and write only the new field
using Firestore update-time preconditions. Confirm that all pilot names
match, that unrelated detail rows and the three months of totals are
unchanged, and that the route without the correct key still returns 404.
Do not commit real transaction data, credentials, or generated snapshots.

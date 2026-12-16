import datetime as dt
import json
import logging
import os

from summary import BOGOTA, aggregate
from detail import OBJECT, build_snapshot, entry

EVENT_TYPE = "google.cloud.firestore.document.v1.written"
EVENT_LIMIT = 3_000_000
SNAPSHOT_NAME = "monthly-summary-v1.json"
TOTAL_FIELDS = ("context", "type", "currency", "isTransfer", "date", "amount", "category")
DETAIL_FIELDS = TOTAL_FIELDS + ("title", "subcategory", "comments", "merchant", "description", "concept", "displayName")


def decode_docs(body):
    from google.events.cloud import firestore as event_firestore
    message = event_firestore.DocumentEventData()
    message._pb.ParseFromString(body)
    return [(doc.name, project_fields(doc._pb.fields)) for doc in (message.old_value, message.value)]


def project_fields(fields):
    def value(field):
        if field is None:
            return None
        kind = field.WhichOneof("value_type")
        if kind in {"integer_value", "double_value", "string_value", "boolean_value"}:
            return getattr(field, kind)
        if kind == "timestamp_value":
            return field.timestamp_value.ToDatetime(tzinfo=dt.timezone.utc)
        if kind == "map_value":
            return value(field.map_value.fields.get("name"))
        return None

    return {key:value(fields.get(key)) for key in DETAIL_FIELDS}


def needs_refresh(docs, project, today, detail_enabled=False):
    prefix = f"projects/{project}/databases/(default)/documents/finance_transactions/"
    if len(docs) != 2:
        return False
    names = {name for name, _ in docs if name}
    if (len(names) != 1 or any(not name.startswith(prefix)
           or not name[len(prefix):] or "/" in name[len(prefix):] for name in names)):
        return False
    before, after = (row for _, row in docs)
    if detail_enabled:
        return entry(before, today) != entry(after, today)
    return aggregate([before], today) != aggregate([after], today)


def create_writer(db, bucket, detail_enabled=False):
    from google.api_core.exceptions import NotFound, PreconditionFailed
    from main import projected_rows

    def refresh(today):
        names = (SNAPSHOT_NAME, OBJECT) if detail_enabled else (SNAPSHOT_NAME,)
        for _ in range(2):
            current = {}
            for name in names:
                existing = bucket.blob(name)
                try:
                    prior = existing.download_as_bytes(timeout=5)
                    generation = existing.generation
                    if generation is None:
                        raise RuntimeError("Missing snapshot version")
                except NotFound:
                    prior, generation = None, 0
                current[name] = (prior, generation)
            fields = DETAIL_FIELDS if detail_enabled else TOTAL_FIELDS
            rows = list(projected_rows(db, today, fields))
            snapshots = {SNAPSHOT_NAME: aggregate(rows, today)}
            if detail_enabled:
                snapshots[OBJECT] = build_snapshot(rows, today)
            written = False
            try:
                for name, snapshot in snapshots.items():
                    payload = json.dumps(snapshot, ensure_ascii=False, separators=(",", ":")).encode()
                    prior, generation = current[name]
                    if prior == payload:
                        continue
                    blob = bucket.blob(name)
                    blob.cache_control = "private, no-store"
                    blob.upload_from_string(payload, content_type="application/json",
                                            if_generation_match=generation, timeout=10)
                    written = True
                return "written" if written else "unchanged"
            except PreconditionFailed:
                continue
        raise RuntimeError("Concurrent snapshot replacement")

    return refresh


def build_app(project, refresh, decoder=decode_docs, clock=lambda: dt.datetime.now(BOGOTA).date(), detail_enabled=False):
    def app(env, respond):
        def empty(status):
            respond(status, [("Content-Length", "0"), ("Cache-Control", "no-store")])
            return [b""]

        path = env.get("PATH_INFO")
        if path not in {"/firestore", "/reconcile"} or env.get("QUERY_STRING"):
            return empty("404 Not Found")
        if env.get("REQUEST_METHOD") != "POST":
            return empty("405 Method Not Allowed")
        today = clock()
        if path == "/firestore":
            if (env.get("HTTP_CE_TYPE") != EVENT_TYPE
                    or env.get("CONTENT_TYPE", "").split(";")[0] != "application/protobuf"):
                return empty("400 Bad Request")
            try:
                size = int(env.get("CONTENT_LENGTH") or 0)
                if not 0 < size <= EVENT_LIMIT:
                    return empty("413 Payload Too Large")
                docs = decoder(env["wsgi.input"].read(size))
            except Exception:
                return empty("400 Bad Request")
            if not needs_refresh(docs, project, today, detail_enabled):
                return empty("204 No Content")
        try:
            outcome = refresh(today)
            print(f"widget_snapshot_refresh outcome={outcome}", flush=True)
        except Exception as exc:
            logging.warning("widget_snapshot_refresh error_type=%s", type(exc).__name__)
            return empty("503 Service Unavailable")
        return empty("204 No Content")
    return app


def create_app():
    from google.cloud import firestore, storage
    project = os.environ["WIDGET_PROJECT"]
    db = firestore.Client(project=project)
    bucket = storage.Client(project=project).bucket(os.environ["WIDGET_BUCKET"])
    detail_enabled = os.environ.get("WIDGET_DETAIL_ENABLED") == "1"
    return build_app(project, create_writer(db, bucket, detail_enabled), detail_enabled=detail_enabled)



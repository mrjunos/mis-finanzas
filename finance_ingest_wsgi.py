"""Authenticated Pub/Sub transport; Cloud Run IAM is the perimeter."""
import base64
import binascii
import json
import logging
import os
import re
import time

LOG = logging.getLogger(__name__)
MAX_REQUEST_BYTES = 16_384
HISTORY_ID = re.compile(r"[0-9]{1,40}\Z")
GMAIL_MESSAGE_ID = re.compile(r"[0-9a-f]{10,32}\Z")
TOPIC = re.compile(r"projects/[a-z0-9-]+/topics/[A-Za-z0-9._~+%-]+\Z")


def parse_notice(payload, mailbox, subscription):
    """Validate the wrapped Pub/Sub shape and bind it to one mailbox."""
    if not isinstance(payload, dict) or payload.get("subscription") != subscription:
        raise ValueError("Unexpected subscription")
    message = payload.get("message")
    if not isinstance(message, dict) or not isinstance(message.get("data"), str):
        raise ValueError("Missing Pub/Sub payload")
    encoded = message["data"].encode("ascii")
    try:
        raw = base64.b64decode(encoded + b"=" * (-len(encoded) % 4), altchars=b"-_", validate=True)
        notice = json.loads(raw)
    except (ValueError, binascii.Error) as exc:
        raise ValueError("Invalid watch notice") from exc
    if not isinstance(notice, dict) or str(notice.get("emailAddress", "")).casefold() != mailbox.casefold():
        raise ValueError("Unexpected mailbox")
    if not HISTORY_ID.fullmatch(str(notice.get("historyId", ""))):
        raise ValueError("Missing history ID")


def make_app(run_pending, renew_watch, *, mailbox, subscription, mode):
    if mode not in {"shadow", "single-write", "write"} or not mailbox or not subscription:
        raise ValueError("Invalid import configuration")

    def respond(start, code):
        start(code, [("Content-Length", "0"), ("Cache-Control", "no-store")])
        return [b""]

    def app(environ, start_response):
        path = environ.get("PATH_INFO")
        method = environ.get("REQUEST_METHOD")
        if path == "/healthz" and method == "GET":
            return respond(start_response, "204 No Content")
        if path not in {"/push", "/reconcile", "/renew-watch"}:
            return respond(start_response, "404 Not Found")
        if method != "POST":
            return respond(start_response, "405 Method Not Allowed")
        try:
            length = int(environ.get("CONTENT_LENGTH") or 0)
            if not 0 <= length <= MAX_REQUEST_BYTES:
                return respond(start_response, "413 Payload Too Large")
            if path == "/push":
                body = environ["wsgi.input"].read(length)
                parse_notice(json.loads(body), mailbox, subscription)
        except (ValueError, UnicodeError, KeyError, RecursionError):
            return respond(start_response, "400 Bad Request")

        started = time.monotonic()
        try:
            if path == "/renew-watch":
                renewal = renew_watch()
                LOG.info("watch_renewed expiration_ms=%s", int(renewal["expiration"]))
            else:
                result = run_pending(shadow=(mode == "shadow"))
                counts = result["counts"]
                LOG.info(
                    "import_scan mode=%s processed=%d pending=%d existing=%d ignored=%d held=%d retry=%d remaining=%s elapsed_ms=%d",
                    mode, counts.get("processed", 0), counts.get("pending", 0),
                    counts.get("existing", 0), counts.get("ignored", 0),
                    counts.get("held", 0), counts.get("retry", 0),
                    bool(result["has_more"]), int((time.monotonic() - started) * 1000),
                )
                if mode != "shadow" and (counts.get("retry") or result["has_more"]):
                    return respond(start_response, "503 Service Unavailable")
        except Exception as exc:
            LOG.error("import_operation_failed cause=%s", type(exc).__name__)
            return respond(start_response, "503 Service Unavailable")
        return respond(start_response, "204 No Content")

    return app


def scoped_import(email_id, process, already_processed, db, gmail, client_factory, label):
    """Process one operator-selected, pending Gmail message without scanning the inbox."""
    if not GMAIL_MESSAGE_ID.fullmatch(email_id):
        raise ValueError("Invalid pilot Gmail message ID")
    if already_processed(db, email_id):
        return {"counts": {"existing": 1}, "has_more": False}
    outcome = process(db, gmail, client_factory(), label, email_id)
    return {"counts": {outcome: 1}, "has_more": False}


def create_app():
    """Resolve server credentials lazily; never accept arbitrary Gmail arguments."""
    from google import genai
    from gmail_finanzas_sync import (
        authenticate_gmail, drain_pending, get_configured_label, get_label_id,
        is_processed, pending_ids, process_pending_message,
    )
    from utils import conectar_db

    topic = os.environ["FINANCE_WATCH_TOPIC"]
    if not TOPIC.fullmatch(topic):
        raise ValueError("Invalid watch topic")
    mailbox = os.environ["FINANCE_GMAIL_MAILBOX"]
    subscription = os.environ["FINANCE_PUSH_SUBSCRIPTION"]
    mode = os.getenv("FINANCE_IMPORT_MODE", "shadow")
    pilot_id = os.getenv("FINANCE_PILOT_GMAIL_ID", "")
    if mode == "single-write":
        if not GMAIL_MESSAGE_ID.fullmatch(pilot_id):
            raise ValueError("Single-write mode requires an exact Gmail message ID")
    elif pilot_id:
        raise ValueError("Pilot message ID may only be set in single-write mode")

    def context(*, persist):
        db = conectar_db(use_adc=True)
        gmail = authenticate_gmail(db, persist_refresh=persist)
        account = gmail.users().getProfile(userId="me").execute().get("emailAddress", "")
        if account.casefold() != mailbox.casefold():
            raise RuntimeError("OAuth mailbox mismatch")
        label = get_label_id(gmail, get_configured_label(db))
        if not label:
            raise RuntimeError("Configured Gmail label not found")
        return db, gmail, label

    def run_pending(*, shadow):
        db, gmail, label = context(persist=False)
        if shadow:
            ids, has_more = pending_ids(gmail, label, max_pages=1)
            return {"counts": {"pending": len(ids)}, "has_more": has_more}
        def make_client():
            return genai.Client(api_key=os.environ["GEMINI_API_KEY"])
        if mode == "single-write":
            return scoped_import(pilot_id, process_pending_message, is_processed,
                                 db, gmail, make_client, label)
        return drain_pending(db, gmail, make_client(), label, max_pages=1)

    def renew_watch():
        _, gmail, label = context(persist=False)
        return gmail.users().watch(
            userId="me", body={"topicName": topic, "labelIds": [label], "labelFilterBehavior": "include"}
        ).execute()

    return make_app(run_pending, renew_watch, mailbox=mailbox, subscription=subscription, mode=mode)

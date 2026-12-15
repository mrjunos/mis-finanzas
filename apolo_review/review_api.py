"""Private, single-owner review service; does not ingest or create ledger rows."""
import hashlib
import hmac
import json
import logging
import os
import re
from http import HTTPStatus

ID_RE = re.compile(r"[A-Za-z0-9_-]{1,128}", re.ASCII)
FIELDS = ("title", "category", "subcategory", "status")
VIEW = ("date", "amount", "currency", *FIELDS)
READ_TYPES = ("debit", "credit", "transfer")
READ_CONTEXTS = ("personal", "business")
MAX_BODY = 4096


class ApiError(Exception):
    def __init__(self, status, code):
        self.status, self.code = status, code


def safe_account_label(value):
    """Return a short private ledger alias, never an unmasked account number."""
    if (not isinstance(value, str) or not 1 <= len(value) <= 96
            or not value.isprintable() or "@" in value or "://" in value):
        return None
    value = value.strip()
    if value.casefold() in ("", "general", "unknown", "sin especificar"):
        return None
    return re.sub(r"\d(?:[ .-]*\d){4,}",
                  lambda match: "••••" + "".join(filter(str.isdigit, match.group()))[-4:],
                  value)


def projection(data):
    result = {key: data[key] for key in VIEW if key in data}
    movement_type = "transfer" if data.get("isTransfer") is True else data.get("type")
    if movement_type in READ_TYPES:
        result["type"] = movement_type
    context = data.get("context")
    if context in READ_CONTEXTS:
        result["context"] = context
    account = safe_account_label(data.get("card"))
    if account and movement_type in ("debit", "transfer"):
        result["originAccount"] = account
    if account and movement_type == "credit":
        result["destinationAccount"] = account
    if movement_type == "transfer":
        dest = safe_account_label(data.get("destinationCard"))
        if dest:
            result["destinationAccount"] = dest
    return result


def patch_for(data, update, categories, accounts):
    current_cat = data.get("category")
    target_cat = update.get("category", current_cat)
    if "category" in update or "subcategory" in update:
        if not isinstance(target_cat, str) or target_cat not in categories:
            raise ApiError(422, "unknown_category")
        # An omitted subcategory cannot silently survive a category change.
        if target_cat != current_cat and "subcategory" not in update:
            update = {**update, "subcategory": ""}
        sub = update.get("subcategory", data.get("subcategory", ""))
        if sub and sub not in categories[target_cat]:
            raise ApiError(422, "unknown_subcategory")
    if update.get("status") == "reviewed":
        if data.get("type") == "transfer" or data.get("isTransfer"):
            raise ApiError(409, "transfer_needs_manual_review")
        if not data.get("card") or data["card"] not in accounts:
            raise ApiError(409, "account_needs_review")
        resolution = data.get("cardResolution")
        if isinstance(resolution, dict) and resolution.get("status") == "unresolved":
            raise ApiError(409, "account_needs_review")
        if data.get("status") not in ("pending", "reviewed"):
            raise ApiError(409, "unsupported_status_transition")
    return {k: v for k, v in update.items() if data.get(k) != v}


def ensure_source(data, message_id):
    source = data.get("source")
    if not isinstance(source, dict) or source.get("provider") != "gmail" or source.get("gmailMessageId") != message_id:
        raise ApiError(404, "transaction_not_found")


def parse_body(environ):
    if environ.get("CONTENT_TYPE", "").split(";", 1)[0] != "application/json":
        raise ApiError(415, "json_required")
    try:
        size = int(environ.get("CONTENT_LENGTH", ""))
    except ValueError:
        raise ApiError(411, "content_length_required") from None
    if size < 1 or size > MAX_BODY:
        raise ApiError(413, "invalid_body_size")
    try:
        def unique_object(pairs):
            obj = {}
            for key, value in pairs:
                if key in obj:
                    raise ValueError("duplicate key")
                obj[key] = value
            return obj
        body = json.loads(environ["wsgi.input"].read(size), object_pairs_hook=unique_object)
    except (UnicodeError, ValueError, RecursionError):
        raise ApiError(400, "invalid_json") from None
    if not isinstance(body, dict):
        raise ApiError(400, "invalid_body")
    return body


def parse_update(body):
    if set(body) != {"gmailMessageId", "version", "review"}:
        raise ApiError(400, "invalid_fields")
    version, review = body["version"], body["review"]
    if not isinstance(version, str) or not 1 <= len(version) <= 128:
        raise ApiError(400, "version_required")
    if not isinstance(review, dict) or not review or not set(review) <= set(FIELDS):
        raise ApiError(400, "invalid_review_fields")
    normalized = {}
    for field, value in review.items():
        if not isinstance(value, str) or len(value) > (200 if field == "title" else 100):
            raise ApiError(400, "invalid_review_value")
        if any(ord(c) < 32 or ord(c) == 127 for c in value):
            raise ApiError(400, "invalid_review_value")
        value = value.strip()
        if (not value and field != "subcategory") or (field == "status" and value != "reviewed"):
            raise ApiError(400, "invalid_review_value")
        normalized[field] = value
    return version, normalized


def create_app(store, authenticate, *, read_scope=None, write_scope=None):
    for scope in (read_scope, write_scope):
        if scope is not None and not re.fullmatch(r"[a-f0-9]{64}", scope):
            raise ValueError("Invalid review scope")
    if write_scope is not None and (read_scope is None or not hmac.compare_digest(read_scope, write_scope)):
        raise ValueError("The write pilot requires the matching single-record read scope")
    def application(environ, start_response):
        headers = [("Content-Type", "application/json"), ("Cache-Control", "private, no-store"),
                   ("X-Content-Type-Options", "nosniff")]
        try:
            path = environ.get("PATH_INFO")
            if path not in ("/v1/transactions:lookup", "/v1/transactions:review"):
                raise ApiError(404, "not_found")
            if environ.get("REQUEST_METHOD") != "POST":
                headers.append(("Allow", "POST"))
                raise ApiError(405, "method_not_allowed")
            actor = authenticate(environ.get("HTTP_AUTHORIZATION", ""))
            body = parse_body(environ)
            mid = body.get("gmailMessageId")
            if not isinstance(mid, str) or not ID_RE.fullmatch(mid):
                raise ApiError(400, "invalid_gmail_message_id")
            is_lookup = path.endswith(":lookup")
            if not is_lookup and write_scope is None:
                raise ApiError(403, "review_disabled")
            if read_scope is not None:
                digest = hashlib.sha256(mid.encode("utf-8")).hexdigest()
                if not hmac.compare_digest(read_scope, digest):
                    raise ApiError(404, "transaction_not_found")
            if is_lookup:
                if set(body) != {"gmailMessageId"}:
                    raise ApiError(400, "invalid_fields")
                result = store.lookup(mid)
            else:
                version, update = parse_update(body)
                result = store.review(mid, version, update, actor)
            status = 200
        except ApiError as e:
            status, result = e.status, {"error": e.code}
        except Exception:
            # Never log identifiers, financial payloads, or backend exception details.
            logging.error("Finance review request failed")
            status, result = 503, {"error": "temporarily_unavailable"}
        payload = json.dumps(result, ensure_ascii=False, allow_nan=False).encode("utf-8")
        headers.append(("Content-Length", str(len(payload))))
        start_response(f"{status} {HTTPStatus(status).phrase}", headers)
        return [payload]
    return application


def _version(snapshot):
    # RFC3339 at nanosecond precision; microseconds alone can lose concurrency data.
    return snapshot.update_time.rfc3339()


class FirestoreStore:
    def __init__(self, db, transactional, server_timestamp):
        self.db, self.transactional, self.server_timestamp = db, transactional, server_timestamp

    def _read(self, snapshot, mid):
        if not snapshot.exists:
            raise ApiError(404, "transaction_not_found")
        data = snapshot.to_dict()
        ensure_source(data, mid)
        return data

    def _ref(self, mid):
        return self.db.collection("finance_transactions").document("gmail_" + mid)

    def lookup(self, mid):
        snapshot = self._ref(mid).get()
        return {"transaction": projection(self._read(snapshot, mid)), "version": _version(snapshot)}

    def review(self, mid, expected, update, actor):
        ref = self._ref(mid)
        audit_ref = self.db.collection("apolo_finance_review_audit").document()

        @self.transactional
        def apply(transaction):
            snapshot = ref.get(transaction=transaction)
            data = self._read(snapshot, mid)
            if _version(snapshot) != expected:
                raise ApiError(412, "version_mismatch")
            categories, accounts = {}, []
            if any(k in update for k in ("category", "subcategory", "status")):
                config = self.db.collection("finance_settings").document("default")
                config = config.get(transaction=transaction)
                if not config.exists:
                    raise ApiError(503, "category_config_unavailable")
                config = config.to_dict()
                accounts = config.get("accounts") or []
                for row in config.get("categories", []):
                    if isinstance(row, str):
                        categories[row] = []
                    elif isinstance(row, dict) and isinstance(row.get("name"), str):
                        categories[row["name"]] = row.get("subcategories") or []
            patch = patch_for(data, update, categories, accounts)
            if patch:
                transaction.update(ref, patch)
                transaction.create(audit_ref, {
                    "transactionId": ref.id, "actor": actor,
                    "before": {k: data.get(k) for k in patch}, "after": patch,
                    "previousVersion": expected, "reviewedAt": self.server_timestamp,
                })
            return {"transaction": projection({**data, **patch}), "changed": bool(patch)}
        return apply(self.db.transaction())


    def advanced_preview(self, mid, changes):
        from advanced import plan_for

        snapshot = self._ref(mid).get()
        data = self._read(snapshot, mid)
        patch = plan_for(data, changes)
        return {"version": _version(snapshot), "before": {k: data.get(k) for k in patch}, "after": patch}

    def advanced_apply(self, mid, expected, changes, actor, jti):
        from advanced import plan_for

        ref = self._ref(mid)
        audit_ref = self.db.collection("apolo_finance_review_audit").document("advanced_" + jti)

        @self.transactional
        def apply(transaction):
            snapshot = ref.get(transaction=transaction)
            data = self._read(snapshot, mid)
            if _version(snapshot) != expected:
                raise ApiError(412, "version_mismatch")
            if audit_ref.get(transaction=transaction).exists:
                raise ApiError(409, "approval_already_used")
            patch = plan_for(data, changes)
            if not patch:
                raise ApiError(409, "no_changes_to_apply")
            transaction.update(ref, patch)
            transaction.create(audit_ref, {
                "transactionId": ref.id, "actor": actor, "operation": "advanced_correction",
                "before": {k: data.get(k) for k in patch}, "after": patch,
                "previousVersion": expected, "reviewedAt": self.server_timestamp,
            })
            return {"changed": True, "fields": sorted(patch)}
        return apply(self.db.transaction())


def google_authenticator(audience, actor_email, actor_subject):
    from google.auth.transport.requests import Request
    from google.oauth2.id_token import verify_oauth2_token
    # Discovery/keys are fetched by google-auth over HTTPS. Never accept bearer
    # tokens via URL, or identity values from client-supplied headers.
    def authenticate(value):
        prefix, sep, token = value.partition(" ")
        if prefix.lower() != "bearer" or not sep or not token or len(token) > 8192:
            raise ApiError(401, "authentication_required")
        try:
            claims = verify_oauth2_token(token, Request(), audience=audience)
        except ValueError:
            raise ApiError(401, "invalid_identity_token") from None
        if (claims.get("email") != actor_email or claims.get("email_verified") is not True
                or claims.get("sub") != actor_subject):
            raise ApiError(403, "identity_not_authorized")
        return claims["email"]
    return authenticate


def create_production_app():
    from google.cloud import firestore
    auth = google_authenticator(os.environ["REVIEW_TOKEN_AUDIENCE"],
                               os.environ["REVIEW_ACTOR_EMAIL"],
                               os.environ["REVIEW_ACTOR_SUBJECT"])
    db = firestore.Client(project=os.environ["REVIEW_FIRESTORE_PROJECT"])
    return create_app(
        FirestoreStore(db, firestore.transactional, firestore.SERVER_TIMESTAMP), auth,
        read_scope=os.environ.get("REVIEW_PILOT_RECORD_SHA256"),
        write_scope=os.environ.get("REVIEW_WRITE_RECORD_SHA256"),
    )

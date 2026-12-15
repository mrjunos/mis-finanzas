import hmac
import json
import logging
import os
import re

from summary import CATEGORIES, WINDOW, currency_value, minor_units

HEADERS = (
    ("Content-Type", "application/json; charset=utf-8"),
    ("Cache-Control", "private, no-store"),
    ("X-Robots-Tag", "noindex, nofollow"),
    ("X-Content-Type-Options", "nosniff"),
    ("Referrer-Policy", "no-referrer"),
)


def sanitize(data):
    if not isinstance(data, dict) or data.get("currency") != "COP":
        raise ValueError("Invalid snapshot")
    months = data.get("months")
    if not isinstance(months, list) or len(months) != WINDOW:
        raise ValueError("Invalid window")
    result = []
    seen = set()
    for item in months:
        m = item["month"]
        if not isinstance(m, str) or not re.fullmatch(r"20\d{2}-(0[1-9]|1[0-2])", m) or m in seen:
            raise ValueError("Invalid month")
        seen.add(m)
        safe = {}
        for key, value in item["categories"].items():
            if key in CATEGORIES:
                n = minor_units(value)
                if not n:
                    raise ValueError("Invalid aggregate")
                safe[key] = n
        result.append({"month":m,"total":currency_value(sum(safe.values())),
                       "categories":{k:currency_value(v) for k,v in safe.items()}})
    return {"currency":"COP","months":result}


def build_app(read_snapshot, path):
    if not re.fullmatch(r"/widget/[A-Za-z0-9_-]{32,80}", path):
        raise ValueError("Invalid deployment path")

    def app(environ, respond):
        def out(status, body):
            encoded = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
            respond(status, [*HEADERS, ("Content-Length",str(len(encoded)))])
            return [encoded] if environ.get("REQUEST_METHOD") != "HEAD" else [b""]

        if (not hmac.compare_digest(environ.get("PATH_INFO", "").encode(),path.encode())
                or environ.get("QUERY_STRING")):
            return out("404 Not Found", {"error":"not_found"})
        if environ.get("REQUEST_METHOD") not in {"GET","HEAD"}:
            return out("405 Method Not Allowed", {"error":"method_not_allowed"})
        try:
            raw = read_snapshot()
            if len(raw) > 8192:
                raise ValueError("Invalid snapshot size")
            data = sanitize(json.loads(raw))
        except Exception as exc:
            logging.warning("widget_snapshot_unavailable error_type=%s", type(exc).__name__)
            return out("503 Service Unavailable", {"error":"summary_unavailable"})
        return out("200 OK", data)
    return app


def snapshot_reader(bucket, retry=None):
    # A download can populate Blob.generation with the version it read.
    # Use a fresh handle for every request so an hourly replacement is visible.
    return lambda: bucket.blob("monthly-summary-v1.json").download_as_bytes(timeout=5, retry=retry)


def create_app():
    from google.api_core.retry import Retry
    from google.cloud import storage
    bucket = storage.Client().bucket(os.environ["WIDGET_BUCKET"])
    return build_app(snapshot_reader(bucket, Retry(timeout=7)), os.environ["WIDGET_PATH"])

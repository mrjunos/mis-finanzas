"""Read the isolated detail snapshot over a separately revocable HTTPS link."""
import datetime as dt
import hmac
import json
import os
import re

from detail import OBJECT, SAFE_LABELS, fallback
from summary import BOGOTA, CATEGORIES, WINDOW, currency_value, minor_units, shift_month

LIMIT = 4_000_000
TOKEN = re.compile(r"[A-Za-z0-9_-]{40,96}", re.ASCII)
QUERY = re.compile(r"month=(\d{4}-(?:0[1-9]|1[0-2]))", re.ASCII)
PATH = re.compile(r"/widget/([A-Za-z0-9_-]{40,96})/detalle", re.ASCII)
HEADERS = [("Cache-Control", "private, no-store"), ("X-Content-Type-Options", "nosniff"),
           ("X-Robots-Tag", "noindex, nofollow"), ("Referrer-Policy", "no-referrer"),
           ("Content-Type", "application/json; charset=utf-8")]

def clean(value, month, today):
    if value["currency"] != "COP" or value["month"] != month:
        raise ValueError("Invalid snapshot")
    out, used = [], set()
    for group in value["categories"]:
        cat = group["name"]
        if cat not in CATEGORIES or cat in used:
            raise ValueError("Invalid category")
        used.add(cat)
        labels = {label for (category, _), label in SAFE_LABELS.items() if category == cat}
        labels.add(fallback(cat))
        rows, total = [], 0
        for item in group["expenses"]:
            date = dt.date.fromisoformat(item["date"])
            cents = minor_units(item["amount"])
            if date.isoformat() != item["date"] or item["date"][:7] != month or date > today or not cents:
                raise ValueError("Invalid expense")
            label = item["description"] if isinstance(item["description"], str) and item["description"] in labels else fallback(cat)
            rows.append({"date": date.isoformat(), "amount": currency_value(cents), "description": label})
            total += cents
        out.append({"name": cat, "total": currency_value(total),
                    "expenses": sorted(rows, key=lambda item: item["date"], reverse=True)})
    return {"currency": "COP", "month": month, "categories": out}

def build_app(token, read, clock=lambda: dt.datetime.now(BOGOTA).date()):
    if not TOKEN.fullmatch(token):
        raise ValueError("Invalid detail route credential")
    def app(env, respond):
        method = env.get("REQUEST_METHOD")
        def reply(status, data, extra=()):
            body = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()
            respond(status, HEADERS + list(extra) + [("Content-Length", str(len(body)))])
            return [b"" if method == "HEAD" else body]
        path = PATH.fullmatch(env.get("PATH_INFO", ""))
        if not path or not hmac.compare_digest(path[1], token):
            return reply("404 Not Found", {"error": "not_found"})
        if method not in ("GET", "HEAD"):
            return reply("405 Method Not Allowed", {"error": "method_not_allowed"}, [("Allow", "GET, HEAD")])
        today = clock()
        query = QUERY.fullmatch(env.get("QUERY_STRING", ""))
        if not query or query[1] not in {shift_month(today, -i).strftime("%Y-%m") for i in range(WINDOW)}:
            return reply("404 Not Found", {"error": "month_not_available"})
        try:
            raw = read()
            if len(raw) > LIMIT:
                raise ValueError("Snapshot exceeds limit")
            data = clean(json.loads(raw)[query[1]], query[1], today)
        except Exception:
            return reply("503 Service Unavailable", {"error": "detail_unavailable"})
        return reply("200 OK", data)
    return app

def create_app():
    from google.cloud import storage
    bucket = storage.Client().bucket(os.environ["WIDGET_BUCKET"])
    def read():
        blob = bucket.blob(OBJECT)
        return blob.download_as_bytes(end=LIMIT, timeout=5)
    return build_app(os.environ["WIDGET_DETAIL_TOKEN"], read)

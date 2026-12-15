"""Read one widget month; display only counts and rows that need a concept."""
import argparse
from collections import Counter
import datetime as dt
import json
import subprocess
import urllib.parse
import urllib.request

from detail import MISSING, display_label, fallback, normalize, source_missing, SUBS
from summary import BOGOTA, CATEGORIES, contribution, currency_value, shift_month

SOURCE = ("title", "comments", "merchant", "description", "concept")
FIELDS = ("date", "currency", "type", "isTransfer", "context", "amount", "category", "subcategory") + SOURCE

def unpack(field):
    if not isinstance(field, dict) or not field:
        return None
    key, value = next(iter(field.items()))
    if key == "mapValue":
        return {k: unpack(v) for k, v in value.get("fields", {}).items()}
    if key == "arrayValue":
        return [unpack(v) for v in value.get("values", [])]
    if key == "integerValue":
        return int(value)
    return value

def view(data):
    return {key: unpack(value) for key, value in data.get("fields", {}).items()}

def audit(rows, today, month, config):
    out = {"eligible":0, "without_origin_description":0, "generic_after_fix":0,
           "transfers_missing_motive":0, "origin_fields_present":Counter(),
           "category_counts":Counter(), "needs_input":[]}
    for row in rows:
        item = contribution(row, today)
        if not item or item[0].strftime("%Y-%m") != month:
            continue
        date, cat, cents = item
        out["eligible"] += 1
        out["category_counts"][cat] += 1
        for key in SOURCE:
            if normalize(row.get(key)) not in MISSING:
                out["origin_fields_present"][key] += 1
        empty = source_missing(row)
        out["without_origin_description"] += empty
        label = display_label(row, cat)
        out["generic_after_fix"] += label in {"Por identificar", fallback(cat)}
        missing_motive = label == "Transferencia"
        out["transfers_missing_motive"] += missing_motive
        if empty or missing_motive:
            out["needs_input"].append({"date":date.isoformat(), "amount":currency_value(cents),
                                       "category":cat, "why":"no_origin" if empty else "unknown_transfer_motive"})
    categories = config.get("categories") or []
    out["configured_category_summary"] = {}
    for c in categories:
        if isinstance(c, str):
            c = {"name": c}
        if not isinstance(c, dict) or c.get("type") == "credit" or c.get("context") == "business":
            continue
        name, subs = c.get("name"), c.get("subcategories") or []
        cat = name if name in CATEGORIES else "Otras categorías personalizadas"
        counts = out["configured_category_summary"].setdefault(cat, {"configured_subcategories":0, "recognized_safe_subcategories":0})
        counts["configured_subcategories"] += len(subs)
        counts["recognized_safe_subcategories"] += sum((name, normalize(s)) in SUBS for s in subs)
    out["needs_input_count"] = len(out["needs_input"])
    out["needs_input"] = sorted(out["needs_input"], key=lambda r:r["date"], reverse=True)[:12]
    return out

def main():
    p = argparse.ArgumentParser()
    p.add_argument("--project", required=True)
    p.add_argument("--month", required=True)
    args = p.parse_args()
    first = dt.date.fromisoformat(args.month + "-01")
    end = shift_month(first, 1)
    today = dt.datetime.now(BOGOTA).date()
    if not shift_month(today, -2) <= first <= today:
        p.error("Select a month included in the live widget.")
    token = subprocess.check_output(["gcloud","auth","print-access-token","--quiet"],text=True).strip()
    if not token:
        p.error("No authenticated Cloud SDK access.")
    project = urllib.parse.quote(args.project, safe="")
    base = f"https://firestore.googleapis.com/v1/projects/{project}/databases/(default)/documents"
    def fetch(route, body=None):
        request = urllib.request.Request(base + route, data=None if body is None else json.dumps(body).encode(),
                headers={"Authorization":"Bearer " + token, "Content-Type":"application/json"})
        with urllib.request.urlopen(request, timeout=25) as r:
            return json.load(r)
    def projected_rows():
        for kind, lo, hi in (
            ("stringValue", first.isoformat(), end.isoformat()),
            ("timestampValue", dt.datetime.combine(first, dt.time(), BOGOTA).isoformat(),
                               dt.datetime.combine(end, dt.time(), BOGOTA).isoformat()),
        ):
            query = {"structuredQuery":{
                "from":[{"collectionId":"finance_transactions"}],
                "select":{"fields":[{"fieldPath":key} for key in FIELDS]},
                "where":{"compositeFilter":{"op":"AND","filters":[
                  {"fieldFilter":{"field":{"fieldPath":"date"},"op":op,"value":{kind:value}}}
                  for op,value in (("GREATER_THAN_OR_EQUAL",lo),("LESS_THAN",hi))]}}}}
            for result in fetch(":runQuery",query):
                if "document" in result:
                    yield view(result["document"])
    config = view(fetch("/finance_settings/default?mask.fieldPaths=categories"))
    print(json.dumps(audit(projected_rows(), today, args.month, config), ensure_ascii=False, indent=2))

if __name__ == "__main__":
    main()

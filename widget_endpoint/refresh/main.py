import datetime as dt
import json
import os

from google.cloud import firestore, storage
from google.cloud.firestore_v1.base_query import FieldFilter
from summary import BOGOTA, WINDOW, aggregate, shift_month

FIELDS = ("context","type","currency","isTransfer","date","amount","category")


def projected_rows(db, today, fields=FIELDS):
    first, last = shift_month(today, 1-WINDOW), shift_month(today, 1)
    col = db.collection("finance_transactions")
    ranges = (
        (first.isoformat(),last.isoformat()),
        (dt.datetime.combine(first,dt.time(),BOGOTA),dt.datetime.combine(last,dt.time(),BOGOTA)),
    )
    for lo, hi in ranges:
        q = col.where(filter=FieldFilter("date",">=",lo)).where(filter=FieldFilter("date","<",hi)).select(fields)
        yield from (snapshot.to_dict() for snapshot in q.stream(timeout=25))


def main():
    today = dt.datetime.now(BOGOTA).date()
    payload = json.dumps(aggregate(projected_rows(firestore.Client(), today),today),
                         ensure_ascii=False,separators=(",",":")).encode()
    target = storage.Client().bucket(os.environ["WIDGET_BUCKET"]).blob("monthly-summary-v1.json")
    target.cache_control = "private, no-store"
    target.upload_from_string(payload,content_type="application/json",timeout=10)


if __name__ == "__main__":
    main()


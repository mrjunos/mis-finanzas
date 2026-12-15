import datetime as dt
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from zoneinfo import ZoneInfo

BOGOTA = ZoneInfo("America/Bogota")
CATEGORIES = (
    "Hogar", "Comida", "Transporte", "Salud y Bienestar", "Estilo de Vida y Ocio",
    "Financiero y Deudas", "Ropa", "Educación", "Entretenimiento", "Otros",
)
WINDOW = 3


def shift_month(day, offset):
    n = day.year * 12 + day.month - 1 + offset
    return dt.date(n // 12, n % 12 + 1, 1)


def local_day(value):
    if isinstance(value, dt.datetime):
        return (value.astimezone(BOGOTA) if value.tzinfo else value).date()
    if isinstance(value, dt.date):
        return value
    if isinstance(value, str):
        try:
            return dt.date.fromisoformat(value)
        except ValueError:
            try:
                return local_day(dt.datetime.fromisoformat(value.replace("Z", "+00:00")))
            except ValueError:
                return None
    return None


def minor_units(value):
    if isinstance(value, bool):
        return None
    try:
        amount = Decimal(str(value))
        if not amount.is_finite() or amount <= 0 or amount > 10**12:
            return None
        return int((amount * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    except (TypeError, ValueError, InvalidOperation):
        return None


def currency_value(cents):
    return cents // 100 if cents % 100 == 0 else cents / 100


def contribution(row, today):
    if (row.get("context") != "personal" or row.get("type") != "debit"
            or row.get("currency") != "COP" or row.get("isTransfer") is True):
        return None
    day = local_day(row.get("date"))
    amount = minor_units(row.get("amount"))
    if not day or not shift_month(today, 1-WINDOW) <= day <= today or not amount:
        return None
    raw = row.get("category")
    if isinstance(raw, dict):
        raw = raw.get("name")
    cat = raw if isinstance(raw, str) and raw in CATEGORIES else "Otros"
    return day, cat, amount


def aggregate(rows, today):
    months = [shift_month(today, i).strftime("%Y-%m") for i in range(0, -WINDOW, -1)]
    counts = {m: {} for m in months}
    for row in rows:
        item = contribution(row, today)
        if item is None:
            continue
        day, cat, amount = item
        m = day.strftime("%Y-%m")
        totals = counts[m]
        totals[cat] = totals.get(cat, 0) + amount
    return {"currency":"COP","months":[
        {"month":m,"total":currency_value(sum(counts[m].values())),
         "categories":{c:currency_value(counts[m][c]) for c in CATEGORIES if c in counts[m]}}
        for m in months
    ]}


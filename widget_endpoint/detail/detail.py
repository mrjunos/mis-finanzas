"""Project only safe detail fields; raw titles never leave the private writer."""
from summary import CATEGORIES, WINDOW, contribution, currency_value, shift_month

OBJECT = "monthly-details-v1.json"
SAFE_LABELS = {
    ("Comida", "desayuno"): "Desayuno",
    ("Comida", "almuerzo"): "Almuerzo",
    ("Comida", "cena"): "Cena",
    ("Transporte", "metro"): "Metro",
    ("Transporte", "uber"): "Viaje en app",
    ("Transporte", "transporte a la oficina"): "Traslado",
    ("Transporte", "transporte a terapia"): "Traslado",
    ("Hogar", "tapete"): "Tapete",
}
def fallback(category):
    return "Gasto personal" if category == "Otros" else f"Gasto en {category}"

def entry(row, today):
    value = contribution(row, today)
    if value is None:
        return None
    day, category, cents = value
    raw = row.get("title")
    key = raw.strip().casefold() if isinstance(raw, str) else ""
    label = SAFE_LABELS.get((category, key), fallback(category))
    return day.isoformat(), category, cents, label

def build_snapshot(rows, today):
    months = {shift_month(today, -i).strftime("%Y-%m"): {} for i in range(WINDOW)}
    for row in rows:
        if (value := entry(row, today)) is not None:
            date, category, cents, label = value
            months[date[:7]].setdefault(category, []).append((date, cents, label))
    return {
        month: {
            "currency": "COP", "month": month,
            "categories": [
                {"name": cat, "total": currency_value(sum(c for _, c, _ in groups[cat])),
                 "expenses": [{"date": d, "amount": currency_value(c), "description": label}
                              for d, c, label in sorted(groups[cat], reverse=True)]}
                for cat in CATEGORIES if cat in groups
            ],
        } for month, groups in months.items()
    }

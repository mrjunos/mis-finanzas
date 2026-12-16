"""Project only safe detail fields; raw titles never leave the private writer."""
import json
from pathlib import Path
import re
import unicodedata

from summary import CATEGORIES, WINDOW, contribution, currency_value, shift_month

OBJECT = "monthly-details-v1.json"
# Stored labels are data, not derived a second time by the widget.
PILOT_MODES = ("Uber", "DiDi", "Metro", "Taxi", "Bus", "Moto", "Transporte")
PILOT_DESTINATIONS = ("Oficina", "Terapia")
PILOT_LABELS = {"Por identificar", *PILOT_MODES} | {
    f"{mode} · {destination}" for mode in PILOT_MODES
    for destination in PILOT_DESTINATIONS
}

CANONICAL_DISPLAY_NAMES = frozenset(json.loads(
    Path(__file__).with_name("finance-display-names.json").read_text(encoding="utf-8")
))

def stored_display_label(row):
    value = row.get("displayName")
    if value is None:
        return None
    return value if isinstance(value, str) and value in CANONICAL_DISPLAY_NAMES else "Por identificar"

# Return vetted display strings, never a matched substring, comment, or raw title.
LABELS = {
    "uber": "Uber", "uber rides": "Uber", "dlo uber rides": "Uber",
    "uber trip": "Uber", "dlo uber trip": "Uber",
    "metro": "Metro", "metromedellin": "Metro", "metro medellin": "Metro",
    "exito": "Éxito", "almacenes exito": "Éxito", "exito com": "Éxito",
    "netflix": "Netflix", "netflix com": "Netflix", "spotify": "Spotify",
    "spotify premium": "Spotify", "rappi prime": "Rappi Prime", "rappi": "Rappi",
    "homecenter": "Homecenter", "decathlon": "Decathlon", "jumbo": "Jumbo",
    "amazon": "Amazon", "amazon com": "Amazon", "chatgpt": "ChatGPT",
    "openai chatgpt": "ChatGPT", "action black": "Action Black",
    "dhl": "DHL", "epm": "EPM", "tigo": "Tigo", "somos internet": "Somos Internet",
    "bold sa libertar": "Libertar", "libertar": "Libertar",
    "frisby": "Frisby", "kfc": "KFC", "animal cocina": "Animal Cocina",
    "torrealta": "Torrealta", "torrealta viva envigado": "Torrealta",
    "desayuno": "Desayuno", "almuerzo": "Almuerzo", "cena": "Cena",
    "almuerzo con la familia": "Almuerzo", "almuerzo de hoy": "Almuerzo",
    "tapete": "Tapete", "medias": "Medias", "pollo congelado": "Pollo congelado",
    "transporte a la oficina": "Traslado", "transporte a terapia": "Traslado",
    "transporte en moto": "Transporte en moto", "parqueadero": "Parqueadero",
    "gasolina": "Gasolina", "intereses": "Intereses", "terapia": "Consulta",
    "arriendo": "Arriendo", "compra de cafe bk": "Café BK",
}
# A combined subcategory never implies one specific merchant or mode.
SUBS = {
    ("Transporte", "uber taxi"): "Taxi / app",
    ("Transporte", "metro bus"): "Transporte público",
    ("Transporte", "gasolina peajes"): "Combustible / peajes",
    ("Transporte", "parqueadero"): "Parqueadero",
    ("Transporte", "vuelos"): "Vuelos",
    ("Comida", "domicilios rappi"): "Domicilio",
    ("Comida", "restaurantes cafes"): "Restaurante / café",
    ("Hogar", "mercado"): "Mercado", ("Hogar", "arriendo"): "Arriendo",
    ("Hogar", "muebles"): "Muebles", ("Hogar", "internet"): "Internet",
    ("Hogar", "servicios publicos"): "Servicios públicos",
    ("Hogar", "plan celular"): "Plan celular",
    ("Salud y Bienestar", "gym"): "Gimnasio",
    ("Salud y Bienestar", "citas medicas copagos"): "Consulta / copago",
    ("Salud y Bienestar", "medicamentos farmacia"): "Farmacia",
    ("Estilo de Vida y Ocio", "suscripciones"): "Suscripción",
    ("Estilo de Vida y Ocio", "regalos"): "Regalo",
    ("Financiero y Deudas", "intereses comisiones"): "Intereses / comisiones",
    ("Financiero y Deudas", "seguros"): "Seguro",
}
MOTIVES = {
    "Traslado": "Transporte", "Transporte en moto": "Transporte",
    "Almuerzo": "Almuerzo", "Desayuno": "Desayuno", "Cena": "Cena",
    "Café BK": "Café BK", "Consulta": "Consulta", "Arriendo": "Arriendo",
}
MISSING = {"", "sin concepto especificado", "sin descripcion", "sin concepto",
           "importado automaticamente desde gmail via ia", "movimiento", "n a"}
TRANSFER = re.compile(r"^(?:(?:bancolombia|nequi) )?(?:transferencia|transferiste|traslado|enviaste|giro)\b")
BANK_PREFIX = re.compile(r"^(?:compra(?: en| con tarjeta en)?|pago(?: en| a)?|comercio)\s+")
BANK_TAIL = re.compile(r"\s+(?:ref(?:erencia)?|aut(?:orizacion)?|codigo|orden|pedido|transaccion)\s+\d+(?:\s+\d+)*$")
SIGNAL = re.compile(r"\b(?:en el comercio|comercio|concepto|descripcion|motivo)\s+([a-z]+(?: [a-z]+){0,4})(?:\s+\d+|$)")

def raw_label(value):
    if isinstance(value, dict):
        value = value.get("name")
    return value if isinstance(value, str) else ""

def normalize(value):
    raw = unicodedata.normalize("NFKD", raw_label(value)[:800].casefold())
    text = "".join(ch for ch in raw if not unicodedata.combining(ch))
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())

def find_label(value, *, note=False):
    raw = raw_label(value)
    if re.search(r"[^\s@]+@[^\s@]+", raw):
        return None
    key = normalize(raw)
    key = BANK_PREFIX.sub("", BANK_TAIL.sub("", key))
    if result := LABELS.get(key):
        return result
    if note:
        for match in SIGNAL.finditer(key):
            if result := LABELS.get(match.group(1)):
                return result
    return None

def source_missing(row):
    return all(normalize(row.get(key)) in MISSING for key in
               ("title", "merchant", "description", "concept", "comments"))

def fallback(category):
    return "Gasto personal" if category == "Otros" else f"Gasto en {category}"

def display_label(row, category):
    if (stored := stored_display_label(row)) is not None:
        return stored
    title = row.get("title")
    notes = row.get("comments")
    concept = row.get("concept")
    description = row.get("description")
    label = (find_label(title) or find_label(row.get("merchant")) or find_label(concept)
             or find_label(description) or find_label(notes, note=True))
    if any(TRANSFER.match(normalize(t)) for t in (title, description, notes)):
        if purpose := MOTIVES.get(label or find_label(title, note=True)):
            return f"Transferencia · {purpose}"
        return "Transferencia"
    if label:
        return label
    if sub := SUBS.get((category, normalize(row.get("subcategory")))):
        return sub
    return "Por identificar" if source_missing(row) else fallback(category)

def accepted_labels(category):
    # Older snapshots remain readable during a reader-first deployment.
    return ({fallback(category), "Por identificar", "Transferencia", "Viaje en app"}
            | CANONICAL_DISPLAY_NAMES
            | set(LABELS.values()) | {v for (cat, _), v in SUBS.items() if cat == category}
            | {f"Transferencia · {v}" for v in MOTIVES.values()})

def entry(row, today):
    value = contribution(row, today)
    if value is None:
        return None
    day, category, cents = value
    label = display_label(row, category)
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


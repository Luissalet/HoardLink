"""How an entry of the capture door is shown: the words of its buttons, its facts, and its agent tools."""

from __future__ import annotations

import re
from datetime import date
from typing import Any

from .. import money

#: What the button that takes it there says.
DOES: dict[str, tuple[str, str]] = {
    "paper": ("Guardar en {app}", "Keep in {app}"), "ticket": ("Llevar el ticket a {app}", "Take the receipt to {app}"), "expense": ("Apuntar el gasto en {app}", "Record the expense in {app}"),
    "item": ("Añadir a {app}", "Add to {app}"), "recipe": ("Guardar la receta en {app}", "Keep the recipe in {app}"), "shopping": ("Añadir a la compra", "Add to the shopping list"),
    "contact": ("Guardar el contacto en {app}", "Keep the contact in {app}"), "reminder": ("Recordar", "Remind me"), "shipment": ("Seguir el envío en {app}", "Follow the parcel in {app}"),
    "trip": ("Añadir al viaje en {app}", "Add to the trip in {app}"), "idea": ("Guardar la idea en {app}", "Keep the idea in {app}"), "note": ("Guardar la nota en {app}", "Keep the note in {app}"),
    "quote": ("Guardar la cita en {app}", "Keep the quote in {app}"), "watch": ("Vigilar el precio en {app}", "Watch the price in {app}"), "game": ("Añadir a la lista de {app}", "Add to the {app} list"),
    "model3d": ("Guardar la pieza en {app}", "Keep the part in {app}"), "statement": ("Importar en {app}", "Import into {app}"), "cards": ("Estudiar en {app}", "Study in {app}"),
}
_KEEP = ("Guardar en {app}", "Keep in {app}")
_FACT = {"amount": ("Importe", "Amount"), "due": ("Día", "Day"), "date": ("Fecha", "Date"), "time": ("Hora", "Time"), "place": ("Sitio", "Place"), "price": ("Precio", "Price"),
         "merchant": ("Comercio", "Shop"), "warranty_months": ("Garantía", "Warranty"), "phones": ("Teléfono", "Phone"), "emails": ("Correo", "E-mail"), "company": ("Empresa", "Company"),
         "number": ("Número", "Number"), "source": ("De", "From")}
_FACTS_OF = {"paper": ("amount", "due", "date"), "ticket": ("amount", "date"), "expense": ("merchant", "amount", "date"), "item": ("price", "merchant", "date", "warranty_months", "place"),
             "reminder": ("due", "time", "place"), "contact": ("phones", "emails", "company"), "shipment": ("number",), "watch": ("price",), "trip": ("due",), "quote": ("source",)}
_WEEK = {"es": "lun mar mié jue vie sáb dom".split(), "en": "Mon Tue Wed Thu Fri Sat Sun".split()}
_MONTH = {"es": "ene feb mar abr may jun jul ago sep oct nov dic".split(), "en": "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()}


def app_label(name: str) -> str:
    """«Kafka's Hoard» and «Home Hoard» as people say them."""
    return re.sub(r"\s*['’]s\s+Hoard$|\s+Hoard$", "", name).strip() or name


def does(what: str, app: str) -> dict[str, str]:
    es, en = DOES.get(what, _KEEP)
    return {"es": es.format(app=app), "en": en.format(app=app)}


def day(iso: str, lang: str) -> str:
    try:
        d = date.fromisoformat(iso[:10])
    except ValueError:
        return iso
    return f"{_WEEK[lang][d.weekday()]} {d.day} {_MONTH[lang][d.month - 1]}" + (f" {d.year}" if d.year != date.today().year else "")


def facts_of(g: Any) -> list[dict[str, Any]]:
    """What was read of a guess, to see at a glance and to correct: ``[{key, raw, label, value}]``."""
    out = []
    for key in _FACTS_OF.get(g.what, ()):
        raw = g.data.get(key)
        if raw in (None, "", [], 0):
            continue
        value = {"es": str(raw), "en": str(raw)}
        if key in ("amount", "price"):
            value = {lang: money.format_money(raw, g.data.get("currency") or "EUR", lang) for lang in ("es", "en")}
        elif key in ("due", "date"):
            value = {lang: day(str(raw), lang) for lang in ("es", "en")}
        elif key == "warranty_months":
            n, es, en = (raw // 12, "año", "year") if raw % 12 == 0 else (raw, "mes", "month")
            value = {"es": f"{n} {es if n == 1 else 'años' if es == 'año' else 'meses'}", "en": f"{n} {en}{'' if n == 1 else 's'}"}
        elif isinstance(raw, list):
            value = dict.fromkeys(("es", "en"), ", ".join(str(v) for v in raw[:2]))
        label = ("Vence", "Due") if key == "due" and g.what == "paper" and g.kind != "appointment" else _FACT[key]
        out.append({"key": key, "raw": raw, "label": {"es": label[0], "en": label[1]}, "value": value})
    return out


_ID = {"type": "string", "description": "The entry's id."}
TOOLS: list[dict[str, Any]] = [
    {"name": "hub_capture",
     "description": "Put anything at the one door of the family: a text, a web address or a local file (a photo of a paper, a PDF, a recording, a 3D model). The Hub reads it, says what it is and where it goes, and waits "
                    "for a yes; place=true takes it there now when there is nothing to ask. Answers the entry with its places, the other things it gives (the expense of a receipt, the object of a warranty) and the "
                    "question when it is not clear.\nKeywords: guarda esto, apunta esto, mete esto donde toque, capturar, save this, file this away.",
     "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}, "url": {"type": "string"}, "path": {"type": "string", "description": "Absolute path of a local file."}, "title": {"type": "string"},
                                                      "note": {"type": "string", "description": "What the person said about it."}, "place": {"type": "boolean", "description": "Take it to its place now when there is nothing to ask."}}}},
    {"name": "hub_captures",
     "description": "What has arrived and has no place yet (state=waiting), or where things went (state=placed). With id, one entry whole.\nKeywords: sin sitio, pendientes de guardar, dónde fue, unfiled, inbox.",
     "inputSchema": {"type": "object", "properties": {"state": {"type": "string", "enum": ["waiting", "placed", "discarded"]}, "id": _ID, "limit": {"type": "integer"}}}, "annotations": {"readOnlyHint": True}},
    {"name": "hub_capture_place",
     "description": "Take an entry to its place: the proposal, one of its places or answers (choice), or any other app/kind (to). also lists the extra things to make from it; without it, the ones already picked.\n"
                    "Keywords: llévalo a, guárdalo en, file it in.",
     "inputSchema": {"type": "object", "properties": {"id": _ID, "choice": {"type": "string", "description": "The id of a place or of an answer, such as paper>kafka/document."},
                                                      "to": {"type": "string", "description": "app/kind, or the id of a material route."}, "also": {"type": "array", "items": {"type": "string"}},
                                                      "into": {"type": "string", "description": "hoard:// address of the thing that takes it."}, "title": {"type": "string"},
                                                      "set": {"type": "object", "description": "Corrected facts: amount, due (YYYY-MM-DD), price…"}, "args": {"type": "object", "description": "Answers to what the app asks."}}, "required": ["id"]}},
    {"name": "hub_capture_undo",
     "description": "Take an entry out of where it went and leave it waiting again; left says what its app keeps. discard=true throws a waiting entry away, and calling again without it brings it back.\nKeywords: ahí no iba, sácalo, tíralo.",
     "inputSchema": {"type": "object", "properties": {"id": _ID, "discard": {"type": "boolean"}}, "required": ["id"]}},
    {"name": "hub_capture_join",
     "description": "Make one paper of several photos that are its pages (ids of waiting entries; pages in an entry says which came together, and sure when they number themselves). They become one PDF, in the order of their page numbers or in the one they came. apart=true with id takes them apart again.\nKeywords: juntar fotos, varias páginas, una sola carta, several pages, one document.",
     "inputSchema": {"type": "object", "properties": {"ids": {"type": "array", "items": {"type": "string"}}, "id": _ID, "apart": {"type": "boolean"}}}},
    {"name": "hub_capture_habits",
     "description": "What goes to its place by itself because the person has said yes to the same several times, and how to change it: direct=true or false for one, forget to start it again.\nKeywords: qué va solo, deja de guardarlo solo.",
     "inputSchema": {"type": "object", "properties": {"sig": {"type": "string"}, "to": {"type": "string"}, "direct": {"type": "boolean"}, "forget": {"type": "string"}}}},
]

__all__ = ["DOES", "TOOLS", "app_label", "does", "day", "facts_of"]

"""Ten shortcuts to start from (:mod:`shortcuts`), all switched off until the person takes one.

Each says what comes out (``to``) and, when several tools of an app could do it, which one (``by``); the way there is worked
out from what the installed apps declare when the gallery is asked for, so a tool renamed in its app does not break one
here. One whose apps are not installed is shown with what it lacks.
"""

from __future__ import annotations

from typing import Any

_TOLD = {"do": "notify", "title": "${result.title}"}

GALLERY: tuple[dict[str, Any], ...] = (
    {"id": "g-write", "icon": "text", "name": {"es": "Ponerme a escribir", "en": "Sit down to write"},
     "when": {"on": "button"}, "with": {"from": "things", "app": "writer", "kind": "writing", "limit": 1, "as": "each"},
     "steps": [{"do": "hub", "tool": "hub_mode_set", "args": {"mode": "escribir"}}, {"do": "open"}], "places": ["home", "palette", "phone"]},
    {"id": "g-listen", "icon": "audio", "name": {"es": "Escuchar lo que he escrito hoy", "en": "Listen to what I wrote today"},
     "when": {"on": "time", "at": "22:00"}, "with": {"from": "things", "app": "writer", "kind": "writing", "since": "last", "limit": 5, "as": "each"},
     "steps": [{"do": "make", "to": "boltagon/reading", "by": "listening_create"}, {"do": "tray"}, _TOLD], "places": ["palette"]},
    {"id": "g-meeting", "icon": "audio", "name": {"es": "Transcribir cada grabación", "en": "Transcribe every recording"},
     "when": {"on": "thing", "app": "baird", "kind": "recording", "change": "new"},
     "steps": [{"do": "make", "to": "talos/recording", "by": "scribe_import_file"}, {"do": "notify", "title": "${result.title}", "body": {"es": "Transcrita", "en": "Transcribed"}}], "places": ["palette"]},
    {"id": "g-trip", "icon": "place", "name": {"es": "Las reservas que archivo, a su viaje", "en": "The bookings I file, to their trip"},
     "when": {"on": "thing", "app": "kafka", "kind": "document", "change": "new"}, "only": [{"field": "thing.title", "op": "contains", "value": {"es": "reserva, billete, vuelo, hotel, embarque", "en": "booking, ticket, flight, hotel, boarding"}}],
     "steps": [{"do": "make", "to": "hermes/segment", "by": "trip_paste"}], "result": "propose", "places": ["palette"]},
    {"id": "g-week", "icon": "page", "name": {"es": "Las lecturas de la semana, en un audio", "en": "The week's reading as one audio"},
     "when": {"on": "time", "at": "18:00", "days": ["fri"]}, "with": {"from": "things", "app": "links", "kind": "link", "since": "7d", "limit": 12, "as": "together"},
     "steps": [{"do": "write", "text": {"es": "Conviértelo en un guion para escucharlo de seguido: qué dice cada artículo y qué merece leerse entero. Frases cortas, sin listas ni enlaces, unos ocho minutos.",
                                        "en": "Turn it into a script to listen to in one go: what each article says and which deserve a full read. Short sentences, no lists or links, about eight minutes."}},
               {"do": "make", "to": "boltagon/reading", "by": "listening_create"}, {"do": "tray"}, _TOLD], "places": ["palette"]},
    {"id": "g-invoice", "icon": "expense", "name": {"es": "Las facturas que archivo, a las cuentas", "en": "The invoices I file, to the accounts"},
     "when": {"on": "thing", "app": "kafka", "kind": "document", "change": "new"}, "only": [{"field": "thing.title", "op": "contains", "value": {"es": "factura, recibo, ticket", "en": "invoice, receipt, bill"}}],
     "steps": [{"do": "make", "to": "ledger/tx", "by": "expense_record"}], "result": "propose", "places": ["palette"]},
    {"id": "g-arrived", "icon": "product", "name": {"es": "Lo que llega, al inventario de casa", "en": "What arrives, to the home inventory"},
     "when": {"on": "thing", "app": "hermes", "kind": "shipment", "change": "changed"}, "only": [{"field": "thing.summary", "op": "contains", "value": "entregado, delivered"}],
     "steps": [{"do": "make", "to": "homehoard/item", "by": "item_add_from_purchase"}], "result": "propose", "places": ["palette"]},
    {"id": "g-figure", "icon": "mesh", "name": {"es": "Una foto, en figura para imprimir", "en": "A photo into a figure to print"},
     "when": {"on": "button"}, "with": {"from": "selected", "type": "image"},
     "steps": [{"do": "make", "to": "vulcan/generation", "by": "vulcan_model_from_image"}, {"do": "tray"}, _TOLD], "places": ["palette", "phone"]},
    {"id": "g-sell", "icon": "product", "name": {"es": "Poner una pieza a la venta", "en": "Put a print up for sale"},
     "when": {"on": "button"}, "with": {"from": "selected", "app": "vulcan", "kind": "model", "type": "mesh"},
     "steps": [{"do": "make", "to": "mercator/launch", "by": "launch_create"}, {"do": "open"}], "places": ["palette"]},
    {"id": "g-recipe", "icon": "recipe", "name": {"es": "Las recetas que guardo, al recetario", "en": "The recipes I save, to the cookbook"},
     "when": {"on": "thing", "app": "links", "kind": "link", "change": "new"}, "only": [{"field": "thing.text", "op": "contains", "value": {"es": "ingredientes", "en": "ingredients"}}],
     "steps": [{"do": "make", "to": "cookhoard/recipe-draft", "by": "import_recipe_text"}, _TOLD], "places": ["palette"]},
)

__all__ = ["GALLERY"]

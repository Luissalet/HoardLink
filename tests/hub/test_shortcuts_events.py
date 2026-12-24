"""What happens in the apps as people say it: each sentence is read as the event that is published, or as nothing that anybody tells."""

from __future__ import annotations

import pytest

from hoard_link.hub import shortcuts_events as events
from hoard_link.hub.shortcuts_model import EVENTS

from ._hub_fakes import wait_for
from .test_materials import _label, family  # noqa: F401
from .test_shortcuts import _iso

PAPERS = {"things": [{"kind": "document", "type": "document", "label": _label("Papel"), "formats": ["document/pdf", "text/markdown"]},
                     {"kind": "deadline", "type": "deadline", "label": _label("Plazo"), "formats": ["deadline/json"]}]}
PRINTS = {"things": [{"kind": "model", "type": "mesh", "label": _label("Pieza"), "formats": ["mesh/stl"]}]}


@pytest.fixture
def house(family):  # noqa: F811
    add, new_hub = family
    kafka = add("kafka", PAPERS)
    for app in ("vulcan", "writer", "ledger", "people", "homehoard", "links", "hermes", "cookhoard", "talos"):
        add(app, PRINTS)
    kafka.put("document", "7", "Factura de la luz", "Importe: 40", updated=_iso())
    hub = new_hub()
    hub.facet("materials").refresh_all()
    return hub


INVOICE = [{"field": "event.data.kind", "op": "is", "value": "invoice"}]


@pytest.mark.parametrize("text, event, only", [
    ("Cuando archive una factura en Kafka, avísame", "kafka.document.archived", INVOICE),
    ("When I file an invoice in Kafka, tell me", "kafka.document.archived", INVOICE),
    ("Avísame cuando guarde un papel nuevo en Kafka", "kafka.document.archived", []),
    ("Notify me as soon as a contract is filed in Kafka", "kafka.document.archived", [{"field": "event.data.kind", "op": "is", "value": "contract"}]),
    ("Cuando archive un papel de Endesa en Kafka, avísame", "kafka.document.archived", [{"field": "event.data.merchant", "op": "contains", "value": "Endesa"}]),
    ("Let me know when a deadline is overdue", "kafka.deadline.overdue", []),
    ("Cuando me quede poco para un plazo, avísame", "kafka.deadline.soon", []),
    ("Avísame cuando me pase del presupuesto", "ledger.budget.over", []),
    ("Cuando me paguen una factura, avísame", "ledger.receivables.payment_found", []),
    ("Cuando se me pase un compromiso, avísame", "people.commitment.overdue", []),
    ("Cuando toque revisar la caldera, avísame", "homehoard.maintenance.due", [{"field": "event.data.title", "op": "contains", "value": "caldera"}]),
    ("Avísame si se rompe algo en casa", "homehoard.fault.opened", []),
    ("When a page I watch changes, let me know", "links.watch.changed", []),
    ("Cuando se retrase un vuelo, avísame", "phileas.trip.changed", []),
    ("Cuando algo de la despensa vaya a caducar, avísame", "cookhoard.pantry.expiring", []),
    ("Cuando termine de imprimirse una pieza, avísame", "vulcan.print.finished", []),
    ("When a print fails, tell me", "vulcan.print.failed", []),
    ("Si se cae una web que vigilo, avísame", "cassandra.site.down", []),
    ("Cuando se abra Writer, avísame", "hub.app.started", [{"field": "event.data.app", "op": "is", "value": "writer"}]),
    ("When a meeting's minutes are ready, tell me", "funes.minutes.ready", []),
])
def test_a_sentence_is_the_event_it_speaks_of(house, text, event, only):
    got = house.facet("shortcuts").write(text, "en" if text.split()[0] in ("When", "Notify", "Let") else "es", model=False)
    assert got["doc"]["when"] == {"on": "event", "type": event} and got["doc"]["only"] == only, got["doc"]
    assert [s["do"] for s in got["doc"]["steps"]] == ["notify"] and got["problems"] == [] and got["missing"] == [] and got["notes"] == [], got


@pytest.mark.parametrize("text", ["Avísame cuando el Betis marque un gol", "Cuando borre un papel en Kafka, avísame", "When my boss calls me, tell me", "Cuando termine de escribir un capítulo, avísame"])
def test_what_nobody_tells_is_said_and_nothing_is_offered_instead(house, text):
    got = house.facet("shortcuts").write(text, model=False)
    assert got["doc"]["when"] == {} and [p["at"] for p in got["problems"]] == ["when"]
    assert got["notes"][0]["es"].startswith("Ninguna app avisa de esto") and got["doc"]["steps"][0]["do"] == "notify"


def test_what_cannot_be_told_apart_is_said(house):
    got = house.facet("shortcuts").write("Cuando me llegue un correo de Hacienda, avísame", model=False)
    assert got["doc"]["when"] == {"on": "event", "type": "mail.received"} and "«Hacienda»" in got["notes"][0]["es"]


def test_an_app_that_is_not_here_tells_nothing():
    assert events.read("cuando archive una factura", here=["writer"]) is None
    assert events.read("cuando archive una factura en ledger", here=["writer", "kafka", "ledger"], named=["ledger"]) is None


def test_every_event_that_is_understood_has_its_words():
    assert not {kind for said, _ways in events.SAID for kind in said.split("|")} - set(EVENTS)


def test_the_paper_that_was_filed_is_what_the_steps_work_on(house):
    facet = house.facet("shortcuts")
    doc = facet.write("Cuando archive una factura en Kafka, avísame", model=False)["doc"]
    assert facet.save({**doc, "on": True})["ok"]
    sent = []
    house.facet("notify").send = lambda title, body="", **more: sent.append((title, body, more.get("thing"))) or {"ok": True}
    told = {"doc_id": "7", "kind": "invoice", "merchant": "Luz", "amount": 40}
    facet.runner.start()
    for data in ({**told, "kind": "contract"}, told):
        facet.on_event(house.events.emit("kafka.document.archived", data, source="kafka"))
    assert wait_for(lambda: sent, 10) and sent == [("Factura de la luz", "Cuando archive una factura en Kafka, avísame", "hoard://kafka/document/7")]

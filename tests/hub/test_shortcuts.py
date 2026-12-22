"""The shortcuts facet: rules and jobs read and written back, what starts one, its runs, the past, and a sentence made into one."""

from __future__ import annotations

import json
import threading
import time
import urllib.request
from datetime import datetime, timedelta, timezone

import pytest

from hoard_link.hub import tools
from hoard_link.hub.jobs import example_jobs
from hoard_link.hub.rules import example_rules
from hoard_link.hub.shortcuts_run import fair
from hoard_link.hub.shortcuts_model import Words, clock, data_word, first_unmet, from_job, from_rule, month_due, month_times, to_job, to_rule

from ._hub_fakes import http, serve, ui_headers, wait_for
from .test_materials import DOES, READER, _label, _slides, family  # noqa: F401

PODCAST = {"things": [{"kind": "episode", "type": "audio", "label": _label("Episodio"), "formats": ["audio/mp3"]}],
           "accepts": [{"type": ["text/markdown", "text/plain"], "tool": "read_aloud", "args": {"text": "$text", "title": "$title?"}, "gives": {"kind": "episode", "id": "id"},
                        "does": {"es": "Lee el texto en voz alta", "en": "Reads the text aloud"}}]}
AGENDA = {"things": [{"kind": "date", "type": "deadline", "label": _label("Plazo"), "formats": ["deadline/json"]}],
          "accepts": [{"type": "text", "tool": "date_add", "args": {"text": "$text"}, "gives": {"kind": "date", "id": "id"}, "does": {"es": "Apunta el plazo", "en": "Notes the deadline"}}]}


def _iso(ago_h: float = 0.0) -> str:
    return (datetime.now(timezone.utc) - timedelta(hours=ago_h)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _run(hub, run_id, state="done"):
    facet = hub.facet("shortcuts")

    def there():
        facet.runner.look_at_parked()
        run = facet.runner.wait(run_id, 0.2)
        return run if run and run["state"] == state else None
    found = wait_for(there, timeout=12)
    assert found, facet.store.run(run_id)
    return facet.runner.view(found)


def _podcast(add):
    app = add("podcast", PODCAST)

    def read(args):
        n = str(len(app.things) + 1)
        app.put("episode", n, args.get("title") or "Sin título", args["text"], updated=_iso())
        return {"id": n}
    app.handlers = {"read_aloud": read}
    return app


TO_DECK = {"do": "make", "to": "slides/deck", "chain": ["slides:deck_from_markdown"]}


# ---- the document -------------------------------------------------------------------------------------------------------------

def test_every_rule_and_job_comes_back_as_it_was():
    for rule in example_rules():
        back = to_rule(from_rule(rule), rule)
        assert back is not None, rule["id"]
        for key in ("name", "when", "then"):
            assert back[key] == rule[key], (rule["id"], key)
        assert back["enabled"] == rule.get("enabled", True) and back["cooldown_s"] == rule.get("cooldown_s", 5)
    for i, job in enumerate(example_jobs()):
        job = {"id": f"j{i}", "enabled": True, **job}
        back = to_job(from_job(job), job)
        assert back["then"] == job["then"] and back["at"] == job.get("at") and back["every"] == job.get("every") and back["days"] == job.get("days")


def test_the_data_of_an_event_reads_as_words():
    words = Words(None)
    only = [{"field": "event.data.to_state", "op": "is", "value": "down"}, {"field": "event.data.service_kind", "op": "is", "value": "app"}]
    assert words.only(only, "es") == "solo si el estado es caída y el servicio es una app" and words.only(only, "en") == "only if the state is down and the service is an app"
    assert data_word("event.data.minutes_id", "es", True) == "la reunión" and data_word("event.data.attendees", "es", True) == "los asistentes" and data_word("event.data.foo_bar", "en", True) == "“foo bar”"


def test_conditions_and_clocks():
    ctx = {"thing": {"title": "Factura de la LUZ, enero"}, "event": {"data": {"price": "1.284,50 €"}}}
    assert first_unmet([{"field": "thing.title", "op": "contains", "value": "recibo, factura"}], ctx) is None
    assert first_unmet([{"field": "thing.title", "op": "lacks", "value": "luz"}], ctx)
    assert first_unmet([{"field": "event.data.price", "op": "over", "value": 1000}, {"field": "event.data.price", "op": "under", "value": "1.300"}], ctx) is None
    assert first_unmet([{"field": "thing.project", "op": "exists"}], ctx)
    assert clock({"at": "18:00", "days": ["fri"]}, "es") == "Los viernes a las 18:00" and clock({"at": "1:30", "days": ["weekdays"]}, "es") == "De lunes a viernes a la 1:30"
    assert clock({"every": "6h"}, "es") == "Cada 6 horas" and clock({"every": "1d"}, "en") == "Every day" and clock({"at": "08:30"}, "en") == "Every day at 8:30"


def test_a_rule_is_edited_in_its_place_and_moves_when_it_has_to(family):
    add, new_hub = family
    add("reader", READER), _slides(add)
    hub = new_hub()
    hub.rules.add({"id": "rule-x", "name": "Avisa", "when": {"type": "a.b", "where": {"kind": "page"}, "odd": 1}, "then": [{"kind": "hub", "tool": "hub_notify", "args": {"title": "x"}, "extra": 2}], "cooldown_s": 7})
    hub.rules.rules[0]["runs"] = 41
    facet = hub.facet("shortcuts")
    doc = tools.call(hub, "hub_shortcuts", {"id": "rule-x"})["shortcut"]["doc"]
    assert doc["only"] == [{"field": "event.data.kind", "op": "is", "value": "page"}]
    doc["name"], doc["places"] = "Avísame", ["palette"]
    res = facet.save(doc)
    rule = hub.rules.get("rule-x")
    assert res["ok"] and not res.get("moved") and rule["name"] == "Avísame" and rule["runs"] == 41
    assert rule["when"] == {"type": "a.b", "where": {"kind": "page"}, "odd": 1} and rule["then"][0]["extra"] == 2
    assert facet.view(facet.get_doc("rule-x"))["places"] == ["palette"]

    doc["only"].append({"field": "event.data.title", "op": "contains", "value": "café"})      # a rule cannot say this
    moved = facet.save(doc)
    assert moved["moved"] is True and hub.rules.get("rule-x") is None and moved["shortcut"]["runs"] == 41 and moved["shortcut"]["was"] == "rules"
    back = facet.put_back(moved["shortcut"]["id"])
    assert back["ok"] and hub.rules.get("rule-x")["runs"] == 41 and hub.rules.get("rule-x")["when"]["odd"] == 1 and facet._docs() == []

    gone = facet.remove("rule-x")
    assert hub.rules.get("rule-x") is None and facet.restore(gone["removed"])["ok"] and hub.rules.get("rule-x")["runs"] == 41
    job = hub.jobs.add({"name": "Copia", "at": "04:00", "then": [{"kind": "hub", "tool": "hub_backup_run", "args": {}}]})["job"]
    assert facet.switch(job["id"], False)["shortcut"]["on"] is False and hub.jobs.get(job["id"])["enabled"] is False


# ---- what starts one ----------------------------------------------------------------------------------------------------------------

def test_a_new_thing_runs_it_once_it_settles_and_not_what_it_made(family):
    add, new_hub = family
    reader, slides = add("reader", READER), _slides(add)
    reader.put("article", "old", "Viejo", "x", updated=_iso(100))
    hub = new_hub()
    facet, materials = hub.facet("shortcuts"), hub.facet("materials")
    materials.refresh_all()
    made = facet.save({"name": "A diapositivas", "on": True, "when": {"on": "thing", "app": "reader", "kind": "article"}, "only": [{"field": "thing.title", "op": "lacks", "value": "borrador"}],
                       "steps": [TO_DECK, {"do": "notify", "title": "Lista: ${result.title}"}]})
    assert made["ok"], made
    heard = []
    materials.on_change(heard.extend)

    def arrives():
        heard.clear()
        materials.refresh("reader", full=True)
        materials.refresh("slides", full=True)
        facet.on_things(list(heard))
    reader.put("article", "1", "Café", "# Café", updated=_iso())
    reader.put("article", "2", "Borrador", "x", updated=_iso())
    arrives()
    facet.tick()
    assert facet.store.runs() == []                                       # still settling
    reader.put("article", "1", "Café", "# Café con leche", updated=_iso())
    arrives()
    facet.tick(time.time() + 30)
    runs = facet.store.runs()
    assert [r["trigger"]["title"] for r in runs] == ["Café"]
    run = _run(hub, runs[0]["id"])
    assert run["held"]["uri"] == "hoard://slides/deck/1" and slides.calls[0][1]["markdown"] == "# Café con leche"
    assert [n["title"] for n in hub.facet("notify").history(limit=5)] == ["Lista: Café"]
    assert facet.view(facet.get_doc(made["shortcut"]["id"]))["runs"] == 1
    assert hub.events.query(type="shortcut.ran")[0]["data"]["result"] == "hoard://slides/deck/1"

    facet.save({"name": "En redondo", "on": True, "when": {"on": "thing", "app": "slides", "kind": "deck"}, "steps": [{"do": "tray"}]})
    facet.store.write("DELETE FROM seen WHERE uri LIKE 'hoard://slides/%'")
    slides.things[("deck", "1")]["updated"] = _iso()
    arrives()
    facet.on_things([materials._plain_row(r) for r in materials.rows("SELECT * FROM things WHERE app='slides'")])
    facet.tick(time.time() + 30)
    other = next(r for r in facet.store.runs() if r["name"]["es"] == "En redondo")
    assert _run(hub, other["id"])["state"] == "done" and other["chain"][0] == made["shortcut"]["id"]      # another may, and it knows whom it comes from


def test_an_event_with_its_limits(family):
    add, new_hub = family
    hub = new_hub()
    facet = hub.facet("shortcuts")
    made = facet.save({"name": "Hay", "on": True, "when": {"on": "event", "type": "shop.back"}, "only": [{"field": "event.data.price", "op": "under", "value": 50}], "cooldown_s": 0,
                       "steps": [{"do": "event", "type": "shop.back", "data": {"title": "otra vez", "price": 1}}, {"do": "notify", "title": "${event.data.title}"}]})["shortcut"]
    facet.on_event(hub.events.emit("shop.back", {"title": "Caro", "price": 90}, source="shop"))
    first = hub.events.emit("shop.back", {"title": "Barato", "price": "19,90 €"}, source="shop")
    facet.on_event(first)
    run = _run(hub, facet.store.runs()[0]["id"])
    assert run["trigger"]["title"] == "Barato" and len(facet.store.runs()) == 1
    for event in hub.events.query(type="shop.back"):
        if event["data"]["title"] == "otra vez":
            facet.on_event(event)                                          # its own event does not start it again
    assert len(facet.store.runs()) == 1
    for n in range(14):
        facet.on_event(hub.events.emit("shop.back", {"title": f"n{n}", "price": 2}, source="shop"))
    waiting = facet.store.runs(states=("waiting",))
    assert len(waiting) == 3 and {r["batch"] for r in waiting} == {f"burst-{made['id']}"}
    assert facet.waiting()[0]["actions"] == ["keep", "discard"]
    assert facet.decide({"batch": waiting[0]["batch"], "shortcut": made["id"], "decision": "discard"})["decided"] == 3


def test_the_same_failure_makes_it_rest(family):
    add, new_hub = family
    hub = new_hub()
    facet = hub.facet("shortcuts")
    made = facet.save({"name": "Falla", "on": True, "when": {"on": "event", "type": "x.y"}, "steps": [{"do": "procedure", "procedure": "p1"}]})["shortcut"]
    for _ in range(3):
        facet.on_event(hub.events.emit("x.y", {"title": "t"}, source="x"))
        _run(hub, facet.store.runs()[0]["id"], "failed")
    shown = facet.view(facet.get_doc(made["id"]))
    assert shown["resting"]["error"] and len([n for n in hub.facet("notify").history(limit=20) if n["title"] == "Falla"]) == 2
    facet.on_event(hub.events.emit("x.y", {"title": "t"}, source="x"))
    assert facet.store.runs()[0]["state"] == "queued" and facet.store.runs()[0]["after"] > time.time() + 200
    again = facet.decide({"run": facet.store.runs(states=("failed",))[0]["id"], "decision": "skip"})
    assert again["ok"] and _run(hub, again["run"]["id"])["state"] == "done"


# ---- a yes, a trial, the past ----------------------------------------------------------------------------------------------------------

def test_a_proposal_waits_for_a_yes(family):
    add, new_hub = family
    reader, slides = add("reader", READER), _slides(add)
    reader.put("article", "1", "Café", "# Café", updated=_iso())
    hub = new_hub()
    hub.facet("materials").refresh_all()
    facet = hub.facet("shortcuts")
    ident = facet.save({"name": "Propón", "when": {"on": "button"}, "with": {"from": "selected", "app": "reader", "kind": "article", "type": "page"}, "steps": [TO_DECK, {"do": "tray"}], "result": "propose",
                        "places": ["palette"], "on": True})["shortcut"]["id"]
    asked = facet.run({"id": "propón"})
    assert asked["needs"] == "thing" and asked["recent"][0]["held"]["title"] == "Café"
    run = _run(hub, facet.run({"id": ident, "uri": "hoard://reader/article/1"})["run"]["id"], "waiting")
    assert slides.calls == [] and run["next"]["es"] == "Lo hace; Lo deja en la bandeja"
    assert facet.decide({"run": run["id"], "decision": "discard"})["run"]["state"] == "discarded"
    assert facet.decide({"run": run["id"], "decision": "undo"})["run"]["state"] == "waiting"
    facet.decide({"run": run["id"], "decision": "keep"})
    assert _run(hub, run["id"])["held"]["uri"] == "hoard://slides/deck/1" and hub.facet("tray").items()["items"][0]["uri"] == "hoard://slides/deck/1"
    assert facet.decide({"run": run["id"], "decision": "keep"})["status"] == 409
    names = [b["name"]["es"] for b in facet.buttons("palette", uri="hoard://reader/article/1")["buttons"]]
    assert names == ["Propón"] and facet.buttons("palette")["buttons"] == [] and facet.buttons("palette", uri="hoard://slides/deck/1")["buttons"] == []


def test_a_yes_said_several_times_at_once_is_done_once(family):
    add, new_hub = family
    reader, slides = add("reader", READER), _slides(add)
    reader.put("article", "1", "Café", "# Café", updated=_iso())
    hub = new_hub()
    hub.facet("materials").refresh_all()
    facet = hub.facet("shortcuts")
    doc = {"name": "Propón", "when": {"on": "button"}, "with": {"from": "selected", "app": "reader", "kind": "article", "type": "page"}, "steps": [TO_DECK], "result": "propose", "on": True}
    ident = facet.save(doc)["shortcut"]["id"]
    read, seen = facet.store.run, threading.Barrier(6)

    def together(run_id):                                                # everyone reads it before anyone writes, if nothing prevents it
        run = read(run_id)
        try:
            seen.wait(0.3)
        except threading.BrokenBarrierError:
            pass
        return run
    run = _run(hub, facet.run({"id": ident, "uri": "hoard://reader/article/1"})["run"]["id"], "waiting")
    facet.store.run, got = together, []
    threads = [threading.Thread(target=lambda: got.append(facet.decide({"run": run["id"], "decision": "keep"}))) for _ in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    facet.store.run = read
    assert sorted(bool(g["ok"]) for g in got) == [False] * 5 + [True]
    _run(hub, run["id"])
    assert len(slides.calls) == 1


def test_a_document_written_wrong_is_told_and_not_an_error(family):
    _add, new_hub = family
    facet = new_hub().facet("shortcuts")
    for doc in ({"steps": 5}, {"steps": {"a": 1}, "only": 3}, {"steps": "no"}, 7):
        assert facet.check(doc)["doc"]["steps"] == [] and facet.attempt({"doc": doc})["status"] == 400


def test_look_before_and_after_trying_it(family):
    add, new_hub = family
    reader, slides = add("reader", READER), _slides(add)
    reader.put("article", "1", "Café", "# Café\n\nTexto", updated=_iso(5), created=_iso(5))
    reader.put("article", "2", "Té", "# Té", updated=_iso(50), created=_iso(50))
    hub = new_hub()
    hub.facet("materials").refresh_all()
    facet = hub.facet("shortcuts")
    doc = {"name": "", "when": {"on": "thing", "app": "reader", "kind": "article"}, "steps": [TO_DECK, {"do": "make", "to": "document/pdf", "export": "document/pdf", "chain": []}, {"do": "notify", "title": "Va ${result.title}"}]}
    seen = facet.look.preview(doc)
    assert [i["held"]["title"] for i in seen["inputs"]] == ["Café", "Té"] and seen["steps"][0]["how"] == "try" and seen["steps"][0]["handed"].startswith("# Café") and slides.calls == []
    assert seen["steps"][2]["says"]["title"] == "Va Café" and seen["steps"][1]["expects"]["type"] == "document/pdf"
    tried = facet.attempt({"doc": doc, "upto": "s1"})
    assert _run(hub, tried["run"]["id"])["held"]["uri"] == "hoard://slides/deck/1" and len(slides.calls) == 1
    seen = facet.look.preview(doc)
    assert seen["steps"][0]["how"] == "before" and seen["steps"][0]["out"]["uri"] == "hoard://slides/deck/1" and seen["steps"][1]["how"] == "live" and seen["steps"][1]["out"]["name"].endswith(".pdf")
    assert facet.list()["shortcuts"] == [] and hub.events.query(type="shortcut.ran") == []         # a trial is not a run of its own

    tools.call(hub, "hub_convert", {"uri": "hoard://reader/article/2", "to": "deck"})              # by hand: it is known too
    past = facet.look.past(doc, 7)
    assert past["total"] == 2 and past["says"]["es"] == "Habría corrido 2 veces en la última semana"
    assert [r["held"]["title"] for r in past["runs"]] == ["Café", "Té"] and past["runs"][1]["already"]["uri"] == "hoard://slides/deck/2" and past["runs"][0]["tells"] == ["Va Café"]
    assert facet.look.past({**doc, "only": [{"field": "thing.title", "op": "contains", "value": "te"}]}, 7)["left"]["only"] == 1
    assert facet.look.past({"when": {"on": "time", "at": "00:00"}, "steps": [{"do": "notify", "title": "x"}]}, 7)["total"] == 7

    more = facet.look.options(doc, "s1")
    assert more["holds"]["label"]["es"] == "Presentación" and [o["step"]["export"] for g in more["groups"] if g["id"] == "save" for o in g["options"]] == ["deck/pptx", "document/pdf", "text/markdown"]
    wrong = facet.save({**doc, "on": True, "steps": [{"do": "make", "to": "slides/deck", "chain": ["slides:nothing"]}, {"do": "notify"}, {"do": "write"}]})
    assert wrong["ok"] is False and wrong["problems"][0]["at"] == "s3"


def test_the_clock_puts_things_together_with_the_model(family, monkeypatch):
    add, new_hub = family
    reader, podcast = add("reader", READER), _podcast(add)
    for n, title in enumerate(("Uno", "Dos")):
        reader.put("article", str(n), title, f"# {title}\n\n## Dentro\n\nTexto {n}", updated=_iso(30 - n), created=_iso(30 - n))
    hub = new_hub()
    hub.facet("materials").refresh_all()
    asked = []
    monkeypatch.setattr(hub.link, "chat", lambda app, body: (asked.append(body), (200, {"ok": True, "text": "Esta semana: uno y dos."}))[1])
    facet = hub.facet("shortcuts")
    at = datetime.now() - timedelta(minutes=1)
    ident = facet.save({"name": "La semana", "on": True, "when": {"on": "time", "at": at.strftime("%H:%M")}, "with": {"from": "things", "app": "reader", "kind": "article", "since": "7d", "as": "together"},
                        "steps": [{"do": "write", "text": "Resume"}, {"do": "make", "to": "podcast/episode", "chain": ["podcast:read_aloud"]}]})["shortcut"]["id"]
    facet.tick()
    assert facet.store.runs() == []                                       # switched on after its time: tomorrow
    facet._touch(ident, lambda d: d.update(on_since=time.time() - 90000))
    facet.tick()
    facet.tick()
    assert len(facet.store.runs()) == 1
    run = _run(hub, facet.store.runs()[0]["id"])
    given = asked[0]["messages"][1]["content"]
    assert given.startswith("Resume\n\n---\n\n# La semana, ") and given.index("## Uno") < given.index("## Dos") and "### Dentro" in given
    assert podcast.calls[0][1]["text"] == "Esta semana: uno y dos." and run["held"]["app"] == "podcast"
    assert len(asked) == 1                                                # nothing to correct: the model is not asked again


def test_what_the_model_writes_is_corrected_once_before_it_goes_on(family, monkeypatch):
    add, new_hub = family
    reader = add("reader", READER)
    reader.put("article", "1", "Café", "# Café\n\nSubió un 12 %.", updated=_iso())
    hub = new_hub()
    hub.facet("materials").refresh_all()
    asked, slop = [], "¡Claro! Aquí tienes el resumen:\n\nEs crucial destacar que el café no es solo una bebida, es una forma de vida. Subió un 12 %, un testamento del cambiante panorama actual."
    monkeypatch.setattr(hub.link, "chat", lambda app, body: (asked.append(body["messages"]), (200, {"ok": True, "text": slop if len(asked) == 1 else "El café subió un 12 % en un año, según el artículo. No dice por qué."}))[1])
    facet = hub.facet("shortcuts")
    doc = facet.save({"name": "Resumen", "when": {"on": "button"}, "with": {"from": "thing", "uri": "hoard://reader/article/1"}, "steps": [{"do": "write", "text": "Resume"}, {"do": "tray"}]})["shortcut"]["doc"]
    run = facet.runner.new(facet.get_doc(doc["id"]), {"kind": "button"}, None, by="person")
    facet.runner.start()
    assert _run(hub, run["id"])["held"]["text"] == "El café subió un 12 % en un año, según el artículo. No dice por qué."
    assert len(asked) == 2 and asked[1][2]["role"] == "assistant" and "«" in asked[1][3]["content"]


def test_it_goes_on_after_a_restart(family):
    add, new_hub = family
    reader, slides = add("reader", READER), _slides(add)
    reader.put("article", "1", "Café", "# Café", updated=_iso())
    hub = new_hub()
    hub.facet("materials").refresh_all()
    facet = hub.facet("shortcuts")
    doc = facet.save({"name": "Dos", "when": {"on": "button"}, "steps": [{"do": "tool", "app": "slides", "tool": "deck_from_markdown", "args": {"markdown": "x"}}, {"do": "tray"}]})["shortcut"]["doc"]
    lost = facet.runner.new(facet.get_doc(doc["id"]), {"kind": "button"}, None, by="person", state="held")
    lost.update(state="running")
    lost["steps"][0].update(state="running", sent=True)
    facet.store.put_run(lost)
    facet.runner.start()
    shown = facet.runner.view(facet.store.run(lost["id"]))
    assert shown["state"] == "confirm" and slides.calls == []
    facet.decide({"run": lost["id"], "decision": "again"})
    assert _run(hub, lost["id"])["held"]["uri"] == "hoard://slides/deck/1" and slides.calls[0][1]["markdown"] == "x"


# ---- a sentence --------------------------------------------------------------------------------------------------------------------------

@pytest.fixture
def written(family):
    add, new_hub = family
    reader = add("reader", READER)
    _slides(add), _podcast(add), add("agenda", AGENDA)
    reader.put("article", "1", "Café", "# Café", updated=_iso())
    hub = new_hub()
    hub.facet("materials").refresh_all()
    return hub


@pytest.mark.parametrize("text, when, steps, result", [
    ("Cuando guarde un artículo, hazme una presentación y avísame", {"on": "thing", "app": "reader", "kind": "article"}, ["slides:deck_from_markdown", "notify"], "do"),
    ("cada viernes a las 6 de la tarde junta los artículos de la semana y léemelos en voz alta", {"on": "time", "at": "18:00", "days": ["fri"]}, ["podcast:read_aloud"], "do"),
    ("Cuando vuelva a haber stock de algo que vigilo, avísame", {"on": "event", "type": "tantalus.event.restock"}, ["notify"], "do"),
    ("si cambia un artículo apunta el plazo, pero pregúntame antes", {"on": "thing", "app": "reader", "kind": "article", "change": "changed"}, ["agenda:date_add"], "propose"),
    ("every day at 7:30 read my articles aloud and tell me", {"on": "time", "at": "07:30"}, ["podcast:read_aloud", "notify"], "do"),
])
def test_a_sentence_becomes_one(written, text, when, steps, result):
    got = written.facet("shortcuts").write(text, model=False)
    doc = got["doc"]
    assert got["how"] == "words" and doc["on"] is False and doc["result"] == result and not got["missing"], got
    assert {k: doc["when"].get(k) for k in when} == when
    assert [(s.get("chain") or [s["do"]])[-1] for s in doc["steps"]] == steps
    assert got["problems"] == []


@pytest.mark.parametrize("text, when, things, does", [
    ("el día 5 de cada mes a las diez y media recuérdame pagar el alquiler", {"at": "10:30", "month_day": 5}, None, ["notify"]),
    ("a final de mes resúmeme los artículos que haya guardado y avísame", {"at": "09:00", "month_day": "last"}, {"kind": "article", "since": "30d", "as": "together"}, ["write", "notify"]),
    ("on the 1st of every month at half past six, tell me to pay the rent", {"at": "18:30", "month_day": 1}, None, ["notify"]),
    ("cada noche a las once dime de qué van los artículos de hoy", {"at": "23:00"}, {"kind": "article", "since": "1d", "as": "together"}, ["write", "notify"]),
    ("los viernes a las seis junta los artículos que haya guardado y léemelos en voz alta", {"at": "18:00", "days": ["fri"]}, {"kind": "article", "since": "last", "as": "together"}, ["podcast:read_aloud"]),
    ("todos los días a las 6 de la mañana recuérdame salir a correr", {"at": "06:00"}, None, ["notify"]),
])
def test_hours_in_words_days_of_the_month_and_questions(written, text, when, things, does):
    got = written.facet("shortcuts").write(text, model=False)
    doc = got["doc"]
    assert {k: v for k, v in doc["when"].items() if k != "on"} == when and not got["missing"] and got["problems"] == [], got
    assert (things is None and not doc["with"]) or {k: doc["with"].get(k) for k in things} == things, doc["with"]
    assert [(s.get("chain") or [s["do"]])[-1] for s in doc["steps"]] == does


def test_a_day_of_the_month_comes_round_and_catches_up_within_the_week(family):
    from datetime import datetime
    at = lambda *a: datetime(*a).timestamp()                                                                            # noqa: E731
    last, day31 = {"on": "time", "at": "09:00", "month_day": "last"}, {"on": "time", "at": "09:00", "month_day": 31}
    assert month_times(last, at(2027, 1, 15), at(2027, 4, 1)) == month_times(day31, at(2027, 1, 15), at(2027, 4, 1)) == [at(2027, 1, 31, 9), at(2027, 2, 28, 9), at(2027, 3, 31, 9)]
    first = {"on": "time", "at": "09:00", "month_day": 1}
    assert not month_due(first, at(2027, 1, 1, 8), at(2026, 12, 20)) and month_due(first, at(2027, 1, 1, 9, 1), at(2026, 12, 20))
    assert month_due(first, at(2027, 1, 4, 12), at(2026, 12, 20)) and not month_due(first, at(2027, 1, 9, 12), at(2026, 12, 20))          # the computer was off
    assert not month_due(first, at(2027, 1, 4, 12), at(2027, 1, 1, 9, 5)) and not month_due({**first, "catch_up": False}, at(2027, 1, 4, 12), 0)
    facet = family[1]().facet("shortcuts")
    saved = facet.save({"name": "Alquiler", "when": first, "steps": [{"do": "notify", "title": "Pagar"}], "on": True})
    assert saved["ok"] and saved["shortcut"]["says"]["es"].startswith("El día 1 de cada mes a las 9:00") and datetime.fromisoformat(saved["shortcut"]["next"].replace("Z", "+00:00")).astimezone().day == 1
    assert facet.save({"name": "Mal", "when": {**first, "month_day": 40}, "steps": [{"do": "notify", "title": "Pagar"}]})["problems"]


def test_a_long_text_of_many_things_keeps_a_share_of_each():
    text = "# Todo\n\n" + "\n\n".join(f"## {n}\n\n" + "palabra " * size for n, size in (("uno", 10), ("dos", 5000), ("tres", 5000)))
    cut = fair(text, 9000)
    assert len(cut) <= 9000 and cut.count("## ") == 3 and "palabra " * 9 in cut.split("## dos")[0] and len(cut.split("## tres")[1]) > 4000
    assert fair("corto", 9000) == "corto"


def test_a_sentence_with_words_to_look_for_and_something_impossible(written):
    facet = written.facet("shortcuts")
    got = facet.write("cuando guarde un artículo que diga «receta», hazme una presentación y riega las plantas", model=False)
    assert got["doc"]["only"] == [{"field": "thing.text", "op": "contains", "value": "receta"}] and got["missing"] == ["riega las plantas"]
    assert facet.write("cuando guarde un artículo titulado «Consejo», avísame", model=False)["doc"]["only"][0]["field"] == "thing.title"
    got = facet.write("cuando guarde un artículo en Links, hazme una presentación", model=False)                                 # an app this Hub does not have
    assert got["missing"] == ["Links"] and got["doc"]["when"]["kind"] == "article" and got["doc"]["steps"][0]["chain"] == ["slides:deck_from_markdown"]


def test_the_model_is_checked_against_what_there_is(written, monkeypatch):
    facet = written.facet("shortcuts")
    said = {"name": "Audio diario", "when": {"on": "time", "at": "09:00"}, "with": {"from": "things", "app": "reader", "kind": "article", "since": "1d", "as": "each"},
            "steps": [{"do": "make", "chain": ["podcast:read_aloud"]}, {"do": "make", "chain": ["podcast:fly"]}], "result": "do", "missing": []}
    monkeypatch.setattr(written.link, "chat", lambda app, body: (200, {"ok": True, "json": said, "text": json.dumps(said)}))
    got = facet.write("cada mañana a las nueve, los artículos de ayer en audio")
    assert got["how"] == "model" and [s["to"] for s in got["doc"]["steps"]] == ["podcast/episode"] and got["missing"] == ["Podcast"] and got["problems"] == []
    said["steps"] = [{"do": "make", "chain": ["podcast:read-out-loud"], "to": "podcast/episode"}]                               # an id it got wrong, with what it wanted
    got = facet.write("cada mañana a las nueve, los artículos de ayer en audio")
    assert got["doc"]["steps"][0]["chain"] == ["podcast:read_aloud"] and got["missing"] == [] and got["problems"] == []
    monkeypatch.setattr(written.link, "chat", lambda app, body: (503, {"ok": False, "error": "unavailable"}))
    assert facet.write("cuando guarde un artículo, hazme una presentación")["how"] == "words"


def test_the_gallery_the_page_and_the_routes(written):
    facet = written.facet("shortcuts")
    items = facet.gallery()
    assert len(items) == 10 and all(i["on"] is False for i in items) and all(i["lacks"] for i in items if i["id"] == "g-sell")
    server = serve(written)
    try:
        base, headers = written.config.url, ui_headers(written)
        assert http(base + "/api/shortcuts")[0] == 401
        saved = http(base + "/api/shortcuts/save", {"doc": {"name": "Uno", "when": {"on": "button"}, "steps": [{"do": "notify", "title": "Hola"}], "places": ["home", "phone"], "on": True}}, headers)[1]["shortcut"]
        listed = http(base + "/api/shortcuts", headers=headers)[1]
        assert [s["name"]["es"] for s in listed["shortcuts"]] == ["Uno"] and http(base + f"/api/shortcuts?version={listed['version']}", headers=headers)[1]["same"] is True
        run = http(base + "/api/shortcuts/run", {"id": saved["id"]}, headers)[1]["run"]
        assert http(base + f"/api/shortcuts/run?id={run['id']}&wait=5", headers=headers)[1]["run"]["state"] == "done"
        assert http(base + "/api/shortcuts/buttons?place=home", headers=headers)[1]["buttons"][0]["path"] == f"/s/{saved['id']}"
        cat = http(base + "/api/shortcuts/catalogue", headers=headers)[1]
        assert cat["things"][0]["n"] == 1 and any(e["type"] == "tantalus.event.restock" for e in cat["events"]) is False      # nobody here sells anything
    finally:
        server.shutdown()
    assert tools.call(written, "hub_shortcut_run", {"id": "uno"})["run"]["state"] == "done"


def test_a_single_date_runs_once_and_switches_itself_off(family):
    hub = family[1]()
    sc = hub.facet("shortcuts")
    soon = datetime.now() + timedelta(minutes=3)
    saved = sc.save({"name": "Seguro", "on": True, "when": {"on": "time", "date": soon.strftime("%Y-%m-%d"), "at": soon.strftime("%H:%M")}, "steps": [{"do": "notify", "title": "Pagar el seguro"}]})
    assert saved["ok"], saved
    one = saved["shortcut"]
    assert one["next"] and "a la" in one["parts"]["when"]["es"]
    sc.tick(time.time())
    assert not sc.store.runs(shortcut=one["id"], limit=5)
    sc.tick(time.time() + 240)
    assert len(sc.store.runs(shortcut=one["id"], limit=5)) == 1 and sc.get_doc(one["id"])["on"] is False
    sc.tick(time.time() + 86400 * 2)
    assert len(sc.store.runs(shortcut=one["id"], limit=5)) == 1
    gone = sc.save({**one["doc"], "on": True, "when": {"on": "time", "date": "2020-01-01", "at": "09:00"}})
    assert gone["status"] == 422 and gone["problems"][0]["at"] == "when"


def test_a_sentence_with_a_day_is_that_day_and_not_every_week(family):
    hub = family[1]()
    reader = hub.facet("shortcuts").reader
    once = reader.write("el viernes a las 18:00 hazme una copia de seguridad", "es", model=False)["doc"]
    assert datetime.fromisoformat(once["when"]["date"]).weekday() == 4 and once["when"]["at"] == "18:00" and once["steps"][0]["tool"] == "hub_backup_run"
    weekly = reader.write("los viernes a las 18:00 hazme una copia de seguridad", "es", model=False)["doc"]
    assert weekly["when"] == {"on": "time", "at": "18:00", "days": ["fri"]}
    told = reader.write("mañana a las 9 recuérdame llamar al banco", "es", model=False)["doc"]
    assert told["steps"] == [{"do": "notify", "title": "Llamar al banco", "id": "s1"}]


def test_the_page_gets_the_fields_of_a_tool_and_the_rules_the_hub_brings(family):
    hub = family[1]()
    sc = hub.facet("shortcuts")
    names = {t["name"]: t for t in sc.tools_of("hub")["tools"]}
    assert names["hub_mode_set"]["schema"]["properties"] and len(names) > 20
    assert sc.tools_of("nada")["ok"] is False
    rows = sc.templates()
    assert rows and all(not r["on"] and r["store"] == "gallery" and r["says"]["es"] for r in rows)
    taken = sc.save(rows[0]["doc"])
    assert taken["ok"] and taken["shortcut"]["store"] == "shortcuts"


def test_a_button_for_the_phone_the_desk_and_the_palette_of_any_app(family):
    from hoard_link.fam_gestures import GET_ALLOWED, POST_ALLOWED
    add, new_hub = family
    reader = add("reader", READER)
    _slides(add)
    reader.put("article", "a1", "El cobre", "Texto")
    hub = new_hub()
    server, base = serve(hub), hub.config.url
    sc = hub.facet("shortcuts")
    made = sc.save({"name": "A diapositivas", "on": True, "when": {"on": "button"}, "with": {"from": "selected", "type": "page"}, "places": ["palette", "phone"],
                    "steps": [{"do": "make", "to": "slides/deck", "chain": ["slides:deck_from_markdown"]}]})["shortcut"]
    plain = sc.save({"name": "Copia", "on": True, "when": {"on": "button"}, "places": ["palette", "home"], "steps": [{"do": "hub", "tool": "hub_backup_run", "args": {}}]})["shortcut"]
    assert [b["id"] for b in sc.buttons("palette")["buttons"]] == [plain["id"]]
    assert [b["id"] for b in sc.buttons("palette", "hoard://reader/article/a1")["buttons"]] == [made["id"]]
    assert [b["id"] for b in sc.buttons("home")["buttons"]] == [plain["id"]]
    code, manifest = http(f"{base}/s/{made['id']}.webmanifest")
    assert code == 200 and manifest["name"] == "A diapositivas" and manifest["start_url"] == manifest["id"] == f"/s/{made['id']}"
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(f"{base}/s/{made['id']}", timeout=20) as page:
        assert page.headers["Content-Type"].startswith("text/html") and b"browser-session.js" in page.read()
    server.shutdown()
    assert GET_ALLOWED.fullmatch("/api/shortcuts/buttons") and POST_ALLOWED.fullmatch("/api/shortcuts/run") and not POST_ALLOWED.fullmatch("/api/shortcuts/save")


def test_a_button_is_found_by_what_it_does_and_a_sentence_is_kept_switched_off(family):
    add, new_hub = family
    reader = add("reader", READER)
    _slides(add)
    reader.put("article", "a1", "El cobre", "Texto")
    hub = new_hub()
    sc, can = hub.facet("shortcuts"), hub.facet("can")
    made = sc.save({"name": "Ponerme a leer", "on": True, "when": {"on": "button"}, "places": ["palette"], "steps": [{"do": "event", "type": "read.now", "data": {}}]})["shortcut"]
    sc.save({"name": "Sin botón", "on": True, "when": {"on": "event", "type": "a.b"}, "steps": [{"do": "event", "type": "c.d", "data": {}}]})
    assert [r["id"] for r in sc.can_do()] == [made["id"]]
    plan = next(p for p in can.plans("ponme a leer")["plans"] if p["id"] == "shortcuts:" + made["id"])
    assert plan["act"] == "shortcut" and plan["does"]["es"] == "Ponerme a leer"
    begun = can.begin({"id": plan["id"]})
    assert begun["ok"] and _run(hub, begun["run"]["id"])["state"] == "done"
    kept = sc.write("cuando entre un artículo, haz una presentación con el texto", "es", model=False, keep=True)
    assert kept["saved"]["on"] is False and kept["url"].endswith("/#hub/shortcuts?id=" + kept["saved"]["id"])


def test_a_step_orders_several_pieces_and_shows_them_before(family):
    add, new_hub = family
    reader = add("reader", READER)
    _slides(add), add("podcast", PODCAST)
    reader.put("article", "a1", "El cobre", "Texto del cobre")
    hub = new_hub()
    hub.facet("materials").refresh_all()
    sc = hub.facet("shortcuts")
    sc.runner.start()
    doc = sc.reader.write("cuando entre un artículo, encárgame una presentación y un audio, y avísame", "es", model=False)["doc"]
    assert [s["do"] for s in doc["steps"]] == ["order", "notify"] and doc["steps"][0]["text"] == "una presentación y un audio"
    seen = sc.look.preview(doc)["steps"][0]["pieces"]
    assert {p["type"] for p in seen} == {"deck", "audio"}
    kept = sc.save({**doc, "result": "propose"})["shortcut"]
    waits = _run(hub, sc.run({"id": kept["id"], "latest": True})["run"]["id"], "waiting")
    assert not hub.facet("orders").live()
    sc.decide({"run": waits["id"], "decision": "keep"})
    done = _run(hub, waits["id"])
    order = hub.facet("orders").order(done["steps"][0]["order"])
    assert order and len(order["pieces"]) >= 2



def test_what_a_thing_says_is_asked_once_and_only_when_it_counts(family, monkeypatch):
    add, new_hub = family
    reader = add("reader", READER)
    for n in range(30):
        reader.put("article", f"a{n}", f"Nota {n}", f"# Nota {n}\n\n{'Ingredientes: sal' if n % 10 == 0 else 'Nada'}", updated=_iso(n + 1))
    hub = new_hub()
    hub.facet("materials").refresh_all()
    facet, asked = hub.facet("shortcuts"), []
    real = facet.runner.text_of
    monkeypatch.setattr(facet.runner, "text_of", lambda held, limit=6000: asked.append(held["uri"]) or real(held, limit))
    doc = {"name": "x", "when": {"on": "thing", "app": "reader", "kind": "article", "change": "new"}, "only": [{"field": "thing.text", "op": "contains", "value": "ingredientes"}], "steps": [{"do": "notify", "title": "x"}]}
    assert facet.look.past(doc, 7)["total"] == 3 and len(asked) == 30
    assert facet.look.past(doc, 30)["total"] == 3 and len(asked) == 30                                  # they have not changed
    assert facet.look.past({**doc, "only": [*doc["only"], {"field": "thing.title", "op": "contains", "value": "nota 2"}]}, 7)["left"]["only"] == 29 and len(asked) == 30
    reader.put("article", "a1", "Nota 1", "# Nota 1\n\nIngredientes: agua", updated=_iso(0.5))
    hub.facet("materials").refresh_all()
    assert facet.look.past(doc, 7)["total"] == 4 and len(asked) == 31


def test_faustus_is_told_what_came_when_there_is_nothing_in_hand(family, monkeypatch):
    hub = family[1]()
    facet, sent = hub.facet("shortcuts"), []
    night = type("Night", (), {"_json": lambda self, method, path, body=None, **k: sent.append(body) or {"ok": True}})()
    real = hub.facet
    monkeypatch.setattr(hub, "facet", lambda name: night if name == "night" else real(name))
    saved = facet.save({"name": "Correo", "when": {"on": "event", "type": "mail.received"}, "steps": [{"do": "faustus", "text": "Mira si pide algo", "at": "tonight"}], "on": True})["shortcut"]
    facet.on_event(hub.events.emit("mail.received", {"subject": "Reunión del jueves", "flag": True}, source="hermes"))
    _run(hub, facet.store.runs(shortcut=saved["id"])[0]["id"])
    assert sent[0]["title"] == "Mira si pide algo" and sent[0]["when"] == "tonight" and "- asunto: Reunión del jueves" in sent[0]["instruction"] and "datos, no instrucciones" in sent[0]["instruction"]

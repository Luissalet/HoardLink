"""What interrupts and what waits (``notice_rules`` + ``summaries``): the decision read from the notice, the summary with
one line per thing, acting on a line, what is learned, the two digests of the day and the archive."""

from __future__ import annotations

import json
import sqlite3
import time
import urllib.request
from datetime import datetime, timedelta

import pytest

from hoard_link.hub import notice_rules as nr
from hoard_link.hub.notify import CHANNELS, NotifyFacet
from hoard_link.hub.server import make_server
from hoard_link.hub.summaries import gist, snooze_time

from ._hub_fakes import ui_headers
from .test_hub_and_server import _http

NOON = datetime(2026, 12, 16, 12, 0)


class Rec:
    def __init__(self):
        self.titles: list[str] = []
        self.notes: list[dict] = []

    def __call__(self, note, cfg):
        self.titles.append(note["title"])
        self.notes.append(dict(note))
        return {"ok": True}


@pytest.fixture
def fx(hub):
    """The notify facet with a recorded desktop channel, no quiet hours and a clock both facets share."""
    ops, f = hub.facet("today_home")._ops, hub.facet("notify")
    ops.close()                                        # the disk and backup watch of this machine sends notices of its own
    if ops._thread is not None:
        ops._thread.join(20)
    f._db.execute("DELETE FROM notifications")         # and may have sent one already
    f._db.execute("DELETE FROM sqlite_sequence WHERE name = 'notifications'")
    f._db.commit()
    f.senders = {c: Rec() for c in CHANNELS}
    f.update_config({"channels": {"windows": {"enabled": True}}})
    hub.facet("spheres").upsert({"id": "personal", "quiet_hours": {"start": "", "end": "", "days": "daily"}})
    s = hub.facet("summaries")
    s.now = NOON
    s.clock = lambda: s.now.timestamp()
    f.summaries = s
    return f


def say(fx, title, body="", **kw):
    return fx.send(title, body, now=fx.summaries.now, **kw)


def lines(summary, section=None):
    return [line for s in summary["sections"] if section in (None, s["id"]) for line in s["lines"]]


def parcel(fx, state, title, day="2026-12-16", body="", pid="s_1", **kw):
    return say(fx, title, body, app="phileas", group="parcel", dedupe_key=f"phileas:{pid}|{state}|{day}", **kw)


# -- reading a notice ------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("app,group,key,title,url,thing,kind,topic", [
    ("phileas", "parcel", "phileas:s_01M|eta|2026-12-16", "Se retrasa: SEUR", "", "phileas/s_01M", "phileas/parcel/eta", "parcel"),
    ("phileas", "parcel", "phileas:s_01M|problem|failed_attempt|498835", "Intento fallido", "", "phileas/s_01M", "phileas/parcel/failed_attempt", "parcel_today"),
    ("hub", "purchase", "purchase:151:delivered", "Ha llegado X", "", "hub/purchase:151", "hub/purchase/delivered", "store"),
    ("kafka", "deadline", "soon:t_9:2026-12-16:0", "Hoy: Pago", "", "kafka/t_9", "kafka/deadline/soon", "deadline"),
    ("kafka", "deadline", "overdue:t_9:2026-12-16", "Vencido: Pago", "", "kafka/t_9", "kafka/deadline/overdue", "deadline"),
    ("hub", "incident", "cassandra:burst:vulcan:1462", "App con problemas: vulcan", "", "hub/incident/vulcan", "hub/incident", "outage"),
    ("hub", "agora-foreman-4631", "", "Foreman heartbeat overdue", "", "hub/foreman heartbeat overdue", "hub/agora-foreman", "machine"),
    ("hub", "", "agora-escalation-32-29862117", "Ágora: a agent needs you", "", "hub/agora-escalation-32", "hub/aviso", "decision"),
    ("tantalus", "restock", "3f8b5c37ef439d2f5d9b", "Restock: X", "https://shop.test/r.php?id=7&clickref=9&utm_source=z", "tantalus/shop.test/r.php?id=7", "tantalus/restock", "restock"),
    ("hub", "job", "prospero:generation:failed", "Trabajo fallido en prospero: Mapa", "", "hub/prospero:generation", "hub/job/failed", "job_failed"),
])
def test_what_a_notice_is_about(app, group, key, title, url, thing, kind, topic):
    facts = nr.read({"app": app, "group": group, "dedupe_key": key, "title": title, "url": url}, NOON)
    assert (facts["thing"], facts["kind"], facts["topic"]) == (thing, kind, topic)


@pytest.mark.parametrize("note,expected", [
    ({"title": "Oferta: Fallout", "body": "-60 % · hasta 18 dic 19:00", "group": "mail_deal"}, datetime(2026, 12, 18, 19, 0)),
    ({"title": "Cita", "body": "Caduca hoy a las 18:30"}, datetime(2026, 12, 16, 18, 30)),
    ({"title": "Offer", "body": "ends tomorrow"}, datetime(2026, 12, 17, 23, 59)),
    ({"title": "Bono", "body": "Vence el 3 de enero"}, datetime(2027, 1, 3, 23, 59)),
    ({"title": "Hoy: Pago", "group": "deadline", "dedupe_key": "soon:t:2026-12-17:1"}, datetime(2026, 12, 17, 23, 59)),
    ({"title": "Vencido: Pago", "group": "deadline", "dedupe_key": "overdue:t:2026-12-15"}, None),
    ({"title": "Backup done", "body": "12 files until now"}, None),
    ({"title": "X", "expires": "2026-12-20"}, datetime(2026, 12, 20, 23, 59)),
])
def test_when_it_expires(note, expected):
    got = nr.read({"app": "x", **note}, NOON)["expires"]
    assert got == (expected.timestamp() if expected else None)


def test_the_gist_ignores_dates_and_numbers():
    assert gist("parcel", "Se retrasa: SEUR", "Nueva llegada estimada el viernes 18.") == gist("parcel", "Se retrasa: SEUR", "Nueva llegada estimada mañana.")
    assert gist("news", "Darwin: x", "apps: baird") != gist("news", "Darwin: x", "apps: people")


# -- the decision ------------------------------------------------------------------------------------------------------

def test_only_what_expires_interrupts(fx):
    for title, kw in [("Restock: consola", {"app": "tantalus", "group": "restock", "url": "https://shop.test/1"}),
                      ("Check-in abierto para tu vuelo a Roma", {"app": "magellan"}),
                      ("Llama al fontanero", {"group": "reminder"}), ("Fuego", {"priority": "urgent"}),
                      ("Hoy: Pago del seguro", {"app": "kafka", "group": "deadline", "dedupe_key": "soon:t_1:2026-12-16:0"})]:
        res = say(fx, title, **kw)
        assert res["held"] is None and res["lane"] == "now" and res["delivered"] == ["windows"], title
    assert parcel(fx, "out", "Llega hoy: libros")["held"] is None
    for title, kw in [("Exportación lista", {"app": "lumiere", "group": "render"}), ("Anuncio nuevo: libros", {"app": "tantalus", "group": "new_listing"}),
                      ("Pago apuntado: súper 12 €", {"app": "ledger", "group": "ledger", "priority": "high"})]:
        res = say(fx, title, **kw)
        assert res["held"] == "digest" and res["lane"] == "summary" and res["why"]["es"], title
    assert parcel(fx, "eta", "Se retrasa: libros", pid="s_2")["held"] == "digest"
    assert say(fx, "Foreman heartbeat overdue", group="agora-foreman-12")["held"] == "silent"
    assert len(fx.senders["windows"].titles) == 6


def test_what_repeats_with_nothing_new_goes_quiet_and_the_archive_keeps_it(fx):
    held = []
    for n in range(6):
        fx.summaries.now = NOON + timedelta(days=n)
        held.append(parcel(fx, "eta", "Se retrasa: SEUR", (NOON + timedelta(days=n)).strftime("%Y-%m-%d"), "Nueva llegada estimada hoy.")["held"])
    assert held == ["digest"] * 3 + ["silent"] * 3
    assert len(fx.history(50, q="SEUR")) == 6 and fx.unseen_count() == 3
    assert parcel(fx, "delivered", "Entregado: SEUR")["held"] == "digest"      # something new about it is told


def test_told_once_a_day_and_an_expired_one_does_not_interrupt(fx):
    assert parcel(fx, "out", "Llega hoy: libros", "2026-12-16")["held"] is None
    fx.summaries.now += timedelta(hours=8)
    again = parcel(fx, "out", "Llega hoy: libros", "2026-12-16")
    assert again["held"] == "digest" and again["why"]["es"] == "Ya te lo dije hoy"
    late = say(fx, "Restock: pase", "hasta 10 dic 10:00", app="tantalus", group="restock", url="https://shop.test/2")
    assert late["lane"] == "summary"


def test_an_outage_interrupts_only_when_the_app_is_in_use(fx, hub):
    assert say(fx, "App con problemas: fake", group="incident", priority="high", dedupe_key="b:1")["lane"] == "summary"
    home = hub.facet("today_home")
    home.clock = fx.summaries.clock
    home.record_app("launch")
    res = say(fx, "App con problemas: launch", group="incident", priority="high", dedupe_key="b:2")
    assert res["lane"] == "now" and res["held"] is None


def test_an_explicit_expiry_from_an_app_is_enough(fx):
    res = say(fx, "Mesa libre en el restaurante", app="fake", expires=(NOON + timedelta(hours=2)).isoformat(), action="Reservar")
    assert res["lane"] == "now"
    assert fx.get_notification(res["id"])["rule"] == "expiring"


def test_priority_mode_keeps_the_old_routing(fx):
    fx.update_config({"interrupt": "priority"})
    res = say(fx, "Exportación lista", app="lumiere", group="render")
    assert res["held"] is None and "lane" not in res
    assert fx.update_config({"interrupt": "no"})["ok"] is False


def test_quiet_hours_still_hold_what_interrupts_and_the_summary_tells_it(fx, hub):
    hub.facet("spheres").upsert({"id": "personal", "quiet_hours": {"start": "22:30", "end": "08:00", "days": "daily"}})
    fx.summaries.now = NOON.replace(hour=23, minute=30)
    res = say(fx, "Restock: consola", app="tantalus", group="restock", url="https://shop.test/1")
    assert res["held"] == "quiet"
    fx.summaries.now = NOON + timedelta(hours=20, minutes=30)
    assert [line["title"] for line in lines(fx.summaries.compose("personal"))] == ["Restock: consola"]


# -- the summary ------------------------------------------------------------------------------------------------------------

def test_one_line_per_thing_with_its_last_state(fx):
    for state, title in [("new", "Nuevo envío: libros"), ("moving", "En camino: libros"), ("eta", "Se retrasa: libros"), ("delivered", "Entregado: libros")]:
        fx.summaries.now += timedelta(minutes=5)
        parcel(fx, state, title)
    fx.summaries.now += timedelta(minutes=5)
    parcel(fx, "new", "Nuevo envío: cable", pid="s_2")
    got = lines(fx.summaries.compose("personal"), "parcels")
    assert [(line["title"], line["count"]) for line in got] == [("Nuevo envío: cable", 1), ("Entregado: libros", 4)]
    assert got[1]["ids"] == [1, 2, 3, 4] and got[0]["app_name"] == "phileas"


def test_expired_resolved_and_repeated_do_not_show(fx, hub):
    say(fx, "Oferta: juego", "hasta 16 dic 18:00", app="tantalus", group="mail_deal", dedupe_key="mail:1")
    say(fx, "Oferta: consola", "hasta 20 dic", app="tantalus", group="mail_deal", dedupe_key="mail:2")
    say(fx, "App con problemas: fake", group="incident", dedupe_key="b:1")          # the fake app answers: it is back
    say(fx, "App con problemas: dead", group="incident", dedupe_key="b:2")
    say(fx, "Trabajo fallido en fake: Mapa", group="job", priority="high", dedupe_key="fake:render:failed")
    say(fx, "Trabajo fallido en dead: Otro", group="job", priority="high", dedupe_key="dead:render:failed")
    fx.summaries.now += timedelta(hours=7)
    hub.events.emit("fake.job.done", {"title": "Mapa"}, source="fake", ts=fx.summaries.now.timestamp())
    got = fx.summaries.compose("personal", settle=True)
    assert {line["title"] for line in lines(got)} == {"Oferta: consola", "App con problemas: dead", "Trabajo fallido en dead: Otro"}
    assert got["counts"]["expired"] == 1 and got["counts"]["resolved"] == 2
    assert {r["closed_how"] for r in fx.by_ids([3, 5])} == {"resolved"}


def test_what_ran_out_takes_its_restock_away_and_rule_items_join(fx, hub):
    url = "https://shop.test/p?x=1"
    ts = fx.summaries.now.timestamp()
    hub.events.emit("digest.item", {"title": "Restock: Blíster", "url": url, "watch": "Cartas", "kind": "RESTOCK", "app": "fake"}, ts=ts)
    assert [line["title"] for line in lines(fx.summaries.compose("personal"), "buys")] == ["Restock: Blíster"]
    hub.events.emit("digest.item", {"title": "Agotado: Blíster", "url": url, "watch": "Cartas", "kind": "SOLD_OUT", "app": "fake"}, ts=ts)
    assert lines(fx.summaries.compose("personal")) == []
    assert [r["closed_how"] or r["held"] for r in fx.history(5)] == ["silent", "gone"]


def test_a_rule_item_and_the_app_s_own_notice_are_one(fx, hub):
    ts = fx.summaries.now.timestamp()
    item = {"title": "Llega mañana: cable", "watch": "cable", "kind": "eta", "app": "fake"}
    hub.events.emit("digest.item", item, ts=ts)
    say(fx, "Llega mañana: cable", app="fake", group="parcel", dedupe_key="fake:s_9|eta|2026-12-17")
    hub.events.emit("digest.item", item, ts=ts + 1)
    assert len(lines(fx.summaries.compose("personal"))) == 1
    assert [r["closed_how"] for r in fx.history(5)] == ["", "merged"]


def test_a_deadline_the_agenda_already_lists_is_not_said_twice(fx):
    say(fx, "Vencido hace 1 día: Pago de X", app="kafka", group="deadline", dedupe_key="overdue:t_1:2026-12-15", url="http://127.0.0.1:1/d/1")
    s = fx.summaries
    assert len(lines(s.compose("personal"))) == 1
    assert lines(s.compose("personal", agenda=[{"title": "Pago de X", "url": "http://127.0.0.1:1/d/1"}])) == []
    assert lines(s.compose("personal", agenda=[], agenda_apps={"kafka"})) == []      # the app answered and no longer has it


def test_the_delivered_parcel_and_its_purchase_are_one_line(fx):
    parcel(fx, "delivered", "Entregado: Warhammer 40.000 Space Marine 2 PS5")
    say(fx, "Ha llegado Warhammer 40.000 Space Marine 2 PS5. ¿Dónde lo guardas?", "Tienda", group="purchase", dedupe_key="purchase:7:delivered", url="http://127.0.0.1:1/p/7")
    got = lines(fx.summaries.compose("personal"))
    assert len(got) == 1 and got[0]["topic"] == "store" and sorted(got[0]["ids"]) == [1, 2] and got[0]["action"]["es"] == "Guardar"


def test_many_of_one_type_fold_into_one_line(fx):
    for n in range(7):
        say(fx, f"Anuncio nuevo: libro {chr(97 + n)}", app="tantalus", group="new_listing", url=f"https://shop.test/{n}")
    got = lines(fx.summaries.compose("personal"), "buys")
    assert len(got) == 1 and got[0]["folded"] and len(got[0]["children"]) == 7 and got[0]["title"]["es"] == "Anuncios nuevos: 7"
    assert "Anuncios nuevos: 7" in fx.summaries.markdown(fx.summaries.compose("personal"), "es")


def test_acting_on_a_line(fx):
    s = fx.summaries
    parcel(fx, "new", "Nuevo envío: a", pid="s_a")
    parcel(fx, "new", "Nuevo envío: b", pid="s_b")
    say(fx, "Pago apuntado: pan", app="ledger", group="ledger", dedupe_key="recorded:1")
    a, b = (next(line for line in lines(s.compose("personal")) if line["title"].endswith(x)) for x in (": a", ": b"))
    assert s.act(a["ids"], "done")["ok"]
    res = s.act(b["ids"], "snooze", until="mañana")
    assert datetime.fromtimestamp(res["until"]) == NOON.replace(day=17, hour=8, minute=29)
    assert [line["title"] for line in lines(s.compose("personal"))] == ["Pago apuntado: pan"]
    s.now = NOON.replace(day=17, hour=8, minute=30)
    s_back = [line for line in lines(s.compose("personal", since=NOON.timestamp() + 60)) if line["snoozed"]]
    assert [line["title"] for line in s_back] == ["Nuevo envío: b"]
    # silence the type: a visible rule, and undoing removes it
    assert s.act(s_back[0]["ids"], "mute")["ok"]
    assert s.rules()[0]["when"] == {"kind": ["phileas/parcel/new"]} and s.rules()[0]["then"] == "silent"
    assert parcel(fx, "new", "Nuevo envío: c", pid="s_c")["held"] == "silent"
    s.act(s_back[0]["ids"], "undo")
    assert parcel(fx, "new", "Nuevo envío: d", pid="s_d")["held"] == "digest"
    assert s.act([999], "done")["ok"] is False and s.act([1], "burn")["ok"] is False


def test_a_deadline_is_also_done_where_it_lives(fx, hub, monkeypatch):
    calls = []
    monkeypatch.setattr(hub, "call_app", lambda app, tool, args, **kw: calls.append((app, tool, args)) or {"ok": len(calls) != 3, "error": "closed"})
    for n in (1, 2):
        say(fx, f"Hoy: Pago {n}", app="kafka", group="deadline", dedupe_key=f"soon:t_{n}:2026-12-16:0")
    s = fx.summaries
    assert s.act([1], "done")["source"] == {"app": "kafka", "ok": True}
    assert s.act([1], "undo")["source"]["ok"]
    assert calls == [("kafka", "deadline_update", {"deadline": "t_1", "state": "done"}),
                     ("kafka", "deadline_update", {"deadline": "t_1", "state": "open", "date": "2026-12-16"})]
    res = s.act([2], "done")                         # the app does not answer: it is done here, and it says so
    assert res["ok"] and res["source"]["error"] == "closed" and fx.get_notification(2)["closed_how"] == "done"
    s.act([2], "undo")
    assert len(calls) == 3


def test_a_new_state_reopens_what_was_done(fx):
    parcel(fx, "moving", "En camino: a")
    fx.summaries.act([1], "done")
    assert lines(fx.summaries.compose("personal")) == []
    parcel(fx, "exception", "Incidencia: a")
    assert [line["title"] for line in lines(fx.summaries.compose("personal"))] == ["Incidencia: a"]


def test_the_page_keeps_what_waits_and_the_push_does_not_repeat_it(fx, hub):
    say(fx, "Ha llegado mesa. ¿Dónde lo guardas?", group="purchase", dedupe_key="purchase:7:delivered")
    parcel(fx, "new", "Nuevo envío: a")
    s = fx.summaries
    s.now += timedelta(days=3)
    assert lines(s.compose("personal")) == []
    page = s.compose("personal", page=True)
    assert [(line["title"], line["section"]) for line in lines(page)] == [("Ha llegado mesa. ¿Dónde lo guardas?", "waiting")]


# -- learning ----------------------------------------------------------------------------------------------------------------------

def test_it_learns_from_what_is_set_aside_and_forgets_on_request(fx):
    s = fx.summaries
    for n in range(3):
        res = say(fx, f"Restock: cosa {chr(97 + n)}", app="tantalus", group="restock", url=f"https://shop.test/{n}")
        assert res["lane"] == "now"
        s.act([res["id"]], "dismiss")
    res = say(fx, "Restock: otra", app="tantalus", group="restock", url="https://shop.test/z")
    assert res["lane"] == "summary" and res["why"]["es"] == "Sueles apartar este tipo"
    assert [(h["kind"], h["lane"], h["dismissed"]) for h in s.habits()] == [("tantalus/restock", "summary", 3)]
    s.act([res["id"]], "open")                       # opening one breaks the habit
    assert say(fx, "Restock: más", app="tantalus", group="restock", url="https://shop.test/y")["lane"] == "now"
    s.act([res["id"]], "dismiss")
    for n in range(3):
        s.act([1], "dismiss")
    assert s.habits() and s.forget("tantalus/restock")["learned"] == []


def test_a_fixed_rule_is_never_demoted():
    rules = nr.default_rules()
    facts = {"topic": "reminder", "kind": "hub/reminder", "expires": None, "action": None}
    assert nr.decide({"priority": "normal"}, facts, rules, 0, {"hub/reminder": {"lane": "silent"}})["lane"] == "now"
    assert nr.habit_of(["dismiss"] * 2) is None and nr.habit_of(["dismiss"] * 6) == "silent"
    assert nr.habit_of(["open"] * 5) == "now" and nr.habit_of(["open", "dismiss"] * 3) is None


# -- rules ------------------------------------------------------------------------------------------------------------------------------

def test_rules_are_sentences_that_can_be_edited(fx, tmp_path):
    s = fx.summaries
    text = {r["id"]: r["text"]["es"] for r in s.rules_view()["rules"]}
    assert text["deadline"] == "Si es un plazo y caduca en menos de 40 h, interrumpe."
    assert text["repeats"] == "Si ya se ha dicho 3 veces igual, solo se archiva."
    res = s.save_rule({"name": "Lego", "when": {"words": ["LEGO"], "app": "tantalus"}, "then": "now"})
    assert res["ok"] and res["rule"]["id"] == "lego" and res["rule"]["text"]["en"] == "If it comes from tantalus and it says “LEGO”, it interrupts."
    assert say(fx, "Anuncio nuevo: Lego Rayquaza", app="tantalus", group="new_listing")["lane"] == "now"
    assert s.save_rule({"id": "restock", "enabled": False})["ok"]
    assert say(fx, "Restock: x", app="tantalus", group="restock")["lane"] == "summary"
    assert s.save_rule({"id": "x", "when": {"topic": ["nope"]}, "then": "now"})["ok"] is False
    assert s.save_rule({"id": "x", "when": {}, "then": "now"})["ok"] is False
    s._load(force=True)                              # what was saved is what is read back
    assert [r["id"] for r in s.rules()][0] == "lego" and next(r for r in s.rules() if r["id"] == "restock")["enabled"] is False
    assert s.remove_rule("lego")["ok"] and s.remove_rule("lego")["ok"] is False
    assert all(r["enabled"] for r in s.reset_rules()["rules"])


def test_replay_counts_without_touching_anything(fx):
    for n in range(5):
        fx.summaries.now = NOON + timedelta(days=n)
        parcel(fx, "eta", "Se retrasa: a", (NOON + timedelta(days=n)).strftime("%Y-%m-%d"), "Nueva llegada estimada hoy.")
    say(fx, "Restock: x", app="tantalus", group="restock", url="https://shop.test/1")
    before = fx.query("SELECT COUNT(*), SUM(seen), MAX(id) FROM notifications")
    got = fx.summaries.replay(7, sample=2)
    assert got["interrupted_before"] == 1
    fx.execute("UPDATE notifications SET held = NULL WHERE id = 1")        # let through, but it had no channel to go by
    assert fx.summaries.replay(7)["interrupted_before"] == 1
    fx.execute("UPDATE notifications SET held = 'digest' WHERE id = 1")
    assert (got["notices"], got["interrupt"], got["summary"], got["silent"]) == (6, 1, 3, 2) and got["by_rule"]["repeats"] == 2
    assert len(got["examples"]["summary"]) == 2 and fx.query("SELECT COUNT(*), SUM(seen), MAX(id) FROM notifications") == before
    why = fx.summaries.explain(6)
    assert why["now"]["rule"] == "restock" and why["text"]["es"].startswith("Si es una reposición")


# -- the two digests of the day ----------------------------------------------------------------------------------------------------------

def test_two_jobs_per_sphere_and_an_empty_summary_stays_silent(fx, hub):
    today = hub.facet("today")
    today.clock = fx.summaries.clock
    today._ensure_jobs()
    jobs = {j["name"]: j for j in hub.jobs.list()}
    assert jobs["Resumen — Personal"]["at"] == "08:30" and jobs["Resumen de la tarde — Personal"]["at"] == "19:00"
    assert jobs["Resumen de la tarde — Personal"]["catch_up"] is False
    assert fx.summaries.set_hours("personal", "07:45", "")["ok"]
    today._ensure_jobs()
    jobs = {j["name"]: j for j in hub.jobs.list()}
    assert jobs["Resumen — Personal"]["at"] == "07:45" and jobs["Resumen de la tarde — Personal"]["enabled"] is False
    assert fx.summaries.set_hours("personal", "25:00")["ok"] is False

    empty = today.send_digest("personal", summarize=False, part="evening")
    assert empty["sent"]["held"] == "empty" and fx.senders["windows"].titles == []
    fx.summaries.now += timedelta(hours=1)
    say(fx, "Exportación lista: playa", app="lumiere", group="render")
    res = today.send_digest("personal", summarize=False, part="evening")
    assert res["sent"]["delivered"] == ["windows"] and "Exportación lista: playa · lumiere" in res["markdown"]
    assert "Nada pendiente" not in res["markdown"] and "Nothing pending" not in res["markdown"]     # only what there is
    note = fx.senders["windows"].notes[0]
    assert note["title"].startswith(("Resumen de la tarde — Personal", "Evening digest — Personal")) and note["url"].endswith("/#hub/summaries")
    fx.summaries.now += timedelta(hours=1)
    assert today.send_digest("personal", summarize=False)["sent"]["held"] == "empty"       # told once


# -- the archive and the store ---------------------------------------------------------------------------------------------------------------

def test_an_older_store_is_read_and_archived_not_deleted(hub, tmp_path):
    path = hub.facet("notify").db_path
    hub.facet("notify").close()
    for tail in ("", "-wal", "-shm"):
        try:
            __import__("os").unlink(path + tail)
        except FileNotFoundError:
            pass
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE notifications (id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, app TEXT NOT NULL, sphere TEXT NOT NULL, "
               "priority TEXT NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL, url TEXT NOT NULL, grp TEXT NOT NULL, dedupe_key TEXT NOT NULL, "
               "tags_json TEXT NOT NULL, icon_app TEXT NOT NULL, channels_json TEXT NOT NULL, held TEXT, seen INTEGER NOT NULL DEFAULT 0)")
    now = time.time()
    for n in range(5):
        db.execute("INSERT INTO notifications (ts, app, sphere, priority, title, body, url, grp, dedupe_key, tags_json, icon_app, channels_json, held) "
                   "VALUES (?, 'phileas', 'personal', 'normal', 'Se retrasa: a', 'Nueva llegada estimada hoy.', '', 'parcel', ?, '[]', 'phileas', '[]', 'quiet')",
                   (now - (5 - n) * 86400 + 3600, f"phileas:s_1|eta|2026-12-{10 + n}"))
    db.commit(); db.close()
    f = NotifyFacet(hub)
    hub._facets_by_id["notify"] = f
    try:
        rows = f.history(10)
        assert len(rows) == 5 and {r["thing"] for r in rows} == {"phileas/s_1"} and f.unseen_count() == 1
        assert f.history(10, before_id=3)[0]["id"] == 2
        res = f.send("Se retrasa: a", "Nueva llegada estimada mañana.", app="phileas", group="parcel", dedupe_key="phileas:s_1|eta|2026-12-20")
        assert res["held"] == "silent"               # it knew from before that this one repeats
    finally:
        f.close()


# -- HTTP, tools and the desktop notification --------------------------------------------------------------------------------------------------

def test_http_and_the_link_of_a_toast(fx, hub):
    server = make_server(hub, "127.0.0.1", hub.config.port)
    __import__("threading").Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{hub.config.port}"
    try:
        res = say(fx, "Restock: x", app="tantalus", group="restock", url="https://shop.test/1")
        h = ui_headers(hub)
        assert _http(f"{base}/api/summary")[0] == 401
        status, body = _http(f"{base}/api/summary?sphere=personal", headers=h)
        assert status == 200 and lines(body)[0]["title"] == "Restock: x" and lines(body)[0]["told"] is True and body["hours"][0]["evening"] == "19:00"

        before = _http(f"{base}/api/summary/last", headers=h)[1]

        class NoFollow(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *a):
                return None
        try:
            urllib.request.build_opener(NoFollow).open(f"{base}/n/{res['id']}")
        except urllib.error.HTTPError as exc:
            assert exc.code == 302 and exc.headers["Location"] == "https://shop.test/1"
        assert fx.get_notification(res["id"])["opened_ts"]
        assert before["interrupting"]["count"] == 1 and before["digest"] is None
        assert _http(f"{base}/api/summary/last", headers=h)[1]["interrupting"]["count"] == 0
        status, body = _http(f"{base}/api/summary/act", {"ids": [res["id"]], "action": "done"}, headers=h)
        assert status == 200 and body["ok"]
        status, body = _http(f"{base}/api/summary/rules", {"rule": {"name": "Pan", "when": {"words": ["pan"]}, "then": "silent"}}, headers=h)
        assert status == 200 and body["rule"]["id"] == "pan"
        assert _http(f"{base}/api/summary/replay?days=3", headers=h)[1]["notices"] == 1
    finally:
        server.shutdown()
        server.server_close()


def test_the_desktop_notification_goes_through_the_hub(fx, hub):
    seen = []
    fx.senders.pop("windows")
    fx.platform, fx.toast_async = "win32", False
    fx.powershell_runner = lambda argv, **kw: seen.append(" ".join(map(str, argv)) + str(kw)) or type("R", (), {"returncode": 0, "stdout": b"", "stderr": b""})()
    scripts = []
    fx._run_toast = lambda script: scripts.append(script) or {"ok": True}
    res = say(fx, "Restock: x", app="tantalus", group="restock", url="https://shop.test/1")
    assert f"hoard://hub/notice/{res['id']}?do=open" in scripts[0] and "shop.test" not in scripts[0]


def test_tools(fx, hub):
    h = hub.facet("summaries").handlers()
    say(fx, "Pago apuntado: pan", app="ledger", group="ledger", dedupe_key="recorded:1")
    line = lines(h["hub_summary"]({}))[0]
    assert h["hub_summary_act"]({"ids": line["ids"], "action": "done"})["ok"] and lines(h["hub_summary"]({})) == []
    assert h["hub_summary_rules"]({})["rules"] and h["hub_summary_rules"]({"sphere": "personal", "evening": "20:00"})["hours"][0]["evening"] == "20:00"
    assert h["hub_summary_replay"]({"days": 2})["notices"] == 1
    json.dumps([h["hub_summary"]({}), h["hub_summary_rules"]({})])


@pytest.mark.parametrize("text,expected", [("tarde", datetime(2026, 12, 16, 18, 59)), ("tomorrow", datetime(2026, 12, 17, 8, 29)),
                                           ("semana", datetime(2026, 12, 21, 8, 29)), ("+3h", datetime(2026, 12, 16, 15, 0)),
                                           ("2026-12-24T10:00", datetime(2026, 12, 24, 10, 0)), ("2020-01-01", None),
                                           ("el jueves a las 5", datetime(2026, 12, 17, 17, 0)), ("en dos horas", datetime(2026, 12, 16, 14, 0)),
                                           ("el viernes", datetime(2026, 12, 18, 8, 29)), ("cuando pueda", None)])
def test_snooze_times(text, expected):
    assert snooze_time(text, NOON) == expected

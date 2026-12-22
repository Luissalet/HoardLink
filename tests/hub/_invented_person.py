"""Two months in the life of an invented person, and an absence at the end, for the tests of ``coming_back`` and to look at
the page by hand::

    python -m tests.hub._invented_person --away two_weeks --port 27300 --data /tmp/x

She writes a novel, moves house, prepares a trip, builds a weather station and studies for an exam; bills, recipes and links
are the noise. The apps are small local servers with her things, her dates and her tools; the Hub is the real one.
:data:`QUESTIONS` are ten things somebody who has never seen this should be able to answer after reading the page.
"""

from __future__ import annotations

import argparse
import json
import random
import threading
import time
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from hoard_link import fam_materials as fm
from hoard_link.fam_proposals import Proposals
from hoard_link.hub.config import HubConfig
from hoard_link.hub.core import Hub

from ._hub_fakes import _QuietServer
from .conftest import free_port, write_manifest

DAY = 86400.0
NOVEL, HOME, TRIP, STATION, EXAM = "novela", "casa", "viaje", "sensor", "examen"
BOOK = "La casa del faro"
#: (app, kind, type, id, title, summary, project, matter)
THINGS = [
    ("writer", "chapter", "text", "c1", "El desván", "3.120 palabras", BOOK, NOVEL), ("writer", "chapter", "text", "c2", "La luz que falta", "2.480 palabras", BOOK, NOVEL),
    ("writer", "chapter", "text", "c3", "Inés miente", "2.910 palabras", BOOK, NOVEL), ("writer", "chapter", "text", "c4", "Marea baja", "1.040 palabras", BOOK, NOVEL),
    ("writer", "character", "character", "p1", "Inés Vidal", "protagonista, 34 años", BOOK, NOVEL), ("writer", "character", "character", "p2", "Tomás, el farero", "secundario, 71 años", BOOK, NOVEL),
    ("cicero", "deck", "deck", "d1", "Dossier de La casa del faro para la editorial", "11 diapositivas", "", NOVEL), ("daguerre", "image", "image", "i1", "Faro al anochecer, boceto de portada", "2048 x 3072", "", NOVEL),
    ("links", "link", "page", "l1", "Cómo funciona la lente de un faro", "museo del mar, 1.900 palabras", "", NOVEL),
    ("kafka", "document", "document", "k1", "Contrato de alquiler, calle Olmo 14", "12 páginas", "", HOME), ("kafka", "document", "document", "k2", "Inventario del piso de la calle Olmo", "4 páginas", "", HOME),
    ("ledger", "expense", "expense", "e1", "Fianza de la calle Olmo", "1.700 €", "", HOME), ("ledger", "expense", "expense", "e2", "Furgoneta de la mudanza", "186,40 €", "", HOME),
    ("home", "item", "item", "h1", "Cajas de la mudanza", "23 cajas", "", HOME), ("vulcan", "model", "mesh", "v3", "Soporte de cortina para la calle Olmo", "84 x 40 x 22 mm", "", HOME),
    ("people", "person", "contact", "r1", "Rosa Prieto, casera de la calle Olmo", "teléfono y correo", "", HOME),
    ("magellan", "trip", "place", "t1", "Lisboa en febrero", "4 días, 2 personas", "", TRIP), ("links", "link", "page", "l2", "Tranvía 28 de Lisboa: paradas y horarios", "900 palabras", "", TRIP),
    ("kafka", "document", "document", "k3", "Billetes de avión a Lisboa", "2 páginas", "", TRIP), ("ledger", "expense", "expense", "e3", "Hotel en Alfama, Lisboa", "312 €", "", TRIP),
    ("vulcan", "model", "mesh", "v1", "Carcasa de la estación meteorológica", "120 x 80 x 41 mm", "", STATION), ("vulcan", "model", "mesh", "v2", "Tapa de la estación meteorológica", "120 x 80 x 6 mm", "", STATION),
    ("maxwell", "schematic", "design", "m1", "Estación meteorológica del balcón", "9 componentes", "", STATION), ("links", "link", "page", "l3", "Hoja de datos del sensor BME280", "54 páginas", "", STATION),
    ("hypatia", "subject", "card", "s1", "Estadística: contraste de hipótesis", "64 tarjetas", "", EXAM), ("hypatia", "subject", "card", "s2", "Estadística: regresión lineal", "41 tarjetas", "", EXAM),
    ("kafka", "document", "document", "k4", "Matrícula de Estadística", "1 página", "", EXAM),
    ("kafka", "document", "document", "k9", "Factura de la luz de noviembre", "58,10 €", "", ""), ("cook", "recipe", "recipe", "x1", "Lentejas con verduras", "50 min", "", ""),
    ("cook", "recipe", "recipe", "x2", "Tarta de queso", "80 min", "", ""), ("links", "link", "page", "l8", "Cómo afilar cuchillos en casa", "1.100 palabras", "", ""),
    ("links", "link", "page", "l9", "Los mejores cafés de barrio", "700 palabras", "", ""), ("ledger", "expense", "expense", "e8", "Supermercado", "64,20 €", "", ""),
    ("ledger", "expense", "expense", "e9", "Gimnasio de enero", "39 €", "", ""), ("silver", "team", "game", "g1", "Equipo de lluvia", "6 miembros", "", ""),
]
APPS = {"writer": "Writer's Hoard", "cicero": "Cicero's Hoard", "daguerre": "Daguerre's Hoard", "links": "Links Hoard", "kafka": "Kafka's Hoard", "ledger": "Ledger's Hoard", "home": "Home Hoard",
        "vulcan": "Vulcan's Hoard", "people": "People's Hoard", "magellan": "Magellan's Hoard", "maxwell": "Maxwell's Hoard", "hypatia": "Hypatia's Hoard", "cook": "Cook's Hoard", "silver": "Silver's Hoard",
        "phileas": "Phileas's Hoard"}
TEXTS = {"c1": "El desván olía a sal y a papel mojado. Inés contó los escalones: dieciséis. Arriba, la bombilla no encendió.\n\nTomás había dejado la llave en el clavo, como siempre, y una nota sin firma.",
         "c3": "—No he subido al faro —dijo Inés.\n\nTenía barro en los zapatos. Tomás miró el suelo y luego la ventana, y no dijo nada. La mentira cabía entera en la cocina.",
         "c4": "Con la marea baja aparecían las piedras del embarcadero viejo. Contó nueve."}
AWAY = {"lunch": 4 * 3600.0, "weekend": 2.6 * DAY, "two_weeks": 14 * DAY}
QUESTIONS = {
    "two_weeks": [
        ("¿Qué vence antes de lo que espera tu decisión?", ["Renovar el seguro del piso"]), ("¿Se pasó algún plazo? ¿Cuál?", ["Alta de la luz en la calle Olmo", "venció"]),
        ("¿Qué propone Faustus en el capítulo «Inés miente»?", ["Inés miente", "2 cambios", "barro"]), ("¿Qué quiere la casera?", ["Rosa Prieto", "lectura del contador"]),
        ("¿Qué ha pasado con el vuelo a Lisboa?", ["vuelo a Lisboa", "11:40"]), ("¿De cuánto es la factura del gas?", ["Factura del gas", "47,85"]),
        ("¿Qué falló y cómo quedó?", ["Carcasa de la estación meteorológica", "Falló", "salió"]), ("¿Qué dejó hecho la noche?", ["Marea baja", "Hecho de noche"]),
        ("¿Qué hizo un agente en el dossier para la editorial?", ["Dossier de La casa del faro", "sinopsis"]), ("¿Cuándo es el examen de Estadística?", ["Examen de Estadística"]),
    ],
}


class App:
    """One of her apps: things, preview, dates, tools and proposals over a dict, on a local port."""

    def __init__(self, app_id: str, folder: Path, rows: list[dict[str, Any]], dates: list[dict[str, Any]]):
        self.id, self.port, self.token, self.rows, self.dates, self.calls = app_id, free_port(), f"token-{app_id}", rows, dates, []
        (folder / "data").mkdir(parents=True, exist_ok=True)
        (folder / "data" / "mcp-token").write_text(self.token, encoding="utf-8")
        self.docs = {r["id"]: {"title": r["title"], "text": TEXTS.get(r["id"], r["title"])} for r in rows}
        self.proposals = Proposals(folder / "data", app=app_id, emit=lambda *_a: None)
        for kind in {r["kind"] for r in rows}:
            self.proposals.kind(kind, load=lambda _c, i: self.docs.get(i), apply=self._apply, title=lambda _c, i: self.docs[i]["title"])
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):  # noqa: D102
                pass

            def _json(self, payload: Any, status: int = 200) -> None:
                body = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self) -> None:  # noqa: N802
                url = urlsplit(self.path)
                self._json(outer.read(url.path, {k: v[0] for k, v in parse_qs(url.query).items()}))

            def do_POST(self) -> None:  # noqa: N802
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                try:
                    self._json(outer.write(self.path, body))
                except Exception as exc:  # noqa: BLE001
                    self._json({"error": str(exc)}, 400)

        self.server = _QuietServer(("127.0.0.1", self.port), H)
        self.server.daemon_threads = True
        threading.Thread(target=lambda: self.server.serve_forever(poll_interval=0.05), daemon=True).start()

    def _apply(self, _ctx: Any, ref: Any, value: Any) -> None:
        self.docs[ref.id][ref.parts[0]] = value

    def read(self, path: str, q: dict[str, str]) -> Any:
        if path == "/api/family/things":
            return {"ok": True, "v": 1, "app": self.id, "more": False,
                    "things": [fm.thing(r["kind"], r["id"], r["title"], updated=r["updated"], created=r["created"], summary=r["summary"], revision=r["revision"]) | {
                        "uri": r["uri"], "type": r["type"], "formats": [], "project": {"uri": "", "title": r["project"]} if r["project"] else None} for r in self.rows if not q.get("uri") or q["uri"] == r["uri"]]}
        if path == "/api/family/things/preview":
            r = next(r for r in self.rows if r["uri"] == q["uri"])
            return {"ok": True, "v": 1, "uri": r["uri"], "title": r["title"], "type": r["type"], "revision": r["revision"],
                    "blocks": [{"as": "text", "format": "markdown", "text": f"# {r['title']}\n\n{self.docs[r['id']]['text']}\n\n{r['summary']}", "truncated": False}]}
        if path == "/api/family/agenda":
            return {"ok": True, "items": [d for d in self.dates if q.get("from", "") <= d["start"][:10] <= q.get("to", "9")]}
        if path == "/api/agent/tools":
            return {"tools": [{"name": n, "inputSchema": {"type": "object"}} for n in ("proposal_open", "proposal_decide", "deadline_update")]}
        return {"ok": True, "service": f"{self.id}-hoard"}

    def write(self, path: str, body: dict[str, Any]) -> Any:
        self.calls.append((path, body))
        if path == "/api/agent/undo":
            return {"ok": True, "undone": [1], "conflicts": []}
        name, args = body.get("name"), body.get("arguments") or {}
        if name == "proposal_decide":
            return self.proposals.decide(args["proposal"], keep=args.get("keep"), discard=args.get("discard"))
        if name == "proposal_undo":
            return self.proposals.undo(args["proposal"], args.get("changes"))
        if name == "deadline_update":
            for d in self.dates:
                if d["id"].endswith(":" + args["deadline"]):
                    if args["state"] == "done":
                        d["_was"], d["start"] = d["start"], "1999-01-01"
                    else:
                        d["start"] = d.pop("_was", d["start"])
            return {"ok": True}
        raise ValueError(f"unknown tool: {name}")

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def _stamp(ts: float) -> str:
    return fm.iso(ts) or ""


class Life:
    """The Hub with her two months in it. ``truth``: address -> the matter it belongs to ("" is none)."""

    def __init__(self, folder: Path, away: str = "weekend", *, port: int = 0, now: float = 0.0):
        self.now = now or time.time()
        self.gone = AWAY[away]
        self.left = self.now - self.gone
        self.start = self.left - 60 * DAY
        self.away = away
        self.rng = random.Random(7)
        self.rows = [{"app": a, "kind": k, "type": t, "id": i, "title": title, "summary": s, "project": p, "matter": m, "uri": f"hoard://{a}/{k}/{i}",
                      "created": _stamp(self.start + n * 3600), "updated": _stamp(self.start + n * 3600), "revision": "r1"} for n, (a, k, t, i, title, s, p, m) in enumerate(THINGS)]
        self.truth = {r["uri"]: r["matter"] for r in self.rows}
        self.by_id = {r["id"]: r for r in self.rows}
        self.touched: list[tuple[str, float, float]] = []
        self._two_months()
        dates = self._dates()
        self.arrived = self._arrivals()
        root = folder / "apps"
        self.apps: dict[str, App] = {}
        for app_id, name in APPS.items():
            rows = [r for r in [*self.rows, *self.arrived] if r["app"] == app_id]
            app = App(app_id, root / app_id, rows, dates.get(app_id, []))
            self.apps[app_id] = app
            kinds = {r["kind"]: r["type"] for r in rows}
            write_manifest(root / app_id, app_id, app.port, name=name, extra={"x-family": {"materials": {"v": 1, "things": [
                {"kind": k, "type": t, "label": {"es": k, "en": k}, "formats": []} for k, t in kinds.items()]}}})
        self.hub = Hub(HubConfig(port=port or free_port(), data_dir=str(folder / "hub"), roots=[str(root)], icon_dirs=[], faustus_urls=["http://127.0.0.1:1"], jobs_enabled=False, language="es"))
        self._fill()

    # -- two months ------------------------------------------------------------------------------------------------------
    def _two_months(self) -> None:
        """Evenings with one or two matters, some of the noise in between."""
        rng, when = self.rng, {NOVEL: lambda d: 1.0, HOME: lambda d: .25 if d < 25 else 1.0, TRIP: lambda d: 0.05 if d < 30 else .6, STATION: lambda d: .7 if d < 45 else .35, EXAM: lambda d: .1 if d < 20 else .45}
        noise = [r for r in self.rows if not r["matter"]]
        for day in range(60):
            base = self.start + day * DAY
            midnight = datetime.fromtimestamp(base).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
            for hour in ([19.5, 22.0] if rng.random() < .6 else [21.0]):
                if rng.random() < .18:
                    continue
                matter = rng.choices(list(when), [f(day) for f in when.values()])[0]
                mine = [r for r in self.rows if r["matter"] == matter]
                at = midnight + (hour + rng.random()) * 3600
                for r in rng.sample(mine, min(len(mine), rng.choice([2, 3, 3, 4]))):
                    self._use(r, at, spent=rng.choice([300, 900, 2400]))
                    at += rng.uniform(120, 1500)
                if rng.random() < .35:
                    self._use(rng.choice(noise), at + 200, spent=90)

    def _use(self, r: dict[str, Any], at: float, spent: float) -> None:
        if at < self.left - 1800:
            self.touched.append((r["uri"], at, spent))
            if spent > 600:
                r["updated"], r["revision"] = _stamp(at + spent), f"r{len(self.touched)}"

    # -- while she was away --------------------------------------------------------------------------------------------------
    def at(self, share: float) -> float:
        """A moment of the absence, 0 when she left and 1 when she came back."""
        return self.left + share * self.gone

    def _dates(self) -> dict[str, list[dict[str, Any]]]:
        def day(ts: float) -> str:
            return datetime.fromtimestamp(ts).strftime("%Y-%m-%d")

        def date(app: str, n: str, title: str, ts: float, detail: str, kind: str = "deadline", priority: str = "high") -> dict[str, Any]:
            return {"id": f"{app}:{kind}:{n}", "title": title, "start": day(ts), "kind": kind, "priority": priority, "detail": detail, "url": ""}
        far = [date("kafka", "D_iva", "Impuesto de circulación", self.now + 40 * DAY, "")]
        if self.away == "lunch":
            return {"kafka": [date("kafka", "D_seguro", "Renovar el seguro del piso", self.now + DAY, "Sube a 214 € si se renueva solo"), *far]}
        if self.away == "weekend":
            return {"kafka": [date("kafka", "D_seguro", "Renovar el seguro del piso", self.now + DAY, "Sube a 214 € si se renueva solo"), *far],
                    "hypatia": [date("hypatia", "X1", "Examen de Estadística", self.now + 6 * DAY, "Aula 2.3, a las 9:00", "exam")]}
        return {"kafka": [date("kafka", "D_seguro", "Renovar el seguro del piso", self.now + DAY, "Sube a 214 € si se renueva solo"),
                          date("kafka", "D_luz", "Alta de la luz en la calle Olmo", self.at(.7), "Falta mandar el número del contador"), *far],
                "hypatia": [date("hypatia", "X1", "Examen de Estadística", self.now + 5 * DAY, "Aula 2.3, a las 9:00", "exam")]}

    def _arrivals(self) -> list[dict[str, Any]]:
        new = [("kafka", "document", "document", "n1", "Factura del gas", "47,85 €", .4), ("ledger", "expense", "expense", "n2", "Cobro del gimnasio", "39 €", .5)]
        if self.away != "lunch":
            new += [("kafka", "document", "document", "n3", "Certificado de empadronamiento, calle Olmo", "1 página", .6)]
        if self.away == "two_weeks":
            new += [("ledger", "expense", "expense", f"g{i}", t, s, .1 + i / 12) for i, (t, s) in enumerate([("Supermercado, pedido automático", "71,30 €"), ("Teléfono", "18 €"), ("Seguro del coche", "231 €"), ("Suscripción de música", "10,99 €"), ("Agua", "26,75 €")])]
        rows = [{"app": a, "kind": k, "type": t, "id": i, "title": title, "summary": s, "project": "", "matter": "", "uri": f"hoard://{a}/{k}/{i}", "created": _stamp(self.at(x)), "updated": _stamp(self.at(x)),
                 "revision": "r1"} for a, k, t, i, title, s, x in new]
        return rows

    def _fill(self) -> None:
        hub, facet = self.hub, self.hub.facet("coming_back")
        materials, events, notify = hub.facet("materials"), hub.events, hub.facet("notify")
        desk = hub.facet("desk")
        for uri, at, spent in sorted(self.touched, key=lambda t: t[1]):
            r = next(r for r in self.rows if r["uri"] == uri)
            facet.left({"uri": uri, "title": r["title"], "start": at, "end": at + spent, "spent_s": spent, **({"did": {"words": int(spent / 6)}} if spent > 600 and r["app"] == "writer" else {})}, r["app"])
            if desk is not None and spent > 600:
                desk.db.execute("INSERT INTO history(uri, app, kind, type, title, summary, revision, updated, ts) VALUES (?,?,?,?,?,?,?,?,?)",
                                (uri, r["app"], r["kind"], r["type"], r["title"], r["summary"], f"r{int(at)}", at + spent, at + spent))
        facet.present(self.left - 1500)
        facet.present(self.left)
        for app_id in APPS:
            materials._keep(app_id, [{**r, "project": {"uri": "", "title": r["project"]} if r["project"] else None, "formats": []} for r in [*self.rows, *self.arrived] if r["app"] == app_id])
        writer = self.apps["writer"].proposals
        found = writer.open("hoard://writer/chapter/c3", "Que la mentira se note antes", agent="faustus", session="s1", changes=[
            {"path": "text", "quote": "Tenía barro en los zapatos.", "after": "Tenía barro fresco en los zapatos.", "reason": "El barro la delata"},
            {"path": "title", "after": "Inés miente mal", "reason": "Lo dice la escena"}])
        writer.ready(found.get("proposal", found)["id"], "marco el barro fresco para que la mentira se vea y ajusto el título")
        self._clock(writer, found.get("proposal", found)["id"], self.at(.45))
        events.emit("agent.write", {"journal_id": "J1", "tool": "slide_update", "ok": True, "agent": "faustus", "session": "dossier", "reason": "rehacer la sinopsis en 90 palabras", "undoable": True,
                                    "objects": ["deck:d1/slide:4"]}, source="cicero", ts=self.at(.3))
        events.emit("vulcan.job.failed", {"job_id": "7", "title": "Carcasa de la estación meteorológica", "kind": "slice", "error": "el soporte no llegaba a la base"}, source="vulcan", ts=self.at(.2))
        events.emit("vulcan.job.done", {"job_id": "8", "title": "Carcasa de la estación meteorológica", "kind": "slice"}, source="vulcan", ts=self.at(.25))
        events.emit("mopple.job.failed", {"job_id": "9", "title": "Refresco de la memoria", "kind": "sync", "error": "timeout"}, source="mopple", ts=self.at(.5))
        events.emit("hub.app.stopped", {"app": "ledger"}, ts=self.at(.5))
        quiet: dict[str, Any] = {"channels_override": []}
        notify.send("Listo para recoger: bobina de PETG", "En la tienda de la esquina hasta las 20:00", app="phileas", group="parcel", dedupe_key="parcel:1:pickup", now=self.at(.8),
                    expires=self._today(20), topic="parcel_today", action="Ver el envío", **quiet)
        notify.send("El Hub ha hecho su copia", "31 apps", app="hub", group="operations", dedupe_key="operations:backup", now=self.at(.5), **quiet)
        if self.away != "lunch":
            notify.send("Rosa Prieto: ¿me mandas la lectura del contador?", "La necesita para el alta de la luz de la calle Olmo", app="people", group="reminder", dedupe_key="reply:rosa", now=self.at(.6), action="Responder", **quiet)
            events.emit("materials.failed", {"id": "x", "title": "nada", "state": "failed", "error": "x"}, ts=self.at(.4))
            self._night(self.at(.75))
        if self.away == "two_weeks":
            notify.send("Cambia el vuelo a Lisboa: sale a las 11:40", "Antes salía a las 9:15. El de vuelta no cambia.", app="magellan", group="info_change", dedupe_key="flight:LIS", now=self.at(.35), **quiet)
            notify.send("Repuesto: objetivo de 35 mm", "Quedan 2 unidades", app="tantalus", group="restock", dedupe_key="restock:35", now=self.at(.15), expires=self.at(.2), **quiet)
            for n, share in enumerate((.1, .3, .5, .7)):
                notify.send(f"Entregado: paquete {n + 1}", "En el buzón", app="phileas", group="parcel", dedupe_key=f"parcel:{n + 10}:delivered", now=self.at(share), **quiet)
            events.emit("agent.write", {"journal_id": "J2", "tool": "document_file", "ok": True, "agent": "faustus", "session": "papeles", "reason": "archivar el empadronamiento con el contrato", "undoable": True,
                                        "objects": ["document:n3", "document:k1"]}, source="kafka", ts=self.at(.62))
        facet.seed()

    def _today(self, hour: int) -> float:
        when = datetime.fromtimestamp(self.now).replace(hour=hour, minute=0, second=0, microsecond=0)
        return (when if when.timestamp() > self.now + 600 else when + timedelta(days=1)).timestamp()

    @staticmethod
    def _clock(store: Proposals, pid: str, ts: float) -> None:
        store.db.execute("UPDATE proposals SET created_ts=?, updated_ts=?, ready_ts=? WHERE id=?", (ts, ts, ts, pid))

    def _night(self, ts: float) -> None:
        piece = {"id": "p_3f0c1a9b7e21", "night": datetime.fromtimestamp(ts).strftime("%Y-%m-%d"), "state": "ready", "older": True, "title": "Marea baja", "summary": "La escena del embarcadero, terminada en 640 palabras.",
                 "kind": "document", "thing": {"title": "Marea baja", "source": "app", "app": "writer", "app_name": "Writer", "uri": "hoard://writer/chapter/c4"},
                 "changes_text": {"es": "escribe el final", "en": "writes the end"}, "changes": [{"n": 1, "kind": "added", "where": "Final", "words": 640, "why": "estaba a medias"}],
                 "preview": {"text": TEXTS["c4"], "truncated": False, "format": "markdown"}, "finished": ts, "created": ts - 900, "due": None, "actions": ["keep", "discard", "continue"]}
        path = Path(self.hub.config.data_dir) / "night.json"
        path.write_text(json.dumps({"seen": ts, "night": {"ok": True, "night": piece["night"], "state": "done", "enabled": True, "pieces": [piece], "questions": [], "not_delivered": [], "suggestion": None}}), encoding="utf-8")

    def come_back(self) -> dict[str, Any]:
        """She sits down again: the Hub notices and says what there is."""
        facet = self.hub.facet("coming_back")
        facet.present(self.now)
        return facet.since.view(fresh=True)

    def close(self) -> None:
        for app in self.apps.values():
            app.stop()
        self.hub.close()


def main() -> None:
    from hoard_link.hub.server import make_server
    from hoard_link.hub.ui_session import launch_url
    p = argparse.ArgumentParser()
    p.add_argument("--away", choices=list(AWAY), default="weekend")
    p.add_argument("--port", type=int, default=27300)
    p.add_argument("--data", required=True)
    a = p.parse_args()
    life = Life(Path(a.data), a.away, port=a.port)
    server = make_server(life.hub, port=a.port)
    for f in life.hub.facets:
        if f.id in ("materials", "desk", "coming_back"):
            f.start()
    life.come_back()
    print(launch_url(life.hub.config.url + "/", life.hub.config.data_dir), flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()

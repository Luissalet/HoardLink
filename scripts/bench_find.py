"""Does the family's search find things? 100 questions with a known answer, asked to an invented family.

    python scripts/bench_find.py                                # 118 things written by hand among 13,000 everyday ones
    python scripts/bench_find.py --articles articles.jsonl --size 50000
    python scripts/bench_find.py --before                       # the same, asked to the list of things (GET /api/things?q=)
    python scripts/bench_find.py --set tuning --fails           # the questions used to adjust the weights, and what went wrong

``bench_find/things.txt`` are the things (key|app/kind|type|title|summary|day|project|text), ``questions.txt`` the questions
and ``tuning.txt`` other questions, the ones to look at when changing something: the first are only for measuring.
The rest is made here, always the same: invoices of four years, expenses, photos, contacts, models, meetings, tasks.
``--articles`` adds bulk: a line ``["title", "text"]`` each. Today is always 21 December 2026.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
TODAY = datetime(2026, 12, 21, 18, 0, tzinfo=timezone.utc)
MONTHS = "enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre".split()
LABELS = {"writers/chapter": "Capítulo Chapter", "writers/scene": "Escena Scene", "writers/character": "Personaje Character", "writers/place": "Lugar Place", "writers/note": "Nota Note",
          "kafka/document": "Papel Document", "kafka/deadline": "Plazo Deadline", "ledger/tx": "Movimiento Transaction", "ledger/subscription": "Suscripción Subscription",
          "links/link": "Página guardada Saved page", "links/highlight": "Subrayado Highlight", "links/digest": "Resumen Digest", "vulcan/model": "Modelo 3D 3D model",
          "phidias/project": "Escultura Sculpture", "nikias/project": "Figura Figure", "cicero/deck": "Presentación Presentation", "talos/minutes": "Reunión Meeting",
          "boltagon/recording": "Audio", "daguerre/photo": "Foto Photo", "daguerre/album": "Álbum Album", "hermes/shipment": "Envío Shipment", "hermes/trip": "Viaje Trip",
          "hermes/watcher": "Vigilancia Watch", "home/item": "Objeto Item", "home/task": "Tarea Task", "home/loan": "Préstamo Loan", "cook/recipe": "Receta Recipe",
          "people/person": "Persona Person", "people/gift": "Regalo Gift", "hypatia/document": "Apuntes Notes", "hypatia/exam": "Examen Exam", "hypatia/deck": "Tarjetas Cards",
          "nightingale/dataset": "Datos Dataset", "nightingale/chart": "Gráfico Chart", "silver/battle": "Combate Battle", "gamer/game": "Juego Game", "gamer/list": "Lista List",
          "jobhunter/job": "Candidatura Application", "jobhunter/letter": "Carta Letter", "atlas/project": "Proyecto Project", "atlas/file": "Archivo File", "mercator/post": "Publicación Post",
          "mercator/website": "Web Website", "vitruvius/palette": "Paleta Palette", "vitruvius/diagram": "Diagrama Diagram", "coase/report": "Informe Report", "coase/case": "Caso Case",
          "dantzig/plan": "Plan", "maxwell/record": "Componente Component", "shannon/design": "Placa Board", "prospero/production": "Vídeo Video", "prospero/character": "Personaje Character",
          "drucker/engagement": "Encargo Engagement", "drucker/deliverable": "Entregable Deliverable", "mopple/note": "Nota Note"}


def _iso(when: datetime) -> str:
    return when.strftime("%Y-%m-%dT%H:%M:%SZ")


def written() -> list[dict]:
    out = []
    for line in (HERE / "bench_find" / "things.txt").read_text(encoding="utf-8").splitlines():
        key, place, type_, title, summary, day, project, text = line.split("|", 7)
        app, kind = place.split("/")
        out.append({"key": key, "app": app, "kind": kind, "type": type_, "title": title, "summary": summary, "updated": day + "T10:00:00Z", "project": project, "text": text})
    return out


def everyday(rng: random.Random) -> list[dict]:
    out: list[dict] = []

    def add(place: str, type_: str, title: str, summary: str, when: datetime, text: str = "", project: str = "") -> None:
        app, kind = place.split("/")
        out.append({"key": f"x{len(out)}", "app": app, "kind": kind, "type": type_, "title": title, "summary": summary, "updated": _iso(when), "project": project, "text": text})

    def day(first: int = 2023) -> datetime:
        start = datetime(first, 1, 2, tzinfo=timezone.utc)
        return start + timedelta(days=rng.randrange((TODAY - start).days - 30), hours=rng.randrange(24), minutes=rng.randrange(60))

    def euros(value: float) -> str:
        return f"{value:.2f}".replace(".", ",")
    for year in (2023, 2024, 2025, 2026):
        for month in range(12):
            when = datetime(year, month + 1, 28, 9, tzinfo=timezone.utc) + timedelta(days=7)
            if when > datetime(2026, 10, 30, tzinfo=timezone.utc):
                break
            for what, base in (("de la luz", 60), ("del agua", 25), ("del gas", 45), ("de internet", 38), ("del móvil", 19)):
                paid = euros(base + rng.random() * 30)
                add("kafka/document", "document", f"Factura {what} {MONTHS[month]}", f"{paid} €, pagada", when, f"Periodo de facturación de {MONTHS[month]} de {year}. Total {paid} euros. Domiciliación bancaria.", "Casa")
    shops = ("Supermercado Alameda|Gasolinera Norte|Bar La Esquina|Farmacia Central|Panadería Rueda|Ferretería Luján|Librería Zafra|Frutería Pepi|Cine Astoria|Parking Centro|Tintorería Sol|Peluquería Uno|"
             "Papelería Arco|Taxi|Metro recarga|Pizzería Da Nino|Kebab Estambul|Floristería Lis|Óptica Real|Zapatería Paso").split("|")
    for _ in range(4200):
        add("ledger/tx", "expense", rng.choice(shops), f"-{euros(2 + rng.expovariate(1 / 25))} €", day(), rng.choice(["Pago con tarjeta", "Pago en efectivo", "Compra semanal", "Pago con el móvil"]))
    who = ("Un gato|Dos niños|Un grupo de amigos|Una bicicleta|Un coche rojo|La plaza vacía|Un plato de pasta|Una taza de café|Un árbol torcido|Una calle mojada|El salón a medio pintar|Un cartel de obra|Una estantería|"
           "El perro del vecino|Una mesa con papeles").split("|")
    where = "en la ventana|junto al río|en el parque|de noche|con lluvia|al mediodía|en la terraza|delante de una iglesia|en el garaje|con luz de lámpara|en el mercado|desde arriba".split("|")
    for i in range(4300):
        add("daguerre/photo", "image", f"IMG_{10000 + i}", f"{rng.choice(who)} {rng.choice(where)}", day())
    first = "Ana Luis Carmen Pedro Nuria Raúl Elisa Hugo Irene Pablo Sonia Óscar Teresa Iván Clara Mario Rocío Andrés Eva Gonzalo Silvia Bruno Olga Víctor Pilar".split()
    last = "García López Martín Vidal Romero Navas Gil Serrano Molina Ortega Rubio Marín Iglesias Nieto Cano Prieto Vega Lozano Rojas Pardo".split()
    jobs = "Compañero de trabajo|Vecina del tercero|Primo|Dentista|Fontanero|Profesora|Cliente|Amiga de la facultad|Electricista|Contable|Entrenador|Tía".split("|")
    for _ in range(240):
        add("people/person", "contact", f"{rng.choice(first)} {rng.choice(last)} {rng.choice(last)}", rng.choice(jobs), day(),
            rng.choice(["Prefiere que le escriban.", "Vive en Zaragoza.", "Tiene dos hijos.", "Le gusta el cine.", "Habla francés."]))
    parts = ("Soporte de móvil|Bandeja de tornillos|Caja con tapa|Separador de cajones|Llavero|Portavelas|Clip para cables|Pie de lámpara|Engranaje|Tapón de tubo|Bisagra|Colgador de llaves|Figura de lechuza|Peana|"
             "Funda de pilas|Regla plegable").split("|")
    for _ in range(420):
        add("vulcan/model", "mesh", f"{rng.choice(parts)} v{rng.randrange(1, 6)}", f"{rng.randrange(4, 180)} g, {rng.choice(['PLA', 'PETG', 'ABS', 'TPU'])}", day(2024))
    for dish in ("Tortilla de patatas|Gazpacho|Croquetas de jamón|Pisto|Arroz al horno|Pollo al limón|Ensalada de pasta|Crema de calabaza|Albóndigas en salsa|Merluza en salsa verde|Empanada de atún|Hummus|Tacos de cerdo|"
                 "Risotto de setas|Flan de huevo|Tarta de queso|Galletas de avena|Pan de molde|Sopa de cebolla|Fabada").split("|"):
        add("cook/recipe", "recipe", dish, f"{rng.randrange(2, 7)} raciones, {rng.randrange(15, 90)} min", day(2024), "Ingredientes y pasos anotados a mano. Probar de sal al final.")
    topics = "presupuesto trimestral|planificación de sprint|revisión de incidencias|formación interna|vacaciones del equipo|migración de la base de datos|seguimiento comercial|retrospectiva".split("|")
    for _ in range(320):
        add("talos/minutes", "text", f"Reunión: {rng.choice(topics)}", f"{rng.randrange(12, 80)} min, {rng.randrange(1, 7)} acuerdos", day(2025),
            f"Se repasa {rng.choice(topics)}. {rng.choice(first)} prepara el documento y {rng.choice(first)} lo revisa antes del lunes. Se acuerda volver a hablar en dos semanas.")
    chores = ("Comprar bombillas|Llamar al fontanero|Regar las plantas|Cambiar las sábanas|Renovar el DNI|Llevar el abrigo a la tintorería|Hacer copia de seguridad|Limpiar el horno|Pedir cita en el médico|"
              "Devolver el paquete|Ordenar el trastero|Pagar el parking").split("|")
    for _ in range(500):
        add("home/task", "task", rng.choice(chores), rng.choice(["Hecho", "Pendiente", "Cada mes"]), day(2024))
    return out


def articles(rng: random.Random, path: str, count: int, length: int) -> list[dict]:
    homes = [("links", "link", "page")] * 3 + [("mopple", "note", "text"), ("hypatia", "document", "document"), ("atlas", "file", "document"), ("darwin", "document", "document"), ("borges", "document", "document")]
    out = []
    with open(path, encoding="utf-8") as fh:
        for i, line in enumerate(fh):
            if len(out) >= count:
                break
            title, text = json.loads(line)
            app, kind, type_ = homes[rng.randrange(len(homes))]
            when = TODAY - timedelta(days=rng.randrange(1, 1000), minutes=rng.randrange(1440))
            out.append({"key": f"a{i}", "app": app, "kind": kind, "type": type_, "title": title, "summary": f"{len(text.split())} palabras" if app == "links" else "", "updated": _iso(when), "project": "",
                        "text": text[:length]})
    return out


def family(size: int = 0, path: str = "", length: int = 2600) -> list[dict]:
    rng = random.Random(21)
    rows = written() + everyday(rng)
    if path and size > len(rows):
        rows += articles(rng, path, size - len(rows), length)
    elif size:
        rows = rows[:max(size, 118)]
    for r in rows:
        r.update(uri=f"hoard://{r['app']}/{r['kind']}/{r['key']}", revision="r-" + r["key"], extra=LABELS.get(f"{r['app']}/{r['kind']}", ""), created="")
    return rows


def questions(name: str) -> list[tuple[str, set[str]]]:
    lines = (HERE / "bench_find" / f"{name}.txt").read_text(encoding="utf-8").splitlines()
    return [(q, set(keys.split(","))) for q, keys in (line.split("|") for line in lines if line.strip())]


def kinds() -> dict:
    out: dict = {}
    for place, label in LABELS.items():
        if len(label.split()) <= 2:
            for word in label.lower().split():
                for form in (word, word + "s", word + "es"):
                    out.setdefault(form, {})[tuple(place.split("/"))] = ""
    return out


class After:
    """The index of ``GET /api/find``."""

    def __init__(self, args: argparse.Namespace, rows: list[dict]):
        from hoard_link import encoder
        from hoard_link.hub import find_index, find_words
        from hoard_link.text import fold
        self.fw, self.model = find_words, None if args.no_meaning else encoder.load()
        if self.model is None and not args.no_meaning:
            print("without the encoder (python -m hoard_link.encoder install): words only")
        folder = Path(args.data or tempfile.gettempdir())
        path = folder / f"bench-find-{len(rows)}-{args.length}.db"
        if args.fresh:
            for tail in ("", "-wal", "-shm"):
                Path(str(path) + tail).unlink(missing_ok=True)
        self.index = find_index.FindIndex(str(path))
        if not self.index.counts()["things"]:
            started = time.perf_counter()
            self.index.put(rows[::-1])
            for r in rows:
                self.index.read(r["uri"], r["revision"], r["text"])
            print(f"words: {time.perf_counter() - started:.0f} s, {self.index.counts()}", flush=True)
        if self.model is not None:
            self.index.use_model(self.model.id)                          # first: a run cut short goes on where it was
            started, done = time.perf_counter(), 0
            while some := self.index.bare(256):
                self.index.set_vectors(some, self.model.encode([t for _, _, t in some], threads=args.threads))
                done += len(some)
                if done % 5120 == 0:
                    print(f"  {done} passages, {done / (time.perf_counter() - started):.0f} a second", flush=True)
            started = time.perf_counter()
            held = self.index.warm()
            print(f"meaning: {held} passages in memory in {time.perf_counter() - started:.2f} s; file of {os.path.getsize(path) >> 20} MB", flush=True)
        self.apps = {r["app"]: [r["app"]] for r in rows}
        self.kinds = {fold(w): v for w, v in kinds().items()}
        self.people = self.index.people()

    def ask(self, q: str) -> list[dict]:
        self.asked = self.fw.read(q, TODAY.date(), apps=self.apps, kinds=self.kinds)
        vector = self.model.encode([self.asked.meaning], kind="query")[0] if self.model is not None else None
        return self.index.search(self.asked, vector, limit=10, today=TODAY.date(), people=self.people)["hits"]


class Before:
    """``GET /api/things?q=``: every word in the title, the summary or the project, newest first."""

    def __init__(self, args: argparse.Namespace, rows: list[dict]):
        from types import SimpleNamespace
        from hoard_link.hub.materials import MaterialsFacet
        apps = [SimpleNamespace(id=a, name=a, family={"materials": {"things": []}}) for a in sorted({r["app"] for r in rows})]
        hub = SimpleNamespace(config=SimpleNamespace(data_dir=tempfile.mkdtemp(prefix="bench-find-")), apps=apps, get=lambda _a: None, guest=lambda _a: None, events=SimpleNamespace(emit=lambda *_a, **_k: None))
        self.facet = MaterialsFacet(hub)
        by_app: dict[str, list[dict]] = {}
        for r in rows:
            by_app.setdefault(r["app"], []).append({**r, "project": {"title": r["project"]} if r["project"] else None})
        for app, some in by_app.items():
            self.facet._keep(app, some)

    def ask(self, q: str) -> list[dict]:
        return self.facet.things(q=q, limit=10)["things"]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--size", type=int, default=0)
    parser.add_argument("--articles", default="")
    parser.add_argument("--length", type=int, default=2600, help="characters kept of each article")
    parser.add_argument("--set", default="tuning,questions")
    parser.add_argument("--data", default="", help="folder of the index (the temporary one); it is used again if it is there")
    parser.add_argument("--threads", type=int, default=1)
    for flag in ("before", "fresh", "fails", "no-meaning", "json"):
        parser.add_argument("--" + flag, action="store_true")
    args = parser.parse_args()
    rows = family(args.size, args.articles, args.length)
    key = {r["uri"]: r["key"] for r in rows}
    asker = (Before if args.before else After)(args, rows)
    for name in args.set.split(","):
        places, times, wrong = [], [], []
        asker.ask("prueba")
        for q, good in questions(name):
            started = time.perf_counter()
            hits = asker.ask(q)
            times.append((time.perf_counter() - started) * 1000)
            place = next((i + 1 for i, h in enumerate(hits) if key[h["uri"]] in good), 0)
            places.append(place)
            if place != 1:
                wrong.append((q, good, place, hits))
        total, times = len(places), sorted(times)
        among = lambda n: round(100 * sum(0 < p <= n for p in places) / total)  # noqa: E731
        told = {"set": name, "things": len(rows), "first": among(1), "among_3": among(3), "among_10": among(10), "mrr": round(sum(1 / p for p in places if p) / total, 3),
                "ms_middle": round(times[total // 2], 1), "ms_95": round(times[int(total * 0.95)], 1), "ms_worst": round(times[-1], 1)}
        print(json.dumps(told) if args.json else f"{name}: {told['first']} % first, {told['among_3']} % among 3, {told['among_10']} % among 10 (mrr {told['mrr']}); "
              f"{told['ms_middle']} ms, 95 % under {told['ms_95']}, worst {told['ms_worst']}; {len(rows)} things", flush=True)
        for q, good, place, hits in wrong if args.fails else ():
            print(f"  {place or '-':>2} «{q}» wants {'/'.join(sorted(good))}")
            for i, h in enumerate(hits):
                if i < 3 or key[h["uri"]] in good:
                    print(f"       {key[h['uri']]:>5} {h['title'][:44]:44} {h.get('summary', '')[:34]:34} {h.get('score', '')} {h.get('words', '')} {h.get('meaning', '')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

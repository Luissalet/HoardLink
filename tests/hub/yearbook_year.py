"""An invented year, as nine apps would tell it (``fam_milestones`` rows), and an almost empty one."""

from __future__ import annotations

from typing import Any

from hoard_link import fam_milestones as ms

NOVEL = "La casa de los relojes parados"
OPENING_1 = "Era una noche oscura y todos los relojes de la casa se habían parado a la vez, como si alguien les hubiera dado una orden secreta."
OPENING_2 = "Mi abuelo daba cuerda a once relojes cada domingo. El primero que se saltó fue el de la cocina."


def writer() -> list[dict[str, Any]]:
    book = ("book", "casa")
    months = {"2025-10": 2100, "2025-11": 5400, "2025-12": 3900, "2026-01": 6240, "2026-02": 9810, "2026-03": 21450, "2026-04": 12300, "2026-05": 4120, "2026-06": 610, "2026-11": 3940, "2026-12": 5200}
    chapters = [("3", "El reloj de la cocina", "2026-01-25", 3, None), ("4", "Once llaves", "2026-02-15", 3, None),
                ("5", "La cuerda del domingo", "2026-02-27", 3, "Dar cuerda no es poner en hora. Eso lo aprendí tarde, con la llave ya en el bolsillo de otro."),
                ("6", "El desván", "2026-03-08", 4, "En el desván los relojes no estaban parados. Estaban esperando a que alguien subiera a preguntarles la hora."),
                ("7", "La relojera de la calle Mayor", "2026-03-17", 4, None), ("8", "Las tres y diez", "2026-03-29", 4, None),
                ("9", "Mareas", "2026-04-20", 3, None), ("10", "El péndulo", "2026-05-09", 3, None), ("11", "Nueve campanadas", "2026-12-13", 4, "Volvió a sonar la novena, y esta vez la contó en voz alta.")]
    rows = [ms.thread(*book, NOVEL, unit="words", months=months, started="2025-10-05", last="2026-12-20", total=75070, where=("capítulo 12 de 22", "chapter 12 of 22"),
                      first=ms.version("2025-10-05", text=OPENING_1), latest=ms.version("2026-12-18", text=OPENING_2), type="document"),
            ms.milestone("made", "character", "berta", "Berta, la relojera", at="2026-03-02", of=book, type="character", rank=3)]
    rows += [ms.milestone("finished", "chapter", i, t, at=d, rank=k, quote=q, of=book, type="text", note=(f"Capítulo {i}", f"Chapter {i}")) for i, t, d, k, q in chapters]
    rows.append(ms.milestone("finished", "story", "faro", "El farero que coleccionaba silencios", at="2026-08-23", rank=4, type="text", note=("Un cuento de nueve páginas", "A nine-page story"),
                             quote="A las siete encendía el faro y a las siete y uno ya no se oía nada."))
    return rows


def vulcan() -> list[dict[str, Any]]:
    prints = [("cubo", "Cubo de calibración", "2026-06-06", 5, True, None), ("tijeras", "Funda para las tijeras de podar", "2026-06-13", 3, False, ("A la tercera", "On the third try")),
              ("maceta", "Maceta con desagüe", "2026-06-20", 2, False, None), ("sensor1", "Carcasa del sensor de lluvia", "2026-07-04", 3, False, None),
              ("faro", "Faro para la estantería", "2026-07-18", 4, False, ("Once horas y media", "Eleven and a half hours")), ("gancho", "Gancho para la bici", "2026-07-22", 2, False, None),
              ("estacion", "Mástil de la estación meteorológica", "2026-08-08", 4, False, None), ("pajaro", "Comedero para gorriones", "2026-08-29", 3, False, None),
              ("tapa", "Tapa del bote de café", "2026-09-12", 2, False, None), ("reloj", "Engranajes de un reloj de péndulo", "2026-10-10", 4, False, ("Catorce piezas", "Fourteen parts")),
              ("belen", "Figuras del belén", "2026-12-05", 4, False, ("Siete figuras", "Seven figures"))]
    rows = [ms.milestone("made", "print", i, t, at=d, rank=r, first=f, note=n, type="mesh") for i, t, d, r, f, n in prints]
    rows.append(ms.thread("model", "sensor", "Carcasa del sensor de lluvia", unit="versions", months={"2026-07": 5, "2026-08": 2}, started="2026-07-02", last="2026-08-02", ended="2026-08-02",
                          state="finished", first=ms.version("2026-07-02", picture="sensor-v1.jpg"), latest=ms.version("2026-08-02", picture="sensor-v7.jpg"), type="mesh"))
    return rows


def cook() -> list[dict[str, Any]]:
    recipes = [("pan", "Pan de masa madre", "2026-01-11", 4, True, ("Salió plano", "It came out flat")), ("cocido", "Cocido de los domingos", "2026-01-18", 2, False, None),
               ("torrijas", "Torrijas", "2026-03-29", 3, False, None), ("bacalao", "Bacalao dorado como en Lisboa", "2026-04-19", 4, False, None), ("gazpacho", "Gazpacho", "2026-07-05", 2, False, None),
               ("pan2", "Pan de centeno", "2026-10-04", 3, False, ("Con greña, por fin", "With an ear, at last")), ("calabaza", "Crema de calabaza asada", "2026-10-18", 2, False, None),
               ("roscon", "Roscón de prueba", "2026-12-19", 3, False, None)]
    august = [("a1", "Sardinas a la brasa"), ("a2", "Salmorejo"), ("a3", "Tortilla de patata y cebolla"), ("a4", "Pimientos asados"), ("a5", "Higos con queso"), ("a6", "Arroz a banda"),
              ("a7", "Ensalada de tomate y albahaca")]
    rows = [ms.milestone("made", "recipe", i, t, at=d, rank=r, first=f, note=n, type="recipe") for i, t, d, r, f, n in recipes]
    return rows + [ms.milestone("made", "recipe", i, t, at=f"2026-08-{3 + 3 * n:02d}", rank=2, type="recipe") for n, (i, t) in enumerate(august)]


def gamer() -> list[dict[str, Any]]:
    return [
        ms.thread("show", "marea", "El archivo de la marea", unit="hours", months={"2026-01": 14, "2026-02": 21, "2026-03": 3}, started="2026-01-03", last="2026-03-01", ended="2026-03-01", state="finished", total=38, type="game"),
        ms.thread("show", "norte", "Norte magnético", unit="hours", months={"2026-05": 9, "2026-06": 4}, started="2026-05-02", last="2026-06-08", state="open", total=13, where=("segundo acto", "second act"), type="game"),
        ms.thread("show", "trenes", "Trenes de noche", unit="hours", months={"2026-09": 26, "2026-10": 31, "2026-11": 12}, started="2026-09-05", last="2026-11-15", ended="2026-11-15", state="finished", total=69, type="game"),
        ms.milestone("finished", "show", "marea", "El archivo de la marea", at="2026-03-01", rank=4, note=("38 horas", "38 hours"), type="game", of=("show", "marea")),
        ms.milestone("finished", "show", "trenes", "Trenes de noche", at="2026-11-15", rank=5, note=("69 horas", "69 hours"), type="game", of=("show", "trenes")),
        ms.milestone("arrived", "show", "bosque", "Bosque en miniatura", at="2026-12-08", rank=2, type="game"),
    ]


def links() -> list[dict[str, Any]]:
    read = [("l1", "Cómo se repara un reloj de péndulo", "2026-01-14", 3), ("l2", "Dónde comer en Lisboa sin hacer cola", "2026-02-22", 3), ("l3", "El tranvía 28 cumple un siglo", "2026-03-11", 2),
            ("l4", "Una estación meteorológica con tres sensores", "2026-05-17", 4), ("l5", "Por qué se despega la primera capa", "2026-06-07", 3), ("l6", "Fotografiar la Vía Láctea sin telescopio", "2026-08-02", 3),
            ("l7", "Historia de los faros del Cantábrico", "2026-08-16", 3), ("l8", "Qué oye un gorrión", "2026-09-20", 2), ("l9", "Los trenes nocturnos vuelven a Europa", "2026-10-25", 3), ("l10", "Greña, alveolo y paciencia", "2026-09-27", 3)]
    return [ms.milestone("read", "link", i, t, at=d, rank=r, type="page") for i, t, d, r in read]


def hermes() -> list[dict[str, Any]]:
    return [ms.milestone("went", "trip", "lisboa", "Lisboa", at="2026-04-03", until="2026-04-08", rank=5, type="place"),
            ms.milestone("went", "trip", "asturias", "Faros de Asturias", at="2026-08-14", until="2026-08-21", rank=5, type="place"),
            ms.milestone("made", "mail", "m1", "Reserva confirmada", at="2026-03-02", about="mail", type="text")]


def hypatia() -> list[dict[str, Any]]:
    return [ms.thread("subject", "portugues", "Portugués", unit="exercises", months={"2026-01": 120, "2026-02": 160, "2026-03": 210, "2026-04": 40, "2026-09": 90, "2026-10": 130}, started="2026-01-08", last="2026-10-30",
                      state="open", where=("nivel A2", "level A2"), type="card"),
            ms.milestone("learned", "exam", "a1", "Portugués A1", at="2026-03-26", rank=4, type="card", note=("Con un 8,7", "With 8.7 out of 10"), of=("subject", "portugues"))]


def daguerre() -> list[dict[str, Any]]:
    shots = [("p1", "Tranvía en Graça", "2026-04-04", 4), ("p2", "Azulejos del mercado", "2026-04-05", 3), ("p3", "El Tajo desde Lisboa", "2026-04-07", 4), ("p4", "Niebla en Peñas", "2026-08-15", 4),
             ("p5", "Faro de Cabo Vidio", "2026-08-17", 5), ("p6", "Vía Láctea sobre el prado", "2026-08-19", 4), ("p7", "La primera nevada", "2026-12-14", 4), ("p8", "Hojas en el patio", "2026-10-31", 3)]
    return [ms.milestone("made", "photo", i, t, at=d, rank=r, type="image") for i, t, d, r in shots]


def repos() -> list[dict[str, Any]]:
    return [ms.thread("repo", "estacion", "Veleta", unit="commits", months={"2026-05": 14, "2026-06": 38, "2026-07": 61, "2026-08": 22, "2026-09": 9}, started="2026-05-23", last="2026-09-27", type="code"),
            ms.milestone("published", "repo", "estacion", "Veleta", at="2026-08-30", rank=4, note=("Versión 1.0", "Version 1.0"), type="code", of=("repo", "estacion"))]


def ledger() -> list[dict[str, Any]]:
    return [ms.milestone("made", "expense", "e1", "Impresora 3D", at="2026-06-03", about="money", type="expense")]


APPS = {"writer": ("Writer", writer), "vulcan": ("Vulcan", vulcan), "cookhoard": ("Cook", cook), "gamerhoard": ("GamerHoard", gamer), "links": ("Links", links), "hermes": ("Hermes", hermes),
        "hypatia": ("Hypatia", hypatia), "daguerre": ("Daguerre", daguerre), "repos": ("Código", repos), "ledger": ("Ledger", ledger)}
EDGES = [["hoard://links/link/l4", "hoard://repos/repo/estacion", "source"], ["hoard://repos/repo/estacion", "hoard://vulcan/print/sensor1", "made"],
         ["hoard://vulcan/print/sensor1", "hoard://vulcan/print/estacion", "made"]]


def empty() -> list[dict[str, Any]]:
    return [ms.milestone("made", "recipe", "x", "Lentejas", at="2026-02-10", rank=2, type="recipe"), ms.milestone("read", "link", "y", "El sueño de los peces", at="2026-02-12", rank=2, type="page"),
            ms.milestone("made", "photo", "z", "La playa en septiembre", at="2026-09-03", rank=3, type="image")]


def raw(apps: dict[str, Any] = APPS, *, first: str = "2026-01-01", last: str = "2026-12-31", kind: str = "year", about: tuple[str, ...] = (), edges: Any = None, pictures: Any = None) -> dict[str, Any]:
    """The same rows as the gatherer leaves them, without a Hub."""
    import asyncio
    threads, marks = [], []
    for app, (_name, fn) in apps.items():
        _status, body = asyncio.run(ms.Provider(app, lambda q, fn=fn: fn(), manifest="none").answer({"from": first, "to": last, "about": ",".join(about)}))
        threads += [{**t, "app": app} for t in body["threads"]]
        marks += [{**m, "app": app} for m in body["milestones"]]
    label = {"year": {"es": first[:4], "en": first[:4]}}.get(kind)
    return {"v": 1, "made": last, "about": list(about), "range": {"from": first, "to": last, "kind": kind, **({"label": label} if label else {})}, "apps": {a: {"name": n} for a, (n, _f) in apps.items()},
            "threads": threads, "milestones": marks, "edges": EDGES if edges is None else edges, "pictures": pictures or {}}

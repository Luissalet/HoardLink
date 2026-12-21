"""Made-up histories of proposals with preferences hidden in them, to see whether the Hub finds them and invents none.

An agent edits chapters, decks, expenses, recipes, papers and pages; a person keeps or discards each change. What the person
likes is written here as rules over *what the agent did* (not over the traits the Hub reads), and followed nine times out of
ten. Everything else is decided by how good each app's proposals usually are and how good that one was.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

DAY = 86400.0

SENTENCES = """La casa olía a humedad y a pan viejo.|Marta cerró la puerta del desván y bajó despacio, contando los peldaños.|El tren llegó a Burgos con dos horas de retraso.
Nadie quiso hablar del incendio durante la cena.|Su padre guardaba las llaves en una lata de galletas, detrás de la harina.|El perro ladró una vez y volvió a dormirse.
La carta seguía sobre la mesa, sin abrir, con el sello torcido.|Julián encendió la radio y dejó que hablaran otros.|A mediodía el patio era un horno y las sábanas colgaban quietas.
El médico miró la radiografía, asintió y pidió otra silla.|Había perdido el paraguas en algún andén.|Los niños salieron corriendo hacia el río, y la abuela los siguió con el bastón en alto.
Compraron dos billetes para el sábado.|La lluvia borró las marcas de tiza del suelo.|En la fotografía aparecían cuatro hombres delante de un camión, y ninguno sonreía.
El reloj de la estación marcaba las siete, aunque ya era de noche.|Elvira firmó sin leer la última página.|Volvieron por la carretera vieja, entre viñas y postes caídos.
El ascensor olía a tabaco.|Nunca supo quién había pagado la cuenta del hotel.|La vecina de arriba arrastraba muebles cada madrugada, y él los contaba.
Tomás dejó el sombrero sobre la cama y se sentó a esperar.|El barco tardó tres días en cruzar el estrecho.|Las campanas empezaron a sonar antes de tiempo.""".replace("\n", "|").split("|")
ADVERBS = "lentamente rápidamente suavemente tristemente claramente profundamente inevitablemente silenciosamente extrañamente finalmente ligeramente amargamente".split()
ADJECTIVES = "hermoso terrible viejo oscuro inmenso frágil amarillo helado".split()
SIMILES = ["como un animal herido", "como si nada importara", "como una sombra", "como un reloj roto", "como quien pide perdón", "como una promesa"]
FILLERS = ["Además", "En definitiva", "Por otro lado", "Asimismo", "En este sentido"]
SYNONYMS = {"casa": "vivienda", "miró": "observó", "olía": "apestaba", "guardaba": "escondía", "llegó": "arribó", "dejó": "abandonó", "cerró": "atrancó",
            "quiso": "deseó", "firmó": "rubricó", "Compraron": "Adquirieron", "perdido": "extraviado", "encendió": "prendió", "siguió": "persiguió", "tardó": "demoró"}
TOPICS = ["ventas", "plazos", "costes", "equipo", "riesgos", "clientes", "márgenes", "pedidos", "almacén", "contratos", "calidad", "visitas"]
CATEGORIES = ["Ocio", "Hogar", "Transporte", "Comida", "Salud", "Otros"]


@dataclass
class Edit:
    """One change of the made-up agent: the change itself and what it did to get there."""

    app: str
    kind: str
    thing: str
    change: dict[str, Any]
    did: set[str]
    proposal: str = ""
    ts: float = 0.0
    kept: bool = False
    corrected: Any = None
    status: str = ""


# ---------------------------------------------------------------------------------------------------------------------
# the agent
# ---------------------------------------------------------------------------------------------------------------------

def _prose(rng: random.Random) -> tuple[str, str, set[str]]:
    before = rng.choice(SENTENCES)
    did: set[str] = set()
    text = before[:-1]
    options = ["adverb", "simile", "short", "synonym", "filler", "exclam", "dots", "split", "rewrite", "adjective", "spelling", "dash", "talk", "extend"]
    weights = [24, 9, 13, 14, 7, 4, 6, 6, 8, 10, 7, 5, 5, 8]
    for op in rng.choices(options, weights, k=rng.choice([1, 1, 1, 2])):
        words = text.split()
        if op == "adverb":
            at = rng.randrange(2, len(words) + 1)
            words.insert(at, rng.choice(ADVERBS))
            text = " ".join(words)
        elif op == "simile":
            text += ", " + rng.choice(SIMILES)
        elif op == "short":
            if len(words) < 9:
                continue
            text = (text.split(",")[0] if "," in text and len(text.split(",")[0].split()) > 3 else " ".join(words[:max(4, len(words) * 6 // 10)])).rstrip(",")
        elif op == "synonym":
            hits = [w for w in words if w in SYNONYMS]
            if not hits:
                continue
            word = rng.choice(hits)
            text = text.replace(word, SYNONYMS[word], 1)
        elif op == "filler":
            text = rng.choice(FILLERS) + ", " + text[0].lower() + text[1:]
        elif op == "exclam":
            text = "¡" + text + "!"
        elif op == "dots":
            text += ".."
        elif op == "split":
            if ", y " not in text and " y " not in text:
                continue
            left, right = text.split(", y " if ", y " in text else " y ", 1)
            text = left + ". " + right[0].upper() + right[1:]
        elif op == "rewrite":
            text = rng.choice([s for s in SENTENCES if s != before])[:-1]
        elif op == "adjective":
            at = rng.randrange(2, len(words) + 1)
            words.insert(at, rng.choice(ADJECTIVES))
            text = " ".join(words)
        elif op == "spelling":
            if did:
                continue
            before = before.replace("ó", "o", 1) if "ó" in before else before.replace("í", "i", 1)
        elif op == "dash":
            words.insert(max(2, len(words) // 2), "—" + rng.choice(["o eso creía", "otra vez", "según dijo", "nadie lo discutió"]) + "—")
            text = " ".join(words)
        elif op == "talk":
            text = "—" + text
        elif op == "extend":
            text += ", " + rng.choice(["y nadie dijo nada más en toda la tarde", "con la luz de la cocina todavía encendida", "mientras fuera pasaban los camiones"])
        did.add(op)
        if op in ("rewrite", "spelling"):
            break
    after = text + ("" if text.endswith("!") else ".")
    return before, after, did


def _anchored(rng: random.Random, path: str, before: str, after: str) -> dict[str, Any]:
    return {"op": "set", "path": path, "before": before, "after": after, "reason": "", "anchor": {"quote": before, "prefix": "", "suffix": "", "start": rng.randrange(4000)}}


def writer(rng: random.Random) -> list[Edit]:
    chapter = f"c{rng.randrange(1, 25)}"
    out = []
    for _ in range(rng.choice([3, 5, 6, 8, 10, 14])):
        before, after, did = _prose(rng)
        if before != after and did:
            out.append(Edit("writer", "chapter", chapter, _anchored(rng, "text", before, after), did))
    return out


def _bullets(rng: random.Random, n: int) -> str:
    return "\n".join(f"{rng.choice(TOPICS).capitalize()} {rng.choice(['suben', 'bajan', 'siguen igual', 'mejoran', 'se retrasan'])} en {rng.choice(['enero', 'mayo', 'el norte', 'la tienda'])}" for _ in range(n))


def cicero(rng: random.Random) -> list[Edit]:
    deck, out = f"d{rng.randrange(1, 15)}", []
    for _ in range(rng.choice([3, 4, 6, 8])):
        slide = f"s{rng.randrange(1, 400)}"
        what = rng.choices(["body", "notes", "title", "insert", "delete", "order"], [40, 22, 14, 14, 6, 4])[0]
        if what == "body":
            a, b = rng.choice([1, 2, 3, 5, 6]), rng.choice([1, 1, 2, 3, 4, 5, 7])
            did = {"body", "one" if b == 1 else "many" if b >= 4 else "few"}
            out.append(Edit("cicero", "deck", deck, {"op": "set", "path": f"slides/{slide}/body", "before": _bullets(rng, a), "after": _bullets(rng, b)}, did))
        elif what == "notes":
            before, after, did = _prose(rng)
            if before != after and did:
                out.append(Edit("cicero", "deck", deck, _anchored(rng, f"slides/{slide}/notes", before, after), did | {"notes"}))
        elif what == "title":
            out.append(Edit("cicero", "deck", deck, {"op": "set", "path": f"slides/{slide}/title", "before": _bullets(rng, 1), "after": _bullets(rng, 1)}, {"title"}))
        elif what == "insert":
            n = rng.choice([1, 2, 3, 5, 7])
            out.append(Edit("cicero", "deck", deck, {"op": "insert", "path": f"slides/n{rng.randrange(900)}", "before": None,
                                                     "after": {"id": "n1", "title": _bullets(rng, 1), "body": _bullets(rng, n)}}, {"insert"}))
        elif what == "delete":
            out.append(Edit("cicero", "deck", deck, {"op": "delete", "path": f"slides/{slide}", "before": {"id": slide, "title": _bullets(rng, 1)}, "after": None}, {"delete"}))
        else:
            out.append(Edit("cicero", "deck", deck, {"op": "set", "path": f"slides/{slide}/@after", "before": "s1", "after": "s2"}, {"order"}))
    return out


def ledger(rng: random.Random) -> list[Edit]:
    out = []
    for _ in range(rng.choice([1, 1, 2, 3, 5])):
        entry = f"{rng.randrange(1, 9000)}"
        if rng.random() < 0.7:
            old, new = rng.sample(CATEGORIES, 2)
            empty = rng.random() < 0.35
            out.append(Edit("ledger", "account", "a1", {"op": "set", "path": f"entries/{entry}/category", "before": None if empty else old, "after": new},
                            {"category", "to " + new} | ({"filled"} if empty else {"replaced"})))
        else:
            old = round(rng.uniform(4, 300), 2)
            new = round(old) if rng.random() < 0.4 else round(old * rng.uniform(0.9, 1.1), 2)
            if new != old:
                out.append(Edit("ledger", "account", "a1", {"op": "set", "path": f"entries/{entry}/amount", "before": old, "after": new}, {"amount", "raise" if new > old else "lower"}))
    return out


def cook(rng: random.Random) -> list[Edit]:
    recipe, out = f"r{rng.randrange(1, 60)}", []
    for _ in range(rng.choice([1, 2, 3, 4])):
        if rng.random() < 0.6:
            old = rng.choice([5, 10, 20, 50, 100, 200, 250])
            new = max(1, round(old * rng.choice([0.4, 0.7, 0.8, 1.2, 1.5, 2.5])))
            what = rng.choice(["salt", "sugar", "oil"])
            out.append(Edit("cook", "recipe", recipe, {"op": "set", "path": f"ingredients/{what}/amount", "before": f"{old} g", "after": f"{new} g"}, {"quantity", "raise" if new > old else "lower"}))
        else:
            before, after, did = _prose(rng)
            if before != after and did:
                out.append(Edit("cook", "recipe", recipe, _anchored(rng, "notes", before, after), did | {"notes"}))
    return out


def kafka(rng: random.Random) -> list[Edit]:
    paper, out = f"{rng.randrange(1, 300)}", []
    for _ in range(rng.choice([1, 2, 2, 3])):
        what = rng.choice(["due", "tags", "title"])
        if what == "due":
            a, b = sorted(rng.sample(range(1, 28), 2))
            later = rng.random() < 0.5
            out.append(Edit("kafka", "document", paper, {"op": "set", "path": "due", "before": f"2026-11-{a if later else b:02d}", "after": f"2026-11-{b if later else a:02d}"}, {"due", "later" if later else "earlier"}))
        elif what == "tags":
            old = rng.sample(["casa", "coche", "banco", "seguro", "luz"], 2)
            more = rng.random() < 0.6
            out.append(Edit("kafka", "document", paper, {"op": "set", "path": "tags", "before": old, "after": old + [rng.choice(["urgente", "2026", "revisar"])] if more else old[:1]}, {"tags", "more" if more else "less"}))
        else:
            out.append(Edit("kafka", "document", paper, {"op": "set", "path": "title", "before": f"Factura {rng.choice(TOPICS)}", "after": f"{rng.choice(TOPICS).capitalize()} del {rng.randrange(1, 28)} de noviembre"}, {"title"}))
    return out


def vitruvius(rng: random.Random) -> list[Edit]:
    page, out = f"p{rng.randrange(1, 12)}", []
    for _ in range(rng.choice([2, 3, 5, 7])):
        r1, p1, c1 = rng.choice([4, 6, 8]), rng.choice([8, 12, 16]), rng.choice(["#3b6ea5", "#7a4b2a", "#445544"])
        r2, p2, c2, shadow, did = r1, p1, c1, "", set()
        for op in rng.choices(["round", "square", "pad", "tight", "vivid", "shadow", "text"], [5, 3, 5, 3, 4, 4, 5], k=rng.choice([1, 1, 2])):
            did.add(op)
            r2, p2 = (r1 + 8 if op == "round" else 2 if op == "square" else r2), (p1 + 12 if op == "pad" else p1 - 5 if op == "tight" else p2)
            c2 = {"#3b6ea5": "#0a7cff", "#7a4b2a": "#d65a00", "#445544": "#10b010"}[c1] if op == "vivid" else c2
            shadow = "box-shadow: 0 8px 30px #0005; " if op == "shadow" else shadow
        text = rng.choice(["Ver el pedido", "Pagar", "Salir"])
        after_text = text + " ahora" if "text" in did else text
        make = lambda r, p, c, s, t: f'<a style="border-radius: {r}px; padding: {p}px; {s}color: {c}">{t}</a>'  # noqa: E731
        out.append(Edit("vitruvius", "page", page, _anchored(rng, "html", make(r1, p1, c1, "", text), make(r2, p2, c2, shadow, after_text)), did))
    return out


AGENTS: dict[str, tuple[Callable[[random.Random], list[Edit]], int]] = {
    "writer": (writer, 30), "cicero": (cicero, 24), "ledger": (ledger, 20), "cook": (cook, 14), "kafka": (kafka, 14), "vitruvius": (vitruvius, 14)}


# ---------------------------------------------------------------------------------------------------------------------
# the person
# ---------------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Taste:
    """A hidden rule: what it applies to, what the person does then and which findings say the same."""

    name: str
    lean: str
    applies: Callable[[Edit], bool]
    says: frozenset[str]
    apps: frozenset[str] = frozenset()               # where a finding may place it; empty is anywhere
    seen: bool = True                                # False: the Hub has no trait for it, so it can only be missed


def _t(name: str, lean: str, app: str, did: str, says: str, also: str = "", seen: bool = True) -> Taste:
    apps = frozenset(app.split()) if app else frozenset()
    return Taste(name, lean, lambda e: (not apps or e.app in apps) and did in e.did and (not also or also in e.did), frozenset(says.split("|")), apps, seen)


TASTES = [
    _t("adverbios fuera en la novela", "discard", "writer", "adverb", "mente+"),
    _t("adverbios fuera en todas partes", "discard", "", "adverb", "mente+"),
    _t("comparaciones fuera en la novela", "discard", "writer", "simile", "simile+"),
    _t("frases más cortas en la novela", "keep", "writer", "short", "shorter"),
    _t("nada de conectores de relleno", "discard", "", "filler", "filler+|joins"),
    _t("no reescribir frases enteras", "discard", "writer", "rewrite", "rewrite"),
    _t("la ortografía siempre", "keep", "writer", "spelling", "spelling"),
    _t("sinónimos fuera", "discard", "writer", "synonym", "swap"),
    _t("puntos suspensivos fuera", "discard", "writer", "dots", "dots+"),
    _t("una idea por diapositiva", "keep", "cicero", "one", "lines<=1"),
    _t("no llenar diapositivas", "discard", "cicero", "many", "lines>=4|lines>=7"),
    _t("no añadir diapositivas", "discard", "cicero", "insert", "op:insert|at:slides/*"),
    _t("la categoría Otros no", "discard", "ledger", "to Otros", "sets:Otros"),
    _t("no cambiar una categoría ya puesta", "discard", "ledger", "category", "overwrites", also="replaced"),
    _t("no subir cantidades en recetas", "discard", "cook", "raise", "up"),
    _t("no retrasar plazos", "discard", "kafka", "later", "later"),
    _t("las esquinas rectas", "discard", "vitruvius", "round", "rounder"),
    _t("sin sombras", "discard", "vitruvius", "shadow", "shadow+"),
    _t("adjetivos fuera", "discard", "writer", "adjective", "word_in"),
    _t("nada de rellenar con la luz de la cocina", "discard", "writer", "extend", "—", seen=False),
]


@dataclass
class World:
    edits: list[Edit]
    tastes: list[Taste]
    now: float
    until: dict[str, float] = field(default_factory=dict)


def make_world(seed: int, *, tastes: Optional[int] = None, proposals: Optional[int] = None, days: int = 200, follows: float = 0.92,
               names: Optional[list[str]] = None, now: float = 1_798_000_000.0) -> World:
    """A history. ``tastes=0`` is a person with no particular preference (each app and each proposal has its own luck)."""
    rng = random.Random(seed)
    n = rng.randrange(60, 160) if proposals is None else proposals
    hidden = [t for t in TASTES if t.name in names] if names is not None else rng.sample(TASTES, rng.randrange(3, 7) if tastes is None else tastes)
    if {"adverbios fuera en la novela", "adverbios fuera en todas partes"} <= {t.name for t in hidden}:
        hidden = [t for t in hidden if t.name != "adverbios fuera en la novela"]
    base = {app: rng.uniform(0.45, 0.8) for app in AGENTS}
    names_, weights = list(AGENTS), [w for _f, w in AGENTS.values()]
    edits: list[Edit] = []
    for i in range(n):
        app = rng.choices(names_, weights)[0]
        ts = now - rng.uniform(0, days) * DAY
        luck = rng.gauss(0, 0.7)
        batch = AGENTS[app][0](rng)
        for e in batch:
            e.proposal, e.ts = f"p{seed}-{i}", ts
            decide(e, hidden, base[app], luck, follows, rng)
        if len(batch) > 1 and rng.random() < 0.12:                         # «keep all», «discard all»
            most = sum(e.kept for e in batch) * 2 >= len(batch)
            for e in batch:
                e.kept = most
        edits += batch
    return World(sorted(edits, key=lambda e: e.ts), hidden, now)


def decide(e: Edit, hidden: list[Taste], base: float, luck: float, follows: float, rng: random.Random) -> None:
    said = [t for t in hidden if t.applies(e)]
    if said:
        lean = "discard" if any(t.lean == "discard" for t in said) else "keep"
        e.kept = (lean == "keep") == (rng.random() < follows)
    else:
        e.kept = rng.random() < 1 / (1 + math.exp(-(math.log(base / (1 - base)) + luck)))


def matches(taste: Taste, trait: str, lean: str, scope: tuple[str, ...]) -> bool:
    """The finding says what the rule says, in its place or in a part of it."""
    return trait in taste.says and lean == taste.lean and (not taste.apps or scope[0] in taste.apps)


#: The same thing said from its other side, or of the whole field it happens in: true, but not the rule.
_NEAR = {"overwrites": {("fills", "keep"), ("at:entries/*/category", "discard"), ("at:entries/*/amount", "keep")}, "up": {("down", "keep"), ("at:ingredients/*/amount", "discard")},
         "later": {("earlier", "keep"), ("at:due", "discard")}, "lines>=4": {("lines<=1", "keep")}, "lines<=1": {("lines>=4", "discard"), ("at:slides/*/body", "keep")},
         "rounder": {("squarer", "keep")}, "shorter": {("longer", "discard")}}


def near(taste: Taste, trait: str, lean: str, scope: tuple[str, ...]) -> bool:
    if trait in taste.says and lean == taste.lean:
        return True                                                        # said of more places than the rule
    return any((trait, lean) in _NEAR.get(said, ()) for said in taste.says) and (not taste.apps or scope[0] in taste.apps)

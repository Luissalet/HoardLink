"""From what is wanted to a plan of pieces: what comes out, of what, with which app, in what order and what is left to decide.

The steps are worked out from what the apps declare (:mod:`materials_graph`), never from a list of steps: this module only
chooses, for each want of :mod:`order_words`, where it comes from (a thing in front, or another piece of the same order) and
which of the ways between the two is best, puts into each piece what goes in it (the table and the pictures of a
presentation, the look of a character in a video) and cuts a long way where something worth seeing comes out, so the person
can say «not like that» there. A new app takes part from the day it declares its materials.

A **piece** is one conversion of the Hub (:mod:`materials_run`) plus what is added to its result and, when what holds the parts
is not yet what was asked, a last step that finishes it::

    {"id": "p2", "want": 1, "name": {es, en}, "title": "…", "type": "mesh", "route": "<route id>", "from": {"piece": "p1"},
     "adds": [{"from": {"thing": "t1"}, "route": "<route id>"}], "finish": "<route id>" | None, "after": ["p1"], …}
"""

from __future__ import annotations

import heapq
import itertools
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Optional

from ..fam_materials import PIVOTS, fits, label_of, split_type
from .materials_graph import Holder, Registry, Route, Step
from .order_words import NOUNS, Noun, Reading, Want, fold

#: The argument of a tool where a person's words go, when its manifest does not say it (``"says"`` of an entry).
WORDS_ARGS = ("instructions", "instruction", "prompt", "brief", "request", "direction", "guidance", "extra_prompt", "style_prompt")
#: Of the closed vocabulary: what is worth seeing on the way, what somebody has to make, and what usually goes in what.
SEEN = frozenset({"image", "mesh", "text", "audio", "video", "deck", "document", "design", "table"})
MEDIA = frozenset({"image", "video", "audio", "mesh", "voice"})
_SEEN, _WRITTEN = frozenset({"image", "video", "mesh"}), frozenset({"text", "quote", "document", "page", "deck", "link", "recipe", "data", "table", "code"})
GOES_IN = {("image", "video"), ("audio", "video"), ("character", "video"), ("image", "product"), ("mesh", "product"), ("video", "product"), ("text", "product")}
#: What is made by looking at a picture.
LOOKS_AT = {"mesh": frozenset({"image"})}
PRINT_FORMATS = ("mesh/3mf", "mesh/stl", "mesh/step", "mesh/obj")
SECONDS = {"seconds": 6.0, "minutes": 150.0, "hours": 5400.0}
MAX_PIECES = 60
_KEEPS = re.compile(r"(?:^|\| )(guarda|anade|archiva|importa|recibe|registra|apunta|mete|pone|adjunta|lleva|trae|deja|crea una nota|"
                    r"save|keep|add|import|file|store|receive|record|attach|put|bring|create a note|creates a note)")

#: What designs or copies something has made it, however little it takes.
_DESIGNS = re.compile(r"^(disena|copia|calca|design|copies|traces)")
_LOOKS = re.compile(r"^(busca|abre|mira|comprueba|revisa|find|look|open|check|search)")


@dataclass
class Origin:
    """Something a piece can come from: a thing in front (``t0``), another piece (``p1``) or the words themselves."""
    id: str
    holder: Holder
    title: str
    row: dict[str, Any] = field(default_factory=dict)
    piece: Optional[dict[str, Any]] = None

    @property
    def base(self) -> str:
        return self.holder.base

    @property
    def ref(self) -> dict[str, str]:
        return {"words": "1"} if self.id == "words" else {"piece": self.id} if self.piece is not None else {"thing": self.id}


@dataclass
class Job:
    want: int
    spec: Want
    of: Optional[str] = None               # the thing it is for, when there is one for each
    n: int = 0                             # which of several


def words_arg(entry: dict[str, Any], properties: Iterable[str] = ()) -> Optional[str]:
    """Where the words of a person go in a tool: what the entry says, an ask with that name, or an argument of the live
    tool with it that the manifest does not already fill."""
    if isinstance(entry.get("says"), str) and entry["says"]:
        return entry["says"]
    asked = [a["arg"] for a in entry.get("asks") or [] if a["arg"].split(".")[-1] in WORDS_ARGS]
    if asked:
        return asked[0]
    filled = set(entry.get("args") or {})
    return next((name for name in WORDS_ARGS if name in set(properties) and name not in filled), None)


def _stems(text: str) -> set[str]:
    return {w[:5] for w in re.findall(r"[a-zñ]{4,}", fold(text))}


_TYPE_WORDS = {t: {s.split()[0][:5] for n in NOUNS if n.type == t for s in n.say if len(s) > 3} for t in {n.type for n in NOUNS}}


class Planner:
    def __init__(self, registry: Registry, reading: Reading, things: list[dict[str, Any]], *, status: Callable[[str], dict[str, Any]],
                 trust: Optional[Callable[[str], float]] = None, timing: Optional[Callable[[str], Optional[float]]] = None,
                 place: Optional[Callable[[str, dict[str, Any]], dict[str, str]]] = None, properties: Optional[Callable[[str, str], Iterable[str]]] = None,
                 answers: Optional[dict[str, Any]] = None, learned: Optional[dict[str, Any]] = None, memo: Optional[dict[Any, Any]] = None):
        self.reg, self.reading, self.things = registry, reading, things
        self.status, self.trust = status, trust
        self.timing = timing or (lambda step: None)
        self.place = place or (lambda app, entry: {"es": "", "en": ""})
        self.properties = properties or (lambda app, tool: ())
        self.answers, self.learned = answers or {}, learned or {}
        self.lang = reading.lang
        self.pieces: list[dict[str, Any]] = []
        self.missing: list[dict[str, Any]] = []
        self.origins: dict[str, Origin] = {}
        self.end: dict[str, Holder] = {}
        self.memo: dict[Any, Any] = {} if memo is None else memo          # the ways already worked out with this registry
        for i, row in enumerate(things):
            key = row.setdefault("id", f"t{i}")
            self.origins[key] = Origin(key, row["holder"], str(row.get("title") or ""), row)

    # -- the ways -------------------------------------------------------------------------------------------------------------
    def steps(self, held: Holder) -> list[Step]:
        """Every tool that takes ``held`` and gives something else. An app may also take in its own thing of another kind (a
        generated mesh into its library), because what follows works on its own copy."""
        key = ("steps", held.key, held.formats)
        if key not in self.memo:
            out = [s for s in self.reg.steps_from(held) if s.entry["into"] is None]
            for app, entry in self.reg.accepts if held.thing else ():
                if app != held.app or entry["into"] or entry["outside"] or (way := self.reg.enters(held, app, entry)) is None:
                    continue
                for i, give in enumerate(entry["gives"]):
                    made = self.reg._out(app, entry, give)
                    if made.key != held.key:
                        out.append(Step(app, entry["tool"], entry, way[0], i, made, way[1] + 0.05 * i))
            self.memo[key] = out
        return self.memo[key]

    def ways(self, held: Holder, to: str) -> list[Route]:
        """The ways from ``held`` to ``to`` in a few steps, cheapest first. Halfway there is a material that travels
        between apps, or a thing the same app goes on with (a character it takes in and draws)."""
        key = ("ways", held.key, held.formats, to)
        if key in self.memo:
            return self.memo[key]
        found: list[Route] = []
        asked = self.reg.reaches(held, to)
        if asked == "" and held.base == to:
            asked = next((f for f in held.formats if fits(f, to)), "")          # what is in front, as its app gives it
        if asked and held.thing:
            found.append(Route(held, [], held, asked, 0.4))
        count, popped, best = itertools.count(), {}, 1e9
        heap: list[tuple[float, int, Holder, tuple[Step, ...]]] = [(0.0, next(count), held, ())]
        while heap and len(found) < 600:
            cost, _, at, path = heapq.heappop(heap)
            if cost > best + 5.5:
                break
            there = False
            if path:
                export = self.reg.reaches(at, to)
                if export is not None:
                    found.append(Route(held, list(path), at, export, cost + (0.15 if export else 0.0)))
                    if not self.keeps(path[-1]):
                        best, there = min(best, cost), True                    # from here, only what its own app makes better of it
            if len(path) >= 5 or sum(1 for s in path if not self.keeps(s)) >= 4:
                continue
            spot = (at.key, path[-1].app if path else "")
            popped[spot] = popped.get(spot, 0) + 1
            if popped[spot] > 4:
                continue
            seen = {s.out.key for s in path} | {held.key}
            for step in self.steps(at):
                if step.out.key in seen or (path and not at.thing and step.app == path[-1].app):
                    continue
                own = path and at.thing and step.app == at.app
                if there and not (own and (step.entry["side"] == "delivers" or self._heavy(step) and step.out.base == at.base)):
                    continue
                if path and not own and (at.base not in PIVOTS or self.keeps(path[-1])):
                    continue                                                   # kept somewhere: only that app goes on with it
                if step.out.base in {s.out.base for s in path} and not own:
                    continue
                if not self._up(step.app):
                    continue
                heapq.heappush(heap, (cost + self.price(step) + (0.0 if own or not path else 0.15), next(count), step.out, (*path, step)))
        self.memo[key] = sorted(found, key=lambda r: r.cost)
        return self.memo[key]

    def _up(self, app: str) -> bool:
        key = ("up", app)
        if key not in self.memo:
            now = self.status(app)
            self.memo[key] = bool(now.get("running") or now.get("can_start"))
        return self.memo[key]

    def keeps(self, step: Step) -> bool:
        """Whether a step only puts away what it is given: an app has it in a second and says so («Guarda…», «Añade…»)."""
        if step.entry["side"] != "accepts" or self._heavy(step):
            return False
        key = ("keeps", step.id, step.takes)
        if key not in self.memo:
            told = fold(f"{step.entry['does'].get('es', '')} | {step.entry['does'].get('en', '')}")
            taken = "" if step.takes == "@" else split_type(step.takes)[0]
            self.memo[key] = bool(_KEEPS.search(told)) or (bool(taken) and (taken == step.out.base or step.out.base in MEDIA and not _DESIGNS.match(told)))
        return self.memo[key]

    def price(self, step: Step) -> float:
        key = ("price", step.id, step.takes)
        if key not in self.memo:
            self.memo[key] = Registry._cost(step, self.status, self.trust)
        return self.memo[key]

    def into(self, held: Holder, end: Holder) -> Optional[Route]:
        if not end.thing:
            return None
        key = ("into", held.key, held.formats, end.key)
        if key not in self.memo:
            steps = [Step(app, entry["tool"], entry, way[0], 0, end, way[1]) for app, entry in self.reg.accepts
                     if app == end.app and entry["into"] == end.kind and not entry["outside"] and (way := self.reg.enters(held, app, entry)) is not None]
            self.memo[key] = min((Route(held, [s], end, "", self.price(s)) for s in steps), key=lambda r: r.cost, default=None)
        return self.memo[key]

    def _own(self, held: Holder) -> list[Route]:
        """What the app of a thing makes of it by itself."""
        return [Route(held, [step], step.out, "", self.price(step)) for step in self.steps(held)
                if step.app == held.app and step.entry["side"] == "delivers"]

    @staticmethod
    def _heavy(step: Step) -> bool:
        return step.entry["time"] != "seconds" or bool(set(step.entry["needs"]) & {"model", "gpu"}) or step.entry["quality"] == "guess"

    @staticmethod
    def shows(end: Holder) -> str:
        """The material a result really is: a clip that its app keeps among its pictures is a video."""
        bases = {split_type(f)[0] for f in end.formats}
        return end.base if not bases or end.base in bases or not bases <= MEDIA else next(iter(bases)) if len(bases) == 1 else end.base

    def says(self, step: Step) -> Optional[str]:
        return words_arg(step.entry, self.properties(step.app, step.tool))

    @staticmethod
    def named(want: Want, *texts: str) -> bool:
        """Whether some words say what was asked for by one of its names."""
        return bool({s[:5] for say in want.noun.say for s in say.split() if len(s) > 3} & _stems(" ".join(texts)))

    def score(self, origin: Origin, want: Want, route: Route) -> Optional[float]:
        """What a way costs for this want, or None when it does not give what was asked."""
        to = want.to
        base = split_type(to)[0] if to.partition("/")[0] not in self.reg.names else ""
        if not route.steps:
            if origin.base == base and not want.format and self.named(want, *self.reg.end_label(origin.holder).values()):
                return 0.1                                                     # the minutes of a meeting that are already in front
            return 0.4 if want.format and origin.base == base else None       # it is already that: saved in the format asked
        if base and self.shows(route.end) != base and not (route.end.base in ("deck", "document") and base in ("deck", "document") and want.format):
            return None                                                        # a picture of a presentation is not art
        last = route.steps[-1]
        cost = route.cost
        if last.entry["side"] == "accepts":
            if self.keeps(last) and not (want.printable and origin.base == base):
                cost += 3.0                                                    # an app that puts away what it is given has not made it
            cost += min(1.5, 0.12 * max(0, len(last.entry["types"]) - 7))      # and one that takes anything makes nothing in particular
        if origin.id == "words" and not (self._heavy(last) or _DESIGNS.match(fold(last.entry["does"].get("es", "")))):
            return None                                                        # somebody has to make it out of a sentence
        if base in _SEEN and origin.base not in _WRITTEN and route.steps[0].takes.startswith("text"):
            cost += 1.2                                                        # made from what is written of it, not from what it looks like
        if base == "mesh" and (origin.base == "character" or want.noun.es == "Figura" or origin.piece is not None and origin.base == "image") and any("mesh/step" in s.out.formats for s in route.steps if getattr(s, "out", None)):
            cost += 4.0                                                        # a part drawn with its measures is nobody's figure
        cost += sum(4.0 for a, b in zip(route.steps, route.steps[1:]) if a.out.base == "image" and "mesh/step" in b.out.formats)      # nor is a part measured on a drawing
        if want.noun.es == "Pieza" and origin.base in _WRITTEN and any(s.takes.startswith("image") for s in route.steps):
            cost += 4.0                                                        # nor does a drawing of a hook hold anything
        cost += sum(2.0 for a, b in zip(route.steps, route.steps[1:]) if a.out.base in ("video", "deck", "document") and b.takes.startswith("image"))      # the cover of something is not a picture of what it is about
        if want.printable and base == "mesh":
            offers = route.end.formats or (route.end.type,)
            if not any(f in PRINT_FORMATS for f in offers):
                cost += 1.5
            elif "mesh/3mf" in offers:
                cost -= 0.15
            if want.noun.es == "Figura" and "guess" == last.entry["quality"]:
                cost += 1.2                                                    # what a model imagines still has to be closed and stood on something
        if want.format and route.export and not fits(route.export, want.format):
            return None
        does = _stems(" ".join(last.entry["does"].values()))
        told = does | _stems(" ".join([last.tool.replace("_", " "), *self.reg.end_label(route.end).values()]))
        own = {s[:5] for say in want.noun.say for s in say.split() if len(s) > 3}
        makes = not _LOOKS.match(fold(last.entry["does"].get("es") or last.entry["does"].get("en", "")))
        if not makes:
            cost += 0.8                                                        # it opens it or looks at it: nothing is made yet
        if makes and want.printable and re.search(r"imprim|print", fold(" ".join(last.entry["does"].values()))):
            cost -= 1.7 if own & does else 0.0 if (_TYPE_WORDS.get(base, set()) - own) & does else 1.0      # what gets a figure ready is for figures
        if base in MEDIA and not own & told and any(e["into"] == route.end.kind and a == route.end.app and any(split_type(t)[0] == base for t in e["types"]) for a, e in self.reg.accepts):
            cost += 1.5                                                        # an album is where pictures go, not the picture
        if origin.id == "words" and base in _WRITTEN and not (makes and own & does):
            return None                                                        # nor is a sentence a chapter for having gone through an app
        if own & told:
            cost -= 1.2 if all(self._heavy(s) or self.keeps(s) for s in route.steps[:-1]) else 1.2 / len(route.steps)
            cost -= 0.75 if makes and own & does and self._heavy(last) else 0.0           # it says it makes that, in as many words
        elif base and (_TYPE_WORDS.get(base, set()) - own) & told:
            cost += 0.12                                                       # it says it makes another thing of the kind
        if (self.reading.details or origin.id == "words") and self.says(last):
            cost -= 0.25
        return cost

    def best(self, origin: Origin, want: Want) -> Optional[tuple[float, Route]]:
        rows = [(cost, route) for route in self.ways(origin.holder, want.to) if (cost := self.score(origin, want, route)) is not None]
        return min(rows, key=lambda r: r[0]) if rows else None

    # -- who comes from what ----------------------------------------------------------------------------------------------------
    def _named(self, row: dict[str, Any]) -> list[Origin]:
        """The things in front a reference names."""
        out = [o for k, o in self.origins.items() if o.piece is None and o.id != "words"
               and (o.base in row["types"] or (row.get("kind") and o.holder.key == row["kind"]))]
        exact = [o for o in out if row.get("kind") and o.holder.key == row["kind"]]
        return exact or out

    def jobs(self) -> list[Job]:
        out = []
        for i, want in enumerate(self.reading.wants):
            many: list[Optional[str]] = [None]
            if want.each:
                rows = [o.id for r in want.refs if "types" in r for o in self._named(r)] or [o.id for o in self.origins.values() if o.piece is None]
                first = self.origins[rows[0]].base if rows else ""
                many = [r for r in dict.fromkeys(rows) if self.origins[r].base == first] or [None]
            for of in many:
                for n in range(want.count):
                    out.append(Job(i, want, of, n))
        return out[:MAX_PIECES]

    def _allowed(self, job: Job, placed: dict[tuple[int, Optional[str], int], str], left: list[Job], relax: bool) -> Optional[list[Origin]]:
        """The origins a job may take, or None while one it names has still to be placed."""
        pieces: list[Origin] = []
        for ref in job.spec.refs:
            if "want" in ref:
                same = [p for (w, of, n), p in placed.items() if w == ref["want"] and (of == job.of or of is None or job.of is None)]
                if same:
                    pieces += [self.origins[p] for p in same]
                elif not relax and any(j.want == ref["want"] for j in left):
                    return None
        if job.of:
            mine = [self.origins[job.of]] + [self.origins[p] for (w, of, n), p in placed.items() if of == job.of]
        else:
            named = [o for r in job.spec.refs if "types" in r for o in self._named(r)]
            twins = {p for (w, of, n), p in placed.items() if w == job.want}                                 # three of the same are three, not one made from another
            mine = named or [o for o in self.origins.values() if o.id != "words" and o.id not in twins]
        pool = pieces if any(r.get("strong") for r in job.spec.refs if "want" in r) and pieces else [*pieces, *mine]
        pool = list({o.id: o for o in pool}.values())
        wanted = job.spec.noun.made_from
        if wanted and not any(o.base in wanted for o in pool):
            # A render waits for the model of the same order, and is just a picture when there is none.
            if not relax and any(j.spec.noun.type in wanted and j is not job and (j.of == job.of or j.of is None) for j in left):
                return None
            others = [o for o in self.origins.values() if o.base in wanted and (o.piece is None or not job.of or o.row.get("of") in (None, job.of))]
            pool = others or pool
        elif wanted:
            pool = [o for o in pool if o.base in wanted]
        elif job.spec.noun.type in LOOKS_AT and job.spec.noun.es != "Pieza" and not pieces and not any(o.base in LOOKS_AT[job.spec.noun.type] for o in pool if o.piece is None):
            # A model of a character is made from the picture the same order draws of them, so what is said of it reaches the model.
            drawn = LOOKS_AT[job.spec.noun.type]
            if not relax and any(j.spec.noun.type in drawn and job.spec.noun.type not in j.spec.noun.made_from and j is not job and (j.of == job.of or j.of is None) for j in left):
                return None
            pool = [o for (w, of, n), p in placed.items() if (o := self.origins[p]).base in drawn and job.spec.noun.type not in self.reading.wants[w].noun.made_from and (of == job.of or of is None or job.of is None)] or pool
        elif not pieces and pool and "words" in self.origins and not self.things:
            pool = [self.origins["words"]]                                     # a hook and a poster asked for in one sentence have nothing to do with each other
        if not pool and "words" in self.origins:
            pool = [self.origins["words"]]
        return pool

    def build(self) -> dict[str, Any]:
        """Place every want, cheapest first, each from the best origin it may take."""
        if not self.things or any(r.get("soft") and not self._named(r) for w in self.reading.wants for r in w.refs if "types" in r):
            self.origins["words"] = Origin("words", self.reg.loose("text/plain"), "")
        left, placed, relax = self.jobs(), {}, False
        while left and len(self.pieces) < MAX_PIECES:
            choices, waiting = [], 0
            for job in left:
                pool = self._allowed(job, placed, left, relax)
                if pool is None:
                    waiting += 1
                    continue
                rows = [(found[0] + 0.02 * k, k, job, o, found[1]) for k, o in enumerate(pool) if (found := self.best(o, job.spec))]
                if rows:
                    choices.append(min(rows, key=lambda r: r[:2]))
            if choices:
                cost, _, job, origin, route = min(choices, key=lambda r: (r[0], r[2].want, r[2].n))
                piece = self._put(job, origin, route)
                placed[(job.want, job.of, job.n)] = piece["id"]
                left.remove(job)
                relax = False
            elif waiting and not relax:
                relax = True
            else:
                for job in left:
                    if not any(m["want"] == job.want for m in self.missing):
                        self.missing.append(self._no_way(job))
                break
        self._assemble()
        self._order()
        return self._shown()

    def _no_way(self, job: Job) -> dict[str, Any]:
        noun, have = job.spec.noun, [o for o in self.origins.values() if o.piece is None and o.id != "words"]
        if not have:
            why = {"es": "Pon delante de qué sale", "en": "Put in front what it comes from"}
        else:
            why = {"es": "Ninguna app instalada sabe sacarlo de lo que hay delante", "en": "No installed app can make it out of what is in front"}
        return {"want": job.want, "name": {"es": noun.es, "en": noun.en}, "type": noun.type, "words": job.spec.words, "why": why}

    # -- pieces -----------------------------------------------------------------------------------------------------------------------
    def _put(self, job: Job, origin: Origin, route: Route) -> dict[str, Any]:
        """The piece of a want; a long way leaves a piece at every place where something worth seeing comes out."""
        cuts = [i for i, step in enumerate(route.steps[:-1], 1) if self._heavy(step) and step.out.base in SEEN and any(self._heavy(s) for s in route.steps[i:])]
        start, held = 0, origin
        for cut in cuts:
            steps = route.steps[start:cut]
            part = Route(held.holder, steps, steps[-1].out, "", 0.0)
            known = next((p for p in self.pieces if p["route"] == part.id and p["from"] == held.ref), None)
            if known is None:
                label = label_of(steps[-1].out.base)
                known = self._piece(job, held, part, Noun((), steps[-1].out.base, label["es"], label["en"]), implicit=True)
            held, start = self.origins[known["id"]], cut
        rest = Route(held.holder, route.steps[start:], route.end, route.export, 0.0)
        return self._piece(job, held, rest, job.spec.noun)

    def _piece(self, job: Job, origin: Origin, route: Route, noun: Noun, implicit: bool = False) -> dict[str, Any]:
        key = f"p{len(self.pieces) + 1}"
        of = job.of or origin.row.get("of")
        subject = self.origins[of].title if of else self._subject(origin)
        end = Holder(route.export, (route.export,)) if route.export else route.end
        piece = {"id": key, "want": job.want, "implicit": implicit, "name": {"es": noun.es, "en": noun.en}, "type": end.type, "of": of, "n": job.n,
                 "title": self._title(noun, subject, job), "words": "" if implicit else job.spec.words, "params": {} if implicit else dict(job.spec.params),
                 "printable": job.spec.printable and not implicit, "from": origin.ref, "route": route.id, "adds": [], "finish": None,
                 "after": [origin.id] if origin.piece is not None else [], "steps": list(route.steps), "export": route.export}
        self.pieces.append(piece)
        self.end[key] = end
        self.origins[key] = Origin(key, end, piece["title"], {"of": of}, piece)
        return piece

    def _subject(self, origin: Origin) -> str:
        while origin.piece is not None:
            ref = origin.piece["from"]
            origin = self.origins.get(ref.get("piece") or ref.get("thing") or "words") or Origin("words", self.reg.loose("text/plain"), "")
        return origin.title

    def _title(self, noun: Noun, subject: str, job: Job) -> str:
        name = noun.es if self.lang == "es" else noun.en
        if not subject:
            name = self._said(name, noun, job)
        if re.match(rf"{re.escape(fold(name))}\b", fold(subject)):
            return subject[:160]                                               # «Acta: reunión del lunes» is its own title
        text = f"{name} de {subject}" if subject and self.lang == "es" else f"{name} of {subject}" if subject else name
        return (text + (f" {job.n + 1}" if job.spec.count > 1 else ""))[:160]

    @staticmethod
    def _said(name: str, noun: Noun, job: Job) -> str:
        """What something made out of a sentence alone is called: as the sentence calls it, without its measure or what it is for."""
        said = re.sub(r"\s*\b(?:de |of |in )?\d+(?:[.,]\d+)?\s*(?:cm|mm|m|s|seg\w*|sec\w*|min\w*|pulgadas|inch\w*)\b|\s*,?\s*\b(?:para|e|a) imprimir\w*|\s*\b(?:to print|for printing|printable)\b", "", job.spec.words, flags=re.I)
        head = next((m for w in sorted(job.spec.noun.say, key=len, reverse=True) if (m := re.search(rf"\b{re.escape(w)}\w*", fold(said)))), None)
        if head is None or len(fold(said)) != len(said):
            return name
        about = re.split(r"[,.;:]", said[head.end():])[0].rstrip()
        about = about if len(about) <= 60 else about[:60].rsplit(" ", 1)[0]
        own = name if noun is not job.spec.noun else said[head.start():head.end()] if job.spec.count == 1 else said[head.start():head.end()].rstrip("s") if noun.es == "Pieza" else name
        return (own[:1].upper() + own[1:] + about).strip()

    # -- what goes in each -----------------------------------------------------------------------------------------------------------------
    def _uses(self, piece: dict[str, Any]) -> set[str]:
        """Everything a piece comes from, all the way up."""
        out, pending = set(), [piece]
        while pending:
            p = pending.pop()
            for ref in [p["from"], *(a["from"] for a in p["adds"])]:
                key = ref.get("piece") or ref.get("thing")
                if key and key not in out:
                    out.add(key)
                    if "piece" in ref:
                        pending.append(self.origins[key].piece)
        return out

    def _add(self, piece: dict[str, Any], origin: Origin, route: Route) -> None:
        piece["adds"].append({"from": origin.ref, "route": route.id, "steps": list(route.steps)})
        if origin.piece is not None and origin.id not in piece["after"]:
            piece["after"].append(origin.id)

    def _assemble(self) -> None:
        """Put into each piece what the sentence says goes in it, what usually does, and what nobody has used yet."""
        for piece in [p for p in self.pieces if not p["implicit"]]:
            want = self.reading.wants[piece["want"]]
            named = []
            for ref in want.refs:
                if "want" in ref:
                    named += [self.origins[p["id"]] for p in self.pieces if p["want"] == ref["want"] and not p["implicit"] and p["of"] in (None, piece["of"])]
                elif not want.each:
                    named += self._named(ref)
            usual = [self.origins[p["id"]] for p in self.pieces if p is not piece and not p["implicit"] and p["of"] == piece["of"]
                     and (split_type(p["type"])[0], want.noun.type) in GOES_IN and (p["of"] or self._subject(self.origins[p["id"]]))]
            usual += [o for o in self.origins.values() if o.piece is None and o.id != "words" and (o.base, want.noun.type) in GOES_IN and not want.each]
            extras = []
            for origin in {o.id: o for o in [*named, *usual]}.values():
                if origin.id != piece["id"] and origin.id not in self._uses(piece) and (origin.piece is None or piece["id"] not in self._uses(origin.piece) | {origin.id}):
                    extras.append(origin)
            if extras:
                self._hold(piece, want, extras)
        used = set().union(set(), *(self._uses(p) for p in self.pieces))
        for origin in [o for o in self.origins.values() if o.piece is None and o.id != "words" and o.id not in used]:
            rows = []
            for i, piece in enumerate(self.pieces):
                route = self.into(origin.holder, self.end[piece["id"]]) if not piece["implicit"] and not piece["finish"] else None
                if route is not None:
                    rows.append((route.cost, i, piece, route))
            if rows:
                _, _, piece, route = min(rows, key=lambda r: r[:2])
                self._add(piece, origin, route)
            else:
                self.origins[origin.id].row["unused"] = True

    def _hold(self, piece: dict[str, Any], want: Want, extras: list[Origin]) -> None:
        """Keep the way there is and add what it takes, or go through a thing that takes the parts and is finished later,
        whichever leaves less out."""
        origin = self.origins[piece["from"].get("piece") or piece["from"].get("thing") or "words"]
        straight = [(o, r) for o in extras if (r := self.into(o.holder, self.end[piece["id"]]))]
        best_score = (self.best(origin, want) or (3.0,))[0] - 2.0 * len(straight)
        best: Optional[tuple[Route, list[tuple[Origin, Route]], Route]] = None
        if len(straight) < len(extras):
            takes = {(app, entry["into"]) for app, entry in self.reg.accepts if entry["into"]}
            for step in self.steps(origin.holder):                             # what holds the parts is one step away, and its own app finishes it
                held = step.out
                if not held.thing or (held.app, held.kind) not in takes or held.key == self.end[piece["id"]].key or not self._up(step.app):
                    continue
                parts = [(o, r) for o in extras if (r := self.into(o.holder, held))]
                if len(parts) <= len(straight):
                    continue
                ends = [(cost, i, r) for i, r in enumerate(self._own(held)) if (cost := self.score(Origin("x", held, "", {}, piece), want, r)) is not None]
                if not ends:
                    continue
                last_cost, _, last = min(ends)
                first = Route(origin.holder, [step], held, "", self.price(step))
                score = first.cost + 0.4 * len(parts) + last_cost - 2.0 * len(parts)
                if score < best_score:
                    best_score, best = score, (first, parts, last)
        if best is None:
            for o, route in straight:
                self._add(piece, o, route)
            return
        first, parts, last = best
        piece.update(route=first.id, steps=list(first.steps), finish=last.id, finish_steps=list(last.steps), export=last.export)
        self.end[piece["id"]] = Holder(last.export, (last.export,)) if last.export else last.end
        piece["type"] = self.end[piece["id"]].type
        self.origins[piece["id"]].holder = self.end[piece["id"]]
        for o, route in parts:
            self._add(piece, o, route)

    # -- in order, with its time, its machine and what is left to decide ----------------------------------------------------------------------
    def _order(self) -> None:
        by, depth = {p["id"]: p for p in self.pieces}, {}

        def level(key: str) -> int:
            if key not in depth:
                depth[key] = 0
                depth[key] = 1 + max((level(a) for a in by[key]["after"]), default=-1)
            return depth[key]
        for p in self.pieces:
            p["level"] = level(p["id"])
        self.pieces.sort(key=lambda p: (p["level"], p["want"], p["of"] or "", p["n"], p["id"]))

    def _seconds(self, step: Step) -> float:
        return (self.timing(step.id) or 0) / 1000 or SECONDS[step.entry["time"]]

    def _shown(self) -> dict[str, Any]:
        questions: dict[str, dict[str, Any]] = {}
        out, done = [], {}
        for p in self.pieces:
            steps: list[Step] = [*p["steps"], *(s for a in p["adds"] for s in a["steps"]), *p.get("finish_steps", ())]
            own = sum(self._seconds(s) for s in steps) + (1.0 if p["export"] else 0.0)
            done[p["id"]] = own + max((done[a] for a in p["after"]), default=0.0)
            args, given, choices = {}, {**self.reading.params, **p["params"]}, {}
            says, offers = [], []
            for s in steps:
                arg = self.says(s)
                if arg:
                    says.append(s.id)
                for ask in s.entry["asks"]:
                    if ask["arg"] == arg:
                        continue                                               # the words of the order go there
                    key = f"{s.id}|{ask['arg']}"
                    if ask.get("options"):
                        choices[ask["arg"]] = named_options(ask["options"])
                    found = next((v for v in (self.answers.get(key), value_for(ask["arg"], given), chosen(choices.get(ask["arg"]), p["words"]), self.learned.get(key), ask.get("default")) if v not in (None, "")), None)
                    if found is not None:
                        args[ask["arg"]] = found
                    if ask["arg"] not in [o["arg"] for o in offers]:
                        offers.append({k: ask[k] for k in ("arg", "label", "options", "default") if ask.get(k) not in (None, [])})
                    if ask["required"] and (found is None or (key not in self.answers and value_for(ask["arg"], given) is None)):
                        row = questions.setdefault(key, {"id": key, "kind": "value", "label": ask["label"], "app": s.app, "arg": ask["arg"], "value": found, "pieces": [],
                                                         **({"options": ask["options"]} if ask.get("options") else {})})
                        row["pieces"].append(p["id"])
            heavy = max(steps, key=self._seconds) if steps else None
            apps = list(dict.fromkeys(s.app for s in steps)) or [self.origins[p["from"].get("thing") or p["from"].get("piece")].holder.app]
            route = {"steps": [{"app": s.app, "app_name": self.reg.names.get(s.app, s.app), "tool": s.tool, "step": s.id, "does": s.entry["does"], "time": s.entry["time"],
                                "needs": s.entry["needs"], "seconds": round(self._seconds(s), 1)} for s in steps]}
            out.append({**{k: p[k] for k in ("id", "want", "implicit", "name", "type", "title", "of", "from", "route", "finish", "after", "level", "words", "printable", "export")},
                        "adds": [{"from": a["from"], "route": a["route"]} for a in p["adds"]], "args": args, **({"choices": choices} if choices else {}), **({"offers": offers} if offers else {}), "says": says, "apps": apps,
                        "app": steps[-1].app if steps else apps[0], "app_name": self.reg.names.get(steps[-1].app if steps else apps[0], apps[0]), **route,
                        "does": steps[-1].entry["does"] if steps else {"es": "Lo guarda en ese formato", "en": "Saves it in that format"},
                        "seconds": round(own, 1), "time": _time_word(own), "starts": [a for a in apps if not self.status(a).get("running")],
                        "machine": self.place(heavy.app, heavy.entry) if heavy else self.place(apps[0], {})})
        things = [{**{k: v for k, v in o.row.items() if k != "holder"}, "used": not o.row.get("unused")} for o in self.origins.values() if o.piece is None and o.id != "words"]
        total = max(done.values(), default=0.0)
        return {"pieces": out, "missing": self.missing, "questions": list(questions.values()), "things": things, "seconds": round(total, 1), "time": _time_word(total),
                "details": self.reading.details, "by": self.reading.by}


def value_for(arg: str, given: dict[str, Any]) -> Any:
    """What the sentence already said about a detail a tool asks for, by the name of the argument."""
    name = fold(arg).split(".")[-1]
    if name.endswith("_mm") or name in ("size", "height", "length", "width", "alto", "tamano"):
        return given.get("size_mm") if not any(w in name for w in ("thick", "wall", "layer", "margin")) else None
    if name in ("duration", "duration_s", "seconds", "length_s") or name.endswith("_seconds"):
        return given.get("duration_s")
    if name in ("minutes", "duration_min"):
        return round(given["duration_s"] / 60, 2) if given.get("duration_s") else None
    if name in ("slides", "slide_count"):
        return given.get("slides")
    if name in ("pages", "page_count"):
        return given.get("pages")
    if name in ("lang", "language", "locale"):
        return given.get("lang")
    return None


def named_options(options: list[Any]) -> dict[str, Any]:
    """What a person calls each option of an ask: ``{"de espaldas": "back", "from behind": "back"}``."""
    out: dict[str, Any] = {}
    for o in options:
        value = o.get("value", o.get("id")) if isinstance(o, dict) else o
        label = o.get("label") if isinstance(o, dict) else o
        for name in label.values() if isinstance(label, dict) else (label,):
            if isinstance(name, str) and len(name) > 2:
                out[fold(name)] = value
    return out


def chosen(names: Optional[dict[str, Any]], text: str) -> Any:
    """The option a sentence names, the longest name first."""
    plain = fold(text or "")
    return next((v for name, v in sorted((names or {}).items(), key=lambda kv: -len(kv[0])) if re.search(rf"(?<!\w){re.escape(name)}(?!\w)", plain)), None)


def _time_word(seconds: float) -> str:
    return "seconds" if seconds < 60 else "minutes" if seconds < 3600 else "hours"


__all__ = ["MAX_PIECES", "Planner", "WORDS_ARGS", "chosen", "value_for", "words_arg"]

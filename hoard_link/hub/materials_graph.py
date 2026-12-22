"""The way from one material to another, worked out from what the apps declare (``x-family.materials``).

No app names another here and nothing is called: a :class:`Registry` holds the declarations of every installed app
(running or not) and :meth:`Registry.routes` searches them. A :class:`Holder` is what is in hand at a point of the way: a
thing of an app (it can be exported in its formats, or handed over by its address) or a loose material (a file, a text, an
address). Each step is one tool of one app; taking a thing out of its app in some format belongs to the step that uses it.

``x-family.handoffs`` (``{tool, accepts: [app/kind | kind], result_kind}``) are read as receivers by kind that take the
item's reference, so nothing already declared is lost.

What keeps the routes sensible: a type is never visited twice, only the types in ``fam_materials.PIVOTS`` can be halfway,
the same app does not hand to itself (nor, unless it is asked for, gets back what it gave), a route goes through a model's guess at most once, and a longer way to the same last
step is dropped. What a thing is counts, not every format it can be saved in: the cover of a presentation is a picture
*of* it (:func:`likeness`), so it is used only when a picture is what was asked, and never halfway. The order is by cost:
every step costs one, plus what is slow, what needs a model or the network, what loses something, what only makes sense
for some contents (a recipe read from any text), what has failed before and what cannot start now.
"""

from __future__ import annotations

import heapq
import itertools
import math
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Optional

from ..fam_materials import (CONTENT_MARKS, PIVOTS, TYPES, fits, is_textual, is_type, label_of, marks_in, read_declaration, split_type)

MAX_STEPS = 3
#: The type of a kind for an app that declares no materials yet (its addresses still name the kind).
KIND_TYPES = {
    "deck": "deck", "slide": "deck", "document": "document", "source": "document", "file": "document", "book": "document", "paper": "document",
    "link": "link", "article": "page", "digest": "text", "minutes": "text", "note": "text", "chapter": "text", "scene": "text", "post": "text",
    "highlight": "quote", "quote": "quote", "section": "text", "evidence": "quote", "model": "mesh", "mesh": "mesh", "export": "mesh", "image": "image",
    "photo": "image", "board": "image", "album": "image", "video": "video", "production": "video", "audio": "audio", "recording": "audio", "voice": "voice",
    "character": "character", "person": "contact", "contact": "contact", "company": "contact", "dataset": "table", "chart": "table", "recipe": "recipe",
    "reminder": "deadline", "deadline": "deadline", "task": "task", "tx": "expense", "invoice": "expense", "shipment": "product", "purchase": "product",
    "game": "game", "battle": "game", "card": "card", "trip": "place", "place": "place", "style": "style", "theme": "style", "item": "item",
}
TIME_COST = {"seconds": 0.0, "minutes": 0.45, "hours": 1.4}
QUALITY_COST = {"exact": 0.0, "good": 0.25, "guess": 0.7}
NEED_COST = {"model": 0.2, "gpu": 0.1, "internet": 0.25}
LABELS_EXPORT = {"es": "Lo guarda como {}", "en": "Saves it as {}"}
#: The same words, in another binding.
WRITTEN = frozenset({"text", "quote", "document", "deck", "page", "code", "recipe", "card"})
#: What a thing is still itself as, although the type is another, and what it costs.
STILL = {("audio", "text"): 0.15, ("video", "text"): 0.2, ("voice", "audio"): 0.0, ("video", "audio"): 0.1, ("table", "document"): 0.15, ("table", "text"): 0.15,
         ("table", "page"): 0.15, ("document", "table"): 0.3, ("design", "page"): 0.05, ("design", "image"): 0.1, ("design", "code"): 0.1, ("style", "image"): 0.3,
         ("image", "document"): 0.2, ("print", "mesh"): 0.0, ("mesh", "print"): 0.0, ("page", "link"): 0.0, ("product", "link"): 0.0, ("video", "link"): 0.05,
         ("image", "design"): 0.2, ("quote", "link"): 0.3}
#: Contents any text, document or picture may or may not hold: reading one out of them only makes sense for some.
GENERIC = frozenset({"text", "document", "page", "image", "link", "quote", "audio", "video", "deck"})
AS_A_VIEW = 0.6
#: The text of a sound or a film made on the way is its notes, not what is said in it.
ONLY_NOTES = 0.5
#: Words out of a sound, a film, a picture or a solid (or the other way) in seconds and with no model: it is filed, not read.
ONLY_FILED = 0.5
SENSED = frozenset({"audio", "voice", "video", "image", "mesh"})


def likeness(kind: str, fmt: str, *, surely: bool = False) -> Optional[float]:
    """What it costs to take a thing of type ``kind`` as ``fmt``: 0 when it is the same content, None when it is only a
    view of it (the cover of a presentation, the frame of a video, the picture of a model). ``surely``: a record a paper
    may hold (its amount, its due date) does not count."""
    a, b = split_type(kind)[0], split_type(fmt)[0]
    if a in WRITTEN and b not in PIVOTS and b not in WRITTEN and b != "link":
        return None if surely else 0.1
    if a == b or (a in WRITTEN and b in WRITTEN):
        return 0.0
    if (a, b) in STILL:
        return STILL[(a, b)]
    if b in ("text", "data") and a not in PIVOTS:                        # a character, a place or a task, written down
        return 0.15
    return None


@dataclass(frozen=True)
class Holder:
    type: str                        # "deck", or "text/markdown" for a loose material
    formats: tuple[str, ...] = ()    # what it can be had as
    app: str = ""
    kind: str = ""                   # set: it is a thing, with an address

    @property
    def thing(self) -> bool:
        return bool(self.kind)

    @property
    def base(self) -> str:
        return split_type(self.type)[0]

    @property
    def key(self) -> str:
        return f"{self.app}/{self.kind}" if self.thing else self.type


@dataclass
class Step:
    app: str
    tool: str
    entry: dict[str, Any]
    takes: str                       # the format it is handed in, "@" for its address
    give: int
    out: Holder
    cost: float = 0.0
    lacks: list[dict[str, Any]] = field(default_factory=list)   # what a receiver needs and the material does not say

    @property
    def id(self) -> str:
        return f"{self.app}:{self.entry['id']}" + (f"#{self.give}" if self.give else "")

    @property
    def about(self) -> bool:
        """It takes anything by its address and gives a loose text (what is known about it, a summary of its history):
        that speaks of the thing, it is not the thing saved in another way."""
        return self.takes == "@" and not self.out.thing and len({split_type(t)[0] for t in self.entry.get("types") or ()}) >= 8


@dataclass
class Route:
    start: Holder
    steps: list[Step]
    end: Holder
    export: str = ""                 # the format the last thing is saved as
    cost: float = 0.0
    blocked: list[dict[str, Any]] = field(default_factory=list)

    @property
    def id(self) -> str:
        parts = [self.start.key]
        for step in self.steps:
            parts += [step.takes, step.id]
        return ">".join(parts + ([self.export] if self.export else []))

    @property
    def score(self) -> float:
        return round(min(1.0, math.exp(-0.32 * max(0.0, self.cost - 1.0))), 2)


def _needed(value: Any) -> set[str]:
    """The marks of ``args`` that are not optional."""
    if isinstance(value, str):
        return set() if value.endswith("?") and value.startswith("$") else marks_in(value)
    if isinstance(value, dict):
        return set().union(set(), *(_needed(v) for v in value.values()))
    if isinstance(value, list):
        return set().union(set(), *(_needed(v) for v in value))
    return set()


def _usable(fmt: str, marks: set[str]) -> bool:
    """Whether a material in ``fmt`` can fill the content marks a tool asks for."""
    sub = split_type(fmt)[1]
    for mark in marks:
        if mark == "url" and fmt != "link/url":
            return False
        if mark == "text" and not (is_textual(fmt) or sub in ("json", "geojson", "gpx", "xml") or fmt == "link/url"):
            return False
        if mark == "json" and sub not in ("json", "geojson", "gltf"):
            return False
        if mark == "path" and fmt == "link/url":
            return False
    return True


def handoff_entries(family: Any, name: str) -> list[dict[str, Any]]:
    """The receivers of ``x-family.handoffs`` as ``accepts`` entries."""
    out = []
    for row in (family.get("handoffs") if isinstance(family, dict) else None) or []:
        if not isinstance(row, dict) or not isinstance(row.get("tool"), str) or not isinstance(row.get("accepts"), list):
            continue
        kinds, types = [], []
        for token in row["accepts"]:
            token = str(token or "").strip()
            if token.startswith("hoard://"):
                token = "/".join(token[8:].split("/")[:2])
            if not token:
                continue
            (types if "/" in token and is_type(token) else kinds).append(token)
        label = row.get("label") if isinstance(row.get("label"), dict) and row["label"].get("es") and row["label"].get("en") else None
        result = str(row.get("result_kind") or "").rsplit("/", 1)[-1]
        fixed = row.get("search_payload") if isinstance(row.get("search_payload"), dict) else {}
        out.append({
            "id": row["tool"], "tool": row["tool"], "side": "accepts", "types": types, "kinds": kinds, "from": [], "into": None,
            "args": {"v": row.get("v", 1), "origin": "$origin", "payload": fixed}, "handoff": True,
            "gives": [{"kind": result, "uri": ["result.uri", "uri", "receipt.uri", "result.result.uri"], "revision": ["result.revision", "revision"]}] if result else [],
            "does": label or {"es": f"Lo envía a {name}", "en": f"Sends it to {name}"}, "time": "seconds", "quality": "exact", "needs": [], "asks": [],
            "outside": False})
    return out


class Registry:
    """The declarations of the installed apps. ``apps`` are ``{id, name, family}`` rows."""

    def __init__(self, apps: Iterable[dict[str, Any]]):
        self.names: dict[str, str] = {}
        self.kinds: dict[tuple[str, str], dict[str, Any]] = {}
        self.accepts: list[tuple[str, dict[str, Any]]] = []
        self.delivers: dict[str, list[dict[str, Any]]] = {}
        self.declared: dict[str, dict[str, Any]] = {}
        self._ways: dict[tuple[Holder, int, bool, bool], Optional[tuple[str, float]]] = {}
        #: ``{(app, tool): fields}`` of the receivers whose catalogue has been read (``handoffs.compose``).
        self.fields: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for app in apps:
            app_id, family = str(app.get("id") or ""), app.get("family") or {}
            if not app_id:
                continue
            name = self.names[app_id] = str(app.get("name") or app_id)
            read = read_declaration(family, app=app_id)
            if read["declared"]:
                self.declared[app_id] = read
            for thing in read["things"]:
                self.kinds[(app_id, thing["kind"])] = thing
            for entry in read["accepts"]:
                self.accepts.append((app_id, entry))
            own = {e["tool"] for e in read["accepts"]}
            for entry in handoff_entries(family, name):
                if entry["tool"] not in own and entry["gives"]:
                    self.accepts.append((app_id, entry))
            self.delivers[app_id] = read["delivers"]

    # -- what is in hand ------------------------------------------------------------------------------------------------
    def type_of_kind(self, app: str, kind: str) -> str:
        known = self.kinds.get((app, kind))
        if known:
            return known["type"]
        words = kind.replace("_", "-").split("-")
        return KIND_TYPES.get(kind) or KIND_TYPES.get(words[-1]) or KIND_TYPES.get(words[0]) or "data"

    def holder(self, app: str, kind: str, *, type_: str = "", formats: Optional[Iterable[str]] = None) -> Holder:
        """A thing of an app. ``formats``: what this one can be had as (none is none), or all those of its kind."""
        known = self.kinds.get((app, kind)) or {}
        return Holder(type=type_ or self.type_of_kind(app, kind), formats=tuple(known.get("formats") or () if formats is None else formats), app=app, kind=kind)

    @staticmethod
    def loose(type_: str) -> Holder:
        return Holder(type=type_, formats=(type_,) if "/" in type_ else tuple(f"{type_}/{f}" for f in TYPES[type_][2]))

    def _out(self, app: str, entry: dict[str, Any], give: dict[str, Any]) -> Holder:
        return self.holder(app, give["kind"], formats=give.get("formats")) if give.get("kind") else self.loose(give["type"])

    # -- one step ---------------------------------------------------------------------------------------------------------
    @staticmethod
    def content_marks(entry: dict[str, Any]) -> set[str]:
        """The marks of the entry that ask for the content itself."""
        return _needed(entry["args"]) & CONTENT_MARKS or marks_in(entry["args"]) & CONTENT_MARKS

    def ways_in(self, held: Holder, entry: dict[str, Any]) -> list[str]:
        """The formats of ``held`` an entry can take, the best first."""
        content = self.content_marks(entry)
        ways = [f for wanted in entry["types"] for f in held.formats if fits(f, wanted) and _usable(f, content)]
        if held.thing and any(k in (held.key, held.kind) for k in entry["kinds"]):
            ways += [f for f in held.formats if _usable(f, content)]
        return list(dict.fromkeys(ways))

    def enters(self, held: Holder, app: str, entry: dict[str, Any], *, halfway: bool = False, views: bool = True) -> Optional[tuple[str, float]]:
        """How ``held`` goes into an ``accepts`` entry: ``(format or "@", extra cost)``, or None. ``halfway``: it is a thing
        made on the way, so only what it surely is counts. ``views``: a picture of it will do. The declarations do not change
        while this registry lives, so each answer is worked out once."""
        key = (held, id(entry), halfway, views)
        if key not in self._ways:
            if len(self._ways) > 60_000:
                self._ways.clear()
            self._ways[key] = self._enters(held, app, entry, halfway, views)
        return self._ways[key]

    def _enters(self, held: Holder, app: str, entry: dict[str, Any], halfway: bool, views: bool) -> Optional[tuple[str, float]]:
        named = held.thing and any(k in (held.key, held.kind) for k in entry["kinds"])
        if not self.content_marks(entry):                                # by its address: the receiver reads it
            if not held.thing and _needed(entry["args"]) <= {"title", "name", "lang"}:
                # A loose one goes too when its name is all the tool needs (an object bought, a game to buy).
                return next(((f, 0.1) for f in held.formats for t in entry["types"] if fits(f, t)), None)
            if not held.thing or held.app == app:
                return None
            if named or any(fits(held.type, t) for t in entry["types"]):
                return "@", 0.0
            likes = [likeness(held.type, f) for f in held.formats if any(fits(f, t) for t in entry["types"])]
            likes = [v for v in likes if v is not None]
            return ("@", min(likes) + (ONLY_NOTES if halfway and held.base in SENSED else 0.0)) if likes else None
        best: Optional[tuple[str, float]] = None
        for have in self.ways_in(held, entry):
            like = 0.0 if not held.thing else likeness(held.type, have, surely=halfway)
            if like is None:
                if halfway or not (views or named):
                    continue
                like = AS_A_VIEW
            elif halfway and held.base in SENSED and split_type(have)[0] in WRITTEN:
                like += ONLY_NOTES
            order = min((i for i, t in enumerate(entry["types"]) if fits(have, t)), default=0)
            other = 0.0 if any(split_type(have)[0] == split_type(t)[0] for t in entry["types"]) else 0.06
            cost = like + 0.02 * order + (0.1 if halfway else 0.01) * held.formats.index(have) + other
            if best is None or cost < best[1]:
                best = (have, cost)
        return best

    def lacks(self, held: Holder, app: str, entry: dict[str, Any]) -> Optional[list[dict[str, Any]]]:
        """What a receiver declared as a handoff has to be told by the person. None when it needs of the thing something
        ``held`` does not have (the web address of a paper): it cannot go there."""
        said = {"title", "uri", "origin", "excerpt", "revision", "id"} | ({"url"} if "link/url" in held.formats else set())
        out = []
        for f in self.fields.get((app, entry["tool"]), ()) if entry.get("handoff") else ():
            default = f.get("default")
            mark = default[1:] if isinstance(default, str) and default.startswith("$") else ""
            if f["required"] and mark and mark not in said:
                return None
            if f["required"] and f["type"] != "ref" and not mark and default is None:
                label = f.get("title") or f["name"]
                out.append({"arg": f["name"], "label": {"es": label, "en": label}, "required": True, "type": f["type"]})
        return out

    def receivers(self, held: Holder, app: str = "") -> list[dict[str, Any]]:
        """The things of other apps ``held`` can be added to as it is."""
        out = []
        for name, entry in self.accepts:
            if entry["into"] is None or entry["outside"] or name == held.app or (app and name != app) or self.enters(held, name, entry) is None:
                continue
            known = self.kinds.get((name, entry["into"]))
            out.append({"app": name, "app_name": self.names.get(name, name), "kind": entry["into"], "label": dict(known["label"]) if known else label_of("data"),
                        "tool": entry["tool"], "does": entry["does"], "time": entry["time"], "needs": entry["needs"]})
        return out

    def steps_from(self, held: Holder, *, last_app: str = "", into: Optional[tuple[str, str]] = None, outside: bool = False, halfway: bool = False,
                   views: bool = True, wary: bool = False) -> Iterable[Step]:
        """The tools that take ``held``. ``wary``: with the extra cost of what only makes sense for some contents or only files them."""
        for app, entry in self.accepts:
            if entry["outside"] and not outside:
                continue
            if (into is None) != (entry["into"] is None) and not (into and entry["into"] is None):
                continue
            if entry["into"] is not None and into != (app, entry["into"]):
                continue
            if app == held.app or app == last_app:
                continue
            way = self.enters(held, app, entry, halfway=halfway, views=views)
            if way is None:
                continue
            taken = split_type(way[0])[0] if way[0] != "@" else held.base
            lacks = self.lacks(held, app, entry)
            if lacks is None:
                continue
            for i, give in enumerate(entry["gives"]):
                out = self._out(app, entry, give)
                more = 0.45 if wary and entry["into"] is None and out.base not in PIVOTS and taken in GENERIC and out.base != taken else 0.0
                if wary and entry["into"] is None and entry["time"] == "seconds" and not entry["needs"] and \
                        ((taken in SENSED and out.base in WRITTEN) or (taken in WRITTEN and out.base in SENSED)):
                    more += ONLY_FILED
                yield Step(app, entry["tool"], entry, way[0], i, out, way[1] + 0.05 * i + more + (0.8 if lacks else 0.0), lacks)
        if held.thing:
            for entry in self.delivers.get(held.app, ()):
                if held.kind in entry["from"] and (outside or not entry["outside"]):
                    for i, give in enumerate(entry["gives"]):
                        yield Step(held.app, entry["tool"], entry, "@", i, self._out(held.app, entry, give), 0.05 * i)

    # -- the search ---------------------------------------------------------------------------------------------------------
    def reaches(self, held: Holder, to: str, *, halfway: bool = False) -> Optional[str]:
        """Whether ``held`` is what was asked: ``""`` as it is, a format when it has to be saved as it, None when not. A
        thing made on the way (``halfway``) has to be of that type, or have that very format as itself."""
        if to in self.names:
            return "" if held.thing and held.app == to else None
        if not is_type(to):                                              # app/kind
            return "" if held.thing and held.key == to else None
        if "/" in to:
            if not held.thing:
                return "" if fits(held.type, to) else None
            if halfway:
                return next((f for f in held.formats if f == to and likeness(held.type, f, surely=True) is not None), None)
            return next((f for f in held.formats if f == to), None) or next((f for f in held.formats if fits(f, to)), None)
        if fits(held.type, to):
            return ""
        return next((f for f in held.formats if fits(f, to)), None) if held.thing and not halfway else None

    def routes(self, start: Holder, to: str = "", *, into: Optional[tuple[str, str]] = None, status: Optional[Callable[[str], dict[str, Any]]] = None,
               trust: Optional[Callable[[str], float]] = None, limit: int = 5, max_steps: int = MAX_STEPS, outside: bool = False) -> list[Route]:
        """The best routes from ``start``: to ``to`` (a type, ``type/format``, an app or ``app/kind``), into a thing, or, with
        neither, everything that can be done, nearest first. ``status(app)`` says ``{running, can_start, reason}``;
        ``trust(step id)`` how often it has worked (0 to 1)."""
        state = status or (lambda app: {"running": True, "can_start": True})
        found: dict[str, Route] = {}
        count = itertools.count()
        heap: list[tuple[float, int, Holder, tuple[Step, ...]]] = [(0.0, next(count), start, ())]
        popped: dict[tuple[str, str, int], int] = {}
        best_cost: Optional[float] = None
        many = not to and into is None
        reached: dict[str, int] = {}                                     # with no target: the fewest steps to each type
        while heap and len(popped) < 6000:
            cost, _, held, path = heapq.heappop(heap)
            if best_cost is not None and not many and cost > best_cost + 2.5:
                break
            if path:
                route = self._finish(start, path, held, cost, to, into, state, trust)
                if route is not None and not (many and len(path) > 1 and held.thing and held.app == start.app) and self._keep(route, found, many, reached, limit):
                    found.setdefault(route.id, route)
                    if not route.blocked:
                        best_cost = cost if best_cost is None else min(best_cost, cost)
                        if not many and sum(1 for r in found.values() if not r.blocked) >= limit:
                            break
            if len(path) >= max_steps or (path and held.base not in PIVOTS):
                continue
            if path and into is not None and path[-1].entry["into"] is not None:
                continue
            if path and path[-1].about:
                continue                                                 # words about the thing are not the thing: nothing is made from them
            key = (held.key, path[-1].app if path else "", len(path))
            popped[key] = popped.get(key, 0) + 1
            if popped[key] > 3:
                continue
            seen = {start.base, *(s.out.base for s in path)}
            guesses = sum(1 for s in path if s.entry["quality"] == "guess")
            if many and path and (start.base not in PIVOTS | {"link"} or self._only_kept(path[-1])):
                continue                                                 # a record goes where it is kept; what was only put in a box is not a way on
            before = {start.base, *(s.out.base for s in path[:-1])} - {held.base}
            for step in self.steps_from(held, last_app=path[-1].app if path and path[-1].entry["side"] == "accepts" else "", into=into, outside=outside,
                                        halfway=bool(path), views=not many, wary=True):
                ends_into = step.entry["into"] is not None
                if path and step.takes != "@" and split_type(step.takes)[0] in before:
                    continue                                             # back to what it already was
                if step.out.base in seen and not ends_into:
                    # The same type again is only worth it as the last step, into another app (a text sent to another app).
                    if path or not step.out.thing or step.out.app == start.app:
                        continue
                if (guesses and step.entry["quality"] == "guess") or (many and step.lacks):
                    continue
                if many and path and step.takes == "@" and step.entry["side"] == "accepts":
                    continue                                             # by the address of what was just filed: nothing is made of it
                heapq.heappush(heap, (cost + self._cost(step, state, trust), next(count), step.out, (*path, step)))
        if to and into is None:                                          # what the thing itself can be saved as
            asked = self.reaches(start, to)
            if asked and start.thing:
                route = Route(start, [], start, asked, 0.4, self._blocked([start.app], state))
                if "/" not in to and split_type(to)[0] not in PIVOTS:    # an expense, a task: kept by an app, not saved as a file
                    route.cost = max([r.cost + 0.1 for r in found.values() if not r.blocked], default=0.4)
                found[route.id] = route
        rows = sorted(found.values(), key=lambda r: (bool(r.blocked), r.cost))
        return self._tidy(rows, many)[:limit]

    @staticmethod
    def _only_kept(step: Step) -> bool:
        """A sound, a film or a picture put as it is in a container of another type (a montage, an album) or in a note."""
        entry, taken = step.entry, split_type(step.takes)[0] if step.takes != "@" else ""
        return entry["time"] == "seconds" and not entry["needs"] and entry["quality"] == "exact" and taken in SENSED and step.out.base in SENSED | WRITTEN and taken != step.out.base

    def _finish(self, start: Holder, path: tuple[Step, ...], held: Holder, cost: float, to: str, into: Optional[tuple[str, str]],
                state: Callable[[str], dict[str, Any]], trust: Optional[Callable[[str], float]] = None) -> Optional[Route]:
        export = ""
        if into is not None:
            if path[-1].entry["into"] is None:
                return None
        elif to:
            asked = self.reaches(held, to, halfway=True)
            if asked is None:
                return None
            export = asked
            cost += 0.1 * held.formats.index(export) if export else 0.0
            if export and trust is not None:                             # what that tool makes has not come out in it before
                cost += 8.0 * max(0.0, 0.9 - trust(f"{path[-1].id}>{export}"))
        apps = [start.app] if start.thing else []
        apps += [a for s in path for a in (s.app, *s.entry.get("uses", ()))]
        return Route(start, list(path), held, export, cost + (0.15 if export else 0.0), self._blocked(apps, state))

    @staticmethod
    def _blocked(apps: Iterable[str], state: Callable[[str], dict[str, Any]]) -> list[dict[str, Any]]:
        out = []
        for app in dict.fromkeys(apps):
            now = state(app)
            if not now.get("running") and not now.get("can_start"):
                out.append({"app": app, "reason": now.get("reason") or "cannot_start"})
        return out

    @staticmethod
    def _keep(route: Route, found: dict[str, Route], many: bool, reached: dict[str, int], limit: int) -> bool:
        if not many:
            return True
        kind = f"{route.end.app}/{route.end.kind}" if route.end.thing else route.end.base
        steps = len(route.steps)
        if route.blocked:
            return steps == 1
        if steps > reached.get(route.end.base, 99) or steps > reached.get(kind, 99):
            return False                                                 # a longer way to a type already at hand
        reached[route.end.base] = min(steps, reached.get(route.end.base, 99))
        reached[kind] = min(steps, reached.get(kind, 99))
        return True

    @staticmethod
    def _tidy(rows: list[Route], many: bool) -> list[Route]:
        out, last, ways = [], {}, set()
        by_address = lambda r: r.steps[-1].entry.get("handoff") or (r.steps[-1].takes == "@" and r.steps[-1].entry["side"] == "accepts")
        native = {r.end.key for r in rows if r.steps and not r.blocked and not by_address(r)}
        for route in rows:
            way = tuple(s.id for s in route.steps) + (route.export,)
            end = (route.steps[-1].id if route.steps else "", route.export)
            if many and by_address(route) and route.end.key in native:
                continue                                                 # the same thing, by its address: only among the ways to it
            if way in ways or (end in last and last[end] < len(route.steps)) or (many and end in last):
                continue                                                 # the same steps in another format, or a detour to the same end
            ways.add(way)
            last.setdefault(end, len(route.steps))
            out.append(route)
        return out

    @staticmethod
    def _cost(step: Step, state: Callable[[str], dict[str, Any]], trust: Optional[Callable[[str], float]]) -> float:
        entry = step.entry
        cost = 1.0 + step.cost + TIME_COST[entry["time"]] + QUALITY_COST[entry["quality"]] + sum(NEED_COST.get(n, 0.1) for n in entry["needs"])
        if entry.get("handoff"):
            cost += 0.35
        if any(a["required"] for a in entry["asks"]):
            cost += 0.5
        if trust is not None:
            cost += 2.0 * (1.0 - trust(step.id))
        for app in (step.app, *entry.get("uses", ())):
            now = state(app)
            if not now.get("running"):
                cost += 0.08 if now.get("can_start") else 2.2
        return cost

    def build(self, route_id: str) -> Route:
        """The route a ``Route.id`` names, against the declarations of now (``KeyError`` when a step is no longer there)."""
        parts = str(route_id or "").split(">")
        app, _, kind = parts[0].partition("/")
        start = self.holder(app, kind) if app in self.names and kind else self.loose(parts[0])
        rest, steps, held = parts[1:], [], start
        while len(rest) >= 2:
            takes, name = rest[0], rest[1]
            rest = rest[2:]
            step_app, _, entry_id = name.partition(":")
            entry_id, _, give = entry_id.partition("#")
            pool = [e for a, e in self.accepts if a == step_app] + list(self.delivers.get(step_app, ()))
            entry = next((e for e in pool if e["id"] == entry_id), None)
            if entry is None or int(give or 0) >= len(entry["gives"]):
                raise KeyError(name)
            out = self._out(step_app, entry, entry["gives"][int(give or 0)])
            steps.append(Step(step_app, entry["tool"], entry, takes, int(give or 0), out))
            held = out
        return Route(start, steps, held, rest[0] if rest else "", float(len(steps)))

    # -- as data ------------------------------------------------------------------------------------------------------------
    def end_label(self, held: Holder) -> dict[str, str]:
        known = self.kinds.get((held.app, held.kind)) if held.thing else None
        return dict(known["label"]) if known else label_of(held.type)

    def describe(self, route: Route, status: Optional[Callable[[str], dict[str, Any]]] = None) -> dict[str, Any]:
        """A route as the HTTP answers show it."""
        steps = []
        for step in route.steps:
            entry = step.entry
            steps.append({"app": step.app, "app_name": self.names.get(step.app, step.app), "tool": step.tool, "takes": step.takes if step.takes != "@" else "address",
                          "gives": step.out.key if step.out.thing else step.out.type, "gives_label": self.end_label(step.out), "does": entry["does"],
                          "time": entry["time"], "needs": entry["needs"], "quality": entry["quality"]})
        if route.export:
            app = route.end.app
            label = label_of(route.export)
            steps.append({"app": app, "app_name": self.names.get(app, app), "tool": "family_material", "takes": route.end.kind, "gives": route.export,
                          "gives_label": label, "does": {k: LABELS_EXPORT[k].format(label[k]) for k in ("es", "en")}, "time": "seconds", "needs": [], "quality": "exact"})
        apps = list(dict.fromkeys([*([route.start.app] if route.start.thing else []), *(a for s in route.steps for a in (s.app, *s.entry.get("uses", ())))]))
        now = {a: (status(a) if status else {"running": True}) for a in apps}
        end_type = route.export or route.end.type
        order = {"seconds": 0, "minutes": 1, "hours": 2}
        return {
            "id": route.id, "to": split_type(end_type)[0], "to_type": end_type, "to_label": label_of(route.export) if route.export else self.end_label(route.end),
            "app": steps[-1]["app"], "app_name": steps[-1]["app_name"], "does": steps[-1]["does"], "steps": steps,
            "time": max((s["time"] for s in steps), key=order.get), "needs": list(dict.fromkeys(n for s in steps for n in s["needs"])),
            "ready": all(v.get("running") for v in now.values()), "starts": [a for a, v in now.items() if not v.get("running")],
            "asks": [{**a, "app": s.app} for s in route.steps for a in (*s.entry["asks"], *s.lacks)], "handoff": any(s.entry.get("handoff") for s in route.steps),
            "score": route.score, **({"blocked": route.blocked} if route.blocked else {})}

    def overview(self) -> dict[str, Any]:
        """The whole registry: the vocabulary and, per app, what it has, takes and gives."""
        takes: dict[str, list[dict[str, Any]]] = {}
        for app, entry in self.accepts:
            takes.setdefault(app, []).append(entry)
        def row(entry: dict[str, Any]) -> dict[str, Any]:
            return {k: entry[k] for k in ("id", "tool", "types", "kinds", "from", "into", "gives", "does", "time", "needs", "uses", "quality") if entry.get(k)} | \
                ({"handoff": True} if entry.get("handoff") else {}) | ({"outside": True} if entry.get("outside") else {})
        return {"types": [{"type": t, "label": label_of(t), "formats": list(v[2]), "halfway": t in PIVOTS} for t, v in TYPES.items()],
                "apps": [{"app": a, "name": n, "declared": a in self.declared, "things": (self.declared.get(a) or {}).get("things", []),
                          "accepts": [row(e) for e in takes.get(a, [])], "delivers": [row(e) for e in self.delivers.get(a, [])],
                          "errors": (self.declared.get(a) or {}).get("errors", [])}
                         for a, n in sorted(self.names.items()) if a in self.declared or takes.get(a)]}


__all__ = ["Holder", "Step", "Route", "Registry", "handoff_entries", "KIND_TYPES", "MAX_STEPS"]

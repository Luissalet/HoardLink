"""What the family does, as *moves* between places, now and in the past (for :mod:`live_map`).

The bus says many things in many shapes: a call, a page read, a finished turn, a job, a conversion. The map needs one shape
for all of them, the same live and when a day is played back:

``{t, d, k, a, b, w, ok, n}``: when it ended, how long it took (seconds), its kind, from which place to which, what it was,
whether it went well and how many it stands for; plus ``via`` (the module inside the app that did it), ``tok`` (model tokens),
``x`` (a title), ``u`` (the thing) and ``e`` (the error) when there are any.

A *place* is an app that has its own window in the house (:data:`HOUSE`), or one of :data:`OUTSIDE`. A module that lives inside
another app belongs to that app. :func:`moves_of` is pure: the same event always gives the same moves.

:class:`Past` reads a stretch of time back as moves from the records the Hub already has. The map keeps none.
"""

from __future__ import annotations

import re
import time
from typing import Any, Callable, Iterable, Optional

from .. import trace
from .events import COUNTED, INTERNAL_TYPES

#: The house, from the roof down: on each floor a left and a right wing, and in each wing the windows of its apps. An app keeps
#: its window for good: where something is, is part of knowing what it is.
HOUSE: tuple[tuple[tuple[str, dict[str, str], tuple[str, ...]], ...], ...] = (
    (("write", {"es": "Escribir", "en": "Writing"}, ("writer", "cicero", "drucker")),
     ("voice", {"es": "Voz", "en": "Voice"}, ("boltagon", "hyde", "dorian"))),
    (("image", {"es": "Imagen", "en": "Pictures"}, ("prospero", "daguerre", "baird", "kinect-hoard")),
     ("pieces", {"es": "Piezas", "en": "Pieces"}, ("vulcan", "phidias", "nikias", "seurat"))),
    (("know", {"es": "Saber", "en": "Knowledge"}, ("mopple", "links", "magellan", "atlas")),
     ("data", {"es": "Datos", "en": "Data"}, ("nightingale", "dantzig", "maxwell", "shannon"))),
    (("study", {"es": "Estudiar", "en": "Study"}, ("hypatia", "darwin", "coase")),
     ("home", {"es": "Casa", "en": "Home"}, ("homehoard", "cookhoard", "people"))),
    (("papers", {"es": "Papeles y dinero", "en": "Papers and money"}, ("kafka", "ledger", "mercator")),
     ("mail", {"es": "Correo y compras", "en": "Mail and shopping"}, ("hermes", "jobhunter"))),
    (("play", {"es": "Jugar", "en": "Play"}, ("gamerhoard", "silver")),
     ("code", {"es": "Código y modelos", "en": "Code and models"}, ("vitruvius", "gargantua", "talos", "pygmalion", "prometheus"))),
)
WINGS = {wing: name for floor in HOUSE for wing, name, _apps in floor}
#: Where an app nobody placed goes, by the first material it holds.
WING_OF_TYPE = {"text": "write", "document": "write", "deck": "write", "quote": "know", "page": "know", "link": "know", "card": "study",
                "image": "image", "video": "image", "audio": "voice", "voice": "voice", "mesh": "pieces", "print": "pieces", "table": "data",
                "expense": "papers", "deadline": "papers", "task": "papers", "product": "mail", "contact": "home", "item": "home", "recipe": "home",
                "place": "home", "game": "play", "code": "code", "design": "code", "style": "code", "model": "code", "character": "write"}
#: Places that are not apps: the shaft, the cellar and what is outside the house.
OUTSIDE = ("faustus", "agora", "hub", "model", "web", "mail", "you", "machine")

KINDS = ("call", "web", "turn", "job", "made", "thing", "agent", "mail", "notice", "power", "gpu", "wait", "stall", "rule", "news", "move")
#: Kinds that deserve a mark of their own in the day, not only a count in its minute.
MARKED = frozenset({"job", "made", "thing", "power", "gpu", "wait", "stall", "move", "agent"})
_PERSON = ("ui", "person", "me", "hub-page")
_JOB = re.compile(r"^(?P<app>[a-z0-9_\-]+)\.job\.(?P<state>queued|started|progress|paused|done|failed|cancelled)$")
_URI = re.compile(r"^hoard://([a-z0-9_-]+)/")
_ARROW = re.compile(r"\s*→\s*[\w./ -]+$")
#: Bus machinery that says nothing about what the family does.
SILENT = frozenset({"hub.screens.news", "agora.usage.reported", "agora.agent.heartbeat", "hub.manifest.reloaded", "hub.summary.changed", "hub.repos.scan",
                    "hub.repos.fetch", "hub.repos.push_command", "hub.lane.acquired", "hub.lane.released", "hub.lane.expired", "hub.fleet.changed",
                    "hub.mode.saved", "hub.job.ran", "hub.sphere.changed", "tray.changed", "digest.item", "notify.held", "work.failed", "web.open",
                    "web.open.done", "proposal.changed", "hub.today.digest", "agent.undo", "waiting.changed", "faults.changed", "faustus.turn.ended"})


def app_of(uri: Any) -> str:
    """The app of a ``hoard://`` address, or ''."""
    found = _URI.match(str(uri or ""))
    return found.group(1) if found else ""


def _num(value: Any) -> float:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0.0


def _text(value: Any, limit: int = 140) -> str:
    return " ".join(str(value or "").split())[:limit]


def plain_title(title: Any) -> str:
    """The title of a conversion without the arrow that says where it goes («The lamp → deck»): that is said apart."""
    return _ARROW.sub("", _text(title))


def who_asks(name: Any, home: Callable[[str], tuple[str, str]]) -> str:
    """The place of whoever signs a call: an app, the person, the Hub itself or, when nobody in the house has that name, an agent."""
    name = str(name or "").strip().lower()
    if name in OUTSIDE:
        return name
    if name in _PERSON:
        return "you"
    return "hub" if name in ("", "unknown") else (home(name)[0] or "agora")


def whose_turn(origin: Any, home: Callable[[str], tuple[str, str]]) -> str:
    """Who a turn of Faustus is for: the person, an app, an agent, or itself (also when an older one does not say)."""
    kind, name = (str(origin.get("kind") or ""), str(origin.get("name") or "").lower()) if isinstance(origin, dict) and origin else ("own", "")
    return "you" if kind in ("", "person") else name if home(name)[0] else "agora" if kind == "agent" else "faustus"


def moves_of(event: dict[str, Any], home: Callable[[str], tuple[str, str]]) -> list[dict[str, Any]]:
    """The moves an event stands for. ``home(app id)`` gives ``(place, module)``: the app that has the window, and the module
    inside it when they differ."""
    kind, src = str(event.get("type") or ""), str(event.get("source") or "")
    data = event.get("data") if isinstance(event.get("data"), dict) else {}
    ts = _num(event.get("ts")) or time.time()
    if kind in SILENT:
        return []

    def move(k: str, a: str, b: str, what: str = "", *, ok: bool = True, dur: float = 0.0, **more: Any) -> dict[str, Any]:
        (pa, va), (pb, vb) = place(a), place(b)
        out = {"t": round(ts, 3), "d": round(max(0.0, dur), 3), "k": k, "a": pa, "b": pb, "w": what, "ok": 1 if ok else 0, "n": 1}
        via = vb or va
        if via:
            out["via"] = via
        out.update({key: value for key, value in more.items() if value not in (None, "", 0)})
        return out

    def place(name: str) -> tuple[str, str]:
        name = str(name or "").strip().lower()
        if name in OUTSIDE:
            return name, ""
        if name in _PERSON:
            return "you", ""
        found = home(name) if name else ("", "")
        return found if found[0] else ("hub", "")

    def asker() -> str:          # the name itself when it is an app, so the module inside it is not lost
        name = data.get("caller")
        return "agora" if who_asks(name, home) == "agora" else name

    if kind == "hub.call":
        return [move("call", asker(), data.get("app"), _text(data.get("tool"), 80), ok=data.get("ok") is not False,
                     dur=_num(data.get("ms")) / 1000, e=_text(data.get("error")) or None)]
    if kind == "agent.call":
        # A call that came through the Hub is already there as ``hub.call``; what is left was asked to the app directly.
        caller = str(data.get("caller") or "").strip().lower()
        if caller in ("", "hub", "ui", "hub-tool", "unknown") or (caller not in OUTSIDE and home(caller)[0]):
            return []
        return [move("call", caller if caller in OUTSIDE else "agora", src, _text(data.get("tool"), 80), ok=data.get("ok") is not False,
                     dur=_num(data.get("ms")) / 1000)]
    if kind == trace.EVENT_TYPE:
        # The same goes for the span of a proxied tool call; the stages inside an app (transcribe, speak...) are only here.
        if data.get("label_en") == trace.LABELS["call"][1]:
            return [move("call", asker(), data.get("callee"), _text(data.get("operation"), 80), ok=data.get("outcome") not in ("error", "timeout"),
                         dur=_num(data.get("duration_ms")) / 1000, span=1)]
        return [move("call", asker(), data.get("callee"), _text(data.get("operation"), 80), ok=data.get("outcome") not in ("error", "timeout"),
                     dur=_num(data.get("duration_ms")) / 1000)]
    if kind == "hub.link.chat":
        return [move("turn", data.get("app"), "model", _text(data.get("model"), 80), ok=data.get("ok") is not False, dur=_num(data.get("ms")) / 1000,
                     tok=int(_num(data.get("tokens")))or None, e=_text(data.get("error")) or None)]
    if kind in ("faustus.turn.completed", "faustus.turn.started"):
        origin = data.get("origin") if isinstance(data.get("origin"), dict) else {}
        status = str(data.get("status") or "ok")
        return [move("turn", whose_turn(origin, home), "faustus", _text(data.get("model"), 80), ok=status != "error", dur=_num(data.get("duration_s")),
                     tok=int(_num(data.get("input_tokens")) + _num(data.get("output_tokens"))) or None, id=_text(data.get("session_id"), 80) or None,
                     x=_text(origin.get("label")) or None, st="start" if kind.endswith("started") else None)]
    if kind in ("web.fetch", "web.search"):
        return [move("web", asker(), "web", "search" if kind == "web.search" else "read", ok=data.get("ok") is not False,
                     dur=_num(data.get("ms")) / 1000, x=_text(data.get("host"), 80) or None)]
    if kind == "mail.received" or kind == "chat.received":
        return [move("mail", "mail", "hub", "chat" if kind.startswith("chat") else "mail", x=_text(data.get("subject") or data.get("title")) or None)]
    if kind == "notify.sent":
        return [move("notice", data.get("app") or src, "you", _text(data.get("priority"), 20), x=_text(data.get("title")) or None)]
    job = _JOB.match(kind)
    if job:
        app, state = job.group("app"), job.group("state")
        if state == "progress":
            return []
        return [move("job", app, app, state, ok=state != "failed", x=_text(data.get("title")) or None, id=_text(data.get("job_id"), 80) or None,
                     dur=_num(data.get("elapsed_s")), e=_text(data.get("error")) or None)]
    if kind == "materials.converted":
        a, b = app_of(data.get("from")) or "you", str(data.get("app") or app_of(data.get("result")) or "hub")
        return [move("made", a, b, _text(data.get("type"), 60), x=plain_title(data.get("title")) or None, u=_text(data.get("result"), 400) or None, f=_text(data.get("from"), 400) or None,
                     id=_text(data.get("id"), 80) or None)]
    if kind == "materials.failed":
        failed = str(data.get("state") or "failed") == "failed"
        return [move("made" if failed else "wait", "hub", "hub" if failed else "you", _text(data.get("state"), 20), ok=False if failed else True,
                     x=plain_title(data.get("title")) or None, id=_text(data.get("id"), 80) or None, e=_text(data.get("error")) or None)]
    if kind == "refs.linked":
        a, b = app_of(data.get("from")), app_of(data.get("to"))
        return [move("news", a, b, "link")] if a and b and a != b else []
    if kind in ("hub.app.started", "hub.app.stopped", "hub.keepalive.started"):
        on = not kind.endswith("stopped")
        return [move("power", data.get("by") if data.get("by") in _PERSON else "hub", data.get("app"), "on" if on else "off",
                     ok=data.get("ok") is not False and data.get("ready") is not False, e=_text(data.get("error")) or None)]
    if kind in ("hub.faustus.started", "hub.faustus.stopped"):
        return [move("power", "hub", "faustus", "on" if kind.endswith("started") else "off")]
    if kind == "hub.placement.changed":
        return [move("move", "machine", "faustus", _text(data.get("location"), 40), ok=data.get("ok") is not False)]
    if kind.startswith("hub.lease."):
        what = kind.rsplit(".", 1)[1]
        if what not in ("granted", "released"):
            return []
        return [move("gpu", data.get("owner"), "machine", what, x=_text(data.get("purpose")) or None, id=_text(data.get("lease_id"), 80) or None,
                     gpu=data.get("gpu") if isinstance(data.get("gpu"), int) else None)]
    if kind in ("hub.calls.stopped", "hub.calls.resumed"):
        return [move("stall", data.get("caller") or "hub", data.get("app"), "held" if kind.endswith("stopped") else "resumed", ok=kind.endswith("resumed"),
                     x=_text(data.get("tool")) or None, e=_text(data.get("error")) or None, id=_text(data.get("id"), 80) or None)]
    if kind in ("order.started", "order.done", "order.piece.stopped"):          # its pieces are told by their conversions
        begun, title, key = kind == "order.started", _text(data.get("title")) or None, _text(data.get("order"), 80) or None
        return [move("news", "you", "hub", kind, x=title, id=key) if begun else move("wait", "hub", "you", kind, x=title, id=key, e=_text(data.get("error")) or None)]
    if kind in ("capture.placed", "blender.returned"):          # what the person hands in goes from them to the app that keeps it
        return [move("made", "you", data.get("app"), kind.split(".")[0], x=_text(data.get("title")) or None, u=_text(data.get("uri"), 400) or None)]
    if kind in ("capture.waiting", "shortcut.waiting"):
        return [move("wait", "hub", "you", kind, x=_text(data.get("title")) or None)]
    if kind == "shortcut.ran":
        name = data.get("name")
        return [move("rule", "hub", "hub", "shortcut", ok=data.get("ok") is not False, x=_text(name.get("es") if isinstance(name, dict) else name) or None)]
    if kind == "hub.rule.ran":
        return [move("rule", str(data.get("event_type") or "").split(".")[0] or "hub", "hub", "rule", ok=data.get("ok") is not False, x=_text(data.get("name")) or None)]
    if kind in ("proposal.ready", "night.ready", "night.piece.ready", "proposal.closed"):
        if kind == "proposal.closed":
            return [move("wait", "you", app_of(data.get("uri")) or src, "decided")]
        return [move("wait", app_of(data.get("uri")) or ("faustus" if kind.startswith("night") else src), "you", kind,
                     x=_text(data.get("title")) or None, u=_text(data.get("uri"), 400) or None)]
    if kind.startswith("agora."):
        parts = kind.split(".")
        if parts[1] in ("task", "message", "thread", "order", "review"):
            who = str(data.get("agent") or data.get("by") or data.get("author") or "")
            return [move("agent", "agora", "agora", ".".join(parts[1:]), x=_text(data.get("title")) or None, id=_text(data.get("task_id"), 20) or None,
                         who=_text(who, 60) or None, space=_text(data.get("space_id"), 60) or None)]
        return []
    if kind.startswith(("hub.backup", "hub.brain", "hub.disk", "hub.apps.", "hub.service", "purchases.", "hub.mode")):
        return [move("news", "hub", "hub", kind, ok=not kind.endswith("failed"), x=_text(data.get("title")) or None)]
    if src and src != "hub" and "." in kind:
        return [move("news", src, src, kind, ok=not kind.endswith((".failed", ".error")), x=_text(data.get("title") or data.get("name")) or None,
                     u=_text(data.get("uri"), 400) or None)]
    return []


class Dedupe:
    """A call through the Hub leaves up to three records (the Hub's, the proxy's span, the app's own). One is kept."""

    WINDOW_S = 6.0

    def __init__(self) -> None:
        self._calls: dict[tuple[str, str], float] = {}

    def fresh(self, move: dict[str, Any]) -> bool:
        if move["k"] != "call":
            return True
        pair = (move["a"], move["b"])
        if move.pop("span", None):
            return abs(move["t"] - self._calls.get(pair, 0.0)) > self.WINDOW_S
        self._calls[pair] = move["t"]
        if len(self._calls) > 4000:
            self._calls = {p: t for p, t in self._calls.items() if move["t"] - t < 60}
        return True


class Past:
    """What went on in a stretch of time, read from the records there already are: the bus (``events.py``: its rows, and by the
    minute where they were pruned) and what changed in each thing (``desk.py``). Nothing of its own is kept."""

    #: Rows of the bus that say when an app was open.
    OPENED = ("hub.app.started", "hub.app.stopped", "hub.keepalive.started", "hub.faustus.started", "hub.faustus.stopped")
    PAGE = 2000
    MOST = 24000

    def __init__(self, events: Any, home: Callable[[str], tuple[str, str]], changes: Callable[[float, float], list[dict[str, Any]]], *,
                 now: Callable[[], float] = time.time):
        self._events, self._home, self._changes, self._now = events, home, changes, now

    def first(self) -> Optional[float]:
        return self._events.first_ts()

    def _said(self, since: float, until: float) -> Iterable[dict[str, Any]]:
        """The ordinary events of a stretch: everything but the machinery, which comes by the minute."""
        last, seen = 0, 0
        skip = tuple({*COUNTED, *INTERNAL_TYPES, *SILENT, trace.EVENT_TYPE})
        while seen < self.MOST:
            rows = self._events.query(since_id=last, since_ts=since, until_ts=until, exclude_types=skip, limit=self.PAGE, newest_first=False)
            if not rows and not last:
                return
            yield from rows
            seen += len(rows)
            if len(rows) < self.PAGE:
                return
            last = rows[-1]["id"]

    def moves(self, since: float, until: float) -> Iterable[dict[str, Any]]:
        """Every move of a stretch; those of the machinery stand for a minute (``n``, ``bad`` of them failed)."""
        for row in self._events.minutes(since, until):
            whole = {"type": row["type"], "source": row["source"], "ts": row["ts"] + 30, "data": {
                **row["data"], "ok": row["bad"] < row["n"], "ms": row["ms"], "duration_s": row["ms"] / 1000, "input_tokens": row["tokens"]}}
            for m in moves_of(whole, self._home):
                yield {**m, "n": row["n"], "bad": row["bad"]}
        for event in self._said(since, until):
            for m in moves_of(event, self._home):
                yield {**m, "bad": 0 if m["ok"] else 1}
        for c in self._changes(since, until):
            window, module = self._home(c.get("app") or "")
            if window and not c.get("gone"):
                yield {"t": float(c["ts"]), "d": 0.0, "k": "thing", "a": window, "b": window, "w": str(c.get("type") or ""), "ok": 1, "n": 1, "bad": 0,
                       "x": str(c.get("title") or "")[:140], "u": c.get("uri") or "", **({"new": 1} if c.get("new") else {}), **({"via": module} if module else {})}

    def day(self, since: float, until: float, step: int = 60) -> dict[str, Any]:
        """A stretch small enough to send: ``rows`` is ``[bin, kind, from, to, count, seconds, failed, tokens]`` with the kinds and
        places as positions in ``kinds`` and ``places``; ``marks`` are the moves that deserve one of their own; ``open`` says how the
        apps were at the start and ``changes`` when that changed."""
        step = max(60, int(step // 60) * 60)
        bins: dict[tuple[int, str, str, str], list[float]] = {}
        marks: list[dict[str, Any]] = []
        for m in self.moves(since, until):
            if m.get("st") == "start":
                continue
            row = bins.setdefault((int(m["t"] // step), m["k"], m["a"], m["b"]), [0, 0.0, 0, 0])
            row[0] += m["n"]
            row[1] += m["d"]
            row[2] += m["bad"]
            row[3] += m.get("tok") or 0
            if m["k"] in MARKED:
                marks.append({k: v for k, v in m.items() if k not in ("n", "bad")})
        kinds: dict[str, int] = {}
        places: dict[str, int] = {}
        rows = [[b * step, kinds.setdefault(k, len(kinds)), places.setdefault(a, len(places)), places.setdefault(c, len(places)), int(n), round(s, 2), int(bad), int(tok)]
                for (b, k, a, c), (n, s, bad, tok) in sorted(bins.items())]
        marks.sort(key=lambda m: m["t"])
        opened, changes = self.states(since, until)
        return {"since": since, "until": until, "step": step, "kinds": list(kinds), "places": list(places), "rows": rows, "marks": marks[-3000:], "open": opened, "changes": changes}

    def states(self, since: float, until: float) -> tuple[dict[str, str], list[dict[str, Any]]]:
        """How each app was at the start of a stretch, as far as the bus says, and every change inside it."""
        opened: dict[str, str] = {}
        changes = []
        for event in reversed(self._events.query(type="|".join(self.OPENED), until_ts=until, limit=self.PAGE)):
            for m in moves_of(event, self._home):
                if m["k"] != "power" or not m["ok"]:
                    continue
                if event["ts"] <= since:
                    opened[m["b"]] = m["w"]
                else:
                    changes.append({"t": event["ts"], "app": m["b"], "state": m["w"]})
                    opened.setdefault(m["b"], "off" if m["w"] == "on" else "on")      # it changed to this, so it was the other thing
        return opened, changes

    def totals(self, since: float, until: float, *, kind: str = "", place: str = "") -> list[dict[str, Any]]:
        """Counts per pair of places in a stretch, most first."""
        found: dict[tuple[str, str, str], dict[str, Any]] = {}
        for m in self.moves(since, until):
            if (kind and m["k"] != kind) or (place and place not in (m["a"], m["b"])) or m.get("st") == "start":
                continue
            row = found.setdefault((m["k"], m["a"], m["b"]), {"k": m["k"], "a": m["a"], "b": m["b"], "n": 0, "s": 0.0, "bad": 0, "tok": 0, "last": 0.0})
            row["n"] += m["n"]
            row["s"] = round(row["s"] + m["d"], 2)
            row["bad"] += m["bad"]
            row["tok"] += m.get("tok") or 0
            row["last"] = max(row["last"], m["t"])
        return sorted(found.values(), key=lambda r: -r["n"])[:400]


def fold(moves: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Moves of the same kind, pair and outcome that come together, as one with its count."""
    out: dict[tuple[Any, ...], dict[str, Any]] = {}
    for m in moves:
        key = (m["k"], m["a"], m["b"], m["w"], m["ok"], m.get("via"), m.get("st"), m.get("id"))
        held = out.get(key)
        if held is None:
            out[key] = dict(m)
        else:
            held["n"] += m.get("n", 1)
            held["t"] = max(held["t"], m["t"])
            held["d"] = max(held["d"], m["d"])
            if m.get("tok"):
                held["tok"] = held.get("tok", 0) + m["tok"]
    return list(out.values())


__all__ = ["HOUSE", "WINGS", "WING_OF_TYPE", "OUTSIDE", "KINDS", "MARKED", "moves_of", "app_of", "Dedupe", "Past", "fold"]

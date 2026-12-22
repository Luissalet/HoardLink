"""The crew of the orders: starts every piece as soon as what it comes from is there, looks at it, and does it again when it
is weak, before the person sees it.

One thread hands out the work; each piece is made in a thread of its own out of conversions of the ``materials`` facet (the
piece, what is added to it, what finishes it), whose state is on disk, so a closed Hub goes on where it was. Nothing waits for a
decision: what follows is made from the piece as it came out, and made again if the person asks for it otherwise.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from typing import Any, Optional

from ..fam_materials import split_type
from .order_checks import look
from .order_words import fold

logger = logging.getLogger("hoard_hub.orders")

AT_ONCE = 4                    # pieces being made at the same time
HEAVY_AT_ONCE = 2              # of them, those that need a model or the graphics card (their own servers queue the rest)
TRIES = 3                      # times a piece is made before it is shown as it is, or given up
TICK_S = 2.0
_PASSING = ("did not start", "still starting", "not running", "app_away", "HTTP 503", "connection", "timed out")

_NO_MODEL = re.compile(r"no_model|no (?:local |language )*model|model\w* (?:is |are )?(?:not |un)(?:running|available|loaded|reachable)|none is resident|no llama\.cpp|no hay (?:ning[uú]n )?modelo|llm_(?:un|not_)", re.I)
#: The same, said of a language model in so many words: it counts for any step (another way to the piece may think where the first did not).
_NO_WRITER = re.compile(r"no language model|language model (?:is |did |does )?not|llm unavailable|hace falta el modelo de lenguaje|sin modelo de lenguaje", re.I)
#: A piece that waits for a model looks again this often, and gives up after a day.
HOLD_S, HOLD_MOST_S = 120.0, 86400.0

#: Where the title of a thing is read on it.
READ_ON = frozenset({"deck", "document", "page", "video", "text", "audio", "product"})


class Changed(Exception):
    """The person changed the piece, or stopped the order, while it was being made."""


class Crew:
    def __init__(self, facet: Any):
        self.facet, self.hub = facet, facet.hub
        self._lock = threading.RLock()
        self._making: dict[tuple[str, str], tuple[int, bool]] = {}      # (order, piece) -> (version, heavy)
        self._wake = threading.Event()
        self._thread: Optional[threading.Thread] = None

    @property
    def closing(self) -> bool:
        return self.facet.closing.is_set()

    @property
    def runner(self) -> Any:
        return self.hub.facet("materials").runner

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="hub-orders", daemon=True)
        self._thread.start()

    def wake(self) -> None:
        self._wake.set()

    def busy(self) -> int:
        return len(self._making)

    # -- handing out ------------------------------------------------------------------------------------------------------------
    def _loop(self) -> None:
        while not self.closing:
            self._wake.wait(TICK_S if self._making else 20.0)
            self._wake.clear()
            if self.closing:
                return
            try:
                self.hand_out()
            except Exception:  # noqa: BLE001 - the next round tries again
                if not self.closing:
                    logger.exception("the orders could not be handed out")

    def hand_out(self) -> None:
        for order in self.facet.live():
            pieces = {p["id"]: p for p in order["pieces"]}
            for piece in order["pieces"]:
                if piece["state"] not in ("waiting", "making") or any(not self._there(pieces.get(a)) for a in piece["after"]):
                    continue
                if piece["state"] == "waiting" and ((piece.get("work") or {}).get("hold") or {}).get("until", 0) > time.time():
                    continue
                with self._lock:
                    key, heavy = (order["id"], piece["id"]), self._heavy(piece)
                    if key in self._making or len(self._making) >= AT_ONCE or (heavy and sum(1 for _, h in self._making.values() if h) >= HEAVY_AT_ONCE):
                        continue
                    self._making[key] = (piece["version"], heavy)
                threading.Thread(target=self._work, args=(order["id"], piece["id"], piece["version"]), name=f"order-{order['id']}-{piece['id']}", daemon=True).start()

    @staticmethod
    def _there(piece: Optional[dict[str, Any]]) -> bool:
        return piece is not None and piece["state"] in ("ready", "kept") and bool(piece.get("result"))

    @staticmethod
    def _heavy(piece: dict[str, Any]) -> bool:
        return any(set(s.get("needs") or []) & {"gpu", "model"} for s in piece["steps"])

    def _work(self, order_id: str, piece_id: str, version: int) -> None:
        try:
            self.make(order_id, piece_id, version)
        except Changed:
            pass
        except Exception as exc:  # noqa: BLE001 - said on the piece
            if not self.closing:
                logger.exception("piece %s of %s stopped", piece_id, order_id)
                self.facet.piece_stopped(order_id, piece_id, version, {"es": "Se ha parado por un fallo del Hub", "en": "It stopped because of a failure in the Hub"}, detail=f"{type(exc).__name__}: {exc}")
        finally:
            with self._lock:
                self._making.pop((order_id, piece_id), None)
            self.wake()

    # -- one piece ------------------------------------------------------------------------------------------------------------------
    def _now(self, order_id: str, piece_id: str, version: int) -> tuple[dict[str, Any], dict[str, Any]]:
        """The order and the piece as they are, or :class:`Changed` when this version is no longer wanted."""
        order = self.facet.order(order_id)
        piece = next((p for p in (order or {}).get("pieces", ()) if p["id"] == piece_id), None)
        if self.closing or order is None or piece is None or piece["version"] != version or piece["state"] not in ("waiting", "making"):
            raise Changed()
        return order, piece

    def make(self, order_id: str, piece_id: str, version: int) -> None:
        order, piece = self._now(order_id, piece_id, version)
        work = dict(piece.get("work") or {})
        since = (work.get("hold") or {}).get("since") or time.time()
        cut = piece["state"] == "making"                                     # it was being made when the Hub, and often the app, were closed
        if not cut:
            work = {"try": 1, "stage": "main", "jobs": {}, "avoid": [], "tell": []}
            self.facet.set_piece(order_id, piece_id, version, state="making", work=work, started=time.time(), finished=None, error=None, asks=None, made_from=self._revisions(order, piece))
            self.hub.events.emit("order.piece.started", {"order": order_id, "piece": piece_id, "title": piece["title"]})
        while True:
            result, trouble = self._convert(order_id, piece_id, version, work)
            order, piece = self._now(order_id, piece_id, version)
            if trouble is None:
                work["stage"] = "check"
                self.facet.set_piece(order_id, piece_id, version, work=work)
                checks = look(self.hub, piece, result, self._details(order, piece), params={**order["params"], **piece.get("params", {})}, lang=order["lang"])
                order, piece = self._now(order_id, piece_id, version)
                weak = [n for n in checks["notes"] if n["ok"] is False]
                if not weak or work["try"] >= TRIES or not self._can_better(piece, work, weak):
                    self._learn(piece, weak, work, worked=not weak)
                    return self.facet.piece_ready(order_id, piece_id, version, result, checks, work)
                self._learn(piece, weak, work, worked=False)
                work["tell"] = list(dict.fromkeys([*work["tell"], *(n["fix"] for n in weak if n.get("fix"))]))
                if not piece["says"] and work["try"] > 1:
                    self._other_way(order, piece, work, piece["steps"][-1]["step"])
                self.facet.weak(order_id, piece, result, checks, work["try"])
            elif self._no_model(piece, trouble) and time.time() - since < HOLD_MOST_S:
                hold = {"since": since, "until": time.time() + HOLD_S, "why": {"es": "Espera a que haya un modelo de lenguaje en marcha", "en": "Waits for a language model to be running"}}
                self.facet.set_piece(order_id, piece_id, version, state="waiting", work={"hold": hold}, started=None)
                return self.hub.events.emit("order.changed", {"order": order_id, "what": "held", "pieces": [piece_id]})
            elif cut and not trouble.get("asks"):                               # what fails for having been cut short is not the fault of the way it was made
                cut, work = False, {**work, "stage": "main", "jobs": {}}
                self.facet.set_piece(order_id, piece_id, version, work=work)
                continue
            elif trouble.get("asks"):
                return self.facet.piece_stopped(order_id, piece_id, version, trouble["error"], asks=trouble["asks"], detail=trouble.get("detail", ""))
            elif work["try"] >= TRIES or not trouble.get("again"):
                other = work["try"] < TRIES and self._other_way(order, piece, work, trouble.get("step"))
                if not other:
                    return self.facet.piece_stopped(order_id, piece_id, version, trouble["error"], detail=trouble.get("detail", ""))
            work = {**work, "try": work["try"] + 1, "stage": "main", "jobs": {}}
            self.facet.set_piece(order_id, piece_id, version, work=work)
            if trouble is not None:
                self.facet.closing.wait(min(20.0, 2.0 * work["try"]))

    @staticmethod
    def _no_model(piece: dict[str, Any], trouble: dict[str, Any]) -> bool:
        """Whether a step that thinks found nobody to think with: the piece waits for one instead of making do with something else."""
        said = str(trouble.get("detail") or "")
        needs = any("model" in (s.get("needs") or []) for s in piece["steps"])
        return bool(_NO_WRITER.search(said)) or needs and bool(_NO_MODEL.search(said))

    def _called(self, order: dict[str, Any], piece: dict[str, Any]) -> str:
        """The title its app gets. Where the title is read on the thing itself (a deck, a poster, a video, a listing) it is that of what it is
        about; for the rest, which only are kept by it, their own («Figura de Inés Varela»)."""
        about = next((t for t in order["things"] if t["id"] == self.facet._subject(order, piece)), None)
        kind = str(piece["type"]).partition("/")[0]
        if about is None and kind == "image":                                  # drawn from the sentence: what is written on it is only what it says between quotes
            quoted = re.search(r"[«“\"]([^«»“”\"]{2,80})[»”\"]", order["words"])
            return quoted.group(1).strip() if quoted else " "
        shown = kind in READ_ON or (kind == "image" and str((about or {}).get("type") or "").partition("/")[0] in ("text", "document", "page", "deck", "quote"))
        return str((about or {}).get("title") or piece["title"]) if shown else piece["title"]

    def _convert(self, order_id: str, piece_id: str, version: int, work: dict[str, Any]) -> tuple[Optional[dict[str, Any]], Optional[dict[str, Any]]]:
        """The conversions of a piece, one after another: ``(result, None)`` or ``(None, trouble)``."""
        order, piece = self._now(order_id, piece_id, version)
        route = work.get("route") or piece["route"]
        stages = [("main", piece["from"], route, None)] + [(f"add{i}", a["from"], a["route"], "main") for i, a in enumerate(piece["adds"])]
        if piece["finish"] and not work.get("route"):
            stages.append(("finish", None, piece["finish"], "main"))
        held: Optional[dict[str, Any]] = None
        for name, source, way, into in stages:
            job = work["jobs"].get(name)
            if job is None:
                order, piece = self._now(order_id, piece_id, version)
                args = self._source(order, held if name == "finish" else source)
                if args is None:
                    return None, {"error": {"es": "Lo que hacía falta ya no está", "en": "What it needed is no longer there"}}
                args.update(route=way, title=self._called(order, piece), lang=order["lang"], args=dict(piece.get("args") or {}))
                if order.get("project"):
                    args["project"] = order["project"]
                if into and name != "finish":
                    args["into"] = held["uri"] if held and held.get("uri") else ""
                if name in ("main", "finish"):
                    args["say"] = self.brief(order, piece, work)
                begun = self.runner.convert(args, by="orders")
                if begun.get("reason") in ("route_gone", "other_start") and name == "main":     # an app changed its tools: the best way there is now
                    begun = self.runner.convert({**{k: v for k, v in args.items() if k != "route"}, "to": piece["type"]}, by="orders")
                if not begun.get("ok") and into and name != "finish":
                    work.setdefault("left_out", []).append({"n": name, "error": str(begun.get("error") or "")[:200]})
                    continue
                if not begun.get("ok"):
                    return None, {"error": self._plain(begun.get("error")), "detail": str(begun.get("error") or ""), "step": way}
                if begun.get("state") == "needs_input":
                    return None, {"asks": begun.get("asks") or [], "error": {"es": "Falta un dato", "en": "A detail is missing"}}
                job = work["jobs"][name] = begun["id"]
                work["stage"] = name
                self.facet.set_piece(order_id, piece_id, version, work=work)
            done = self._wait(order_id, piece_id, version, job, confirm=name not in (work.get("confirmed") or []))
            if done["state"] != "done":
                failed = next((s for s in done.get("steps") or [] if s.get("error")), {})
                error = str(done.get("error") or "")
                if done["state"] == "needs_input":
                    return None, {"asks": done.get("asks") or [], "error": {"es": "Falta un dato", "en": "A detail is missing"}, "detail": error}
                if into and name != "finish":
                    work.setdefault("left_out", []).append({"n": name, "error": error[:200]})      # the piece is worth showing without it
                    continue
                return None, {"error": self._plain(error, failed.get("app_name")), "detail": error, "step": (failed.get("app") or "") + ":" + (failed.get("tool") or ""),
                              "again": any(p in error for p in _PASSING)}
            if name in ("main", "finish"):
                held = done["result"]
            elif held is not None and held.get("uri"):
                held = {**held, "revision": (done["result"] or {}).get("revision") or held.get("revision")}
        return held, None

    def _source(self, order: dict[str, Any], source: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
        """Where a conversion starts: a thing in front, the result of another piece, or the sentence itself."""
        if source is None:
            return None
        if source.get("words"):
            return {"text": order["words"], "type": "text/plain"}
        if source.get("thing"):
            held = next((t for t in order["things"] if t["id"] == source["thing"]), None)
        elif source.get("piece"):
            held = next((p.get("result") for p in order["pieces"] if p["id"] == source["piece"]), None)
        else:
            held = source
        if not held:
            return None
        if held.get("uri"):
            return {"uri": held["uri"]}
        return {k: held[k] for k in ("path", "text", "url", "type") if held.get(k)}

    def _wait(self, order_id: str, piece_id: str, version: int, job: str, *, confirm: bool) -> dict[str, Any]:
        """Until a conversion ends. One cut short goes on; a lost answer is asked for again once, since what it makes is new
        and can be discarded."""
        resumed = 0
        while True:
            shown = self.runner.wait(job, 4.0)
            state = shown.get("state")
            if state == "waiting" and resumed < 3:
                resumed += 1
                self.runner.resume({"id": job})
            elif state == "needs_confirm" and confirm:
                confirm = False
                self.runner.resume({"id": job, "confirm": True})
            elif state in ("done", "failed", "needs_input", "needs_confirm") or not shown.get("ok"):
                return shown if shown.get("ok") else {"state": "failed", "error": shown.get("error") or "the conversion is gone"}
            self._now(order_id, piece_id, version)
            if self.closing:
                raise Changed()

    # -- what each one is told ---------------------------------------------------------------------------------------------------------
    def brief(self, order: dict[str, Any], piece: dict[str, Any], work: Optional[dict[str, Any]] = None) -> str:
        """What the tool reads: what was asked of this piece, what nothing may lose, what the person changed and what was
        learnt from the tries before."""
        es = order["lang"] == "es"
        lines = [piece.get("words") or order["words"]]
        for d in order["details"]:                                             # the dress was red when it was ordered and is blue now
            for old in d.get("was") or []:
                lines[0] = re.sub(re.escape(old), d["text"], lines[0], flags=re.I)
        first = fold(lines[0])
        details = [d["text"] for d in self._details(order, piece) if fold(d["text"]) not in first]
        if details:
            lines.append(("Que no falte: " if es else "It must have: ") + "; ".join(details) + ".")
        notes = [n["text"] for n in piece.get("notes") or []]
        if notes:
            lines.append(("Cambia esto: " if es else "Change this: ") + "; ".join(notes) + ".")
        tell = [t for t in (work or {}).get("tell") or [] if fold(t) not in fold(" ".join(lines))]
        tell += [t for t in self.facet.lessons(piece) if fold(t) not in fold(" ".join([*lines, *tell]))]
        if tell:
            lines.append(("Cuida: " if es else "Take care of: ") + "; ".join(tell) + ".")
        return "\n".join(line for line in lines if line.strip())[:4000]

    @staticmethod
    def _details(order: dict[str, Any], piece: dict[str, Any]) -> list[dict[str, Any]]:
        """The agreed details a piece has to carry: those of the order, for what shows or tells the same subject."""
        return order["details"] if split_type(piece["type"])[0] in ("image", "video", "mesh", "design", "text", "deck", "document") else []

    def _revisions(self, order: dict[str, Any], piece: dict[str, Any]) -> dict[str, str]:
        """What it is about to be made from, and at which revision."""
        out = {}
        for ref in [piece["from"], *(a["from"] for a in piece["adds"])]:
            key = ref.get("thing") or ref.get("piece")
            held = next((t for t in order["things"] if t["id"] == key), None) or next(({**(p.get("result") or {}), "version": p["version"]} for p in order["pieces"] if p["id"] == key), None)
            if held:
                row = self.hub.facet("materials").look(held["uri"]) if held.get("uri") else None
                out[key] = str((row or {}).get("revision") or held.get("revision") or held.get("version") or "")
        return out

    # -- doing better ----------------------------------------------------------------------------------------------------------------------
    def _can_better(self, piece: dict[str, Any], work: dict[str, Any], weak: list[dict[str, Any]]) -> bool:
        """Whether another try can come out otherwise: the tool listens, or there is another way."""
        if (piece["says"] and any(n.get("fix") for n in weak)) or (self._heavy(piece) and work["try"] == 1):
            return True                                                        # a model never gives the same twice
        order = self.facet.order(piece["order"])
        return bool(order) and self._other_way(order, piece, work, piece["steps"][-1]["step"] if piece["steps"] else None)

    def _other_way(self, order: dict[str, Any], piece: dict[str, Any], work: dict[str, Any], failed: Optional[str]) -> bool:
        """Take the next best way that does not go through what failed."""
        if failed:
            work["avoid"] = list(dict.fromkeys([*work["avoid"], failed]))
        route = self.facet.another_route(order, piece, [*work["avoid"], *([] if not work.get("route") else [work["route"]]), piece["route"]])
        if route is None:
            return False
        work["route"] = route
        return True

    def _learn(self, piece: dict[str, Any], weak: list[dict[str, Any]], work: dict[str, Any], *, worked: bool) -> None:
        step = piece["steps"][-1]["step"] if piece["steps"] else ""
        if not step:
            return
        if worked:
            self.facet.learnt(step, work["tell"])
        else:
            for note in weak:
                if note.get("fix") and not note["id"].startswith("detail:"):
                    self.facet.noticed(step, note["id"], note["fix"])

    @staticmethod
    def _plain(error: Any, app: Optional[str] = None) -> dict[str, str]:
        """An error as the person reads it: what happened and, when it is known, with whom."""
        text, app = str(error or ""), re.sub(r"(?:['’]s)? Hoard$", "", app or "")
        if "Traceback (most recent call last)" in text:                        # what went wrong is its last line, without the name of the exception
            text = re.sub(r"^[\w.]*(?:Error|Exception|Warning)\w*:\s*", "", next((line.strip() for line in reversed(text.splitlines()) if line.strip()), ""))
        who = app or "la app"
        if "did not start" in text or "cannot be started" in text or "stopped" in text:
            return {"es": f"{app or 'Una app'} no se ha encendido", "en": f"{app or 'An app'} did not start"}
        if "not installed" in text:
            return {"es": f"Falta instalar {who}", "en": f"{app or 'An app'} is not installed"}
        if text.startswith("refused: "):
            text = text[9:]
        if text:
            es, slash, en = text.partition(" / ")                              # some apps say it in both languages at once
            said = {"es": es, "en": en} if slash and " / " not in en and len(es) > 12 < len(en) else dict.fromkeys(("es", "en"), text)
            return {k: f"{app}: {v[:200]}" if app else v[:200] for k, v in said.items()}
        return {"es": f"{app or 'La app'} no ha podido", "en": f"{app or 'The app'} could not"}


__all__ = ["AT_ONCE", "Changed", "Crew", "HEAVY_AT_ONCE", "TRIES"]

"""What happened while the person was away, by matter, to be settled and finished (used by :mod:`coming_back`).

:class:`SinceLeft` joins what the Hub already keeps, each thing in its own store: proposals, the night's pieces, notices,
the agenda, conversions, jobs and what agents and apps did to the things of the family. It writes nothing of its own but
which lines have been settled, and settling goes to the owner: a proposal is kept in its app, a deadline is done in its app,
a notice is closed in the notices.

A line: ``{id, what, matter, title, text, at, expires, when, app, things, actions, ref}``. ``what``:

``decide``   waits for the person (a proposal, a piece of the night, a deadline, a reply, a missing detail)
``broken``   failed and still is
``arrived``  came by itself (a paper, a parcel, a payment)
``done``     somebody did it for the person (an agent, a conversion, a finished job)
``fixed``    failed and came out later
``missed``   had a date and it went by

The life of the machine (apps that fell and rose, copies, indexing) is not here. How long one was away changes how much is
told of each matter, not how.
"""

from __future__ import annotations

import hashlib
import logging
import re
import threading
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import datetime, timedelta
from typing import Any, Callable, Optional

from .. import fam_agenda
from .. import fam_materials as fm
from ..fam_proposals import READY
from ..since import resolve_since
from ..sqlkit import dumps, loads
from . import contract
from . import matter_groups as mg

logger = logging.getLogger("hoard_hub.since_left")

DAY = 86400.0
CACHE_S = 20.0
SLOW_S = 6.0                     # what the slow sources (other apps) get before the answer goes out with their last word
AHEAD_S = 7 * DAY                # deadlines this near are part of what waits
AGENDA_EVERY_S = 600.0
LONG_S = 120 * DAY
MACHINE = re.compile(r"\b(backup|snapshot|sync|re?index|embed|vector|refresh|scan|crawl|poll|clean|prune|warm|probe|health|copia de|refresco|sincroni|indexa|limpieza)", re.I)
MACHINE_TOPICS = frozenset({"outage", "upkeep", "machine"})
WAITS = frozenset({"reminder", "flight", "deadline", "payment_failed", "decision", "review", "store", "parcel_today"})
INFO = ("arrived", "done", "fixed", "missed")
#: What is taken from the list of everything that waits (``waiting.py``); the rest of it is read here from its owner, with more.
LISTED = ("piece", "shortcut", "offer", "capture")
ORDER = {"decide": 0, "broken": 1, "arrived": 2, "done": 3, "fixed": 4, "missed": 5}
QUIET_AGENDA = frozenset({"cards", "incident", "birthday", "release"})
DAYS_ES = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")
DAYS_EN = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
MONTHS_ES = ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre")
MONTHS_EN = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
REST = "rest"                    # the matter of what belongs to none
#: Several things of one material, for the line that joins them.
PLURAL = {"document": ("papeles", "documents"), "expense": ("gastos", "expenses"), "page": ("páginas", "pages"), "link": ("enlaces", "links"), "image": ("imágenes", "images"), "text": ("textos", "texts"),
          "audio": ("audios", "recordings"), "video": ("vídeos", "videos"), "contact": ("personas", "contacts"), "product": ("productos", "products"), "item": ("objetos", "items"), "task": ("tareas", "tasks"),
          "deadline": ("plazos", "deadlines"), "mesh": ("piezas", "models"), "deck": ("presentaciones", "presentations"), "table": ("tablas", "tables"), "card": ("tarjetas", "cards"), "game": ("juegos", "games")}


def both(es: str, en: str) -> dict[str, str]:
    return {"es": es, "en": en}


def say(value: Any) -> dict[str, str]:
    return value if isinstance(value, dict) and "es" in value else both(str(value or ""), str(value or ""))


def clip(value: Any, n: int) -> str:
    text = " ".join(str(value or "").split())
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"


def many(n: int, one: tuple[str, str], more: tuple[str, str]) -> dict[str, str]:
    return both(f"{n} {one[0] if n == 1 else more[0]}", f"{n} {one[1] if n == 1 else more[1]}")


def day_name(ts: float, now: float) -> dict[str, str]:
    """hoy, ayer, el jueves 17, el 4 de diciembre."""
    d, today = datetime.fromtimestamp(ts), datetime.fromtimestamp(now)
    gap = (d.date() - today.date()).days
    if gap in (0, 1, -1):
        return {0: both("hoy", "today"), 1: both("mañana", "tomorrow"), -1: both("ayer", "yesterday")}[gap]
    if -7 <= gap <= 7:
        return both(f"el {DAYS_ES[d.weekday()]} {d.day}", f"on {DAYS_EN[d.weekday()]} {d.day}")
    return both(f"el {d.day} de {MONTHS_ES[d.month - 1]}", f"on {d.day} {MONTHS_EN[d.month - 1]}")


def moment(ts: float, now: float) -> dict[str, str]:
    """The day, and the hour when it has one and it is not already days ago."""
    day, d = day_name(ts, now), datetime.fromtimestamp(ts)
    if (d.hour, d.minute) in ((23, 59), (0, 0)) or now - ts > 2 * DAY:
        return day
    return both(f"{day['es']} a las {d.hour}:{d:%M}", f"{day['en']} at {d.hour}:{d:%M}")


def length_of(seconds: float) -> dict[str, str]:
    hours, days = round(seconds / 3600), round(seconds / DAY)
    return many(max(1, hours), ("hora", "hour"), ("horas", "hours")) if hours < 22 else many(max(1, days), ("día", "day"), ("días", "days"))


def parse_since(value: Any, now: float) -> Optional[float]:
    """Like :func:`resolve_since`, plus the name of a weekday («el viernes»)."""
    text = re.sub(r"^(desde\s+|since\s+)?(el\s+|on\s+)?", "", mg.fold(value))
    for names in (DAYS_ES, DAYS_EN):
        for i, name in enumerate(names):
            if text == mg.fold(name):
                today = datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0)
                return (today - timedelta(days=(today.weekday() - i) % 7 or 7)).timestamp()
    return resolve_since(value, now)


def ready(proposals: Any) -> list[dict[str, Any]]:
    """The proposals that wait, without asking which apps are running (that is slow on Windows)."""
    return [p for p in proposals._everything()[0] if p["status"] == READY] if proposals is not None else []


class SinceLeft:
    def __init__(self, facet: Any):
        self.facet, self.hub = facet, facet.hub
        self._lock = threading.RLock()
        self._cache: dict[str, tuple[float, dict[str, Any]]] = {}
        self._slow: dict[str, Any] = {}                       # last answer of each slow source
        self._agenda_at = 0.0
        self._due: list[dict[str, Any]] = []
        self._pool = ThreadPoolExecutor(max_workers=6, thread_name_prefix="since-left")
        self._again = threading.Event()
        self._leads: dict[str, dict[str, str]] = {}
        self._writing: set[str] = set()
        self.model: Optional[Callable[[str, str], Optional[str]]] = None

    def close(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)

    @property
    def db(self) -> Any:
        return self.facet.db

    # -- being away ---------------------------------------------------------------------------------------------------
    def back(self, left: float, back: float) -> None:
        """The person is here again. What was not finished last time goes on."""
        old = self.open_away()
        if old is not None:
            left = max(min(left, old["left_at"]), back - LONG_S)
            self.db.execute("UPDATE away SET closed=? WHERE id=?", (back, old["id"]))
        self.db.execute("INSERT INTO away(left_at, back_at) VALUES (?,?)", (left, back))
        self.stale()

    def open_away(self) -> Any:
        return self.db.one("SELECT * FROM away WHERE closed IS NULL ORDER BY id DESC LIMIT 1")

    def stale(self) -> None:
        with self._lock:
            self._cache.clear()

    def tick(self) -> None:
        """In the background: tell once that there is something to catch up with, and keep the near dates at hand."""
        if time.monotonic() - self._agenda_at > AGENDA_EVERY_S or not self._agenda_at:
            self._agenda_at = time.monotonic()
            now = self.facet.clock()
            self._run("agenda", lambda: self._read_agenda(now - DAY, now + 14 * DAY))
        row = self.open_away()
        if row is not None and not row["said"]:
            found = self.view(fresh=True)
            self.db.execute("UPDATE away SET said=1 WHERE id=?", (row["id"],))
            if found["counts"]["decide"] or found["counts"]["broken"] or found["counts"]["info"]:
                self.hub.events.emit("comeback.ready", {"away_s": round(row["back_at"] - row["left_at"]), "waiting": found["counts"]["decide"], "expiring": len(found["first"]),
                                                        "lines": found["counts"]["total"]}, source="hub")
            else:
                self.db.execute("UPDATE away SET closed=? WHERE id=?", (self.facet.clock(), row["id"]))

    # -- the slow sources ----------------------------------------------------------------------------------------------
    def _run(self, name: str, fn: Callable[[], Any]) -> Any:
        try:
            self._slow[name] = fn()
        except Exception:  # noqa: BLE001 - its last word stays
            logger.debug("%s did not answer", name, exc_info=True)
        return self._slow.get(name)

    def _read_agenda(self, start: float, end: float) -> list[dict[str, Any]]:
        today = self.facet.facet("today")
        if today is None:
            return []
        got = today.agenda(datetime.fromtimestamp(start).date().isoformat(), datetime.fromtimestamp(end).date().isoformat(), None)
        out = []
        for item in got.get("items") or []:
            when = fam_agenda.parse_when(item.get("end") or item.get("start"))
            if when is None:
                continue
            day, exact = when
            ts = exact.timestamp() if exact is not None and not item.get("all_day") else datetime(day.year, day.month, day.day, 23, 59).timestamp()
            out.append({**item, "ts": ts})
        index, words = self.facet.matter_index(), self.facet.vocabulary()
        self._due = [{"ts": i["ts"], "title": i["title"], "url": i.get("url") or "", "app": i["app"], "kind": i.get("kind"),
                      "matter": index.get(str(i.get("url") or "").partition("#")[0]) or mg.belongs(f"{i['title']} {i.get('detail') or ''}", words)}
                     for i in out if i.get("kind") not in QUIET_AGENDA]
        return out

    def due_of(self, matter: str) -> Optional[dict[str, Any]]:
        now = self.facet.clock()
        near = [d for d in self._due if d["matter"] == matter and now - DAY < d["ts"] < now + 14 * DAY]
        best = min(near, key=lambda d: d["ts"], default=None)
        return {"at": best["ts"], "title": best["title"], "when": moment(best["ts"], now)} if best else None

    def due_for(self, uri: str, title: str) -> Optional[dict[str, Any]]:
        now, name = self.facet.clock(), mg.fold(title)
        for d in sorted(self._due, key=lambda d: d["ts"]):
            said = mg.fold(d["title"])
            if now - 2 * DAY < d["ts"] and (d["url"].partition("#")[0] == uri or len(name) >= 6 and (name in said or said in name)):
                when = moment(d["ts"], now)
                return {"text": both(f"{d['title']}: {when['es']}", f"{d['title']}: {when['en']}"), "kind": "deadline", "at": d["ts"]}
        return None

    # -- composing -----------------------------------------------------------------------------------------------------
    def view(self, since: Any = None, fresh: bool = False) -> dict[str, Any]:
        now, row = self.facet.clock(), None
        if since not in (None, ""):
            try:
                left = parse_since(since, now)
            except ValueError as exc:
                return {"ok": False, "status": 400, "error": str(exc)}
            back = now
        else:
            row = self.open_away()
            if row is None:
                return {"ok": True, "away": None, "matters": [], "first": [], "items": {}, "counts": self._counts([]), "headline": both("", "")}
            left, back = row["left_at"], row["back_at"]
        key = f"{round(left)}|{round(back) if row else 'now'}"
        with self._lock:
            kept = self._cache.get(key)
        if kept and not fresh:
            if time.monotonic() - kept[0] > CACHE_S and not self._again.is_set():      # the page gets the last one now and the new one in a moment
                self._again.set()
                try:
                    self._pool.submit(self._afresh, key, left, back, row is not None)
                except RuntimeError:
                    self._again.clear()
            return kept[1]
        out = self.compose(left, back, now, opened=row is not None)
        with self._lock:
            self._cache = {key: (time.monotonic(), out)}
        return out

    def _afresh(self, key: str, left: float, back: float, opened: bool) -> None:
        try:
            out = self.compose(left, back, self.facet.clock(), opened=opened)
            with self._lock:
                before = self._cache.get(key)
                self._cache = {key: (time.monotonic(), out)}
            if before is None or [i["id"] for m in before[1]["matters"] for i in m["items"]] != [i["id"] for m in out["matters"] for i in m["items"]]:
                self.hub.events.emit("comeback.changed", {}, source="hub")
        except Exception:  # noqa: BLE001
            if not self.facet._closing.is_set():
                logger.exception("what happened while away could not be read again")
        finally:
            self._again.clear()

    def compose(self, left: float, back: float, now: float, *, opened: bool = True) -> dict[str, Any]:
        started = time.perf_counter()
        if self.facet._dirty and time.monotonic() - self.facet._grouped > 10:
            self.facet.regroup()
        jobs = [self._pool.submit(self._run, "agenda", lambda: self._read_agenda(left, now + AHEAD_S)), self._pool.submit(self._run, "night", self._read_night),
                self._pool.submit(self._run, "mail", self._read_mail), self._pool.submit(self._run, "waiting", self._read_waiting)]
        wait(jobs, timeout=SLOW_S)
        agenda, rows = self._slow.get("agenda") or [], self.facet.things()
        items: list[dict[str, Any]] = []
        for part in (self._proposals, self._night, self._waits, self._conversions, self._jobs, self._writes, lambda *a: self._notices(*a, agenda), lambda *a: self._deadlines(*a, agenda), self._mail, self._arrivals):
            try:
                items += part(left, back, now, rows, items)
            except Exception:  # noqa: BLE001 - one source that fails leaves the rest
                if self.facet._closing.is_set():
                    raise
                logger.exception("a part of what happened while away could not be read")
        gone = {r["key"]: loads(r["item"], {}) for r in self.db.query("SELECT key, item FROM settled")}
        items = [i for i in items if i["id"] not in gone or (gone[i["id"]].get("until") or 0) and gone[i["id"]]["until"] <= now]
        self._place(items, rows)
        out = self._arrange(items, left, back, now)
        out["took_ms"] = round((time.perf_counter() - started) * 1000, 1)
        out["away"]["open"] = opened
        return out

    def _item(self, id_: str, what: str, title: str, text: dict[str, str], at: float, *, app: str = "", things: Optional[list[str]] = None, expires: Optional[float] = None,
              actions: tuple[str, ...] = (), ref: Optional[dict[str, Any]] = None, url: str = "", **more: Any) -> dict[str, Any]:
        return {"id": id_, "what": what, "title": clip(title, 160), "text": {k: clip(v, 320) for k, v in say(text).items()}, "at": at, "expires": expires, "app": app,
                "app_name": self.facet.app_name(app) if app else "", "things": list(dict.fromkeys(things or [])), "actions": list(actions), "ref": ref or {}, "url": url, **more}

    # what waits: proposals and the pieces of the night
    def _proposals(self, left: float, back: float, now: float, rows: dict, _items: list) -> list[dict[str, Any]]:
        from .coming_back import agent_name, fm_seconds
        facet, out = self.facet.facet("proposals"), []
        for p in ready(facet):
            n = int((p.get("counts") or {}).get("pending") or 0)
            if not n:
                continue
            at, who = fm_seconds(p.get("ready_at") or p.get("updated_at")) or back, agent_name(p.get("agent"))
            why = clip(p.get("summary") or p.get("request"), 200)
            changes = many(n, ("cambio", "change"), ("cambios", "changes"))
            text = both(f"{who or 'Un agente'} propone {changes['es']}" + (f": {why}" if why else ""), f"{who or 'An agent'} proposes {changes['en']}" + (f": {why}" if why else ""))
            out.append(self._item(f"p:{p['app']}/{p['id']}", "decide", p.get("title") or self.facet.title_of(p["uri"]) or p["uri"], text, at, app=p["app"], things=[p["uri"]],
                                  actions=("keep", "discard", "review"), ref={"kind": "proposal", "app": p["app"], "id": p["id"]}, n=n, old=at < left))
        return out

    def _read_night(self) -> dict[str, Any]:
        night = self.facet.facet("night")
        return night.deliveries() if night is not None else {}

    def _night(self, left: float, back: float, now: float, rows: dict, items: list) -> list[dict[str, Any]]:
        got, out = self._slow.get("night") or {}, []
        shown = {i["ref"].get("id") for i in items if i["ref"].get("kind") == "proposal"}
        for p in got.get("pieces") or []:
            if p.get("state") != "ready" or (p.get("proposal") or {}).get("id") in shown:
                continue
            at, thing = float(p.get("finished") or p.get("created") or back), p.get("thing") or {}
            night = day_name(at, now)
            what = clip(p.get("summary") or say(p.get("changes_text"))["es"], 220)
            out.append(self._item(f"n:{p['id']}", "decide", p.get("title") or thing.get("title") or "", both(f"Hecho de noche, {night['es']}: {what}", f"Made at night, {night['en']}: {what}"), at,
                                  app=(p.get("proposal") or {}).get("app") or thing.get("app") or "faustus", things=[thing["uri"]] if thing.get("uri") else [],
                                  actions=tuple(a for a in ("keep", "discard") if a in (p.get("actions") or ("keep", "discard"))) + ("review",), ref={"kind": "night", "id": p["id"]},
                                  expires=float(p["due"]) if p.get("due") and float(p["due"]) > now - DAY else None, old=at < left))
        for q in got.get("questions") or []:
            thing = q.get("thing") or {}
            out.append(self._item(f"q:{q['id']}", "decide", q.get("title") or "", both(str(q.get("question") or ""), str(q.get("question") or "")), back, app="faustus",
                                  things=[thing["uri"]] if thing.get("uri") else [], actions=("answer", "seen"), ref={"kind": "question", "id": q["id"]}))
        return out

    def _read_waiting(self) -> list[dict[str, Any]]:
        facet = self.facet.facet("waiting")
        return facet.rows(kind=",".join(LISTED)) if facet is not None else []

    def _waits(self, left: float, back: float, now: float, rows: dict, items: list) -> list[dict[str, Any]]:
        """Pieces of an order, what a shortcut asks, what has no place yet and results made again."""
        out = []
        for r in self._slow.get("waiting") or []:
            able, where, title = {a["id"] for a in r["actions"] if not a.get("ask")}, str(r.get("open") or ""), say(r["title"])
            uri = str(r.get("uri") or "")
            out.append(self._item(f"e:{r['id']}", "decide", title["es"], r["text"], r["at"] or back, app=r["app"], things=[uri.split("#")[0]] if uri.startswith("hoard://") else [], expires=r["expires"],
                                  actions=(*(a for a in ("keep", "discard") if a in able), *(("review",) if where else ()), "snooze"), ref={"kind": "waiting", "id": r["id"]},
                                  url="" if where.startswith("hoard://") else where, title_i18n=title, n=r["n"], old=bool(r["at"]) and r["at"] < left))
        return out

    # conversions between apps: a detail that is missing, what failed, what came out
    def _conversions(self, left: float, back: float, now: float, rows: dict, _items: list) -> list[dict[str, Any]]:
        from .coming_back import fm_seconds
        materials, out = self.facet.facet("materials"), []
        found = materials.runner.conversions(120)["conversions"] if materials is not None else []
        good: dict[tuple[str, str], float] = {}
        for c in found:
            if c.get("state") == "done":
                good[(str((c.get("from") or {}).get("uri") or c.get("title")), c.get("to") or "")] = fm_seconds(c.get("updated"))
        for c in found:
            at, state, source = fm_seconds(c.get("updated")), c.get("state"), (c.get("from") or {})
            title, things = c.get("title") or source.get("title") or "", [u for u in (source.get("uri"), (c.get("result") or {}).get("uri")) if u]
            ref = {"kind": "conversion", "id": c["id"]}
            if at < left or at > now + 60:
                continue
            if state in ("needs_input", "needs_confirm"):
                missing = ", ".join(say(a.get("label"))["es"] for a in c.get("asks") or [])
                text = both(f"Falta un dato: {missing}", f"A detail is missing: {missing}") if missing else both("Se perdió la respuesta: di si se repite", "The answer was lost: say whether to repeat it")
                out.append(self._item(f"c:{c['id']}", "decide", title, text, at, things=things, actions=("retry", "seen") if state == "needs_confirm" else ("answer", "seen"), ref=ref))
            elif state == "failed":
                fixed = good.get((str(source.get("uri") or c.get("title")), c.get("to") or ""), 0.0)
                error = clip(c.get("error"), 140)
                if fixed > at:
                    out.append(self._item(f"c:{c['id']}", "fixed", title, self._fixed_text(error, at, fixed, now), fixed, things=things, actions=("seen",), ref=ref))
                else:
                    out.append(self._item(f"c:{c['id']}", "broken", title, both(f"No salió: {error}", f"It did not come out: {error}"), at, things=things, actions=("retry", "seen"), ref=ref))
            elif state == "done" and at <= back + 60:
                result = c.get("result") or {}
                label = fm.label_of(result.get("type") or c.get("to") or "data")
                out.append(self._item(f"c:{c['id']}", "done", result.get("title") or title, both(f"{label['es']} hecha a partir de «{source.get('title') or title}»", f"{label['en']} made from “{source.get('title') or title}”"),
                                      at, app=result.get("app") or "", things=things[::-1], actions=("seen",), ref=ref))
        return out

    @staticmethod
    def _fixed_text(error: str, failed: float, fixed: float, now: float) -> dict[str, str]:
        a, b = moment(failed, now), moment(fixed, now)
        return both(f"Falló {a['es']}" + (f" ({error})" if error else "") + f" y salió {b['es']}", f"It failed {a['en']}" + (f" ({error})" if error else "") + f" and came out {b['en']}")

    # jobs of the apps: what failed and came out later, what still fails, what finished
    def _jobs(self, left: float, back: float, now: float, rows: dict, _items: list) -> list[dict[str, Any]]:
        runs: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
        for ev in self.hub.events.query(type="*.job.done|*.job.failed", since_ts=left, limit=2000):
            data = ev["data"]
            title = clip(data.get("title"), 160)
            if ev["source"] == "hub" or not title or MACHINE.search(f"{data.get('kind') or ''} {data.get('job_id') or ''}") or MACHINE.search(title.split(" ")[0]):
                continue
            runs[(ev["source"], mg.fold(title))].append({"ts": ev["ts"], "ok": ev["type"].endswith(".done"), "data": data, "title": title})
        out = []
        for (app, _name), seen in runs.items():
            seen.sort(key=lambda r: r["ts"])
            last, failures = seen[-1], [r for r in seen if not r["ok"]]
            data = last["data"]
            things = [u for u in (data.get("uri"), data.get("thing")) if fm.parse_uri(u)] or [r["uri"] for r in rows.values() if r["app"] == app and mg.fold(r["title"]) == _name][:1]
            key, error = f"j:{app}/{hashlib.sha1((_name + str(round(last['ts']))).encode()).hexdigest()[:12]}", clip(failures[-1]["data"].get("error"), 120) if failures else ""
            url = str(data.get("url") or "")
            if last["ok"] and failures:
                out.append(self._item(key, "fixed", last["title"], self._fixed_text(error, failures[0]["ts"], last["ts"], now), last["ts"], app=app, things=things, actions=("seen",), url=url, ref={"kind": "job", "app": app}))
            elif not last["ok"]:
                when, times = moment(last["ts"], now), f"{len(failures)} veces, " if len(failures) > 1 else ""
                out.append(self._item(key, "broken", last["title"], both(f"Falló {times}{when['es']}: {error or 'sin motivo escrito'}", f"It failed {when['en']}: {error or 'no reason given'}"), last["ts"], app=app,
                                      things=things, actions=("open", "seen"), url=url, ref={"kind": "job", "app": app}))
            elif last["ts"] <= back + 60:
                out.append(self._item(key, "done", last["title"], both("Terminado", "Finished"), last["ts"], app=app, things=things, actions=("seen",), url=url, ref={"kind": "job", "app": app}))
        return out

    # what agents wrote in the things, one line per errand
    def _writes(self, left: float, back: float, now: float, rows: dict, items: list) -> list[dict[str, Any]]:
        from .coming_back import agent_name
        runs: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
        for t in self.facet.attributed(left, back + 60):
            if t["who"] == "agent" and t["uri"] in rows:
                runs[(t["app"], t["session"] or f"{t['name']}@{int(t['ts'] // 3600)}")].append(t)
        out = []
        for (app, session), seen in runs.items():
            uris = list(dict.fromkeys(t["uri"] for t in seen))
            notes = list(dict.fromkeys(t["note"] for t in seen if t["note"]))
            who, n = agent_name(seen[-1]["name"]) or "Un agente", len(seen)
            changes = many(n, ("cambio", "change"), ("cambios", "changes"))
            why = clip("; ".join(notes[:3]), 220)
            text = both(f"{who} hizo {changes['es']}" + (f": {why}" if why else ""), f"{who} made {changes['en']}" + (f": {why}" if why else ""))
            title = rows[uris[0]]["title"]
            undoable = bool(seen[-1]["session"]) and all(t["ref"] for t in seen)
            more = len(uris) - 1
            out.append(self._item(f"w:{app}/{session}", "done", f"{title} y {more} más" if more else title, text, seen[-1]["ts"], app=app, things=uris,
                                  actions=("keep", "discard") if undoable else ("seen",), ref={"kind": "write", "app": app, "session": seen[-1]["session"], "since": left},
                                  **({"children": [rows[u]["title"] for u in uris], "title_i18n": both(f"{title} y {more} más", f"{title} and {more} more")} if more else {})))
        return out

    # notices, already one line per thing with its last state
    def _notices(self, left: float, back: float, now: float, rows: dict, items: list, agenda: list) -> list[dict[str, Any]]:
        summaries, notify, out = self.facet.facet("summaries"), self.facet.facet("notify"), []
        if summaries is None or notify is None:
            return out
        told = {mg.fold(i["title"]) for i in items}
        apps = {i["app"] for i in agenda}
        found = summaries.compose(None, since=left, agenda=agenda, agenda_apps=apps)
        for section in found["sections"]:
            for line in section["lines"]:
                topic = line["topic"]
                if topic in MACHINE_TOPICS or topic == "job_failed" and (any(name and name in mg.fold(say(line["title"])["es"]) for name in told) or MACHINE.search(f"{say(line['title'])['es']} {line['detail']}")):
                    continue
                if topic == "finished" and any(name and name in mg.fold(say(line["title"])["es"]) for name in told):
                    continue
                children = [c["title"] for c in line.get("children") or []]
                waits = not children and (topic in WAITS or line["expires"] is not None and line["action"] is not None)
                what = "decide" if waits else "broken" if topic == "job_failed" else "done" if topic == "finished" else "arrived"
                things = [u for u in (line["thing"], line["url"]) if str(u).startswith("hoard://")] or self._named(line, rows)
                title, detail = line["title"], line["detail"]
                actions = ("done", "snooze", "open") if waits else ("seen", "open") if line["url"] else ("seen",)
                out.append(self._item(f"a:{line['id']}", what, say(title)["es"] if isinstance(title, dict) else title, both(detail, detail), line["ts"], app=line["app"], things=things, expires=line["expires"],
                                      actions=actions, ref={"kind": "notice", "ids": line["ids"]}, url=line["url"], children=children, verb=line["action"], topic=topic, kind=line["kind"], kind_name=line["kind_name"],
                                      **({"title_i18n": title} if isinstance(title, dict) else {})))
        gone: dict[str, dict[str, Any]] = {}
        for r in notify.window(left, now):
            if r["expires"] is not None and left < r["expires"] < now and not r["closed_ts"] and r["lane"] in ("now", "summary") and r["held"] != "duplicate" and not r["opened_ts"]:
                gone[r["thing"] or str(r["id"])] = r
        dues = {mg.fold(i["title"]) for i in agenda}
        for r in gone.values():
            if any(name in mg.fold(r["title"]) for name in dues if len(name) > 5):
                continue
            when = moment(r["expires"], now)
            late = r["topic"] in ("deadline", "payment_failed", "flight")
            out.append(self._item(f"a:{r['id']}", "decide" if late else "missed", r["title"], both(clip(r["body"], 200) or f"Se pasó {when['es']}", clip(r["body"], 200) or f"It went by {when['en']}"), r["ts"],
                                  app=r["app"], expires=r["expires"], things=self._named(r, rows), actions=("done", "seen") if late else ("seen",), ref={"kind": "notice", "ids": [r["id"]]}, url=r["url"], topic=r["topic"]))
        return out

    @staticmethod
    def _named(line: dict[str, Any], rows: dict) -> list[str]:
        """The thing a notice names, when its app lists it with that title."""
        text = mg.fold(say(line["title"])["es"])
        best = max((r for r in rows.values() if r["app"] == line["app"] and len(r["title"]) > 5 and mg.fold(r["title"]) in text), key=lambda r: len(r["title"]), default=None)
        return [best["uri"]] if best else []

    # dates: the ones that went by and the near ones
    def _deadlines(self, left: float, back: float, now: float, rows: dict, items: list, agenda: list) -> list[dict[str, Any]]:
        from .summaries import AT_SOURCE
        out = []
        for i in agenda:
            if i.get("kind") in QUIET_AGENDA or i.get("priority") == "low" or not left - DAY < i["ts"] < now + AHEAD_S:
                continue
            uri = str(i.get("url") or "").partition("#")[0]
            things = [uri] if fm.parse_uri(uri) else self._named({"title": i["title"], "app": i["app"]}, rows)
            past = i["ts"] < now
            if past and i.get("kind") in ("review", "followup", "other", "publish") and i.get("priority") not in ("high", "urgent"):
                continue
            detail = clip(i.get("detail"), 200)
            can = (i["app"], "deadline") in AT_SOURCE and i.get("kind") in ("deadline", "renewal", "maintenance")
            out.append(self._item(f"d:{i['id']}@{datetime.fromtimestamp(i['ts']):%Y%m%d}", "decide", i["title"], both(detail, detail), i["ts"] if past else back, app=i["app"], things=things,
                                  expires=i["ts"], actions=(("done",) if can else ()) + ("snooze", "open", "seen"), ref={"kind": "agenda", "app": i["app"], "id": i["id"]}, url=str(i.get("url") or ""), topic="deadline"))
        return out

    # mail and messages that want an answer
    def _read_mail(self) -> list[dict[str, Any]]:
        today = self.facet.facet("today")
        if today is None:
            return []
        found = today._attention(None, {})
        return [{**m, "_chat": False} for m in found["mail"]] + [{**m, "_chat": True} for m in found["chats"]]

    def _mail(self, left: float, back: float, now: float, rows: dict, items: list) -> list[dict[str, Any]]:
        from .coming_back import fm_seconds
        out = []
        for m in self._slow.get("mail") or []:
            at = float(m["ts"]) if isinstance(m.get("ts"), (int, float)) else fm_seconds(m.get("date") or m.get("ts"))
            if at < left:
                continue
            who, subject = clip(m.get("from_name") or m.get("sender") or m.get("from") or "", 60), clip(m.get("subject") or m.get("title") or m.get("text"), 140)
            body = clip(m.get("snippet") or m.get("summary") or m.get("text") or "", 220)
            out.append(self._item(f"m:{m.get('id')}", "decide", subject or who, both(f"{who}: {body}" if body else who, f"{who}: {body}" if body else who), at, app="hermes" if self.hub.get("hermes") else "",
                                  actions=("done", "snooze", "open"), ref={"kind": "mail", "id": m.get("id")}, url=str(m.get("url") or "")))
        return out

    # what came by itself and nobody told
    def _arrivals(self, left: float, back: float, now: float, rows: dict, items: list) -> list[dict[str, Any]]:
        covered = {u for i in items for u in i["things"]}
        said = [(i["app"], mg.fold(i["title"])) for i in items]
        found = []
        for t in self.facet.attributed(left, back + 60):
            r = rows.get(t["uri"])
            if t["who"] != "auto" or t["what"] != "made" or r is None or t["uri"] in covered:
                continue
            name = mg.fold(r["title"])
            if len(name) > 5 and any(a == r["app"] and name in s for a, s in said):
                continue
            covered.add(t["uri"])
            found.append((t, r))
        out = []
        for t, r in found:
            text = clip(r["summary"], 160)
            plural = PLURAL.get(r["type"].split("/")[0], ("cosas", "things"))
            out.append(self._item(f"t:{t['uri']}", "arrived", r["title"], both(text, text), t["ts"], app=r["app"], things=[t["uri"]], actions=("seen",), ref={"kind": "thing"}, kind=f"{r['app']}/{r['kind']}",
                                  kind_name=both(plural[0].capitalize(), plural[1].capitalize())))
        return out

    # -- by matter ---------------------------------------------------------------------------------------------------------
    def _place(self, items: list[dict[str, Any]], rows: dict) -> None:
        index, words = self.facet.matter_index(), self.facet.vocabulary()
        for i in items:
            mine = next((index[u] for u in i["things"] if u in index), None)
            if mine is None:
                project = " ".join((rows[u].get("project") or {}).get("title") or "" for u in i["things"] if u in rows)
                mine = mg.belongs(f"{i['title']} {i['title']} {i['text']['es']} {' '.join(i.get('children') or [])} {project}", words)
            i["matter"] = mine or REST

    def _arrange(self, items: list[dict[str, Any]], left: float, back: float, now: float) -> dict[str, Any]:
        away = back - left
        room = 5 if away < 14 * 3600 else 6 if away < 4 * DAY else 7          # lines that only inform, per matter; the rest folds
        for i in items:
            i["when"] = moment(i["expires"], now) if i["expires"] else moment(i["at"], now)
            i["late"] = bool(i["expires"] and i["expires"] < now)
        names = {r["id"]: r for r in self.db.query("SELECT id, name, heat, pinned FROM matters")}
        groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for i in items:
            groups[i["matter"]].append(i)
        matters = []
        for key, mine in groups.items():
            mine = self._folded(mine)
            mine.sort(key=lambda i: (ORDER[i["what"]], i["expires"] or 9e12, -i["at"]))
            waits, informs = [i for i in mine if i["what"] not in INFO], [i for i in mine if i["what"] in INFO]
            row = names.get(key)
            matters.append({"id": key, "name": row["name"] if row else "", "heat": row["heat"] if row else -1.0, "items": waits + informs, "shown": len(waits) + min(len(informs), room if len(informs) > room + 1 else len(informs)),
                            "decide": sum(i["what"] == "decide" for i in mine), "expires": min((i["expires"] for i in waits if i["expires"]), default=None)})
        matters.sort(key=lambda m: (m["id"] == REST, m["expires"] is None or m["expires"] > now + 3 * DAY, m["expires"] or 9e12 if (m["expires"] or 9e12) <= now + 3 * DAY else 0, -m["heat"]))
        every = [i for m in matters for i in m["items"]]
        first = [i["id"] for i in sorted((i for i in every if i["what"] == "decide" and i["expires"]), key=lambda i: i["expires"])]
        counts = self._counts(every)
        for m in matters:
            m["lead"] = self._lead(m, now)
        words = sum(len(re.findall(r"\w+", f"{i['title']} {i['text']['es']} {i['when']['es']}")) for m in matters for i in m["items"][:m["shown"]])
        out = {"ok": True, "away": {"from": left, "to": back, "seconds": round(away), "length": length_of(away), "from_text": moment(left, now)}, "counts": counts, "first": first,
               "headline": self._headline(away, counts, every, now), "matters": matters, "read_s": max(20, round(words / 3.6))}
        self._better(out)
        return out

    @staticmethod
    def _folded(mine: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """More than two arrivals of one kind in a matter are one line that says which."""
        kinds: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for i in mine:
            if i["what"] == "arrived" and i.get("kind") and not i.get("children"):
                kinds[i["kind"]].append(i)
        out, done = [], set()
        for i in mine:
            same = kinds.get(i.get("kind") or "") if i["what"] == "arrived" and not i.get("children") else None
            if not same or len(same) <= 2:
                out.append(i)
            elif i["kind"] not in done:
                done.add(i["kind"])
                same.sort(key=lambda x: -x["at"])
                head = re.compile(r"^[^:]{1,24}: ")
                shared = len({m.group(0) for x in same if (m := head.match(x["title"]))}) == 1 and all(head.match(x["title"]) for x in same)
                names = [head.sub("", x["title"]) if shared else x["title"] for x in same]
                names = [f"{n} ({x['text']['es']})" if x["text"]["es"] and len(x["text"]["es"]) < 28 else n for n, x in zip(names, same)]
                listed, label = ", ".join(names[:6]), same[0]["kind_name"]
                title = both(f"{len(same)} {label['es'][:1].lower()}{label['es'][1:]}", f"{len(same)} {label['en'][:1].lower()}{label['en'][1:]}")
                out.append({**same[0], "id": "g:" + hashlib.sha1("|".join(sorted(x["id"] for x in same)).encode()).hexdigest()[:12], "title": title["es"], "title_i18n": title,
                            "text": both(listed + (f" y {len(same) - 6} más" if len(same) > 6 else ""), listed + (f" and {len(same) - 6} more" if len(same) > 6 else "")), "actions": ["seen"], "url": "",
                            "things": [u for x in same for u in x["things"]], "children": names, "ref": {"kind": "group", "ids": [x["id"] for x in same], "notices": [n for x in same for n in x["ref"].get("ids") or []]}})
        return out

    @staticmethod
    def _counts(items: list[dict[str, Any]]) -> dict[str, int]:
        by = {what: sum(1 for i in items if i["what"] == what) for what in ORDER}
        return {**by, "info": sum(by[w] for w in INFO), "total": len(items)}

    def _headline(self, away: float, c: dict[str, int], items: list[dict[str, Any]], now: float) -> dict[str, str]:
        out = {}
        length = length_of(away)
        near = min((i["expires"] for i in items if i["what"] == "decide" and i["expires"] and i["expires"] >= now), default=None)
        late = sum(1 for i in items if i["what"] == "decide" and i["late"])
        for lang in ("es", "en"):
            es = lang == "es"
            parts = []
            if c["decide"]:
                text = (f"{c['decide']} {'cosa espera' if c['decide'] == 1 else 'cosas esperan'} tu decisión" if es else f"{c['decide']} {'thing waits' if c['decide'] == 1 else 'things wait'} for you")
                if near:
                    text += f"; lo primero vence {moment(near, now)['es']}" if es else f"; the first is due {moment(near, now)['en']}"
                if late:
                    text += (f"; {late} ya {'venció' if late == 1 else 'vencieron'}" if es else f"; {late} already went by")
                parts.append(text)
            if c["broken"]:
                parts.append(f"{c['broken']} {'sigue' if c['broken'] == 1 else 'siguen'} sin salir" if es else f"{c['broken']} still {'fails' if c['broken'] == 1 else 'fail'}")
            told = [(c["arrived"], "ha llegado", "han llegado", "arrived", "arrived"), (c["done"], "se ha hecho sola", "se han hecho solas", "was done by itself", "were done by themselves"),
                    (c["fixed"], "falló y ya está bien", "fallaron y ya están bien", "failed and is fine now", "failed and are fine now")]
            told = [f"{n} {(a if n == 1 else b) if es else (d if n == 1 else e)}" for n, a, b, d, e in told if n]
            if told:
                parts.append((", ".join(told[:-1]) + (" y " if es else " and ") if len(told) > 1 else "") + told[-1])
            text = ". ".join(p[:1].upper() + p[1:] for p in parts)
            out[lang] = (f"{length['es']} fuera. " if es else f"{length['en']} away. ") + (text + "." if text else ("Nada nuevo." if es else "Nothing new."))
        return out

    @staticmethod
    def _lead(m: dict[str, Any], now: float) -> dict[str, str]:
        """What matters most of a matter in a few words, without a model."""
        by: dict[str, int] = defaultdict(int)
        for i in m["items"]:
            by[i["what"]] += 1
        names = {"decide": ("por decidir", "to decide"), "broken": ("sin salir", "failing"), "arrived": ("ha llegado|han llegado", "arrived"), "done": ("hecha|hechas", "done"), "fixed": ("arreglada|arregladas", "fixed"),
                 "missed": ("se pasó|se pasaron", "went by")}
        es, en = [], []
        for what in ORDER:
            if by[what]:
                one, _, more = names[what][0].partition("|")
                es.append(f"{by[what]} {one if by[what] == 1 or not more else more}")
                en.append(f"{by[what]} {names[what][1]}")
        return both(", ".join(es), ", ".join(en))

    # -- with a model, a better sentence for each matter -----------------------------------------------------------------------
    def _better(self, out: dict[str, Any]) -> None:
        ask = self.model or (getattr(self.facet.facet("today"), "_default_llm", None) if getattr(self.hub.config, "jobs_enabled", False) else None)
        for m in out["matters"]:
            if len(m["items"]) < 3:
                continue
            facts = "\n".join(f"- [{i['what']}] {i['title']}: {i['text']['es']} ({i['when']['es']})" for i in m["items"][:14])
            key = hashlib.sha1(facts.encode()).hexdigest()
            if key in self._leads:
                m["lead"], m["lead_by"] = self._leads[key], "model"
            elif ask is not None and key not in self._writing and len(self._writing) < 6:
                self._writing.add(key)
                try:
                    self._pool.submit(self._write_lead, ask, key, m["name"], facts)
                except RuntimeError:
                    return

    def _write_lead(self, ask: Callable[[str, str], Optional[str]], key: str, name: str, facts: str) -> None:
        try:
            text = ask("Resumes para una persona que vuelve tras una ausencia qué ha pasado con un asunto suyo. Contesta dos líneas: «ES: » y una frase en español de España de 28 palabras como mucho; «EN: » "
                       "y la misma en inglés. Primero lo que espera su decisión y cuándo vence. Usa solo lo que pone la lista, sin adjetivos, sin saludos y sin consejos.", f"Asunto: {name}\n{facts}")
            found = {k.lower(): v.strip(" «»\"") for k, v in re.findall(r"^\s*(ES|EN)\s*:\s*(.+)$", text or "", re.M)}
            if set(found) == {"es", "en"} and all(faithful(v, f"{name} {facts}") for v in found.values()):
                self._leads[key] = found
                self.stale()
                self.hub.events.emit("comeback.changed", {}, source="hub")
        except Exception:  # noqa: BLE001 - the plain sentence stays
            logger.debug("no sentence for %s", name, exc_info=True)

    # -- settling ----------------------------------------------------------------------------------------------------------------
    def settle(self, args: dict[str, Any]) -> dict[str, Any]:
        """``{ids | matter, action, until?}``. Each line goes to its owner; the answer says which ones did not take it."""
        action = str(args.get("action") or "seen")
        ids = [args["ids"]] if isinstance(args.get("ids"), str) else list(args.get("ids") or [])
        found = self.view(args.get("since"))
        known = {i["id"]: i for m in found.get("matters") or [] for i in m["items"]}
        if args.get("matter"):
            ids = [i["id"] for m in found["matters"] if m["id"] == args["matter"] or mg.fold(m["name"]) == mg.fold(args["matter"]) for i in m["items"] if i["what"] in INFO]
        done, failed = [], []
        for key in ids[:500]:
            row = self.db.one("SELECT * FROM settled WHERE key=?", (key,))
            item = known.get(key) or (loads(row["item"], {}).get("item") if row else None)
            if item is None:
                failed.append({"id": key, "error": both("Esa línea ya no está", "That line is gone")})
                continue
            try:
                error = self._undo(item, row) if action == "undo" else self._act(item, action, args.get("until"))
            except Exception as exc:  # noqa: BLE001 - told line by line
                logger.exception("could not settle %s", key)
                error = both(str(exc), str(exc))
            if error:
                failed.append({"id": key, "title": item["title"], "error": error})
            else:
                done.append(key)
        self.stale()
        self.hub.events.emit("comeback.changed", {}, source="hub")
        return {"ok": bool(done) or not failed, "action": action, "settled": done, "failed": failed, **({"error": failed[0]["error"], "status": 409} if failed and not done else {})}

    def _mark(self, item: dict[str, Any], action: str, until: Optional[float] = None) -> None:
        away = self.open_away()
        keys = [item["id"], *((item["ref"].get("ids") or []) if item["ref"].get("kind") == "group" else [])]
        for key in keys:
            self.db.execute("INSERT OR REPLACE INTO settled(key, at, action, away, item) VALUES (?,?,?,?,?)",
                            (key, self.facet.clock(), action, away["id"] if away else None, dumps({"item": item if key == item["id"] else None, "until": until})))

    def _act(self, item: dict[str, Any], action: str, until: Any = None) -> Optional[dict[str, str]]:
        ref, now = item["ref"], self.facet.clock()
        kind = ref.get("kind")
        if action not in ("keep", "discard", "done", "snooze", "seen", "retry"):
            return both("Esa acción no existe", "There is no such action")
        if action == "snooze":
            from .summaries import snooze_time
            when = snooze_time(until, datetime.fromtimestamp(now))
            if when is None:
                return both("Di hasta cuándo: esta tarde, mañana, la semana que viene o una fecha", "Say until when: evening, tomorrow, week or a date")
            if kind == "notice":
                self.hub.facet("summaries").act(ref["ids"], "snooze", until=when.isoformat())
            self._mark(item, action, when.timestamp())
            return None
        if kind == "proposal" and action in ("keep", "discard"):
            res = self.hub.facet("proposals").act("proposal_decide", ref["app"], ref["id"], {action: "all"}, "person")
            if not res.get("ok"):
                return say(res.get("error"))
            if action == "keep" and not res.get("kept"):
                return both("Ya no encaja: ha cambiado desde entonces", "It no longer fits: it changed since")
        elif kind == "night" and action in ("keep", "discard"):
            res = self.hub.facet("night")._json("POST", f"/deliveries/{ref['id']}/decide", {"decision": action}, timeout=240)
            if not res.get("ok"):
                return say(res.get("error"))
        elif kind == "waiting" and action in ("keep", "discard"):
            res = self.hub.facet("waiting").act(ref["id"], action)
            if not res.get("ok"):
                return say(res.get("error"))
        elif kind == "group" and ref.get("notices"):
            self.hub.facet("notify").close_notices(ref["notices"], "seen", now)
        elif kind == "notice":
            if action == "done":
                res = self.hub.facet("summaries").act(ref["ids"], "done")
                if not res.get("ok"):
                    return say(res.get("error"))
            else:
                self.hub.facet("notify").close_notices(ref["ids"], "seen", now)       # looking at it is not setting that type aside
        elif kind == "agenda" and action == "done":
            from .summaries import AT_SOURCE
            tool, name = AT_SOURCE.get((ref["app"], "deadline"), ("", ""))
            if tool:
                res = self.hub.call_app(ref["app"], tool, {name: str(ref["id"]).rsplit(":", 1)[-1], "state": "done"}, caller="hub", timeout=15.0)
                if not res.get("ok"):
                    return say(res.get("error") or "no answer")
        elif kind == "conversion" and action == "retry":
            res = self.hub.facet("materials").runner.resume({"id": ref["id"], "confirm": True})
            if not res.get("ok"):
                return say(res.get("error"))
        elif kind == "write" and action == "discard":
            app = self.hub.get(ref["app"])
            if app is None or not ref.get("session"):
                return both("No se puede deshacer desde aquí", "It cannot be undone from here")
            known, error = self._undo_writes(ref)
            if known:
                if not error:
                    self._mark(item, action)
                return error
            if self.hub.app_status(app).get("state") != "running":
                self.hub.start(app.id, wait=True)
            status, res = contract.app_request(self.hub.reachable(app), "POST", "/api/agent/undo", {"session": ref["session"], "confirm": True, "reason": "Discarded on coming back"}, timeout=60)
            if status is None or status >= 300 or not (res or {}).get("undone"):
                clash = (res or {}).get("conflicts") if isinstance(res, dict) else None
                return both("Lo has cambiado después: no se toca", "You changed it since: it is left as it is") if clash else both("Su app no ha podido deshacerlo", "Its app could not undo it")
        self._mark(item, action)
        return None

    def _undo_writes(self, ref: dict[str, Any]) -> tuple[bool, Optional[dict[str, str]]]:
        """Undo what an agent did, through the Hub's own list of changes (``changes.py``), which can also put it back.
        ``(False, …)`` when that list does not know these changes: the app is asked itself then."""
        changes = self.hub.facet("changes")
        if changes is None:
            return False, None
        res = changes.undo({"app": ref["app"], "session": ref["session"], **({"since": ref["since"]} if ref.get("since") else {})}, "person")
        if not res.get("ok"):
            return res.get("code") != "nothing", say(res.get("error"))
        if res.get("undone") or res.get("state") == "running":
            ref["op"] = res["op"]
            return True, None
        return True, both("Lo has cambiado después: no se toca", "You changed it since: it is left as it is") if res.get("left") else both("Su app no ha podido deshacerlo", "Its app could not undo it")

    def _undo(self, item: dict[str, Any], row: Any) -> Optional[dict[str, str]]:
        if row is None:
            return both("No hay nada que deshacer", "There is nothing to undo")
        ref, action = item["ref"], row["action"]
        kind = ref.get("kind")
        if kind == "proposal" and action in ("keep", "discard"):
            res = self.hub.facet("proposals").act("proposal_undo", ref["app"], ref["id"], {}, "person")
            if not res.get("ok"):
                return say(res.get("error"))
        elif kind == "night" and action in ("keep", "discard"):
            res = self.hub.facet("night")._json("POST", f"/deliveries/{ref['id']}/decide", {"decision": "undo"}, timeout=240)
            if not res.get("ok"):
                return say(res.get("error"))
        elif kind == "notice" or kind == "group" and ref.get("notices"):
            self.hub.facet("summaries").act(ref["ids"] if kind == "notice" else ref["notices"], "undo")
        elif kind == "agenda" and action == "done":
            from .summaries import AT_SOURCE
            tool, name = AT_SOURCE.get((ref["app"], "deadline"), ("", ""))
            if tool:
                res = self.hub.call_app(ref["app"], tool, {name: str(ref["id"]).rsplit(":", 1)[-1], "state": "open", "date": f"{datetime.fromtimestamp(item['expires']):%Y-%m-%d}"}, caller="hub", timeout=15.0)
                if not res.get("ok"):
                    return say(res.get("error") or "no answer")
        elif kind == "waiting" and action in ("keep", "discard"):
            return both("Se deshace en su sitio: ábrelo", "It is undone in its own place: open it")
        elif kind == "write" and action == "discard" and ref.get("op"):
            res = self.hub.facet("changes").act({"op": ref["op"], "action": "redo"}, "person")
            if not res.get("ok"):
                return say(res.get("error"))
        elif kind == "write" and action == "discard":
            return both("Ya está deshecho en su app; no se puede rehacer desde aquí", "It is already undone in its app; it cannot be redone from here")
        self.db.executemany("DELETE FROM settled WHERE key=?", [(k,) for k in [item["id"], *((ref.get("ids") or []) if kind == "group" else [])]])
        return None

    def finish(self, _args: dict[str, Any]) -> dict[str, Any]:
        """Caught up: what only informs is seen; what waits stays where it always is."""
        row = self.open_away()
        if row is None:
            return {"ok": True, "away": None}
        now, found = self.facet.clock(), self.view()
        for m in found.get("matters") or []:
            for i in m["items"]:
                if i["what"] in INFO:
                    notices = i["ref"].get("notices") or (i["ref"].get("ids") if i["ref"].get("kind") == "notice" else [])
                    if notices:
                        self.hub.facet("notify").close_notices(notices, "seen", now)
                    self._mark(i, "seen")
        self.db.execute("UPDATE away SET closed=? WHERE closed IS NULL", (now,))
        self.stale()
        self.hub.events.emit("comeback.changed", {"closed": True}, source="hub")
        return {"ok": True, "away": None, "waiting": found["counts"]["decide"]}

    # -- for an agent -----------------------------------------------------------------------------------------------------------------
    def tool(self, a: dict[str, Any]) -> Any:
        found = self.view(a.get("since"))
        if found.get("ok") and found["away"] is None:                       # nobody has come back from anywhere: since the last visit
            last = self.db.query("SELECT end FROM visits WHERE sure=1 ORDER BY end DESC LIMIT 2")
            found = self.view(last[-1]["end"] if last else "24h")
        if not found.get("ok") or a.get("format") != "text":
            return found
        return {"ok": True, "text": self.text(found, a.get("lang") or "es")}

    @staticmethod
    def text(found: dict[str, Any], lang: str = "es") -> str:
        """The whole thing to be read, or read out."""
        es = lang == "es"
        heads = {"decide": ("Por decidir", "To decide"), "broken": ("Sigue sin salir", "Still failing"), "arrived": ("Ha llegado", "Arrived"), "done": ("Se ha hecho", "Done"), "fixed": ("Falló y ya está bien", "Failed and is fine now"),
                 "missed": ("Se pasó", "Went by")}

        def line(i: dict[str, Any], matter: str = "") -> str:
            due = (("caducó " if i["what"] == "missed" else "venció " if i["late"] else "vence ") if es else ("ran out " if i["what"] == "missed" else "was due " if i["late"] else "due ")) if i["expires"] else ""
            title, text = (i.get("title_i18n") or {}).get(lang) or i["title"], i["text"][lang]
            when = f"{due}{i['when'][lang]}" if i["when"][lang] not in text else ""
            tail = ", ".join(x for x in (matter, when) if x)
            text = text.rstrip(".") if tail else text
            return f"- {title}" + ("" if not text else f" {text}" if title[-1:] in "?!.:" else f": {text}") + (f" ({tail})" if tail else "")

        lines, first = [found["headline"][lang]], set(found["first"])
        names = {i["id"]: m["name"] for m in found["matters"] for i in m["items"]}
        soon = {i["id"]: i for m in found["matters"] for i in m["items"] if i["id"] in first}
        if soon:
            lines += [f"\n## {'Vence antes' if es else 'Due first'}", *(line(soon[k], names[k]) for k in found["first"])]
        for m in found["matters"]:
            mine = [i for i in m["items"][:m["shown"]] if i["id"] not in first]
            if not mine:
                continue
            lines.append(f"\n## {m['name'] or ('Lo demás' if es else 'Everything else')}")
            what = ""
            for i in mine:
                if i["what"] != what:
                    what = i["what"]
                    lines.append(f"{heads[what][0 if es else 1]}:")
                lines.append(line(i))
            if len(m["items"]) > m["shown"]:
                rest = m["items"][m["shown"]:]
                lines.append(f"- {'y' if es else 'and'} {len(rest)} {'más' if es else 'more'}: " + ", ".join(i["title"] for i in rest[:6]))
        return "\n".join(lines)


_NAME = re.compile(r"\b[A-ZÁÉÍÓÚÑ][\wáéíóúñü]{2,}")


def faithful(text: str, facts: str) -> bool:
    """A sentence of the model only passes when every figure and every name in it is in the facts."""
    source, low = set(re.findall(r"\d+(?:[.,:]\d+)*", facts)), mg.fold(facts)
    if len(text) > 260 or any(n not in source for n in re.findall(r"\d+(?:[.,:]\d+)*", text)):
        return False
    known = {mg.fold(x) for x in (*DAYS_EN, *MONTHS_EN, "Faustus", "January", "February", "March", "April", "June", "July", "August", "September", "October", "November", "December")}
    words = [m for m in _NAME.finditer(text) if m.start() > 0 and not re.search(r"[.!?:]\s*$", text[: m.start()])]
    return all(mg.fold(m.group(0)) in low or mg.fold(m.group(0)) in known for m in words)

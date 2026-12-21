"""Modes: one name for how the person wants everything while they do one thing (facet ``modes``).

A mode gathers what already exists: the front page's blocks, the apps to have ready or let sleep (:meth:`Hub.start` /
:meth:`Hub.stop`, the launch groups of :mod:`profiles`), the model servers on the GPUs (:mod:`launch`, with their leases),
the sphere, and who may interrupt (:meth:`holds`, asked by :meth:`NotifyFacet.send`). ``Todo`` is having none.

``<data>/modes.json``::

    {"modes": [{"id": "escribir", "name": {"es": "Escribir", "en": "Write"},
       "home": {"blocks": ["resume"], "focus": "writer", "apps": [], "types": ["text"], "projects": []},   # [] = everything
       "apps": {"prepare": [], "open": ["writer"], "groups": [], "sleep": ["*"], "keep": []},
       "models": {"services": [{"id": "comfyui", "gpu": null}], "ollama": [], "free": ["comfyui"]},
       "interrupt": {"who": "apps", "apps": ["writer"], "topics": ["reminder"], "urgent": true},
       "sphere": "", "enter": {"hours": [{"start": "09:00", "end": "11:00", "days": "daily"}], "apps": [], "leave_with_app": true}}],
     "session": {...}, "removed": [...]}

**Entering** takes effect at once for the page and the notices; apps and models follow on a worker (``applying``).
**Leaving** undoes only what the mode did: an app it started stops if nobody uses it, one it put to sleep comes back, a
model server likewise; what was already there is not touched. The session is written before each step, so a Hub that
restarts in the middle still knows what to undo.

*In use* means an open window, work in progress reported by the app, a GPU lease, an agent or another app calling it in
the last minutes. An app in use, on the keep-alive list or on another machine never sleeps.
"""

from __future__ import annotations

import copy
import json
import logging
import os
import re
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from typing import Any, Callable, Optional

from .. import notify_channels as nc
from ..atomic import write_json_atomic
from ..service_contracts import OWNERS
from . import notice_rules as nr
from . import procs
from .facets import Facet, Request, deny_anonymous, deny_unless_hub
from .spheres import parse_days

logger = logging.getLogger("hoard_hub.modes")

EVERYTHING = "todo"
TICK_S = 15.0
RECENT_CALL_S = 600.0
WHO = ("all", "apps", "none")
RUNNING = ("running", "starting")
_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
_HHMM = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")


def _name(es: str, en: str) -> dict[str, str]:
    return {"es": es, "en": en}


def blank(mode_id: str = "") -> dict[str, Any]:
    return {"id": mode_id, "name": _name(mode_id.title(), mode_id.title()), "home": {"blocks": [], "focus": "", "apps": [], "types": [], "projects": []},
            "apps": {"prepare": [], "open": [], "groups": [], "sleep": [], "keep": []},
            "models": {"services": [], "ollama": [], "free": []},
            "interrupt": {"who": "all", "apps": [], "topics": [], "urgent": True}, "sphere": "",
            "enter": {"hours": [], "apps": [], "leave_with_app": True}}


def _with(mode_id: str, es: str, en: str, **parts: Any) -> dict[str, Any]:
    out = blank(mode_id)
    out["name"] = _name(es, en)
    for key, value in parts.items():
        out[key] = {**out[key], **value} if isinstance(value, dict) else value
    return out


def default_modes() -> list[dict[str, Any]]:
    return [
        _with(EVERYTHING, "Todo", "Everything"),
        _with("escribir", "Escribir", "Write", home={"blocks": ["resume", "night", "things", "time"], "focus": "writer",
                                                         "types": ["text", "quote", "document", "character", "place", "page", "card", "audio"]},
              apps={"open": ["writer"], "sleep": ["*"]}, models={"free": ["comfyui"]},
              interrupt={"who": "apps", "apps": ["writer"], "topics": ["reminder"]}),
        _with("taller", "Taller", "Workshop", home={"blocks": ["summary", "resume", "apps", "night", "suggestion", "things", "time"],
                                                         "types": ["mesh", "print", "item", "design", "image", "recipe", "video"]},
              apps={"prepare": ["vulcan", "phidias", "nikias"]}, models={"services": [{"id": "comfyui", "gpu": None}]},
              interrupt={"who": "apps", "apps": ["vulcan", "phidias", "nikias", "seurat", "plato", "gepetto", "gulliver"],
                         "topics": ["reminder", "deadline", "parcel_today", "restock", "outage"]}),
        _with("trabajo", "Trabajo", "Work", home={"blocks": ["attention", "summary", "resume", "night", "suggestion", "things", "time"],
                                                      "types": ["deck", "document", "table", "task", "deadline", "contact", "expense", "audio", "link", "code"]},
              apps={"prepare": ["kafka", "people", "cicero"]}, sphere="work",
              interrupt={"who": "apps", "apps": ["kafka", "people", "cicero", "talos", "baird"],
                         "topics": ["reminder", "deadline", "flight", "decision", "outage"]}),
    ]


def _texts(value: Any, field: str, errors: list[str], *, lower: bool = True) -> list[str]:
    if isinstance(value, str):
        value = [v for v in re.split(r"[,\n]", value)]
    if not isinstance(value, (list, tuple)) or not all(isinstance(v, str) for v in value):
        errors.append(f"{field}: a list of texts")
        return []
    return list(dict.fromkeys((v.strip().lower() if lower else v.strip()) for v in value if v.strip()))[:100]


def clean_mode(raw: Any, base: Optional[dict[str, Any]] = None) -> tuple[dict[str, Any], list[str]]:
    """``raw`` over ``base`` (keys left out keep their value), validated: ``(mode, errors)``."""
    if not isinstance(raw, dict):
        return blank(), ["a mode must be an object"]
    errors: list[str] = []
    mode_id = str(raw.get("id") or (base or {}).get("id") or "").strip().lower()
    if not _ID.match(mode_id):
        errors.append("id: 1-32 characters a-z, 0-9, '-' or '_'")
    out = copy.deepcopy(base) if base else blank(mode_id)
    out["id"] = mode_id
    unknown = set(raw) - set(blank()) - {"builtin"}
    if unknown:
        errors.append("unknown: " + ", ".join(sorted(unknown)))
    name = raw.get("name")
    if name is not None:
        if isinstance(name, str):
            name = _name(name, name)
        es, en = (str(name.get(k) or "").strip()[:40] for k in ("es", "en")) if isinstance(name, dict) else ("", "")
        if es or en:
            out["name"] = _name(es or en, en or es)
        else:
            errors.append("name: text or {es, en}")
    lists = {"home": ("blocks", "apps", "types", "projects"), "apps": ("prepare", "open", "groups", "sleep", "keep"), "models": ("ollama", "free"),
             "interrupt": ("apps", "topics"), "enter": ("apps",)}
    for part, keys in lists.items():
        value = raw.get(part)
        if value is None:
            continue
        if not isinstance(value, dict):
            errors.append(f"{part}: an object")
            continue
        extra = set(value) - set(blank()[part])
        if extra:
            errors.append(f"{part}: unknown {', '.join(sorted(extra))}")
        for key in keys:
            if value.get(key) is not None:
                out[part][key] = _texts(value[key], f"{part}.{key}", errors, lower=key not in ("groups", "ollama", "projects"))
    home, models, who, enter = (raw.get(k) if isinstance(raw.get(k), dict) else {} for k in ("home", "models", "interrupt", "enter"))
    if home.get("focus") is not None:
        out["home"]["focus"] = str(home["focus"]).strip().lower()[:64]
    if models.get("services") is not None:
        services = []
        for item in models["services"] if isinstance(models["services"], (list, tuple)) else [None]:
            item = {"id": item} if isinstance(item, str) else item
            gpu = item.get("gpu") if isinstance(item, dict) else None
            if not isinstance(item, dict) or not str(item.get("id") or "").strip() or not (gpu is None or isinstance(gpu, (int, str))):
                errors.append("models.services: [{id, gpu?}]")
                break
            services.append({"id": str(item["id"]).strip(), "gpu": gpu if gpu not in ("", "auto") else None})
        out["models"]["services"] = services
    if who.get("who") is not None:
        if who["who"] in WHO:
            out["interrupt"]["who"] = who["who"]
        else:
            errors.append(f"interrupt.who: {', '.join(WHO)}")
    if who.get("urgent") is not None:
        out["interrupt"]["urgent"] = bool(who["urgent"])
    bad = [t for t in out["interrupt"]["topics"] if t not in nr.TOPICS]
    if bad:
        errors.append(f"interrupt.topics: unknown {', '.join(bad)}")
    if raw.get("sphere") is not None:
        out["sphere"] = str(raw["sphere"]).strip().lower()[:32]
    if enter.get("leave_with_app") is not None:
        out["enter"]["leave_with_app"] = bool(enter["leave_with_app"])
    if enter.get("hours") is not None:
        hours = []
        for item in enter["hours"] if isinstance(enter["hours"], (list, tuple)) else [None]:
            start, end = (str((item or {}).get(k) or "").strip() for k in ("start", "end")) if isinstance(item, dict) else ("", "")
            days = (item or {}).get("days") or "daily" if isinstance(item, dict) else "daily"
            if not _HHMM.match(start) or not _HHMM.match(end) or start == end or not parse_days(days):
                errors.append("enter.hours: [{start: HH:MM, end: HH:MM, days}]")
                break
            hours.append({"start": start.zfill(5), "end": end.zfill(5), "days": days})
        out["enter"]["hours"] = hours
    if mode_id == EVERYTHING and not errors:
        fixed = _with(EVERYTHING, out["name"]["es"], out["name"]["en"])        # having no mode asks nothing of anything
        fixed["home"] = out["home"]
        out = fixed
    return out, errors


class ModesFacet(Facet):
    id = "modes"
    ui_scripts = ("modes.js",)

    def __init__(self, hub: Any, *, clock: Callable[[], float] = time.time):
        super().__init__(hub)
        self.clock = clock
        self.path = os.path.join(hub.config.data_dir, "modes.json")
        self._lock = threading.RLock()
        self._work = threading.Lock()                # one change of apps and models at a time
        self._seq = 0
        self._applying = 0
        self._last: Optional[dict[str, Any]] = None  # what the last change did
        self._open_before: dict[str, bool] = {}
        self._gone = 0
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._unsubscribe: Optional[Callable[[], None]] = None
        self.ollama_url = "http://127.0.0.1:11434"
        self._state = self._load()

    # -- store -----------------------------------------------------------------------------------------------------
    def _load(self) -> dict[str, Any]:
        try:
            with open(self.path, encoding="utf-8-sig") as fh:
                raw = json.load(fh)
        except FileNotFoundError:
            raw = {}
        except (OSError, ValueError):
            logger.warning("modes.json is unreadable; the Hub's own modes apply until one is saved")
            raw = {}
        raw = raw if isinstance(raw, dict) else {}
        removed = [str(x) for x in raw.get("removed") or []]
        modes: list[dict[str, Any]] = []
        for item in raw.get("modes") or []:
            mode, errors = clean_mode(item)
            if errors:
                logger.warning("a mode was skipped: %s", "; ".join(errors))
            elif all(m["id"] != mode["id"] for m in modes):
                modes.append(mode)
        for own in default_modes():
            if own["id"] not in removed and all(m["id"] != own["id"] for m in modes):
                modes.append(own)
        modes.sort(key=lambda m: m["id"] != EVERYTHING)
        session = raw.get("session") if isinstance(raw.get("session"), dict) else {}
        if session.get("mode") not in {m["id"] for m in modes}:
            session = {**session, "mode": EVERYTHING}
        return {"modes": modes, "removed": removed, "session": session, "window": str(raw.get("window") or "")}

    def _save(self) -> None:
        write_json_atomic(self.path, self._state)

    def _facet(self, facet_id: str) -> Any:
        return self.hub.facet(facet_id)

    # -- reading ------------------------------------------------------------------------------------------------------
    def list(self) -> list[dict[str, Any]]:
        with self._lock:
            return copy.deepcopy(self._state["modes"])

    def mode(self, mode_id: Any) -> Optional[dict[str, Any]]:
        """A mode by id or by its name in either language."""
        want = nr.fold(mode_id)
        for m in self.list():
            if want in (m["id"], nr.fold(m["name"]["es"]), nr.fold(m["name"]["en"])):
                return m
        return None

    def active(self) -> dict[str, Any]:
        with self._lock:
            current = self._state["session"].get("mode")
        return self.mode(current) or self.mode(EVERYTHING) or default_modes()[0]

    def active_apps(self) -> set[str]:
        """The apps the active mode is about (one of them falling is something the person notices)."""
        m = self.active()
        return {*m["apps"]["prepare"], *m["apps"]["open"], *([m["home"]["focus"]] if m["home"]["focus"] else [])}

    def sleeping(self, app_id: str) -> bool:
        """The active mode put this app to sleep: nothing automatic wakes it."""
        with self._lock:
            return app_id in (self._state["session"].get("slept") or [])

    def view(self) -> dict[str, Any]:
        with self._lock:
            session = copy.deepcopy(self._state["session"])
        mode = self.active()
        known = {a.id for a in self.hub.apps}
        modes = []
        for m in self.list():
            named = [*m["apps"]["prepare"], *m["apps"]["open"], *([m["home"]["focus"]] if m["home"]["focus"] else [])]
            modes.append({**m, "missing": [a for a in dict.fromkeys(named) if self.hub.get(a) is None], "removable": m["id"] != EVERYTHING})
        return {"ok": True, "active": mode["id"], "mode": mode, "since": session.get("since"), "by": session.get("by") or "", "until": session.get("until"),
                "applying": self._applying > 0, "home": mode["home"],
                "did": {"started": session.get("started") or [], "slept": session.get("slept") or [], "services": session.get("services") or [],
                        "freed": [s["id"] for s in session.get("freed") or []], "ollama": session.get("ollama") or []},
                "last": self._last, "modes": modes, "topics": [{"id": k, "name": _name(v[0], v[1])} for k, v in nr.TOPICS.items() if k != "machine"],
                "apps": sorted(known), "groups": sorted(self.hub.profiles()), "spheres": self._spheres()}

    def _spheres(self) -> list[dict[str, Any]]:
        sp = self._facet("spheres")
        return [{"id": s["id"], "name": s["name"]} for s in sp.list()] if sp else []

    # -- who may interrupt -------------------------------------------------------------------------------------------------
    def holds(self, note: dict[str, Any], verdict: Optional[dict[str, Any]] = None) -> bool:
        """Must this notice wait because of the active mode? (What waits is in the next summary, and told on leaving.)"""
        rule = self.active()["interrupt"]
        if rule["who"] == "all" or (note.get("priority") == "urgent" and rule["urgent"]):
            return False
        if rule["who"] == "none":
            return True
        thing = str((verdict or {}).get("thing") or "")
        about = {str(note.get("app") or "").lower(), *re.split(r"[/:]", thing.lower())}    # the Hub speaks for an app: hub/incident/writer
        return not (about & set(rule["apps"]) or (verdict or {}).get("topic") in rule["topics"])

    # -- editing -----------------------------------------------------------------------------------------------------------------
    def save(self, raw: Any) -> dict[str, Any]:
        """Create or change a mode (keys left out keep their value)."""
        raw = dict(raw) if isinstance(raw, dict) else raw
        if isinstance(raw, dict) and not raw.get("id"):
            name = raw.get("name")
            name = (name.get("es") or name.get("en")) if isinstance(name, dict) else name
            slug = re.sub(r"[^a-z0-9]+", "-", nr.fold(name)).strip("-")[:28]
            taken = {m["id"] for m in self.list()}
            if slug:
                raw["id"] = next(s for s in [slug, *(f"{slug}-{n}" for n in range(2, 999))] if s not in taken)
        base = self.mode(raw.get("id")) if isinstance(raw, dict) else None
        mode, errors = clean_mode(raw, base)
        sphere = mode["sphere"]
        if sphere and self._facet("spheres") is not None and self._facet("spheres").get(sphere) is None:
            errors.append(f"sphere: unknown {sphere}")
        unknown = [g for g in mode["apps"]["groups"] if g not in self.hub.profiles()]
        if unknown:
            errors.append(f"apps.groups: unknown {', '.join(unknown)}")
        if errors:
            return {"ok": False, "status": 400, "error": "; ".join(errors), "errors": errors}
        with self._lock:
            modes = self._state["modes"]
            at = next((i for i, m in enumerate(modes) if m["id"] == mode["id"]), None)
            if at is None:
                modes.append(mode)
            else:
                modes[at] = mode
            self._state["removed"] = [x for x in self._state["removed"] if x != mode["id"]]
            self._save()
            current = self._state["session"].get("mode") == mode["id"]
        if current:
            self._change(mode["id"], "edit")          # what was added or taken away applies now
        self.hub._safe_emit("hub.mode.saved", {"mode": mode["id"]})
        return {"ok": True, "mode": mode, "created": at is None}

    def remove(self, mode_id: Any) -> dict[str, Any]:
        mode = self.mode(mode_id)
        if mode is None:
            return {"ok": False, "status": 404, "error": f"unknown mode: {mode_id}"}
        if mode["id"] == EVERYTHING:
            return {"ok": False, "status": 400, "error": "this mode is having none; it stays"}
        if self.active()["id"] == mode["id"]:
            self.set(EVERYTHING, by="person")
        with self._lock:
            self._state["modes"] = [m for m in self._state["modes"] if m["id"] != mode["id"]]
            self._state["removed"] = sorted({*self._state["removed"], mode["id"]})
            self._save()
        self.hub._safe_emit("hub.mode.saved", {"mode": mode["id"], "removed": True})
        return {"ok": True, "removed": mode["id"]}

    def restore(self) -> dict[str, Any]:
        """The Hub's own modes as they came; the person's stay."""
        with self._lock:
            own = {m["id"]: m for m in default_modes()}
            self._state["modes"] = [*own.values(), *(m for m in self._state["modes"] if m["id"] not in own)]
            self._state["removed"] = []
            self._save()
        return self.view()

    # -- what is being used --------------------------------------------------------------------------------------------------------
    def _using(self, app: Any, row: Optional[dict[str, Any]] = None) -> str:
        """Why ``app`` is in use (``window``, ``working``, ``gpu``, ``calls``), or an empty text."""
        try:
            row = row or next((a for a in self.hub.snapshot().get("apps") or [] if a.get("id") == app.id), {})
            if row.get("windows"):
                return "window"
            if any(l.get("owner") == app.id and l.get("state") == "granted" for l in self.hub.leases.status().get("leases") or []):
                return "gpu"
            since = self.clock() - RECENT_CALL_S
            if self.hub.events.query(type="agent.call", source=app.id, since_ts=since, limit=1):
                return "calls"
            for ev in self.hub.events.query(type="hub.call", text=f'"app": "{app.id}"', since_ts=since, limit=50):
                if (ev.get("data") or {}).get("caller") not in ("hub", None, ""):
                    return "calls"
            return "working" if self.hub.work_in_progress(app) else ""
        except Exception:  # noqa: BLE001 - when it cannot be known, it is in use
            logger.warning("could not tell whether %s is in use", app.id, exc_info=True)
            return "unknown"

    def _resolve(self, ids: Any) -> list[str]:
        return list(dict.fromkeys(app.id for app in (self.hub.get(i) for i in ids) if app is not None))

    def _wanted(self, mode: dict[str, Any]) -> tuple[list[str], list[str]]:
        """``(apps to have ready, of those the ones with a window)`` of a mode, its launch groups included."""
        profiles = self.hub.profiles()
        ready, windows = [*mode["apps"]["prepare"]], [*mode["apps"]["open"]]
        for name in mode["apps"]["groups"]:
            if name in profiles:
                ready += profiles[name].apps
                windows += profiles[name].desktop
        windows = self._resolve(windows)
        return [a for a in self._resolve(ready) if a not in windows], windows

    def plan(self, mode_id: Any) -> dict[str, Any]:
        """What entering a mode would do now, without doing it."""
        mode = self.mode(mode_id)
        if mode is None:
            return {"ok": False, "status": 404, "error": f"unknown mode: {mode_id}", "modes": [m["id"] for m in self.list()]}
        rows = {a["id"]: a for a in self.hub.snapshot().get("apps") or []}
        ready, windows = self._wanted(mode)
        up = {i for i, r in rows.items() if r.get("state") in RUNNING or r.get("where")}
        sleep, stay = self._sleepers(mode, rows, {*ready, *windows})
        with self._lock:
            mine = list(self._state["session"].get("started") or [])
            slept = list(self._state["session"].get("slept") or [])
        return {"ok": True, "mode": mode["id"], "start": [a for a in ready + windows if a not in up], "open": windows,
                "wake": [a for a in slept if a not in sleep and not self._sleeps(mode, a, {*ready, *windows})],
                "stop": [a for a in mine if a not in ready + windows and a in up and self.hub.get(a) and not self._using(self.hub.get(a), rows.get(a))],
                "sleep": sleep, "stay": stay, "services": [s["id"] for s in mode["models"]["services"]], "free": mode["models"]["free"],
                "ollama": mode["models"]["ollama"], "missing": [a for a in [*mode["apps"]["prepare"], *mode["apps"]["open"]] if self.hub.get(a) is None]}

    def _sleeps(self, mode: dict[str, Any], app_id: str, wanted: set[str]) -> bool:
        listed = mode["apps"]["sleep"]
        return app_id not in wanted and app_id not in self._resolve(mode["apps"]["keep"]) and ("*" in listed or app_id in self._resolve(listed))

    def _sleepers(self, mode: dict[str, Any], rows: dict[str, dict[str, Any]], wanted: set[str]) -> tuple[list[str], list[dict[str, str]]]:
        """``(apps to put to sleep, [{app, why}] of the ones that stay)``. Asking for every app spares the services the
        others lean on (memory, voice, embeddings); naming one of them does put it to sleep."""
        if not mode["apps"]["sleep"]:
            return [], []
        keep = self._facet("keepalive")
        always = set(keep.apps()) if keep is not None else set()
        services = set(self._resolve(OWNERS.values()))
        named = set(self._resolve(mode["apps"]["sleep"]))
        asked, stay = [], []
        for app_id, row in rows.items():
            app = self.hub.get(app_id)
            if app is None or row.get("where") or row.get("state") not in RUNNING or not self._sleeps(mode, app.id, wanted):
                continue
            if app.id in always:
                stay.append({"app": app.id, "why": "keep_alive"})
            elif app.id in services and app.id not in named:
                stay.append({"app": app.id, "why": "service"})
            elif not app.launchable:
                stay.append({"app": app.id, "why": "cannot_come_back"})
            else:
                asked.append((app, row))
        sleep = []
        if asked:
            with ThreadPoolExecutor(max_workers=min(8, len(asked))) as pool:
                for (app, _row), why in zip(asked, pool.map(lambda pair: self._using(*pair), asked)):
                    if why:
                        stay.append({"app": app.id, "why": why})
                    else:
                        sleep.append(app.id)
        return sleep, stay

    # -- entering and leaving ------------------------------------------------------------------------------------------------------------
    def set(self, mode_id: Any, *, by: str = "person", until: Optional[float] = None, wait: bool = False) -> dict[str, Any]:
        """Enter a mode (``todo`` leaves the one there is). The page and the notices change now; ``wait`` also waits
        for the apps and the models."""
        mode = self.mode(mode_id)
        if mode is None:
            return {"ok": False, "status": 404, "error": f"unknown mode: {mode_id}", "modes": [m["id"] for m in self.list()]}
        with self._lock:
            before = self._state["session"].get("mode") or EVERYTHING
            if before == mode["id"]:
                self._state["session"].update(by=by if by == "person" else self._state["session"].get("by") or by)
                if by == "person":
                    self._state["session"]["until"] = None
                self._save()
                return {**self.view(), "changed": False}
            since = float(self._state["session"].get("since") or self.clock())
        previous = self.mode(before) or default_modes()[0]
        done = self._change(mode["id"], by, until)
        self.hub._safe_emit("hub.mode.changed", {"from": before, "to": mode["id"], "by": by})
        if before != EVERYTHING:
            self._tell_held(previous, since)
        if wait:
            done.wait(180)
        return {**self.view(), "changed": True, "from": before}

    def _change(self, mode_id: str, by: str, until: Optional[float] = None) -> threading.Event:
        done = threading.Event()
        with self._lock:
            session = self._state["session"]
            if by != "edit":
                session.update(mode=mode_id, since=self.clock(), by=by, until=until)
            self._seq += 1
            seq = self._seq
            self._applying += 1
            self._save()

        def work() -> None:
            try:
                with self._work:
                    if seq == self._seq:             # a newer change makes this one pointless
                        self._apply(mode_id, seq)
            except Exception:  # noqa: BLE001
                logger.exception("applying the mode %s failed", mode_id)
            finally:
                with self._lock:
                    self._applying -= 1
                done.set()
                self.hub._safe_emit("hub.mode.applied", {"mode": mode_id, **{k: v for k, v in (self._last or {}).items() if k != "mode"}})

        threading.Thread(target=work, name="hoard-hub-mode", daemon=True).start()
        return done

    def _note(self, **changes: Any) -> None:
        with self._lock:
            self._state["session"].update(changes)
            self._save()

    def _session(self, key: str) -> list[Any]:
        with self._lock:
            return list(self._state["session"].get(key) or [])

    def _apply(self, mode_id: str, seq: int) -> None:
        mode = self.mode(mode_id)
        if mode is None or self.hub.config.isolated:
            return
        did: dict[str, Any] = {"mode": mode_id, "started": [], "opened": [], "woken": [], "stopped": [], "slept": [], "stay": [], "errors": []}
        self._last = did

        def failed(what: str, res: dict[str, Any]) -> None:
            if not res.get("ok"):
                did["errors"].append({"what": what, "error": str(res.get("error") or "failed")[:200]})

        self._apply_sphere(mode)
        rows = {a["id"]: a for a in self.hub.snapshot().get("apps") or []}
        ready, windows = self._wanted(mode)
        wanted = {*ready, *windows}
        up = {i for i, r in rows.items() if r.get("state") in RUNNING or r.get("where")}

        # 1. what the mode needs
        for app_id in ready + windows:
            if seq != self._seq:
                return
            was_up, slept = app_id in up, app_id in self._session("slept")
            if slept:
                self._note(slept=[a for a in self._session("slept") if a != app_id])
            elif not was_up:
                self._note(started=[*self._session("started"), app_id])            # written first: a Hub that falls here still undoes it
            if app_id in windows:
                res = self.hub.open(app_id, "window") if not rows.get(app_id, {}).get("windows") else {"ok": True}
                did["opened"].append(app_id)
            else:
                res = self.hub.start(app_id, wait=False) if not was_up else {"ok": True}
            failed(app_id, res)
            if not was_up:
                if res.get("ok"):
                    did["started"].append(app_id)
                elif not slept:
                    self._note(started=[a for a in self._session("started") if a != app_id])
        # 2. what the last mode started and nobody uses
        for app_id in self._session("started"):
            app = self.hub.get(app_id)
            if seq != self._seq:
                return
            if app_id in wanted:
                continue
            self._note(started=[a for a in self._session("started") if a != app_id])
            keep = self._facet("keepalive")
            if app is None or app_id not in up or (keep is not None and app_id in keep.apps()):
                continue
            why = self._using(app, rows.get(app_id))
            if why:
                did["stay"].append({"app": app_id, "why": why})
                continue
            res = self._put_down(app_id)
            failed(app_id, res)
            if res.get("ok"):
                did["stopped"].append(app_id)
                if keep is not None:
                    keep.record_stopped([app_id])                                  # it was not running before the mode either
        # 3. what this mode lets sleep, and what wakes up
        sleep, stay = self._sleepers(mode, rows, wanted)
        did["stay"] += stay
        for app_id in sleep:
            if seq != self._seq:
                return
            if app_id in did["stopped"] or app_id in self._session("slept"):
                continue
            self._note(slept=[*self._session("slept"), app_id])
            res = self._put_down(app_id)
            failed(app_id, res)
            if res.get("ok"):
                did["slept"].append(app_id)
            else:
                self._note(slept=[a for a in self._session("slept") if a != app_id])
        for app_id in self._session("slept"):
            if seq != self._seq:
                return
            if app_id in sleep or self._sleeps(mode, app_id, wanted):
                continue
            self._note(slept=[a for a in self._session("slept") if a != app_id])
            if self.hub.get(app_id) is None:
                continue
            res = self.hub.start(app_id, wait=len(did["woken"]) % 3 == 2)           # a few at a time, not thirty at once
            failed(app_id, res)
            if res.get("ok"):
                did["woken"].append(app_id)
        self._apply_models(mode, did, failed)

    def _put_down(self, app_id: str) -> dict[str, Any]:
        """Stop an app without leaving the mark of a manual stop: whoever needs it can start it."""
        res = self.hub.stop(app_id, by="agent")
        if self.hub.stopped_by(app_id) == "agent":
            self.hub._manual_stop([app_id], False)
        return res

    def _apply_sphere(self, mode: dict[str, Any]) -> None:
        spheres = self._facet("spheres")
        if spheres is None:
            return
        with self._lock:
            session = self._state["session"]
            back, given = session.get("sphere_before"), session.get("sphere_given")
        now = spheres.active()
        if mode["sphere"] and spheres.get(mode["sphere"]) is not None:
            if now != mode["sphere"]:
                self._note(sphere_before=back or now, sphere_given=mode["sphere"])
                spheres.set_active(mode["sphere"])
            elif back:
                self._note(sphere_given=mode["sphere"])
        elif back:
            self._note(sphere_before="", sphere_given="")
            if now == given:                         # the person did not choose another one meanwhile
                spheres.set_active(back)

    # -- models ------------------------------------------------------------------------------------------------------------------------------
    def _servers(self) -> list[dict[str, Any]]:
        try:
            return self.hub.services().get("items") or []
        except Exception:  # noqa: BLE001
            logger.warning("the model servers could not be listed", exc_info=True)
            return []

    @staticmethod
    def _is(item: dict[str, Any], wanted: str) -> bool:
        return item["id"] == wanted or item["kind"] == wanted

    def _server_busy(self, item: dict[str, Any]) -> bool:
        """Is a model server rendering for someone? A ComfyUI says so in its queue."""
        if item["kind"] != "comfyui":
            return False
        status, body = procs.fetch_json(item["url"] + "/queue", timeout=3.0)
        return status is None or bool((body or {}).get("queue_running") or (body or {}).get("queue_pending"))

    def _apply_models(self, mode: dict[str, Any], did: dict[str, Any], failed: Callable[[str, dict[str, Any]], None]) -> None:
        want, free = mode["models"]["services"], mode["models"]["free"]
        mine, freed = self._session("services"), self._session("freed")
        if not (want or free or mine or freed or mode["models"]["ollama"] or self._session("ollama")):
            return
        items = self._servers()
        did.update(services=[], freed=[], models=[])
        for spec in want:
            if any(self._is(i, spec["id"]) and i["state"] in RUNNING for i in items):
                continue
            res = self.hub.service_start(spec["id"], gpu=spec["gpu"])
            failed(spec["id"], res)
            if res.get("ok") and not res.get("already"):
                name = str(res.get("service") or spec["id"])
                self._note(services=[*self._session("services"), name])
                did["services"].append(name)
        for name in mine:                                                           # started by the mode that ends
            item = next((i for i in items if i["id"] == name), None)
            if any(self._is(item or {"id": name, "kind": name.split("@")[0]}, s["id"]) for s in want):
                continue
            self._note(services=[s for s in self._session("services") if s != name])
            if item is None or item["state"] not in RUNNING:
                continue
            if self._server_busy(item):
                did["stay"].append({"app": name, "why": "working"})
                continue
            failed(name, self.hub.service_stop(name, by="agent"))
            self._release("service:" + name)
        for item in items:
            if item["state"] != "running" or not item.get("stoppable") or not any(self._is(item, f) for f in free) or item["id"] in mine:
                continue
            if self._server_busy(item):
                did["stay"].append({"app": item["id"], "why": "working"})
                continue
            gpus = [l.get("gpu") for l in self.hub.leases.status().get("leases") or [] if l.get("purpose") == item["id"]]
            self._note(freed=[*self._session("freed"), {"id": item["id"], "gpu": gpus[0] if gpus else None}])
            res = self.hub.service_stop(item["id"], by="agent")
            self._release("service:" + item["id"])
            failed(item["id"], res)
            if res.get("ok"):
                did["freed"].append(item["id"])
        for old in freed:
            if any(self._is({"id": old["id"], "kind": old["id"].split("@")[0]}, f) for f in free):
                continue
            self._note(freed=[s for s in self._session("freed") if s["id"] != old["id"]])
            failed(old["id"], self.hub.service_start(old["id"], gpu=old.get("gpu")))
        self._apply_ollama(mode["models"]["ollama"], did, failed)

    def _release(self, target: str) -> None:
        if self.hub.stopped_by(target) == "agent":
            self.hub._manual_stop([target], False)

    def _ollama(self, model: str, keep: Any) -> dict[str, Any]:
        body = json.dumps({"model": model, "keep_alive": keep, "stream": False}).encode()
        req = urllib.request.Request(self.ollama_url + "/api/generate", body, {"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:  # noqa: S310 - loopback
                return {"ok": resp.status == 200}
        except OSError as exc:
            return {"ok": False, "error": f"Ollama: {exc}"}

    def _apply_ollama(self, want: list[str], did: dict[str, Any], failed: Callable[[str, dict[str, Any]], None]) -> None:
        mine = self._session("ollama")
        if not want and not mine:
            return
        _, body = procs.fetch_json(self.ollama_url + "/api/ps", timeout=3.0)
        loaded = {str(m.get("name")) for m in (body or {}).get("models") or [] if isinstance(m, dict)}
        for model in mine:
            if model not in want:
                self._note(ollama=[m for m in self._session("ollama") if m != model])
                if model in loaded:
                    failed(model, self._ollama(model, 0))
        for model in want:
            if model in loaded or model in mine:
                continue
            res = self._ollama(model, -1)
            failed(model, res)
            if res["ok"]:
                self._note(ollama=[*self._session("ollama"), model])
                did["models"].append(model)

    # -- what waited ------------------------------------------------------------------------------------------------------------------------------
    def _tell_held(self, mode: dict[str, Any], since: float) -> None:
        """On leaving: one notice with what would have interrupted and still matters."""
        notify = self._facet("notify")
        if notify is None or self.active()["interrupt"]["who"] == "none":
            return
        now = self.clock()
        rows = [r for r in notify.window(since, now) if r["held"] == "mode" and not r["closed_ts"] and not r["opened_ts"]
                and (r["expires"] is None or r["expires"] > now)]
        latest = list({r["thing"]: r for r in rows}.values())
        if not latest:
            return
        es = notify._lang() == "es"
        name = mode["name"]["es" if es else "en"]
        n = len(latest)
        title = latest[0]["title"] if n == 1 else (f"Mientras estabas en {name}: {n} avisos" if es else f"While you were in {name}: {n} notices")
        body = latest[0]["body"] if n == 1 else "\n".join(f"- {r['title']}" for r in latest[-8:])
        url = latest[0]["url"] if n == 1 else self.hub.config.url.rstrip("/") + "/#hub/summaries"
        spheres = self._facet("spheres")
        sphere = spheres.get(latest[-1]["sphere"]) if spheres else None
        notify.send(title, body, app=latest[0]["app"] if n == 1 else "hub", sphere=latest[-1]["sphere"], group="mode", url=url,
                    channels_override=[c for c in ((sphere or {}).get("notify") or {}).get("high") or ["windows"] if c != "digest"])

    # -- entering by itself ----------------------------------------------------------------------------------------------------------------------------
    def start(self) -> None:
        self._unsubscribe = self.hub.events.subscribe(self._on_event)
        if self.hub.config.jobs_enabled and not self.hub.config.isolated:      # only the Hub that serves changes modes by itself
            self._thread = threading.Thread(target=self._loop, name="hoard-hub-modes", daemon=True)
            self._thread.start()

    def close(self) -> None:
        self._stop.set()
        if self._unsubscribe:
            self._unsubscribe()
            self._unsubscribe = None

    def _on_event(self, ev: dict[str, Any]) -> None:
        """An app someone starts by hand is awake: leaving the mode has nothing to undo about it."""
        if ev.get("type") == "hub.app.started" and not self._applying:
            app_id = str((ev.get("data") or {}).get("app") or "")
            if app_id in self._session("slept"):
                self._note(slept=[a for a in self._session("slept") if a != app_id])

    def _loop(self) -> None:
        while not self._stop.wait(TICK_S):
            try:
                self.tick()
            except Exception:  # noqa: BLE001
                logger.exception("the modes' clock failed")

    def _app_open(self, app_id: str) -> bool:
        app = self.hub.get(app_id)
        if app is None:
            return False
        if app.kind == "window-app":                  # its own window: it is open while it runs
            return procs.health(app).state == "healthy"
        from . import desktop
        return bool(desktop.list_windows(self.hub.config.profiles_dir).get(app.id))

    def tick(self) -> None:
        """Hours that begin or end, and apps that open or close. Each window enters once: leaving by hand is respected."""
        now = self.clock()
        moment = datetime.fromtimestamp(now)
        with self._lock:
            session = dict(self._state["session"])
        current, by = session.get("mode") or EVERYTHING, str(session.get("by") or "")
        if by == "hours" and session.get("until") and now >= float(session["until"]):
            self.set(EVERYTHING, by="hours")
            return
        for mode in self.list():
            for hours in mode["enter"]["hours"]:
                if not nc.in_quiet_hours(moment, hours["start"], hours["end"], allow_high=False, days=parse_days(hours["days"])):
                    continue
                begins = moment.replace(hour=int(hours["start"][:2]), minute=int(hours["start"][3:]), second=0, microsecond=0)
                if begins > moment:
                    begins -= timedelta(days=1)
                key = f"{mode['id']} {begins:%Y-%m-%d %H:%M}"
                if self._state["window"] == key:
                    continue
                ends = begins.replace(hour=int(hours["end"][:2]), minute=int(hours["end"][3:]))
                ends = ends if ends > begins else ends + timedelta(days=1)
                with self._lock:
                    self._state["window"] = key
                    self._save()
                if current != mode["id"]:
                    self.set(mode["id"], by="hours", until=ends.timestamp())
                return
        watched = {a: m for m in self.list() for a in m["enter"]["apps"]}
        opened = {a: self._app_open(a) for a in watched}
        before, self._open_before = self._open_before, opened
        for app_id, mode in watched.items():
            if opened[app_id] and before.get(app_id) is False and current != mode["id"] and self._applying == 0:
                self.set(mode["id"], by=f"app:{app_id}")
                return
        if by.startswith("app:"):
            app_id = by[4:]
            self._gone = 0 if opened.get(app_id, True) else self._gone + 1
            if self._gone >= 2 and self.active()["enter"]["leave_with_app"]:     # twice in a row: a window that reloads is not closed
                self._gone = 0
                self.set(EVERYTHING, by="app")

    # -- HTTP -------------------------------------------------------------------------------------------------------------------------------------------
    def get(self, req: Request) -> Optional[Any]:
        if req.path not in ("/api/modes", "/api/modes/plan"):
            return None
        denied = deny_anonymous(req)
        if denied:
            return denied
        return self.plan(req.q("id")) if req.path.endswith("/plan") else self.view()

    def post(self, req: Request) -> Optional[Any]:
        if not req.path.startswith("/api/modes"):
            return None
        denied = deny_unless_hub(req)
        if denied:
            return denied
        body = req.body or {}
        if req.path == "/api/modes/set":
            return self.set(body.get("id"), by="person", wait=body.get("wait") is True)
        if req.path == "/api/modes/save":
            return self.save(body.get("mode"))
        if req.path == "/api/modes/remove":
            return self.remove(body.get("id"))
        if req.path == "/api/modes/restore":
            return self.restore()
        return None

    # -- tools ------------------------------------------------------------------------------------------------------------------------------------------
    @classmethod
    def tools(cls) -> list[dict[str, Any]]:
        return [
            {"name": "hub_mode_set",
             "description": "Enter a mode (Todo, Escribir, Taller, Trabajo or your own) / cambiar de modo, modo escribir, concentración.\n"
                            "Changes the front page, which apps are ready or asleep, the model servers and who may interrupt. 'todo' leaves "
                            "the mode and undoes only what it did. dry_run lists what would start, stop and stay.",
             "inputSchema": {"type": "object", "properties": {
                 "mode": {"type": "string", "description": "Id or name."},
                 "wait": {"type": "boolean", "default": False, "description": "Wait until apps and models are done."},
                 "dry_run": {"type": "boolean", "default": False}}, "required": ["mode"], "additionalProperties": False}},
            {"name": "hub_mode_get",
             "description": "The active mode and what it did, or one mode in full / en qué modo estoy.",
             "inputSchema": {"type": "object", "properties": {"mode": {"type": "string"}}, "additionalProperties": False},
             "annotations": {"readOnlyHint": True}},
            {"name": "hub_mode_list", "description": "Every mode with its page, apps, models, interruptions and when it enters by itself / qué modos hay.",
             "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}, "annotations": {"readOnlyHint": True}},
            {"name": "hub_mode_save",
             "description": "Create, change or remove a mode / crear o editar un modo, horario del modo. Keys left out keep their value.\n"
                            "mode: {id?, name, home: {blocks, focus}, apps: {prepare, open, groups, sleep ('*' = the rest), keep}, "
                            "models: {services: [{id, gpu}], ollama, free}, interrupt: {who: all|apps|none, apps, topics, urgent}, sphere, "
                            "enter: {hours: [{start, end, days}], apps, leave_with_app}}.",
             "inputSchema": {"type": "object", "properties": {"mode": {"type": "object"}, "remove": {"type": "string", "description": "Id of the mode to remove."}},
                             "additionalProperties": False}},
        ]

    def handlers(self) -> dict[str, Callable[[dict[str, Any]], Any]]:
        def brief(view: dict[str, Any]) -> dict[str, Any]:
            return {k: v for k, v in view.items() if k not in ("modes", "topics", "apps", "groups", "spheres")}

        def set_mode(a: dict[str, Any]) -> Any:
            return self.plan(a.get("mode")) if a.get("dry_run") else brief(self.set(a.get("mode"), by="agent", wait=bool(a.get("wait"))))

        def get_mode(a: dict[str, Any]) -> Any:
            if not a.get("mode"):
                return brief(self.view())
            mode = self.mode(a["mode"])
            return {"ok": True, "mode": mode} if mode else {"ok": False, "error": f"unknown mode: {a['mode']}", "modes": [m["id"] for m in self.list()]}

        return {"hub_mode_set": set_mode, "hub_mode_get": get_mode,
                "hub_mode_list": lambda a: {"ok": True, "active": self.active()["id"], "modes": self.view()["modes"]},
                "hub_mode_save": lambda a: self.remove(a["remove"]) if a.get("remove") else self.save(a.get("mode"))}

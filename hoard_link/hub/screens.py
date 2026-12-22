"""Screens: what lives on each monitor, in each mode, and everything back in its place by itself (facet ``screens``).

A **scene** says what each monitor holds in a mode: a view of the Hub, the window of an app, a thing of an app or a program
that is already open. Without a mode there is the base scene; a mode changes only the monitors it names. Scenes are placed
when the computer starts, when the mode changes, with a shortcut and when a monitor comes back.

``<data>/screens.json``::

    {"monitors": {"m3": {"id": "m3", "edid": "GSM-5BBF-105NTAB", "port": "5&11a0&0&UID4358", "name": "", "label": "LG ULTRAGEAR",
                         "mm": [597, 336], "rect": [0, 0, 2560, 1440], "distance_cm": null, "dim": true}},
     "scenes": {"todo": {"m1": [{"what": "dia", "as": "ambient", "area": "full"}]}, "escribir": {"m1": [{"what": "negro", …}]}},
     "settings": {…}, "now": {…}, "panels": [ids], "placed": {…}, "hand": {…}, "waiting": {…}, "undo": […], "boot": 0}

**Three promises.** A monitor is known by what it says of itself (EDID and connector), never by its number. A window the
person moved by hand stays where they left it until they ask for everything back, close it or save it there. What was on a
monitor that disappears is written down with its place, and returns to it when the monitor does; nothing is left outside.

What a monitor shows all day is an *ambient view*: a page of the Hub (``/ambient/<view>``) drawn by one process of the
window shell with the GPU off, under every other window. Its size, its light and its slow drift are decided here
(:mod:`screens_plan`); what each view says comes from :mod:`screens_views`.

The system is behind :class:`screens_layer.Layer`. On a computer without one, scenes can be edited and nothing is moved.
"""

from __future__ import annotations

import copy
import json
import logging
import os
import subprocess
import sys
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Any, Callable, Optional
from urllib.parse import urlencode

from .._process import popen_hidden
from ..atomic import write_json_atomic
from . import desktop, screens_views
from . import screens_plan as sp
from .events import matches
from .facets import Facet, Reply, Request, deny_anonymous, deny_unless_hub
from .screens_layer import MAX, MIN, NORMAL, Layer, Monitor, Window, overlap, system_layer

logger = logging.getLogger("hoard_hub.screens")

#: Something changed for the panels: their light, their place, what they show.
NEWS = "hub.screens.news"
BASE = "todo"
TICK_S = 2.0
SAMPLE_S = 4.0
#: A monitor that wakes up appears and disappears a few times: nothing moves until the desk has been still this long.
SETTLE_S = 3.0
OPEN_WAIT_S = 30.0
LONG_POLL_S = 25.0
#: Without the shell asking for this long, its process is gone (or its Hub was).
SHELL_GONE_S = 40.0
PANELS_ID = "_panels"
#: The Hub's own windows, by the profile folder they carry.
OWN = {"_hub": "mesa", "_map": "mapa", "_faustus": "faustus"}
#: Apps that open a device of the person's when they start: only the person starts them.
BY_HAND = {"baird"}
UI_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ui")


def _same(a: Window, saved: dict[str, Any]) -> bool:
    return a.handle == saved.get("handle") and a.pid == saved.get("pid")


class ScreensFacet(Facet):
    id = "screens"
    ui_scripts = ("screens.js",)

    def __init__(self, hub: Any, *, layer: Optional[Layer] = None, clock: Callable[[], float] = time.time):
        super().__init__(hub)
        self.clock = clock
        self.layer = layer or (Layer() if hub.config.isolated else system_layer())
        self.path = os.path.join(hub.config.data_dir, "screens.json")
        self._lock = threading.RLock()
        self._news = threading.Condition(self._lock)
        self._work = threading.Lock()
        self._state = self._load()
        self._here: dict[str, Monitor] = {}
        self._sig: Optional[tuple[Any, ...]] = None
        self._new_sig: Optional[tuple[Any, ...]] = None
        self._new_since = 0.0
        self._sample: dict[int, dict[str, Any]] = {}
        self._sampled = 0.0
        self._seq = 1
        self._applying = 0
        self._last: dict[str, Any] = {}
        self._light = {"level": 1.0, "night": 0.0, "why": "day"}
        self._hold = False
        self._shell: Any = None
        self._shell_error = ""
        self._shell_seen = 0.0
        self._shell_started = 0.0
        self._sunk: dict[str, tuple[int, Any]] = {}
        self._numbers_until = 0.0
        self._edit = (0.0, "")
        self._taken: list[str] = []
        self._stop_keys: Callable[[], None] = lambda: None
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._unsubscribe: Optional[Callable[[], None]] = None
        self._heard: deque[tuple[int, str]] = deque(maxlen=400)       # what has just gone through the bus

    # -- store ---------------------------------------------------------------------------------------------------------
    def _load(self) -> dict[str, Any]:
        try:
            with open(self.path, encoding="utf-8-sig") as fh:
                raw = json.load(fh)
        except FileNotFoundError:
            raw = {}
        except (OSError, ValueError):
            logger.warning("screens.json is unreadable; the monitors start without scenes until one is saved")
            raw = {}
        raw = raw if isinstance(raw, dict) else {}
        scenes: dict[str, dict[str, Any]] = {}
        for mode, held in (raw.get("scenes") or {}).items():
            for monitor, items in (held or {}).items():
                clean, error = sp.clean_items(items)
                if error:
                    logger.warning("what %s holds in %s was skipped: %s", monitor, mode, error)
                else:
                    scenes.setdefault(mode, {})[monitor] = clean
        settings, _ = sp.clean_settings({k: v for k, v in (raw.get("settings") or {}).items() if k in sp.DEFAULTS}, copy.deepcopy(sp.DEFAULTS))
        return {"v": 1, "monitors": {k: v for k, v in (raw.get("monitors") or {}).items() if isinstance(v, dict)}, "scenes": scenes, "settings": settings,
                **{key: raw[key] if isinstance(raw.get(key), dict) else {} for key in ("now", "placed", "hand", "waiting")},
                "undo": raw.get("undo") if isinstance(raw.get("undo"), list) else [], "boot": float(raw.get("boot") or 0),
                "panels": [str(m) for m in raw.get("panels") or []], "dark": bool(raw.get("dark"))}

    def _save(self) -> None:
        write_json_atomic(self.path, self._state)

    def _bump(self) -> None:
        with self._news:
            self._seq += 1
            self._news.notify_all()
        self.hub._safe_emit(NEWS, {"seq": self._seq})             # the panels do not wait with a connection each: they are told

    def _mode(self) -> str:
        modes = self.hub.facet("modes")
        return modes.active()["id"] if modes is not None else BASE

    def _mode_id(self, mode: Any) -> Optional[str]:
        if mode in (None, ""):
            return self._mode()
        modes = self.hub.facet("modes")
        found = modes.mode(mode) if modes is not None else None
        return found["id"] if found else (BASE if mode == BASE else None)

    # -- monitors --------------------------------------------------------------------------------------------------------
    def _see(self, monitors: Optional[list[Monitor]] = None) -> dict[str, Monitor]:
        """The monitors there are now, by their id. A new one is written down."""
        monitors = self.layer.monitors() if monitors is None else monitors
        with self._lock:
            known = self._state["monitors"]
            ids = sp.identify(monitors, known)
            changed = False
            for m in monitors:
                mid = ids[m.handle]
                old = known.get(mid) or {"id": mid, "name": "", "distance_cm": None, "dim": True}
                new = {**old, "edid": m.edid or old.get("edid", ""), "port": m.port, "label": m.label, "mm": list(m.mm), "rect": list(m.rect), "scale": m.scale,
                       "primary": m.primary}
                if new != known.get(mid):
                    known[mid], changed = new, True
            if changed:
                self._save()
            self._here = {ids[m.handle]: m for m in monitors}
            return dict(self._here)

    def monitors(self) -> list[dict[str, Any]]:
        """Every monitor known, the ones here first, from left to right, each with how a person points at it."""
        here = self._see()
        with self._lock:
            rows = [{**copy.deepcopy(k), "here": i in here, "work": list(here[i].work) if i in here else None} for i, k in self._state["monitors"].items()]
        named = sp.places([r for r in rows if r["here"]])
        for r in rows:
            r["place"] = named.get(r["id"]) or r.get("place") or {"es": r["label"], "en": r["label"]}
            r["inches"] = round((r["mm"][0] ** 2 + r["mm"][1] ** 2) ** .5 / 25.4, 1) if r["mm"][0] else None
        return sorted(rows, key=lambda r: (not r["here"], r["rect"][0], r["rect"][1]))

    def find_monitor(self, text: Any) -> tuple[Optional[dict[str, Any]], dict[str, Any]]:
        """The one monitor ``text`` means, or what to answer instead."""
        rows = [m for m in self.monitors()]
        hits = sp.find(text, [m for m in rows if m["here"]]) or sp.find(text, rows)
        if len(hits) == 1:
            return next(m for m in rows if m["id"] == hits[0]), {}
        options = [{"id": m["id"], "name": m["name"] or m["place"]["es"], "label": m["label"], "here": m["here"]} for m in rows if not hits or m["id"] in hits]
        return None, {"ok": False, "status": 409 if hits else 404, "monitors": options,
                      "error": f"several monitors match «{text}»" if hits else f"no monitor matches «{text}»"}

    def save_monitor(self, body: dict[str, Any]) -> dict[str, Any]:
        monitor, error = self.find_monitor(body.get("id") or body.get("monitor"))
        if monitor is None:
            return error
        with self._lock:
            row = self._state["monitors"][monitor["id"]]
            if body.get("forget"):
                if monitor["here"]:
                    return {"ok": False, "status": 409, "error": "it is connected"}
                for held in [*self._state["scenes"].values(), self._state["waiting"], self._state["now"]]:
                    held.pop(monitor["id"], None)
                del self._state["monitors"][monitor["id"]]
                self._save()
                return {"ok": True, "forgotten": monitor["id"]}
            if body.get("name") is not None:
                row["name"] = str(body["name"]).strip()[:40]
            if "distance_cm" in body:
                value = body["distance_cm"]
                if value not in (None, "") and not (isinstance(value, (int, float)) and 40 <= value <= 800):
                    return {"ok": False, "status": 400, "error": "distance_cm: from 40 to 800, or empty for the usual one"}
                row["distance_cm"] = value or None
            if body.get("dim") is not None:
                row["dim"] = bool(body["dim"])
            self._save()
        self._bump()
        return {"ok": True, "monitor": next(m for m in self.monitors() if m["id"] == monitor["id"])}

    # -- windows ------------------------------------------------------------------------------------------------------------
    def _owners(self) -> dict[int, str]:
        """``{pid: app}`` of the windows the Hub opens."""
        return {int(row["pid"]): app for app, rows in desktop.list_windows(self.hub.config.profiles_dir).items() for row in rows}

    def _own(self, windows: list[Window]) -> dict[str, Window]:
        """``{what: window}``: the windows a scene can speak of. The biggest one when an app has several."""
        if self.layer.name == "sim":
            owners = {w.pid: w.exe[6:] for w in windows if w.exe.startswith("hoard:")}
        else:
            owners = self._owners() if windows else {}
        programs = {os.path.basename(a.launch.executable).lower(): "app:" + a.id for a in self.hub.apps if a.kind == "window-app" and a.launch}
        faustus = os.path.normcase(os.path.join(self.hub.config.faustus_dir or "?", "desktop")).lower()
        out: dict[str, Window] = {}
        for w in windows:
            app = owners.get(w.pid)
            if app == PANELS_ID:
                continue
            names = [OWN.get(app) or "app:" + app] if app and (app in OWN or not app.startswith("_")) else []
            if not app and w.path.startswith(faustus) and w.title.startswith("Faustus"):
                names = ["faustus"]
            if not app and w.exe in programs:
                names = [programs[w.exe]]
            if not app:
                names.append("programa:" + w.exe)
            for name in names:
                if name not in out or w.rect[2] * w.rect[3] > out[name].rect[2] * out[name].rect[3]:
                    out[name] = w
        return out

    def _panel_windows(self, windows: list[Window]) -> dict[str, Window]:
        if self.layer.name == "sim":
            return {w.title: w for w in windows if w.exe == "hoard:" + PANELS_ID}
        pids = {pid for pid, app in self._owners().items() if app == PANELS_ID}
        return {w.title: w for w in windows if w.pid in pids}

    @staticmethod
    def _window_of(what: str) -> str:
        """The window that shows something: a thing opens in its app, the Sparks in Prometheus, a computer in Baird."""
        if what.startswith("cosa:hoard://"):
            return "app:" + what[len("cosa:hoard://"):].split("/")[0]
        return {"sparks": "app:prometheus", "camara": "app:baird"}.get(what, what)

    def open_window(self, item: dict[str, Any], *, by_hand: bool = True) -> dict[str, Any]:
        """Open the window of something that has none. ``by_hand``: the person asked for it now."""
        what, cfg = item["what"], self.hub.config
        window = self._window_of(what)
        app_id = window[4:] if window.startswith("app:") else ""
        if window.startswith("programa:"):
            return {"ok": False, "why": "not_open"}
        if app_id in BY_HAND and not by_hand:
            return {"ok": False, "why": "by_hand"}
        if self.layer.name == "sim":
            self.layer.open("hoard:" + (app_id or {v: k for k, v in OWN.items()}[window]), self._name(what))
            return {"ok": True}
        icon = os.path.join(os.path.dirname(desktop.SHELL_DIR), "app-icon.png")

        def show(url: str, profile: str, name: str) -> dict[str, Any]:
            return desktop.open_window(url, profile, cfg.profiles_dir, browser=cfg.browser, size=(int(cfg.window_size[0]), int(cfg.window_size[1])),
                                       engine=cfg.window_engine, name=name, icon=icon)

        if window == "mesa":
            return show(cfg.url, desktop.HUB_WINDOW_ID, "Hoard Hub")
        if window == "mapa":
            return show(cfg.url + "/map?screen=1", "_map", self._name("mapa"))
        if window == "faustus":
            return self._open_faustus(show)
        if what.startswith("cosa:"):
            opener = self.hub.facet("open_uri")
            return opener.open(what[5:], start=True) if opener is not None else {"ok": False, "why": "no_app"}
        return self.hub.open(app_id, "window")

    def _open_faustus(self, show: Callable[[str, str, str], dict[str, Any]]) -> dict[str, Any]:
        folder = os.path.join(self.hub.config.faustus_dir or "", "desktop")
        exe = os.path.join(folder, "node_modules", "electron", "dist", "electron.exe" if os.name == "nt" else "electron")
        if os.path.isfile(exe) and os.path.isfile(os.path.join(folder, "main.cjs")):
            env = {k: v for k, v in os.environ.items() if k != "ELECTRON_RUN_AS_NODE"}
            popen_hidden([exe, folder], cwd=folder, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return {"ok": True}
        url = str(self.hub.faustus_status().get("url") or "")
        return show(url, "_faustus", "Faustus") if url else {"ok": False, "why": "no_app"}

    def _name(self, what: str) -> str:
        es = screens_views.spanish(self.hub)
        if what in sp.VIEWS:
            return sp.VIEWS[what]["name"]["es" if es else "en"]
        kind, _, rest = what.partition(":")
        if kind == "app":
            app = self.hub.get(rest)
            return app.name if app else rest
        if kind == "cosa":
            materials = self.hub.facet("materials")
            row = materials.look(rest) if materials is not None else None
            return (row or {}).get("title") or rest.rsplit("/", 1)[-1]
        return rest.removesuffix(".exe").title()

    # -- the plan --------------------------------------------------------------------------------------------------------------
    def held(self, mode: Optional[str] = None) -> dict[str, list[dict[str, Any]]]:
        """What each monitor holds now (what was put for a while included), or in another mode."""
        with self._lock:
            now = self._state["now"] if mode in (None, self._mode()) else None
            return copy.deepcopy(sp.scene(self._state["scenes"], mode or self._mode(), now))

    def plan(self, mode: Optional[str] = None, *, force: bool = False, opens: bool = True) -> dict[str, Any]:
        """What placing would do, without doing it: one step for each thing on each monitor."""
        mode = mode or self._mode()
        held, here, windows = self.held(mode), self._see(), self.layer.windows()
        own = self._own(windows)
        steps: list[dict[str, Any]] = []
        used: set[str] = set()
        for mid, items in held.items():
            for item in items:
                step = {"monitor": mid, **item, "name": self._name(item["what"])}
                steps.append(step)
                monitor = here.get(mid)
                if monitor is None:
                    step["do"] = "wait"                      # its monitor is not here: it waits for it
                    continue
                if item["as"] == sp.AMBIENT:
                    step["do"] = "show"
                    continue
                key = self._window_of(item["what"])
                if key in used:
                    step.update(do="stay", why="elsewhere")  # one window cannot be in two places
                    continue
                used.add(key)
                rect = step["rect"] = list(sp.area_rect(monitor.work, item["area"]))
                window = own.get(key)
                if window is None:
                    program = key.startswith("programa:")
                    step.update(do="stay" if program or not opens else "open", **({"why": "not_open"} if program or not opens else {}))
                    continue
                step.update(handle=window.handle, window=key)
                if not force and key in self._state["hand"] and _same(window, self._state["hand"][key]):
                    step.update(do="stay", why="hand")
                elif window.state == NORMAL and sp.near(window.rect, tuple(rect), 2):
                    step["do"] = "keep"
                elif window.state == MAX and item["area"] == "full" and sp.monitor_of(window.rect, here) == mid:
                    step["do"] = "keep"
                else:
                    step["do"] = "move"
        # What the last scene placed and this one does not want, where this one puts something else.
        busy = {s["monitor"] for s in steps if s["do"] in ("show", "move", "open", "keep")}
        for key, placed in self._state["placed"].items():
            window = own.get(key)
            if key not in used and window is not None and window.state != MIN and _same(window, placed) and placed.get("monitor") in busy \
                    and key not in self._state["hand"]:
                steps.append({"monitor": placed["monitor"], "what": key, "as": sp.WINDOW, "name": self._name(key), "do": "minimize", "handle": window.handle, "window": key})
        return {"ok": True, "mode": mode, "steps": steps}

    # -- placing -----------------------------------------------------------------------------------------------------------------
    def place(self, mode: Any = None, *, by: str = "person", force: bool = False, wait: bool = False, opens: bool = True,
              kept: bool = False) -> dict[str, Any]:
        """Put everything of a mode in its place. ``force`` also what the person moved by hand. ``kept``: how it was is
        already written down for «undo»."""
        mode_id = self._mode_id(mode)
        if mode_id is None:
            return {"ok": False, "status": 404, "error": f"unknown mode: {mode}"}
        done = threading.Event()
        with self._lock:
            self._applying += 1

        def work() -> None:
            try:
                with self._work:
                    self._apply(mode_id, by, force, opens, kept)
            except Exception:  # noqa: BLE001
                logger.exception("placing %s failed", mode_id)
            finally:
                with self._lock:
                    self._applying -= 1
                done.set()
                self.hub._safe_emit("hub.screens.placed", {"mode": mode_id, "by": by, **{k: len(v) for k, v in self._last.items() if isinstance(v, list)}})

        threading.Thread(target=work, name="hoard-hub-screens-place", daemon=True).start()
        if wait:
            done.wait(OPEN_WAIT_S + 30)
        return {**self.view(), "last": self._last if wait else None}

    def _remember(self, windows: Optional[list[Window]] = None) -> None:
        """How everything was, for «undo»."""
        windows = self.layer.windows() if windows is None else windows
        with self._lock:
            self._state["undo"] = [*self._state["undo"], {
                "at": self.clock(), "now": copy.deepcopy(self._state["now"]), "scenes": copy.deepcopy(self._state["scenes"]), "panels": list(self._state["panels"]), "hand": copy.deepcopy(self._state["hand"]),
                "placed": copy.deepcopy(self._state["placed"]),
                "windows": [{"handle": w.handle, "pid": w.pid, "rect": list(w.rect), "state": w.state} for w in windows]}][-8:]

    def _apply(self, mode: str, by: str, force: bool, opens: bool, kept: bool = False) -> None:
        did: dict[str, Any] = {"mode": mode, "by": by, "at": self.clock(), "moved": [], "opened": [], "minimized": [], "stay": [], "errors": []}
        if self.layer.remote():
            did["errors"].append({"what": "", "why": "remote"})
            self._last = did
            return
        plan = self.plan(mode, force=force, opens=opens)
        windows = {w.handle: w for w in self.layer.windows()}
        if not kept and any(s["do"] in ("move", "open", "minimize") for s in plan["steps"]):
            self._remember(list(windows.values()))
        with self._lock:
            if force:
                self._state["hand"] = {}
            self._state["panels"] = [m for m in {s["monitor"] for s in plan["steps"] if s["as"] == sp.AMBIENT}]
            self._save()
        self._bump()
        self._keep_shell()
        for step in plan["steps"]:
            if step["do"] == "stay":
                did["stay"].append({"what": step["what"], "monitor": step["monitor"], "why": step["why"]})
            elif step["do"] == "keep":
                self._placed(step, windows[step["handle"]])
            elif step["do"] == "minimize":
                if self.layer.minimize(step["handle"]):
                    did["minimized"].append(step["what"])
                with self._lock:
                    self._state["placed"].pop(step["window"], None)
            elif step["do"] == "move":
                self._put(step, windows[step["handle"]], did, "moved")
        closed = [s for s in plan["steps"] if s["do"] == "open"]
        if closed:
            self._open_and_put(closed, did, by == "person")
        with self._lock:
            self._save()
        self._last = did

    def _placed(self, step: dict[str, Any], window: Window) -> None:
        with self._lock:
            self._state["placed"][step["window"]] = {"handle": window.handle, "pid": window.pid, "rect": step["rect"], "area": step["area"],
                                                      "monitor": step["monitor"], "at": self.clock()}
            self._state["hand"].pop(step["window"], None)

    def _put(self, step: dict[str, Any], window: Window, did: dict[str, Any], kind: str) -> None:
        if self.layer.place(window.handle, tuple(step["rect"])):
            self._placed(step, window)
            did[kind].append(step["what"])
        else:
            did["errors"].append({"what": step["what"], "why": "refused"})     # it does not answer, or runs as administrator

    def _open_and_put(self, steps: list[dict[str, Any]], did: dict[str, Any], by_hand: bool) -> None:
        with ThreadPoolExecutor(max_workers=4) as pool:
            for step, res in zip(steps, pool.map(lambda s: self.open_window(s, by_hand=by_hand), steps)):
                if not res.get("ok"):
                    step["failed"] = True
                    did["errors" if not res.get("why") else "stay"].append({"what": step["what"], "monitor": step["monitor"],
                                                                            "why": res.get("why") or str(res.get("error") or "failed")[:200]})
        waiting, deadline = [s for s in steps if not s.get("failed")], time.monotonic() + OPEN_WAIT_S
        seen: dict[str, Any] = {}
        while waiting and time.monotonic() < deadline and not self._stop.is_set():
            own = self._own(self.layer.windows())
            for step in list(waiting):
                key = self._window_of(step["what"])
                window = own.get(key)
                if window is None:
                    continue
                # A window that has just opened puts itself where it was the last time: it is placed once it is still.
                if self.layer.name != "sim" and seen.get(key) != window.rect:
                    seen[key] = window.rect
                    continue
                step["window"] = key
                self._put(step, window, did, "opened")
                waiting.remove(step)
            if waiting:
                self._stop.wait(.05 if self.layer.name == "sim" else .6)
        did["errors"] += [{"what": s["what"], "why": "no_window"} for s in waiting]

    # -- for a while, for good, back --------------------------------------------------------------------------------------------------
    def show(self, body: dict[str, Any], *, by: str = "person") -> dict[str, Any]:
        """Put one thing on a monitor now. It stays until the mode changes, or for good with ``save``."""
        monitor, error = self.find_monitor(body.get("monitor"))
        if monitor is None:
            return error
        what = self._what(body.get("what"))
        item, problem = sp.clean_item({**{k: body[k] for k in ("as", "area", "params") if body.get(k) is not None}, "what": what})
        if item is None:
            return {"ok": False, "status": 400, "error": problem}
        with self._lock:
            held = self.held().get(monitor["id"]) or []
            whole = item["area"] == "full"
            rest = [] if whole else [i for i in held if i["area"] != "full" and i["area"] != item["area"] and i["what"] != item["what"]
                                     and not overlap(sp.area_rect((0, 0, 1000, 1000), i["area"]), sp.area_rect((0, 0, 1000, 1000), item["area"]))]
            self._remember()
            self._set(monitor["id"], [*rest, item], save=body.get("save") is True)
        return {**self.place(by=by, wait=body.get("wait") is True, kept=True), "monitor": monitor["id"], "item": item}

    def clear(self, body: dict[str, Any], *, by: str = "person") -> dict[str, Any]:
        """Leave a monitor empty (or without one of its things)."""
        monitor, error = self.find_monitor(body.get("monitor"))
        if monitor is None:
            return error
        with self._lock:
            held = self.held().get(monitor["id"]) or []
            what = self._what(body["what"]) if body.get("what") else ""
            self._remember()
            self._set(monitor["id"], [i for i in held if what and i["what"] != what], save=body.get("save") is True)
        return self.place(by=by, wait=body.get("wait") is True, kept=True)

    def _set(self, monitor: str, items: list[dict[str, Any]], *, save: bool) -> None:
        if save:
            self._state["scenes"].setdefault(self._mode(), {})[monitor] = items
            self._state["now"].pop(monitor, None)
        else:
            self._state["now"][monitor] = items
        self._save()

    def _what(self, text: Any) -> str:
        """What the person or an agent calls something: its id, its name, an app, an address."""
        text = str(text or "").strip()
        if text.startswith("hoard://"):
            return "cosa:" + text
        if text in sp.VIEWS or text.split(":", 1)[0] in sp.KINDS:
            return text
        want = sp.fold(text)
        for key, view in sp.VIEWS.items():
            if want in (sp.fold(view["name"]["es"]), sp.fold(view["name"]["en"]), sp.fold(view["name"]["es"]).split(" ")[-1]):
                return key
        extra = {"desk": "mesa", "map": "mapa", "avisos": "dia", "agenda": "dia", "resumen": "dia", "notices": "dia", "summary": "dia", "camera": "camara", "baird": "camara",
                 "prometheus": "sparks", "spark": "sparks", "off": "negro", "black": "negro", "apagar": "negro", "nada": "negro"}
        if want in extra:
            return extra[want]
        app = self.hub.get(want) or next((a for a in self.hub.apps if want and want in (sp.fold(a.name), sp.fold(a.name).split("'")[0])), None)
        return "app:" + app.id if app else text

    def save(self, body: dict[str, Any]) -> dict[str, Any]:
        """Change what a mode puts on its monitors: ``monitors: {id: [items] | null}`` (null: what it holds without a mode),
        or ``now: true`` to write down how everything is at this moment."""
        mode = self._mode_id(body.get("mode"))
        if mode is None:
            return {"ok": False, "status": 404, "error": f"unknown mode: {body.get('mode')}"}
        if body.get("now") is True:
            wanted = self._as_it_is(programs=body.get("programs") is True)
        else:
            wanted = body.get("monitors")
        if not isinstance(wanted, dict):
            return {"ok": False, "status": 400, "error": "monitors: {id: [items]}, or now: true"}
        clean: dict[str, Any] = {}
        for text, items in wanted.items():
            monitor, error = self.find_monitor(text)
            if monitor is None:
                return error
            if items is None:
                clean[monitor["id"]] = None
                continue
            clean[monitor["id"]], problem = sp.clean_items(items)
            if problem:
                return {"ok": False, "status": 400, "error": f"{text}: {problem}"}
        with self._lock:
            self._remember()
            scene = self._state["scenes"].setdefault(mode, {})
            base = self._state["scenes"].get(BASE) or {}
            for mid, items in clean.items():
                if items is None or (mode != BASE and items == base.get(mid)) or (mode == BASE and not items):
                    scene.pop(mid, None)
                else:
                    scene[mid] = items
                if mode == self._mode():
                    self._state["now"].pop(mid, None)
            if body.get("now") is True:                       # what was moved by hand is now its place
                self._state["hand"] = {}
            if not scene:
                del self._state["scenes"][mode]
            self._save()
        self._keys()
        self.hub._safe_emit("hub.screens.saved", {"mode": mode})
        if mode == self._mode() and body.get("place") is not False:
            return {**self.place(mode, wait=body.get("wait") is True, kept=True), "saved": mode}
        return {**self.view(), "saved": mode}

    def _as_it_is(self, *, programs: bool = False) -> dict[str, list[dict[str, Any]]]:
        here, windows = self._see(), self.layer.windows()
        held = self.held()
        out: dict[str, list[dict[str, Any]]] = {mid: [i for i in held.get(mid) or [] if i["as"] == sp.AMBIENT] for mid in here}
        speaks = {self._window_of(i["what"]): i["what"] for items in held.values() for i in items if i["as"] == sp.WINDOW}
        for key, w in self._own(windows).items():
            mid = sp.monitor_of(w.rect, here)
            if w.state == MIN or mid is None or (key.startswith("programa:") and not programs and key not in speaks):
                continue
            area = "full" if w.state == MAX else sp.rect_area(here[mid].work, w.rect)
            out[mid].append({"what": speaks.get(key, key), "as": sp.WINDOW, "area": area})
        return out

    def undo(self) -> dict[str, Any]:
        """Everything as it was before the last time it was placed."""
        with self._lock:
            if not self._state["undo"]:
                return {"ok": False, "status": 409, "error": "nothing to undo"}
            before = self._state["undo"].pop()
            self._state.update({k: before[k] for k in ("now", "scenes", "panels", "hand", "placed")})
            self._save()
        now = {w.handle: w for w in self.layer.windows()}
        moved = 0
        for old in before["windows"]:
            w = now.get(old["handle"])
            if w is None or w.pid != old["pid"] or (w.state == old["state"] and sp.near(w.rect, tuple(old["rect"]), 2)):
                continue
            moved += bool(self.layer.minimize(w.handle) if old["state"] == MIN else self.layer.place(w.handle, tuple(old["rect"]), state=old["state"]))
        self._bump()
        self._keep_shell()
        return {**self.view(), "moved": moved}

    def dark(self, on: Any = None) -> dict[str, Any]:
        """Turn every ambient view black, or back."""
        with self._lock:
            self._state["dark"] = (not self._state["dark"]) if on is None else bool(on)
            self._save()
        self._set_light()
        return {"ok": True, "dark": self._state["dark"]}

    def identify(self) -> dict[str, Any]:
        """The name of each monitor, big, on each monitor, for a few seconds."""
        with self._lock:
            self._numbers_until = self.clock() + 5
        self._bump()
        self._keep_shell()
        return {"ok": True, "seconds": 5}

    def suggest(self) -> dict[str, Any]:
        """A first arrangement for this desk, not saved."""
        return {"ok": True, "monitors": sp.suggest([m for m in self.monitors() if m["here"]])}

    def settings(self, body: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            new, errors = sp.clean_settings(body, self._state["settings"])
            if errors:
                return {"ok": False, "status": 400, "error": "; ".join(errors)}
            self._state["settings"] = new
            self._save()
        self._keys()
        self._set_light()
        self._bump()
        return self.view()

    # -- the panels: what the shell draws ------------------------------------------------------------------------------------------------
    def panels(self) -> list[dict[str, Any]]:
        """The ambient views to draw now, with their place in real pixels."""
        out: list[dict[str, Any]] = []
        with self._lock:
            here, held, wanted = dict(self._here), self.held(), set(self._state["panels"])
            numbers = self._numbers_until > self.clock()
        for mid in sorted(wanted & set(here)):
            for n, item in enumerate(held.get(mid) or []):
                if item["as"] == sp.AMBIENT:
                    out.append(self._panel(f"{mid}.{n}", mid, item, here[mid]))
        if numbers:
            out += [{**self._panel(f"{mid}.name", mid, {"what": "nombre", "area": "full"}, m), "top": True} for mid, m in here.items()]
        return out

    def _panel(self, key: str, mid: str, item: dict[str, Any], monitor: Monitor) -> dict[str, Any]:
        what = item["what"]
        view, params = ("cosa", {"uri": what[5:]}) if what.startswith("cosa:") else (what, {})
        params = {**params, **(item.get("params") or {})}
        return {"key": key, "monitor": mid, "view": view, "params": params, "rect": list(sp.area_rect(monitor.work, item["area"])), "scale": monitor.scale,
                "url": f"/ambient/{view}?" + urlencode({"key": key, **params}), "title": "hoard-" + key}

    def panel(self, key: str) -> dict[str, Any]:
        """What the page of one panel needs to draw itself."""
        panel = next((p for p in self.panels() if p["key"] == key), None)
        with self._lock:
            row = self._state["monitors"].get(key.split(".")[0]) or {}
            light = self._light if row.get("dim", True) else {"level": 1.0, "night": 0.0, "why": "day"}
            if self._state["dark"]:
                light = self._light
            distance = row.get("distance_cm") or self._state["settings"]["distance_cm"]
            arc = sp.minute_of_arc(row, distance) if row else 2.1
        return {"ok": True, "here": panel is not None, "arc": arc, "distance_cm": distance, "light": light, "hold": self._hold,
                "lang": "es" if screens_views.spanish(self.hub) else "en", **({k: panel[k] for k in ("view", "params", "monitor")} if panel else {})}

    def _keep_shell(self) -> None:
        """Start the process that draws the panels when there is something to draw. It ends by itself when there is not."""
        if not self.panels() or not self.layer.available or self.layer.name == "sim" and not os.environ.get("HOARD_SCREENS_SHELL"):
            return
        with self._lock:
            now = time.monotonic()
            alive = self._shell is not None and self._shell.poll() is None
            if alive or now - self._shell_seen < SHELL_GONE_S and self._shell_seen or now - self._shell_started < 15 and self._shell_started:
                return
            found = desktop.find_shell()
            if found is None:
                self._shell_error = "no_shell"
                return
            self._shell_started = now
            exe, folder = found
            profile = desktop.profile_dir(self.hub.config.profiles_dir, PANELS_ID)
            os.makedirs(profile, exist_ok=True)
            env = {k: v for k, v in os.environ.items() if k != "ELECTRON_RUN_AS_NODE"}
            cmd = [exe, folder, f"--hoard-panels={self.hub.config.url}", f"--user-data-dir={profile}"]
            if sys.platform.startswith("linux"):
                cmd.append("--no-sandbox")                       # the sandbox of the npm build needs root to install
            try:
                self._shell = popen_hidden(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env,
                                           **({} if sys.platform.startswith("win") else {"start_new_session": True}))
                self._shell_error = ""
                desktop._forget_window_owner(self._shell.pid)
            except OSError as exc:
                self._shell_error = str(exc)

    def _sink(self, windows: list[Window]) -> None:
        """Each panel exactly in its place and under every other window, once for each place it has."""
        panels = self.panels()
        titles = {p["title"] for p in panels}
        seen = [w for w in windows if w.title in titles]
        put = {handle: rect for handle, rect in self._sunk.values()}
        under = [p for p in panels if not p.get("top")]
        if not seen or (len(put) == len(under) and all(w.handle in put and sp.near(w.rect, put[w.handle], 2) for w in seen)
                        and all(self._sunk.get(p["key"], (0, None))[1] == tuple(p["rect"]) for p in under)):
            return                                                    # nothing has changed: no need to ask who owns what
        found = self._panel_windows(seen)
        self._sunk = {k: v for k, v in self._sunk.items() if k in {p["key"] for p in panels}}
        for panel in panels:
            w = found.get(panel["title"])
            rect = tuple(panel["rect"])
            if w is None or panel.get("top") or (self._sunk.get(panel["key"]) == (w.handle, rect) and sp.near(w.rect, rect, 2)):
                continue
            if self.layer.place(w.handle, rect, bottom=True):
                self._sunk[panel["key"]] = (w.handle, rect)

    # -- by itself ----------------------------------------------------------------------------------------------------------------------------
    def start(self) -> None:
        self._unsubscribe = self.hub.events.subscribe(self._on_event)
        self._see()
        if self.layer.available and self.hub.config.jobs_enabled and not self.hub.config.isolated:
            self._thread = threading.Thread(target=self._loop, name="hoard-hub-screens", daemon=True)
            self._thread.start()

    def close(self) -> None:
        self._stop.set()
        self._stop_keys()
        if self._unsubscribe:
            self._unsubscribe()
            self._unsubscribe = None
        self._bump()

    def _loop(self) -> None:
        self._keys()
        if not self._stop.wait(1.0):
            self.turned_on()
        while not self._stop.wait(TICK_S):
            try:
                self.tick()
            except Exception:  # noqa: BLE001
                logger.exception("the screens' clock failed")

    def turned_on(self) -> None:
        """The Hub has started. If the computer has too, everything goes to its place; if only the Hub has, the panels
        come back and no window moves."""
        boot = self.layer.boot()
        with self._lock:
            same = abs(boot - self._state["boot"]) < 120
            self._state["boot"] = boot
            if not same:
                self._state.update(placed={}, hand={}, waiting={}, undo=[], now={}, dark=False)      # handles of another life
            self._save()
        self._sig = sp.signature(self.layer.monitors())
        self._set_light()
        if not self._state["settings"]["auto"]["start"] or not any(self.held().values()):
            return
        if same:
            with self._lock:
                self._state["panels"] = [m for m, items in self.held().items() if any(i["as"] == sp.AMBIENT for i in items)]
            self._bump()
            self._keep_shell()
        else:
            self.place(by="start")

    def _keys(self) -> None:
        """The shortcuts, only once there is something to place: until then no key is taken from anybody."""
        self._stop_keys()
        self._stop_keys, self._taken = (lambda: None), []
        if self._thread is None and self.layer.name != "sim":
            return
        with self._lock:
            keys = {k: v for k, v in self._state["settings"]["shortcuts"].items() if v} if any(self._state["scenes"].values()) else {}
        if keys:
            self._stop_keys, self._taken = self.layer.hotkeys(keys, self._pressed)

    def _pressed(self, name: str) -> None:
        if name == "place":
            self.place(by="shortcut", force=True)
        elif name == "undo":
            self.undo()
        elif name == "dark":
            self.dark()

    def _on_event(self, event: dict[str, Any]) -> None:
        kind = event.get("type")
        if kind == "hub.mode.changed":
            with self._lock:
                self._state["now"] = {}
            if self._state["settings"]["auto"]["mode"] and any(self._state["scenes"].values()):
                self.place(by="mode", opens=False)                # what is open goes now; what the mode opens, when it has
        elif kind == "hub.mode.applied" and self._state["settings"]["auto"]["mode"] and any(self._state["scenes"].values()):
            self.place(by="mode")
        with self._news:
            self._heard.append((int(event.get("id") or 0), str(kind or "")))
            self._news.notify_all()                               # the pages waiting look whether it is about them

    def _set_light(self) -> None:
        idle, playing = self.layer.idle_s(), self.layer.full_screen()
        with self._lock:
            new = sp.light(datetime.fromtimestamp(self.clock()), idle, self._state["settings"], dark=self._state["dark"])
            old, hold = self._light, self._hold
            step = abs(new["level"] - old["level"])
            self._hold = playing or new["level"] == 0             # nobody looks, or a game wants the machine for itself
            if step >= .02 or (step and new["level"] in (0, 1)) or new["why"] != old["why"]:
                self._light = new
            elif hold == self._hold:
                return
        self._bump()

    def tick(self) -> None:
        now = self.clock()
        self._set_light()
        if self._numbers_until and now >= self._numbers_until:
            self._numbers_until = 0.0
            self._bump()
        if self.layer.remote():
            return                                                # these monitors are those of another computer
        monitors = self.layer.monitors()
        if not monitors:
            return                                                # all asleep: what was where is still known
        sig = sp.signature(monitors)
        if self._sig is None:
            self._sig = sig
        if sig != self._sig:
            if sig != self._new_sig:
                self._new_sig, self._new_since = sig, now
            elif now - self._new_since >= SETTLE_S:
                self._new_sig = None
                self.monitors_changed(monitors)
            return
        self._new_sig = None
        if now - self._sampled >= SAMPLE_S and not self._applying:
            self._sampled = now
            windows = self.layer.windows()
            if sp.signature(self.layer.monitors()) == sig:        # not in the middle of a change
                self._watch(windows)
                self._sink(windows)
            self._keep_shell()

    def _watch(self, windows: list[Window]) -> None:
        """Where every window is, to put it back if a monitor disappears, and which ones the person has moved."""
        with self._lock:
            here = dict(self._here)
            sample: dict[int, dict[str, Any]] = {}
            for w in windows:
                mid = sp.monitor_of(w.rect, here)
                if w.state != MIN and mid is not None:
                    work = here[mid].rect
                    sample[w.handle] = {"handle": w.handle, "pid": w.pid, "title": w.title[:120], "exe": w.exe, "monitor": mid, "state": w.state,
                                        "at": [w.rect[0] - work[0], w.rect[1] - work[1], w.rect[2], w.rect[3]]}
            self._sample = sample
            changed, now = False, {w.handle: w for w in windows}
            for key, placed in list(self._state["placed"].items()):
                w = now.get(placed["handle"])
                if w is None or w.pid != placed["pid"]:            # closed: next time it opens in its place
                    self._state["placed"].pop(key)
                    changed = self._state["hand"].pop(key, None) is not None or True
                    continue
                if w.state == MIN:
                    continue
                home = here.get(placed["monitor"])
                whole = home is not None and sp.near(tuple(placed["rect"]), home.work, 2)
                there = sp.near(w.rect, tuple(placed["rect"])) if w.state == NORMAL else whole and sp.monitor_of(w.rect, here) == placed["monitor"]
                if there and key in self._state["hand"]:
                    del self._state["hand"][key]
                    changed = True
                elif not there and (key not in self._state["hand"] or self._state["hand"][key]["rect"] != list(w.rect)):
                    self._state["hand"][key] = {"handle": w.handle, "pid": w.pid, "rect": list(w.rect), "monitor": sp.monitor_of(w.rect, here), "at": self.clock()}
                    changed = True
            if changed:
                self._save()

    def monitors_changed(self, monitors: list[Monitor]) -> None:
        """A monitor has gone, come back, turned or moved, and the desk is still again."""
        before, sample = dict(self._here), self._sample
        here = self._see(monitors)
        self._sig = sp.signature(monitors)
        gone, back = sorted(set(before) - set(here)), sorted(set(here) - set(before))
        logger.info("monitors: %d here, gone %s, back %s", len(here), gone, back)
        if self._state["settings"]["auto"]["plug"]:
            with self._work:
                self._settle(here, sample, gone, back)
        self._sampled = 0.0
        self._bump()
        self._keep_shell()
        self.hub._safe_emit("hub.screens.changed", {"gone": gone, "back": back, "here": len(here)})
        if back and any(self.held().get(m) for m in back):
            self.place(by="plug", opens=False)

    def _settle(self, here: dict[str, Monitor], sample: dict[int, dict[str, Any]], gone: list[str], back: list[str]) -> None:
        now = {w.handle: w for w in self.layer.windows()}
        waiting = self._state["waiting"]
        returned: set[int] = set()
        # The windows of the scene that are in their place take the same part of the monitor, whatever its size is now.
        ours = {p["handle"]: p for key, p in self._state["placed"].items() if key not in self._state["hand"] and p["monitor"] in here}
        for p in ours.values():
            p["rect"] = list(sp.area_rect(here[p["monitor"]].work, p.get("area") or "full"))
        # 1. what waits for a monitor that is back, unless the person has moved it since
        for mid in back:
            for item in waiting.pop(mid, []):
                w = now.get(item["handle"])
                if w is None or w.pid != item["pid"] or w.state == MIN:
                    continue
                if item.get("parked") and not sp.near(w.rect, tuple(item["parked"])) and w.handle in sample and sample[w.handle]["monitor"] in here:
                    continue
                home = here[mid].rect
                rect = sp.into((home[0] + item["at"][0], home[1] + item["at"][1], item["at"][2], item["at"][3]), home)
                if ours.get(w.handle, {}).get("monitor") == mid:
                    rect = tuple(ours[w.handle]["rect"])
                if self.layer.place(w.handle, rect, state=item["state"]):
                    returned.add(w.handle)
        for mid in list(waiting):
            waiting[mid] = [i for i in waiting[mid] if i["handle"] not in returned]
        # 2. what was on a monitor that is still here goes where it was; what was on one that is not, waits for it
        main = next((m for m in here.values() if m.primary), next(iter(here.values())))
        for handle, was in sample.items():
            w = now.get(handle)
            if w is None or w.pid != was["pid"] or handle in returned or w.state == MIN:
                continue
            home = here.get(was["monitor"])
            if home is not None:
                rect = (home.rect[0] + was["at"][0], home.rect[1] + was["at"][1], was["at"][2], was["at"][3])
                if ours.get(handle, {}).get("monitor") == was["monitor"]:
                    rect = tuple(ours[handle]["rect"])
                if w.state != was["state"] or not sp.near(w.rect, rect, 2):
                    self.layer.place(handle, rect if was["state"] == NORMAL else home.work, state=was["state"])
                continue
            seen = sp.monitor_of(w.rect, here)
            rect = w.rect
            if seen is None or overlap(w.rect, here[seen].rect) < w.rect[2] * w.rect[3] * .6:      # left outside, or almost
                rect = sp.into(w.rect, (here[seen] if seen else main).work)
                self.layer.place(handle, rect)
            waiting.setdefault(was["monitor"], []).append({**was, "parked": list(rect)})
        # 3. the window of a scene that has just gone to another monitor was not moved by hand
        with self._lock:
            after = {w.handle: w for w in self.layer.windows()}
            for key, placed in self._state["placed"].items():
                w = after.get(placed["handle"])
                if w is not None and placed["monitor"] not in here:
                    placed["rect"] = list(w.rect)
                if w is not None and key in self._state["hand"]:      # it was moved by hand before: where it is now is where it was
                    self._state["hand"][key]["rect"] = list(w.rect)
            self._state["waiting"] = {k: v[-60:] for k, v in waiting.items() if v}
            self._save()

    # -- what the page asks -----------------------------------------------------------------------------------------------------------------------
    def view(self) -> dict[str, Any]:
        monitors, mode = self.monitors(), self._mode()
        windows = self.layer.windows()
        own = self._own(windows)
        drawn = self._panel_windows(windows)
        with self._lock:
            state = copy.deepcopy({k: self._state[k] for k in ("scenes", "settings", "now", "hand", "waiting", "dark")})
            held = self.held()
            can_undo, panels = bool(self._state["undo"]), {p["key"]: p for p in self.panels()}
        for m in monitors:
            m["items"] = []
            for n, item in enumerate(held.get(m["id"]) or []):
                key = self._window_of(item["what"])
                if not m["here"]:
                    status = "waiting"
                elif item["as"] == sp.AMBIENT:
                    panel = panels.get(f"{m['id']}.{n}")
                    status = "shown" if panel and (panel["title"] in drawn or self.layer.name == "sim") else "ready" if panel else "closed"
                else:
                    w = own.get(key)
                    status = "closed" if w is None else "hand" if key in state["hand"] else "minimized" if w.state == MIN else "shown"
                m["items"].append({**item, "name": self._name(item["what"]), "status": status})
            m["from"] = "now" if m["id"] in state["now"] else "mode" if m["id"] in (state["scenes"].get(mode) or {}) and mode != BASE else "base"
            m["waiting"] = [{"title": i["title"], "exe": i["exe"]} for i in state["waiting"].get(m["id"]) or []]
        modes = self.hub.facet("modes")
        shell_ok = bool(desktop.find_shell())
        return {"ok": True, "layer": self.layer.name, "available": self.layer.available, "remote": self.layer.remote(), "mode": mode,
                "modes": [{"id": m["id"], "name": m["name"], "own": bool(state["scenes"].get(m["id"]))} for m in modes.list()] if modes is not None else [],
                "monitors": monitors, "scenes": state["scenes"], "settings": state["settings"], "taken": self._taken, "light": self._light, "dark": state["dark"],
                "can_undo": can_undo, "applying": self._applying > 0, "last": self._last or None, "panels_error": self._shell_error or ("" if shell_ok else "no_shell"),
                "areas": [{"id": k, "name": {"es": v[0], "en": v[1]}, "area": sp.AREAS[k]} for k, v in sp.AREA_NAMES.items()],
                "views": [{"what": k, "name": v["name"], "as": list(v["as"])} for k, v in sp.VIEWS.items()],
                "apps": [{"what": "app:" + a.id, "name": a.name, "id": a.id} for a in sorted(self.hub.apps, key=lambda a: a.name)],
                "programs": sorted(({"what": k, "name": self._name(k), "title": w.title[:80]} for k, w in own.items() if k.startswith("programa:")), key=lambda p: p["name"])}

    def _wait(self, req: Request, answer: Callable[[], dict[str, Any]], patterns: list[str]) -> dict[str, Any]:
        """Answer at once when something is new for the page, or when ``wait`` seconds have passed without news."""
        seq, since = req.q_int("seq", 0), req.q_int("since", -1)
        deadline = time.monotonic() + min(LONG_POLL_S, max(0, req.q_int("wait", 0)))
        fresh = False
        with self._news:
            while seq == self._seq and not self._stop.is_set() and not fresh:
                fresh = since >= 0 and any(n > since and any(matches(p, kind) for p in patterns) for n, kind in self._heard)
                left = deadline - time.monotonic()
                if fresh or left <= 0:
                    break
                self._news.wait(left)
        with self._lock:
            return {**answer(), "seq": self._seq, "since": self.hub.events.last_id, "fresh": fresh}

    def _leaving(self) -> bool:
        control = getattr(self.hub, "lifecycle", None)
        return self._stop.is_set() and getattr(control, "action", None) == "stop"

    def get(self, req: Request) -> Optional[Any]:
        if req.path.startswith("/ambient/"):
            try:
                with open(os.path.join(UI_DIR, "ambient.html"), "rb") as fh:
                    return Reply(body=fh.read(), content_type="text/html; charset=utf-8", headers={"Cache-Control": "no-cache"})
            except OSError:
                return Reply({"ok": False, "error": "not found"}, 404)
        if req.path != "/api/screens" and not req.path.startswith("/api/screens/"):
            return None
        denied = deny_anonymous(req)
        if denied:
            return denied
        what = req.path[len("/api/screens"):]
        if what == "":
            return self.view()
        if what == "/plan":
            mode = self._mode_id(req.q("mode"))
            return self.plan(mode, force=req.q_bool("force")) if mode else {"ok": False, "status": 404, "error": f"unknown mode: {req.q('mode')}"}
        if what == "/edit":
            (at, monitor), self._edit = self._edit, (0.0, "")
            return {"ok": True, "monitor": monitor if at and time.monotonic() - at < 30 else ""}
        if what == "/suggest":
            return self.suggest()
        if what == "/panels":
            self._shell_seen = time.monotonic()
            return self._wait(req, lambda: {"ok": True, "panels": self.panels(), "bye": self._leaving()}, [])
        if what == "/panel":
            patterns = [p for p in str(req.q("events", "")).split(",") if p]
            return self._wait(req, lambda: self.panel(str(req.q("key", ""))), patterns)
        if what == "/feed":
            return screens_views.feed(self.hub, str(req.q("view", "")), {k: v[0] for k, v in req.query.items()}, self.clock())
        if what == "/camera.jpg":
            picture = screens_views.picture(self.hub)
            return Reply(body=picture, content_type="image/jpeg", headers={"Cache-Control": "no-store"}) if picture else Reply({"ok": False, "error": "no picture"}, 404)
        return None

    def post(self, req: Request) -> Optional[Any]:
        if not req.path.startswith("/api/screens/"):
            return None
        denied = deny_unless_hub(req)
        if denied:
            return denied
        body = req.body or {}
        act = req.path[len("/api/screens/"):]
        if act == "place":
            if body.get("dry") is True:
                mode = self._mode_id(body.get("mode"))
                return self.plan(mode, force=body.get("force") is True) if mode else {"ok": False, "status": 404, "error": f"unknown mode: {body.get('mode')}"}
            return self.place(body.get("mode"), force=body.get("force") is not False, wait=body.get("wait") is True)
        if act == "open":
            return self.open_here(body)
        routes = {"show": self.show, "clear": self.clear, "save": self.save, "monitor": self.save_monitor, "settings": self.settings}
        if act in routes:
            return routes[act](body)
        if act == "undo":
            return self.undo()
        if act == "edit":                                       # «Change» on an ambient view: the Hub's window, at that monitor
            self._edit = (time.monotonic(), str(body.get("monitor") or ""))
            return self.open_window({"what": "mesa"})
        if act == "dark":
            return self.dark(body.get("on"))
        if act == "identify":
            return self.identify()
        return None

    def open_here(self, body: dict[str, Any]) -> dict[str, Any]:
        """«Open» on an ambient view: its full window, on the monitor where the view is. The view stays under it."""
        panel = next((p for p in self.panels() if p["key"] == body.get("key")), None)
        if panel is None:
            return {"ok": False, "status": 404, "error": "that view is no longer there"}
        what = "cosa:" + panel["params"]["uri"] if panel["view"] == "cosa" else {"dia": "mesa", "negro": "mesa"}.get(panel["view"], panel["view"])
        monitor = self._here[panel["monitor"]]
        step = {"what": what, "as": sp.WINDOW, "monitor": panel["monitor"], "window": self._window_of(what), "area": "full",
                "rect": list(sp.area_rect(monitor.work, "full"))}

        def work() -> None:
            did: dict[str, Any] = {"opened": [], "moved": [], "errors": [], "stay": []}
            with self._work:
                window = self._own(self.layer.windows()).get(step["window"])
                if window is not None:
                    self.layer.place(window.handle, tuple(step["rect"]))
                    return
                self._open_and_put([step], did, True)
                with self._lock:
                    self._state["placed"].pop(step["window"], None)          # opened to look at it: no scene owns it

        threading.Thread(target=work, name="hoard-hub-screens-open", daemon=True).start()
        return {"ok": True, "what": what, "monitor": panel["monitor"]}

    # -- tools --------------------------------------------------------------------------------------------------------------------------------------------
    @classmethod
    def tools(cls) -> list[dict[str, Any]]:
        thing = ("What to show: mesa (the Desk), mapa (live map), faustus, dia (notices and agenda), sparks, camara (what Baird sees), negro (off), an app by "
                 "id or name, a hoard:// address, or programa:<exe>.")
        monitor = "Which monitor: id, name, model or where it is («arriba derecha», «vertical izquierda», «principal»)."
        return [
            {"name": "hub_screens",
             "description": "What lives on each monitor, what is waiting for one that is off, and the saved scenes / qué hay en cada pantalla, mis monitores.",
             "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}, "annotations": {"readOnlyHint": True}},
            {"name": "hub_screens_show",
             "description": "Put something on a monitor now / pon el mapa en la pantalla de arriba, apaga esa pantalla, enséñame esto en la vertical.\n"
                            "It stays until the mode changes; save: true keeps it for this mode. clear: true empties the monitor.",
             "inputSchema": {"type": "object", "properties": {
                 "monitor": {"type": "string", "description": monitor}, "what": {"type": "string", "description": thing},
                 "as": {"type": "string", "enum": ["ambient", "window"], "description": "ambient: read from afar, under the windows. window: its usual window."},
                 "area": {"type": "string", "enum": list(sp.AREAS), "default": "full"}, "save": {"type": "boolean", "default": False},
                 "clear": {"type": "boolean", "default": False}}, "required": ["monitor"], "additionalProperties": False}},
            {"name": "hub_screens_place",
             "description": "Put every window and view of a mode in its monitor / coloca las pantallas, pon todo en su sitio.\n"
                            "Windows the person moved by hand stay unless force. dry_run lists what would move. undo puts everything back as it was; "
                            "dark turns the ambient views off or on; identify shows each monitor's name on it.",
             "inputSchema": {"type": "object", "properties": {
                 "mode": {"type": "string", "description": "Id or name; the active one by default."}, "force": {"type": "boolean", "default": False},
                 "dry_run": {"type": "boolean", "default": False}, "undo": {"type": "boolean", "default": False}, "dark": {"type": "boolean"},
                 "identify": {"type": "boolean", "default": False}}, "additionalProperties": False}},
            {"name": "hub_screens_save",
             "description": "Save what each monitor holds in a mode / guarda las pantallas como están ahora, cambia lo que va en cada monitor.\n"
                            "now: true writes down how everything is. monitors: {id: [{what, as, area}] | null} (null: the same as without a mode). "
                            "monitor: {id, name?, distance_cm?, dim?} names a monitor or says from how far it is read. settings: {auto, night, away, shortcuts, distance_cm}.",
             "inputSchema": {"type": "object", "properties": {
                 "mode": {"type": "string"}, "now": {"type": "boolean", "default": False}, "programs": {"type": "boolean", "default": False,
                                                                                                        "description": "With now: other programs' windows too."},
                 "monitors": {"type": "object"}, "monitor": {"type": "object"}, "settings": {"type": "object"}}, "additionalProperties": False}},
        ]

    def handlers(self) -> dict[str, Callable[[dict[str, Any]], Any]]:
        def brief(view: dict[str, Any]) -> dict[str, Any]:
            if not view.get("ok"):
                return view
            rows = [{"id": m["id"], "name": m["name"] or m["place"]["es"], "label": m["label"], "here": m["here"], "primary": m.get("primary", False),
                     "px": m["rect"][2:], "inches": m["inches"], "holds": [{k: i[k] for k in ("what", "name", "as", "area", "status")} for i in m["items"]],
                     **({"waiting": m["waiting"]} if m["waiting"] else {})} for m in view["monitors"]]
            return {"ok": True, "available": view["available"], "mode": view["mode"], "monitors": rows, "dark": view["dark"], "last": view.get("last"),
                    **{k: view[k] for k in ("saved", "moved", "monitor", "item") if k in view},
                    **({"scenes": view["scenes"]} if view["scenes"] else {}), **({"problem": view["panels_error"]} if view["panels_error"] else {})}

        def show(a: dict[str, Any]) -> Any:
            return brief(self.clear({**a, "wait": True}, by="agent") if a.get("clear") else self.show({**a, "wait": True}, by="agent"))

        def place(a: dict[str, Any]) -> Any:
            if a.get("undo"):
                return brief(self.undo())
            if a.get("identify"):
                return self.identify()
            if a.get("dark") is not None:
                return self.dark(a["dark"])
            mode = self._mode_id(a.get("mode"))
            if mode is None:
                return {"ok": False, "error": f"unknown mode: {a.get('mode')}"}
            return self.plan(mode, force=bool(a.get("force"))) if a.get("dry_run") else brief(self.place(mode, by="agent", force=bool(a.get("force")), wait=True))

        def save(a: dict[str, Any]) -> Any:
            if isinstance(a.get("monitor"), dict):
                return self.save_monitor(a["monitor"])
            if isinstance(a.get("settings"), dict):
                res = self.settings(a["settings"])
                return {"ok": True, "settings": res["settings"], "taken": res["taken"]} if res.get("ok") else res
            return brief(self.save({**a, "wait": True}))

        return {"hub_screens": lambda a: brief(self.view()), "hub_screens_show": show, "hub_screens_place": place, "hub_screens_save": save}

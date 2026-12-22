"""The house outside its windows (facet ``outside``): the palette over any program, the tray at the edge of the screen, what
waits next to the clock, and how all that is set.

The window shell of the Hub (``shell/lib/house.cjs``) opens the pages served here and tells what it could do with the settings
(another program may have the key, Windows may give no glass). The settings are a file, ``<data>/outside.json``, which the shell
watches: they are read and written the same with no window open.

``GET /outside/<palette|tray|waiting>`` the three small pages · ``GET /api/outside`` settings and what the window says of itself ·
``POST /api/outside`` changes them · ``/look {paths|text|url}`` what those things are, with a preview · ``/file/<key>`` the bytes of
one of them · ``/show {what, things?}`` opens one of the three on the screen · ``/act {uri}`` what a button of a notice says ·
``/now`` (the shell's own word).
"""

from __future__ import annotations

import json
import os
import re
import sys
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any, Optional
from urllib.parse import parse_qs, quote, unquote, urlsplit

from ..atomic import replace_with_retry
from ..ids import new_ulid
from . import first_window
from .config import system_language
from .facets import Facet, Reply, Request, deny_anonymous, deny_unless_hub
from .first_window import relaunch_line
from .notice_rules import TOPICS
from .tray import _URI, material_of, serve

ROUTE = "/api/outside"
PAGES = ("palette", "tray", "waiting")
EDGES = ("bottom", "top", "left", "right", "off")
DEFAULTS: dict[str, Any] = {"keys": "Ctrl+Alt+J", "edge": "bottom", "notices": True, "glass": "auto", "theme": "system"}
CHOICES = {"edge": EDGES, "glass": ("auto", "off"), "theme": ("system", "dark", "light")}
#: The window answers in a moment or it is not there.
SHOWN_S = 2.5
_MODIFIER = {"ctrl": "Ctrl", "control": "Ctrl", "alt": "Alt", "shift": "Shift", "mayus": "Shift", "mayús": "Shift", "win": "Super", "windows": "Super",
             "super": "Super", "cmd": "Super", "meta": "Super"}
_KEY = re.compile(r"[A-Z0-9]|F([1-9]|1\d|2[0-4])|Space|Tab|Insert|Delete|Home|End|PageUp|PageDown|Up|Down|Left|Right|Plus|numadd|num\d", re.IGNORECASE)
_NAMED = {"espacio": "Space", "arriba": "Up", "abajo": "Down", "izquierda": "Left", "derecha": "Right", "+": "Plus", "supr": "Delete", "inicio": "Home", "fin": "End"}


def keys_of(value: Any) -> Optional[str]:
    """``ctrl + alt + k`` as the shell takes it (``Ctrl+Alt+K``), "" for none, or None when it is not a shortcut."""
    parts = [p.strip() for p in re.split(r"\+(?!$)", str(value or "").strip()) if p.strip()]
    if not parts:
        return ""
    held = [_MODIFIER.get(p.lower()) for p in parts[:-1]]
    key = _NAMED.get(parts[-1].lower(), parts[-1])
    if None in held or not _KEY.fullmatch(key) or parts[-1].lower() in _MODIFIER:
        return None
    if not {"Ctrl", "Alt", "Super"} & set(held) and not re.fullmatch(r"F\d+", key, re.IGNORECASE):
        return None                                                     # a bare letter would no longer be written anywhere
    held = [m for m in ("Ctrl", "Alt", "Shift", "Super") if m in held]
    return "+".join([*held, key.upper() if len(key) == 1 or re.fullmatch(r"[fF]\d+", key) else key[0].upper() + key[1:]])


def on_a_desk() -> bool:
    """Windows, in the session of somebody who has logged in: a service has no screen (session 0)."""
    if not sys.platform.startswith("win"):
        return False
    import ctypes
    session = ctypes.c_ulong()
    return bool(ctypes.windll.kernel32.ProcessIdToSessionId(os.getpid(), ctypes.byref(session)) and session.value)  # type: ignore[attr-defined]


class OutsideFacet(Facet):
    id = "outside"
    ui_scripts = ()

    def __init__(self, hub: Any):
        super().__init__(hub)
        self.settings_file = Path(hub.config.data_dir) / "outside.json"
        self._lock = threading.Lock()
        self._now: dict[str, Any] = {}
        self._files: OrderedDict[str, Path] = OrderedDict()
        self._waits: dict[str, threading.Event] = {}
        self._started: Optional[list[str]] = None          # how the Hub was started, when it was without a window

    # ---- settings
    def settings(self) -> dict[str, Any]:
        try:
            kept = json.loads(self.settings_file.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            kept = {}
        return {**DEFAULTS, **(kept if isinstance(kept, dict) else {})}

    def stand_by(self, argv: list[str]) -> bool:
        """The Hub started without a window: the shell goes next to the clock, so that the key, the edge and the icon work
        from the start. Not when the three are off. If it is already there, it stays as it is."""
        self._started = list(argv)
        kept = self.settings()
        if not (kept["keys"] or kept["edge"] != "off" or kept["notices"]) or not on_a_desk():
            return False
        return first_window.at_once(argv, beside=True) is not None

    def view(self, _args: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        with self._lock:
            now = dict(self._now)
        return {"ok": True, "settings": self.settings(), "defaults": DEFAULTS, "choices": {k: list(v) for k, v in CHOICES.items()}, "window": now or None}

    def change(self, args: dict[str, Any]) -> dict[str, Any]:
        new: dict[str, Any] = {}
        for name, value in args.items():
            if name.endswith("keys"):
                keys = keys_of(value)
                if keys is None:
                    return {"ok": False, "status": 400, "error": "Ctrl, Alt o Win, y una tecla más / Ctrl, Alt or Win, and one more key"}
                new[name] = keys
            elif name in CHOICES:
                if value not in CHOICES[name]:
                    return {"ok": False, "status": 400, "error": f"{name}: {', '.join(CHOICES[name])}"}
                new[name] = value
            elif name == "notices":
                new[name] = bool(value)
        if not new:
            return {"ok": False, "status": 400, "error": "keys, edge, notices, glass, theme"}
        with self._lock:
            idle = not self._now
            kept = {**self.settings(), **new}
            draft = self.settings_file.with_suffix(".tmp")
            draft.write_text(json.dumps(kept, ensure_ascii=False, indent=1), encoding="utf-8")
            replace_with_retry(draft, self.settings_file)
        self.hub.events.emit("outside.changed", {"changed": sorted(new)}, source="hub")
        if idle and self._started is not None:
            self.stand_by(self._started)                    # it was all off, and something is wanted again
        return self.view()

    def now(self, args: dict[str, Any]) -> dict[str, Any]:
        """What the shell says of itself, and that it has shown what it was asked for."""
        shown = str(args.pop("shown", "") or "")
        with self._lock:
            if args:
                self._now = {**self._now, **{k: args[k] for k in ("keys", "taken", "glass", "helper", "edge", "version", "capture_keys") if k in args}, "at": time.time()}
            waits = self._waits.get(shown)
        if waits:
            waits.set()
        return {"ok": True, "settings": self.settings()}

    # ---- what was chosen in another program
    def look(self, args: dict[str, Any]) -> dict[str, Any]:
        """``{paths?, text?, url?, title?}`` as things with their type and what they look like."""
        things, folders = [], 0
        for one in (args.get("paths") or [])[:200]:
            path = Path(str(one))
            if not path.is_absolute():
                continue
            try:
                size = -1 if path.is_dir() else path.stat().st_size
            except OSError:
                continue
            if size < 0:
                folders += 1
                continue
            things.append(self._thing({"path": str(path), "title": path.name, "type": material_of(path.name), "bytes": size}))
        text, url = str(args.get("text") or "").strip(), str(args.get("url") or "").strip()
        if text and _URI.fullmatch(text):
            tray = self.hub.facet("tray")
            known = tray._known(text) if tray is not None else {}
            things.append({"uri": text, "title": known.get("title") or "", "type": known.get("type") or ""})
        elif text and re.fullmatch(r"https?://\S+", text):
            things.append(self._thing({"url": text, "title": str(args.get("title") or "") if text == url else urlsplit(text).hostname or text, "type": "link/url"}))
        elif text:
            things.append(self._thing({"text": text, "title": " ".join(text.split())[:80], "type": "text/plain"}))
        elif url and urlsplit(url).scheme in ("http", "https"):
            things.append(self._thing({"url": url, "title": str(args.get("title") or urlsplit(url).hostname or url), "type": "link/url"}))
        return {"ok": True, "things": things, "folders": folders}

    def _thing(self, thing: dict[str, Any]) -> dict[str, Any]:
        tray, src = self.hub.facet("tray"), ""
        if thing.get("path"):
            key = new_ulid()
            with self._lock:
                self._files[key] = Path(thing["path"])
                while len(self._files) > 400:
                    self._files.popitem(last=False)
            src = f"{ROUTE}/file/{key}"
        if tray is not None:
            thing["preview"] = tray._preview({"id": "", "text": None, "url": None, "path": None, "bytes": 0, **thing}, src)
        return thing

    def front(self, args: dict[str, Any]) -> dict[str, Any]:
        """A window of the family could not put itself in front: the house does it if the person has just asked for it there."""
        window = args.get("window")
        if not isinstance(window, int) or window <= 0:
            return {"ok": False, "status": 400, "error": "window: its number"}
        self.hub.events.emit("outside.front", {"window": window}, source="hub")
        return {"ok": True}

    # ---- showing and answering
    def show(self, args: dict[str, Any]) -> dict[str, Any]:
        """Open one of the three on the person's screen; it says whether a window did."""
        what = str(args.get("what") or "palette")
        if what not in PAGES:
            return {"ok": False, "status": 400, "error": f"what: {', '.join(PAGES)}"}
        things = [x for x in args.get("things") or [] if isinstance(x, (dict, str))][:20]
        # A bare text goes by how it begins: there is nothing else to call it.
        things = [{**x, "title": " ".join(str(x["text"]).split())[:80]} if isinstance(x, dict) and x.get("text") and not (x.get("title") or x.get("uri")) else x for x in things]
        shown = self._asked("outside.show", {"what": what, "query": str(args.get("query") or "")[:500], "things": things})
        return {"ok": True, "shown": what} if shown else {"ok": False, "status": 409, "error": "The Hub's window is closed / La ventana del Hub está cerrada"}

    def _asked(self, event: str, data: dict[str, Any]) -> bool:
        """Ask the window for something and wait a moment for it to say that it did."""
        key, waits = new_ulid(), threading.Event()
        with self._lock:
            self._waits[key] = waits
        try:
            self.hub.events.emit(event, {**data, "key": key}, source="hub")
            return waits.wait(SHOWN_S)
        finally:
            with self._lock:
                self._waits.pop(key, None)

    def act(self, args: dict[str, Any]) -> dict[str, Any]:
        """An address of the family is opened; ``hoard://hub/notice/<id>?do=``, ``hoard://hub/waiting?id=&do=`` and
        ``hoard://hub/show/<what>`` do what a button of a notice says."""
        uri = str(args.get("uri") or "").strip()
        parts = urlsplit(uri)
        if parts.scheme != "hoard":
            return {"ok": False, "status": 400, "error": "uri: hoard://…"}
        said = {k: v[-1] for k, v in parse_qs(parts.query).items()}
        kind, _, rest = parts.path.strip("/").partition("/")
        if parts.netloc == "hub" and kind == "notice":
            facet = self.hub.facet("summaries")
            res = facet.act(rest, said.get("do") or "open", until=said.get("until"))
            if res.get("ok") and res.get("action") == "open" and res.get("url"):
                return {**res, "opened": self._open_page(res["url"])}
            return res
        if parts.netloc == "hub" and kind == "waiting":
            return self.hub.facet("waiting").act(unquote(said.get("id") or rest), said.get("do"), said.get("value"))
        if parts.netloc == "hub" and kind == "show":
            return self.show({"what": rest})
        return self.hub.facet("open_uri").open(uri, start=True)

    def _open_page(self, url: str) -> bool:
        """A page a notice leads to: of the Hub, in its own window; of an app, in the app's; anything else, in the browser."""
        if urlsplit(url).scheme == "hoard":
            return bool(self.hub.facet("open_uri").open(url, start=True).get("ok"))
        where = "{0.scheme}://{0.netloc}".format(urlsplit(url))
        app = next((a for a in self.hub.apps if a.id != "hub" and str(getattr(a, "url", "") or "").startswith(where)), None)
        if app is not None and not url.startswith(self.hub.config.url):
            return bool(self.hub.facet("open_uri")._show(url, app.id, app.name, "window").get("ok"))
        if self._asked("outside.open", {"url": url}):
            return True
        from .desktop import open_in_browser
        return bool(open_in_browser(url).get("ok"))

    # ---- the notices of Windows
    def toast(self, note: dict[str, Any]) -> dict[str, Any]:
        """What the toast of a notice offers besides its text: the answers of what it is about, or to leave it for later."""
        if getattr(self.hub.config, "isolated", False) or not note.get("id"):
            return {}
        said = str(getattr(self.hub.config, "language", "") or "auto")
        lang = said if said in ("es", "en") else system_language()
        handler = relaunch_line() + ' --uri "%1"'
        if note.get("group") in ("digest", "mode"):
            return {"handler": handler, "buttons": [({"es": "Lo que espera", "en": "What waits"}[lang], "hoard://hub/show/waiting")]}
        mine = f"hoard://hub/notice/{note['id']}?do="
        thing, waits = str(note.get("thing") or ""), self.hub.facet("waiting")
        row = next((r for r in (waits.rows() if waits is not None else []) if r["kind"] != "notice" and thing and thing in (r.get("uri"), r.get("open"))), None)
        if row is not None:
            buttons = [(a["label"][lang], f"hoard://hub/waiting?id={quote(row['id'], safe='')}&do={quote(a['id'], safe='')}") for a in row["actions"] if not a.get("ask")][:2]
        else:
            _, _, section, *verb = TOPICS.get(str(note.get("topic") or ""), ("", "", "", "", ""))
            does = verb[lang == "en"] if note.get("url") else ""
            buttons = [(does, mine + "open")] if does else []
            if note.get("expires") or section in ("due", "waiting"):
                buttons += [({"es": "Hecho", "en": "Done"}[lang], mine + "done"), ({"es": "Mañana", "en": "Tomorrow"}[lang], mine + "snooze&until=tomorrow")]
            else:
                buttons += [({"es": "Luego", "en": "Later"}[lang], mine + "snooze&until=%2B3h"), ({"es": "No avisar de esto", "en": "Do not tell me this"}[lang], mine + "mute")]
        return {"handler": handler, "buttons": buttons, "opens": mine + "open"}

    # ---- routes and tools
    def get(self, req: Request) -> Optional[Any]:
        if req.path.startswith("/outside/") and req.path[9:] in PAGES:
            page = (Path(__file__).parent / "ui" / "outside.html").read_text(encoding="utf-8").replace("{{what}}", req.path[9:])
            return Reply(body=page.encode(), content_type="text/html; charset=utf-8", headers={"Cache-Control": "no-cache"})
        if req.path == ROUTE:
            return deny_anonymous(req) or self.view()
        if req.path.startswith(ROUTE + "/file/"):
            if denied := deny_anonymous(req):
                return denied
            with self._lock:
                path = self._files.get(req.path[len(ROUTE) + 6:])
            return serve(path, req) if path is not None and path.is_file() else {"ok": False, "status": 404, "error": "that file is no longer there"}
        return None

    def post(self, req: Request) -> Optional[Any]:
        does = {"": self.change, "/look": self.look, "/show": self.show, "/act": self.act, "/front": self.front, "/now": self.now}
        run = does.get(req.path.removeprefix(ROUTE)) if req.path.startswith(ROUTE) else None
        return None if run is None else deny_unless_hub(req) or run(dict(req.body) if isinstance(req.body, dict) else {})

    @classmethod
    def tools(cls) -> list[dict[str, Any]]:
        return [
            {"name": "hub_outside", "description": "How the house works outside its windows: the key that opens the palette over any program, the tray at the edge of the "
                                                   "screen, the notices next to the clock, glass and theme, and what the window managed to do with it. Keywords: atajo "
                                                   "global, paleta, bandeja del borde, cristal, global shortcut.",
             "inputSchema": {"type": "object", "properties": {}}, "annotations": {"readOnlyHint": True}},
            {"name": "hub_outside_set", "description": "Change it, only what the person asks for. The window takes it in a few seconds. Keywords: cambia el atajo, quita "
                                                       "la bandeja del borde, change the shortcut.",
             "inputSchema": {"type": "object", "properties": {
                 "keys": {"type": "string", "description": "Such as Ctrl+Alt+J; empty for none."},
                 "edge": {"type": "string", "enum": list(EDGES), "description": "Where the tray comes out while something is dragged."},
                 "notices": {"type": "boolean", "description": "The panel of what waits next to the clock."},
                 "glass": {"type": "string", "enum": list(CHOICES["glass"])}, "theme": {"type": "string", "enum": list(CHOICES["theme"])}}}},
            {"name": "hub_outside_show", "description": "Open the palette, the tray or what waits on the person's screen, over what they are doing: only when they ask. "
                                                        "things come in front in the palette. Keywords: ábreme la paleta, enséñame lo que espera, show the palette.",
             "inputSchema": {"type": "object", "properties": {
                 "what": {"type": "string", "enum": list(PAGES)}, "query": {"type": "string", "description": "What to write in the palette."},
                 "things": {"type": "array", "items": {"type": "object", "properties": {"uri": {"type": "string"}, "text": {"type": "string"}, "url": {"type": "string"},
                                                                                        "path": {"type": "string"}, "title": {"type": "string"}, "type": {"type": "string"}}}}}}},
        ]

    def handlers(self) -> dict[str, Any]:
        return {"hub_outside": self.view, "hub_outside_set": self.change, "hub_outside_show": self.show}

"""Blender as one more place of the family (facet ``blender``).

The Hub installs its add-on (``blender_addon/hoard_mesa``) in the Blender versions of this computer and talks with the windows
that have it open. The add-on asks (``POST /api/blender/pulse``, one long question at a time) and gets the tray, what changed
in the things its scene holds and the orders left for it; nothing listens inside Blender.

* ``GET /api/blender`` the versions installed, the state of the add-on in each and the windows open now, with their file,
  their pieces of the family and their branches;
* ``POST /api/blender/install`` / ``/uninstall`` ``{versions?}`` through each Blender's own installer, without a window;
  ``GET /api/blender/addon.zip`` the add-on itself, for its own updates and to install it by hand;
* ``POST /api/blender/bring`` ``{uri | uris, session?}`` puts things in the open Blender, or opens it with them;
* ``POST /api/blender/run|look|check|do`` an order for a window and its answer (tools ``hub_blender_*``);
* ``POST /api/blender/ask`` what the person asks for in the panel: a turn of Faustus that works in a **branch**, a copy in a
  Blender apart, whose changes the person keeps or discards one by one;
* ``POST /api/blender/return`` a piece edited there goes back to its app: as a new revision when the app takes meshes into
  that kind of thing, as a proposal when it has changed there meanwhile, as a new piece, or to the tray.

Page: ``/blender``.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
import zipfile
from pathlib import Path
from typing import Any, Optional

from .. import fam_materials as fm
from .._process import popen_hidden, run_hidden
from ..atomic import read_json, write_json_atomic
from .facets import Facet, Reply, Request, deny_anonymous

logger = logging.getLogger("hoard_hub.blender")

ROUTE = "/api/blender"
PAGE = "/blender"
SOURCE = Path(__file__).parent / "blender_addon" / "hoard_mesa"
MODULE = "hoard_mesa"
MINIMUM = (3, 6)
OPEN_S = 45.0                 # a window that has not asked for this long is closed
MAX_WAIT_S = 25.0
TAKES = ("mesh", "print", "image", "style", "character", "design")      # what the add-on can bring in

INSTALL = r'''
import json, os, shutil, sys
import bpy
job = json.loads(sys.argv[sys.argv.index("--") + 1])
answer = {"ok": True, "blender": bpy.app.version_string}
try:
    addons = bpy.utils.user_resource("SCRIPTS", path="addons", create=True)
    target = os.path.join(addons, job["module"])
    if job["do"] == "install":
        fresh = target + ".new"
        shutil.rmtree(fresh, ignore_errors=True)
        shutil.copytree(job["source"], fresh, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        with open(os.path.join(fresh, "link.json"), "w", encoding="utf-8") as fh:
            json.dump(job["link"], fh)
        if os.path.isdir(target) and not os.path.islink(target):
            shutil.rmtree(target)
        os.replace(fresh, target)
        if addons not in sys.path:
            sys.path.append(addons)
        bpy.ops.preferences.addon_refresh()
        bpy.ops.preferences.addon_enable(module=job["module"])
        if job["module"] not in bpy.context.preferences.addons:
            raise RuntimeError("Blender did not turn the add-on on")
    else:
        if job["module"] in bpy.context.preferences.addons:
            bpy.ops.preferences.addon_disable(module=job["module"])
        if os.path.isdir(target) and not os.path.islink(target):
            shutil.rmtree(target)
    bpy.ops.wm.save_userpref()
    answer["folder"] = target
except Exception as exc:
    answer = {"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)}
print("\n@MESA " + json.dumps(answer))
'''


def version_of(folder: Path) -> str:
    """The version a copy of the add-on gives itself (``core.build_of``): its release and a mark of its files."""
    try:
        release = re.search(r'^RELEASE = "([^"]+)"', (folder / "core.py").read_text(encoding="utf-8"), re.M)
        mark = hashlib.sha1()                                    # noqa: S324 - a mark, not a secret
        for path in sorted(folder.glob("*.py")):
            mark.update(path.name.encode() + path.read_bytes().replace(b"\r\n", b"\n"))
    except OSError:
        return ""
    return f"{release[1] if release else '?'}.{mark.hexdigest()[:8]}"


def addon_version() -> str:
    return version_of(SOURCE)


def addon_zip() -> bytes:
    body = io.BytesIO()
    with zipfile.ZipFile(body, "w", zipfile.ZIP_DEFLATED) as z:
        for path in sorted(SOURCE.glob("*.py")):
            z.write(path, f"{MODULE}/{path.name}")
    return body.getvalue()


# ---------------------------------------------------------------------------------------------------------------------
# the Blenders of this computer
# ---------------------------------------------------------------------------------------------------------------------

def _named_version(path: Path) -> str:
    """``5.2`` from ``Blender 5.2/blender.exe`` or ``blender-5.2.6-linux-x64/blender``; from the program itself when its
    folder does not say."""
    for part in (path.parent.name, path.parent.parent.name, path.parent.parent.parent.name):
        found = re.search(r"(\d+)\.(\d+)", part)
        if found and "blender" in part.lower():
            return f"{found[1]}.{found[2]}"
    for child in sorted(path.parent.glob("[0-9]*.[0-9]*")):       # the folder of its own scripts
        if (child / "scripts").is_dir():
            return child.name
    try:
        said = run_hidden([str(path), "--version"], capture_output=True, stdin=subprocess.DEVNULL, encoding="utf-8", errors="replace", timeout=15)
        found = re.search(r"Blender (\d+)\.(\d+)", said.stdout or "")
        return f"{found[1]}.{found[2]}" if found else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


def blenders(tool_dirs: Any = (), *, isolated: bool = False) -> list[dict[str, str]]:
    """``[{version, path}]``, the newest first and one per version. ``HOARD_BLENDER_PATHS`` names them when they are elsewhere;
    a Hub made for tests sees only those."""
    given = [Path(p) for p in os.environ.get("HOARD_BLENDER_PATHS", "").split(os.pathsep) if p]
    found: list[Path] = list(given)
    if not given and not isolated:
        for key in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)"):
            if os.environ.get(key):
                root = Path(os.environ[key])
                found += root.glob("Blender Foundation/Blender */blender.exe")
                found += root.glob("Steam/steamapps/common/Blender/blender.exe")
        for root in tool_dirs:
            for name in ("blender.exe", "blender"):
                found += Path(root).glob(f"[Bb]lender*/{name}")
        found += Path("/Applications").glob("Blender*.app/Contents/MacOS/Blender") if sys.platform == "darwin" else []
        if which := shutil.which("blender"):
            found.append(Path(which))
    rows: dict[str, dict[str, str]] = {}
    for path in found:
        version = _named_version(path) if path.is_file() else ""
        if version and version not in rows:
            rows[version] = {"version": version, "path": str(path)}
    return sorted(rows.values(), key=lambda r: tuple(map(int, r["version"].split("."))), reverse=True)


def user_addons(version: str, path: str = "") -> Path:
    """Where that Blender keeps the add-ons of the person."""
    if os.environ.get("BLENDER_USER_SCRIPTS"):
        return Path(os.environ["BLENDER_USER_SCRIPTS"]) / "addons"
    if os.environ.get("BLENDER_USER_RESOURCES"):
        return Path(os.environ["BLENDER_USER_RESOURCES"]) / "scripts" / "addons"
    if path:
        portable = Path(path).parent / "portable"
        own = Path(path).parent / version
        if portable.is_dir():
            return portable / "scripts" / "addons"
        if (own / "config").is_dir():
            return own / "scripts" / "addons"
    if os.name == "nt":
        root = Path(os.environ.get("APPDATA") or Path.home() / "AppData/Roaming") / "Blender Foundation" / "Blender"
    elif sys.platform == "darwin":
        root = Path.home() / "Library/Application Support/Blender"
    else:
        root = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "blender"
    return root / version / "scripts" / "addons"


# ---------------------------------------------------------------------------------------------------------------------
# the facet
# ---------------------------------------------------------------------------------------------------------------------

class BlenderFacet(Facet):
    id = "blender"
    ui_scripts = ("blender.js",)
    guest = {"id": "blender", "name": "Blender", "materials": {"v": 1, "things": [
        {"kind": "scene", "type": "mesh", "label": {"es": "Escena de Blender", "en": "Blender scene"}, "formats": ["mesh/blend"]}], "accepts": [
        {"type": ["mesh/3mf", "mesh/glb", "mesh/stl", "mesh/obj", "mesh/ply", "mesh/vox"], "tool": "hub_blender_bring", "id": "bring",
         "args": {"uri": "$uri?", "path": "$path", "title": "$title?"}, "gives": {"kind": "scene", "id": "session"},
         "does": {"es": "La pone en el Blender abierto, a su tamaño y con sus materiales", "en": "Puts it in the open Blender, at its size and with its materials"}, "time": "seconds"},
        {"type": ["image/png", "image/jpeg", "image/webp"], "tool": "hub_blender_bring", "id": "reference",
         "args": {"uri": "$uri?", "path": "$path", "title": "$title?"}, "gives": {"kind": "scene", "id": "session"},
         "does": {"es": "La pone de referencia en el Blender abierto", "en": "Puts it as a reference in the open Blender"}, "time": "seconds"},
        {"type": ["style/json", "character/json"], "tool": "hub_blender_bring", "id": "colours", "args": {"uri": "$uri"}, "gives": {"kind": "scene", "id": "session"},
         "does": {"es": "Lo lleva al Blender abierto: colores como materiales, retratos como referencias",
                  "en": "Takes it to the open Blender: colours as materials, portraits as references"}, "time": "seconds"}]}}

    def __init__(self, hub: Any):
        super().__init__(hub)
        self.folder = Path(hub.config.data_dir) / "blender"
        self._change = threading.Condition()
        self._windows: dict[str, dict[str, Any]] = {}
        self._orders: dict[str, list[dict[str, Any]]] = {}
        self._answers: dict[str, Any] = {}
        self._waiting: set[str] = set()
        self._tick = 0
        self._closing = False
        self._busy: dict[str, str] = {}
        self._turns: dict[str, dict[str, Any]] = {}
        self._offs: list[Any] = []
        self._ready: tuple[float, bool] = (-1e9, False)

    def guest_status(self) -> dict[str, Any]:
        """Asked for every route: it looks at the windows and, at most now and then, at the disk."""
        if self.windows():
            return {"running": True, "can_start": True, "reason": ""}
        when, ready = self._ready
        if time.monotonic() - when > 60:
            ready = any(r["state"] in ("ready", "outdated") for r in self.installed())
            self._ready = (time.monotonic(), ready)
        return {"running": False, "can_start": ready, "reason": "" if ready else "not_installed"}

    def start(self) -> None:
        self._offs.append(self.hub.events.subscribe(self._heard))
        materials = self.hub.facet("materials")
        if materials is not None:
            self._offs.append(materials.on_change(lambda _rows: self._wake()))

    def close(self) -> None:
        self._closing = True
        for off in self._offs:
            off()
        self._wake()

    def _heard(self, event: dict[str, Any]) -> None:
        if event.get("type") == "tray.changed":
            self._wake()

    def _wake(self) -> None:
        with self._change:
            self._tick += 1
            self._change.notify_all()

    def lang(self) -> str:
        lang = str(getattr(self.hub.config, "language", "") or "").lower()[:2]
        if lang not in ("es", "en"):
            from .config import system_language
            lang = system_language()
        return lang

    # -- windows ------------------------------------------------------------------------------------------------------
    def windows(self) -> list[dict[str, Any]]:
        now = time.monotonic()
        with self._change:
            live = [w for w in self._windows.values() if now - w["_seen"] < OPEN_S and not w.get("background")]
        return [{k: v for k, v in w.items() if not k.startswith("_")} for w in sorted(live, key=lambda w: -w["_active"])]

    def window(self, session: str = "") -> Optional[dict[str, Any]]:
        """The window asked for, or the one the person used last."""
        now = time.monotonic()
        with self._change:
            live = [w for w in self._windows.values() if now - w["_seen"] < OPEN_S]
            if session:
                return next((w for w in live if w["session"] == session), None)
            return max(live, key=lambda w: (not w.get("background"), w["_active"]), default=None)

    def pulse(self, body: dict[str, Any]) -> dict[str, Any]:
        session = str(body.get("session") or "")
        if not re.fullmatch(r"[0-9a-f]{8,32}", session):
            return {"ok": False, "status": 400, "error": "session is required"}
        now = time.monotonic()
        keep = ("session", "pid", "blender", "addon", "file", "scene", "objects", "active", "selected", "pieces", "branches", "background")
        with self._change:
            old = self._windows.get(session)
            row = {k: body.get(k) for k in keep}
            moved = old is None or any(old.get(k) != row[k] for k in ("active", "selected", "objects", "file"))
            self._windows[session] = {**row, "_seen": now, "_active": now if moved else old["_active"]}
            self._orders.setdefault(session, [])
            for other in [s for s, w in self._windows.items() if now - w["_seen"] > 600]:
                self._windows.pop(other, None)
                self._orders.pop(other, None)
        seen = body.get("seen") if isinstance(body.get("seen"), dict) else {}
        until = now + max(0.0, min(MAX_WAIT_S, float(body.get("wait") or 0)))
        told = [str(p["uri"]) for p in body.get("pieces") or [] if isinstance(p, dict) and p.get("uri")][:500]
        first = not seen.get("tray") and not seen.get("things")
        while True:
            with self._change:
                tick = self._tick
                orders, self._orders[session] = self._orders.get(session) or [], []
            news = self._news(seen, told)
            if orders or first or news["tray"] is not None or news["things_version"] != str(seen.get("things") or "") or time.monotonic() >= until or self._closing:
                break
            with self._change:
                if self._tick == tick and not self._orders.get(session):
                    self._change.wait(max(0.05, min(5.0, until - time.monotonic())))
                if session in self._windows:
                    self._windows[session]["_seen"] = time.monotonic()
        with self._change:
            if session in self._windows:
                self._windows[session]["_seen"] = time.monotonic()
        return {"ok": True, "lang": self.lang(), "latest": addon_version(), "commands": orders, **news, **({"apps": self._apps()} if first else {})}

    def _news(self, seen: dict[str, Any], told: list[str]) -> dict[str, Any]:
        tray, materials = self.hub.facet("tray"), self.hub.facet("materials")
        items = tray.items() if tray is not None else {"rev": "", "items": []}
        out: dict[str, Any] = {"tray": {"rev": items["rev"], "items": self._dressed(items["items"])} if items["rev"] != seen.get("tray") else None,
                               "things_version": "", "revisions": {}}
        if materials is None:
            return out
        # When the apps were last asked is not news: only the newest thing and how many there are.
        out["things_version"] = materials.rows("SELECT coalesce(max(updated), '') || '/' || count(*) AS v FROM things WHERE "
                                               + " OR ".join(f"type LIKE '{t}%'" for t in TAKES))[0]["v"]
        for uri in told:
            row = next(iter(materials.rows("SELECT revision, title, formats FROM things WHERE uri=?", (uri,))), None)
            if row:
                out["revisions"][uri] = {"revision": row["revision"], "title": row["title"], "formats": json.loads(row["formats"] or "[]")}
        return out

    def _dressed(self, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """The tray with the formats and the revision of each thing, so the window knows what it can take."""
        materials, out = self.hub.facet("materials"), []
        for item in items:
            row = next(iter(materials.rows("SELECT revision, formats, type, title, summary FROM things WHERE uri=?", (item["uri"],))), None) if materials is not None and item.get("uri") else None
            more = {"revision": row["revision"], "formats": json.loads(row["formats"] or "[]"), "type": row["type"], "summary": row["summary"],
                    "app_name": materials.registry().names.get(item.get("app"), item.get("app"))} if row else {}
            out.append({**{k: v for k, v in item.items() if k not in ("preview", "text")}, **more})
        return out

    def _apps(self) -> list[dict[str, Any]]:
        """Where each app that holds something Blender takes is, for when the Hub is off."""
        materials = self.hub.facet("materials")
        if materials is None:
            return []
        out = []
        for (app_id, _kind), thing in materials.registry().kinds.items():
            if str(thing.get("type") or "").split("/")[0] not in TAKES or any(a["id"] == app_id for a in out):
                continue
            app = self.hub.get(app_id)
            if app is not None and materials.elsewhere(materials.host(app_id) or app) is None:
                reached = self.hub.reachable(app)
                out.append({"id": app_id, "name": app.name, "url": reached.url, "token_file": reached.token_file})
        return out

    # -- orders -------------------------------------------------------------------------------------------------------
    def order(self, do: str, *, session: str = "", wait: float = 0.0, **values: Any) -> dict[str, Any]:
        """Leave an order for a window and, with ``wait``, bring its answer."""
        window = self.window(session)
        if window is None:
            return {"ok": False, "status": 409, "code": "no_blender",
                    "error": "No Blender with the Mesa add-on is open / No hay ningún Blender abierto con la Mesa puesta."}
        ident = uuid.uuid4().hex
        with self._change:
            if wait:
                self._waiting.add(ident)
            self._orders.setdefault(window["session"], []).append({"id": ident, "do": do, **values})
            self._tick += 1
            self._change.notify_all()
            if not wait:
                return {"ok": True, "id": ident, "session": window["session"]}
            until = time.monotonic() + wait
            while ident not in self._answers and time.monotonic() < until and not self._closing:
                self._change.wait(max(0.05, min(5.0, until - time.monotonic())))
            answer = self._answers.pop(ident, None)
            self._waiting.discard(ident)
        if answer is None:
            return {"ok": False, "status": 504, "code": "no_answer", "session": window["session"],
                    "error": f"Blender has not answered in {wait:.0f} s: it may be rendering or have a dialog open."}
        return {**answer, "session": window["session"]} if isinstance(answer, dict) else {"ok": True, "answer": answer}

    def answer(self, body: dict[str, Any]) -> dict[str, Any]:
        with self._change:
            if body.get("id") in self._waiting:
                self._answers[str(body["id"])] = body.get("answer")
                self._change.notify_all()
        return {"ok": True}

    # -- the versions of this computer --------------------------------------------------------------------------------
    def installed(self) -> list[dict[str, Any]]:
        latest, rows, windows = addon_version(), [], self.windows()
        for row in blenders(getattr(self.hub.launcher, "tool_dirs", ()), isolated=bool(self.hub.config.isolated)):
            folder = user_addons(row["version"], row["path"]) / MODULE
            has = version_of(folder)
            supported = tuple(map(int, row["version"].split("."))) >= MINIMUM
            state = "too_old" if not supported else "missing" if not has else "outdated" if has != latest else "ready"
            rows.append({**row, "addon": has or None, "state": self._busy.get(row["version"]) or state, "folder": str(folder),
                         "windows": sum(1 for w in windows if str(w.get("blender") or "").startswith(row["version"] + "."))})
        return rows

    def status(self, _args: Any = None) -> dict[str, Any]:
        return {"ok": True, "latest": addon_version(), "blenders": self.installed(), "windows": self.windows(), "returns": self._returns()[:20]}

    def _chosen(self, args: dict[str, Any]) -> list[dict[str, Any]]:
        rows, wanted = self.installed(), args.get("versions")
        wanted = [wanted] if isinstance(wanted, str) else wanted
        return [r for r in rows if (r["version"] in wanted if wanted else r["state"] not in ("too_old", "ready"))]

    def install(self, args: dict[str, Any], do: str = "install") -> dict[str, Any]:
        rows = self._chosen(args) if do == "install" or args.get("versions") else [r for r in self.installed() if r["addon"]]
        if not rows:
            known = self.installed()
            return {"ok": bool(known), "results": [], **({} if known else {"error": "There is no Blender on this computer / No hay ningún Blender en este ordenador"})}
        job = {"do": do, "module": MODULE, "source": str(SOURCE), "link": {"hub": self.hub.config.url, "token_file": self.hub.config.token_file}}
        results = []
        for row in rows:
            if row["state"] == "too_old":
                results.append({"version": row["version"], "ok": False, "error": f"Blender {MINIMUM[0]}.{MINIMUM[1]} or later is needed"})
                continue
            self._busy[row["version"]] = "installing" if do == "install" else "removing"
            try:
                results.append({"version": row["version"], **self._through(row["path"], job), "open": bool(row["windows"]) or self._running(row["path"])})
            finally:
                self._busy.pop(row["version"], None)
        for r in results:
            if r["ok"] and do == "install" and r["open"]:         # the windows that already have it put the new one by themselves
                for w in self.windows():
                    if str(w["blender"]).startswith(r["version"] + ".") and w["addon"] != addon_version():
                        self.order("update", session=w["session"])
        self._ready = (-1e9, False)
        self.hub.events.emit("blender.addon", {"do": do, "versions": [r["version"] for r in results if r["ok"]]}, source="hub")
        return {"ok": all(r["ok"] for r in results), "results": results, "blenders": self.installed()}

    def _through(self, path: str, job: dict[str, Any]) -> dict[str, Any]:
        self.folder.mkdir(parents=True, exist_ok=True)
        script = self.folder / "install.py"
        script.write_text(INSTALL, encoding="utf-8")
        try:
            done = run_hidden([path, "-b", "-noaudio", "-P", str(script), "--", json.dumps(job)], capture_output=True, stdin=subprocess.DEVNULL,
                              encoding="utf-8", errors="replace", timeout=180, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except subprocess.TimeoutExpired:
            return {"ok": False, "error": "Blender did not finish in three minutes"}
        except OSError as exc:
            return {"ok": False, "error": str(exc)}
        line = next((x for x in reversed((done.stdout or "").splitlines()) if x.startswith("@MESA ")), "")
        if not line:
            return {"ok": False, "error": ((done.stderr or done.stdout or "").strip()[-400:] or f"Blender ended with code {done.returncode}")}
        return json.loads(line[6:])

    @staticmethod
    def _running(path: str) -> bool:
        """Whether that Blender is open: it reads its preferences when it starts, so it will not have the add-on until then."""
        try:
            import psutil
        except ImportError:
            return False
        wanted = os.path.normcase(os.path.abspath(path))
        for process in psutil.process_iter(["exe", "cmdline"]):
            exe = process.info.get("exe")
            if exe and os.path.normcase(exe) == wanted and "-b" not in (process.info.get("cmdline") or [])[:3]:
                return True
        return False

    # -- bringing things in -------------------------------------------------------------------------------------------
    def bring(self, args: dict[str, Any]) -> dict[str, Any]:
        """Put things in the open Blender; without one, open the newest that has the add-on, with them."""
        uris = args.get("uris") or [args.get("uri")]
        uris = [str(u) for u in ([uris] if isinstance(uris, str) else uris) if u]
        path = "" if uris else str(args.get("path") or "")       # the thing itself, so the scene remembers where it is from
        things = []
        materials = self.hub.facet("materials")
        for uri in uris:
            row = materials.look(uri) if materials is not None else None
            if row is None:
                return {"ok": False, "status": 404, "error": f"no app has {uri}"}
            things.append({**{k: row[k] for k in ("uri", "app", "kind", "type", "title", "summary", "revision")}, "formats": json.loads(row["formats"] or "[]"),
                           "app_name": materials.registry().names.get(row["app"], row["app"])})
        if path:
            file = Path(path)
            if not file.is_absolute() or not file.is_file():
                return {"ok": False, "status": 404, "error": f"no such file: {path}"}
            things.append({"id": uuid.uuid4().hex, "path": str(file), "title": str(args.get("title") or file.stem), "type": fm.type_of_file(str(file)), "added": time.time()})
        if not things:
            return {"ok": False, "status": 400, "error": "uri, uris or path is required"}
        if self.window(str(args.get("session") or "")) is None:
            opened = self._open()
            if not opened["ok"]:
                return opened
        wait = float(args.get("wait_s") or 0)
        answers = [self.order("bring", session=str(args.get("session") or ""), wait=wait, thing=t) for t in things]
        first = next((a for a in answers if not a.get("ok")), None)
        return first or {"ok": True, "session": answers[0].get("session"), "title": things[0]["title"], "brought": [{"title": t["title"], "objects": a.get("objects")} for t, a in zip(things, answers)]}

    def _open(self) -> dict[str, Any]:
        row = next((r for r in self.installed() if r["state"] in ("ready", "outdated")), None)
        if row is None:
            return {"ok": False, "status": 409, "code": "not_installed", "error": "Put the Mesa in Blender first, from /blender / Pon antes la Mesa en Blender, desde /blender"}
        before = {w["session"] for w in self.windows()}
        try:
            popen_hidden([row["path"]], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=os.name != "nt")
        except OSError as exc:
            return {"ok": False, "status": 500, "error": str(exc)}
        until = time.monotonic() + 60
        while time.monotonic() < until and not self._closing:
            if any(w["session"] not in before for w in self.windows()):
                return {"ok": True}
            time.sleep(0.4)
        return {"ok": False, "status": 504, "error": "Blender has opened but the Mesa has not answered: turn it on in Preferences, Add-ons"}

    # -- back to the app it came from ---------------------------------------------------------------------------------
    def _returns(self) -> list[dict[str, Any]]:
        rows = read_json(self.folder / "returns.json")
        return rows if isinstance(rows, list) else []

    def give_back(self, body: dict[str, Any]) -> dict[str, Any]:
        """A piece as it is in Blender, to its app: ``{uri, revision, path, title, proposal?, after?, picture?}``."""
        materials = self.hub.facet("materials")
        uri, path = str(body.get("uri") or ""), str(body.get("path") or "")
        ref = fm.parse_uri(uri)
        if materials is None or ref is None or not os.path.isfile(path):
            return {"ok": False, "status": 400, "error": "uri and the path of a file are required"}
        row = materials.look(uri, fresh=True)
        name = materials.registry().names.get(ref.app, ref.app)
        kind, title = fm.type_of_file(path), str(body.get("title") or (row or {}).get("title") or ref.id)
        changed = bool(row and body.get("revision") and row["revision"] and row["revision"] != body["revision"])
        origin = {"uri": uri, "revision": str(body.get("revision") or ""), "title": title}
        keep = {"id": uuid.uuid4().hex[:12], "uri": uri, "app": ref.app, "app_name": name, "title": title, "ts": time.time(), "changed_there": changed,
                "after": body.get("after"), "file": body.get("file") or ""}
        keep.update(self._pictures(keep["id"], materials, uri, str(body.get("picture") or "")))
        into = materials.routes(from_=kind, into=uri).get("routes") or [] if row else []
        how, result, error = "", {}, ""
        if into and (changed or body.get("proposal")):
            how, result, error = self._propose(ref, into[0], path, title, uri, body, changed)
        if not how and into:
            how, result, error = self._convert({"path": path, "title": title, "into": uri, "route": into[0]["id"], "origin": origin, "lang": body.get("lang")}, "revision")
        if not how:
            ways = [r for r in materials.routes(from_=kind, to=ref.app).get("routes") or [] if r["app"] == ref.app and not r["asks"]]
            if ways:
                how, result, error = self._convert({"path": path, "title": title, "route": ways[0]["id"], "origin": origin, "lang": body.get("lang")}, "new")
        if not how:
            tray = self.hub.facet("tray")
            kept = self._keep_file(path, title)
            tray.add({"items": [{"path": kept, "title": title, "type": kind}]})
            how, result = "tray", {"path": kept}
        # An app may keep the new version as a thing beside the old one: the scene follows what it has now.
        made = fm.parse_uri(result.get("uri"))
        mine = made.uri if made is not None and (made.app, made.kind) == (ref.app, ref.kind) else uri
        now = materials.look(mine, fresh=True) if how == "revision" else None
        keep.update(how=how, result={k: result.get(k) for k in ("uri", "open", "path", "proposal") if result.get(k)}, **({"note": error} if error else {}))
        self.folder.mkdir(parents=True, exist_ok=True)
        write_json_atomic(self.folder / "returns.json", [keep, *self._returns()][:100])
        self.hub.events.emit("blender.returned", {"uri": uri, "title": title, "how": how, "app": ref.app}, source="hub")
        return {"ok": True, "how": how, "title": title, "app_name": name, "changed_there": changed, "open": result.get("open") or "", "id": keep["id"],
                "uri": now["uri"] if now else uri, "revision": now["revision"] if now else "", **({"note": error} if error else {})}

    def _convert(self, body: dict[str, Any], how: str) -> tuple[str, dict[str, Any], str]:
        runner = self.hub.facet("materials").runner
        begun = runner.convert(body, by="blender")
        if not begun.get("ok") or not begun.get("id"):
            return "", {}, str(begun.get("error") or begun.get("state") or "")
        done = runner.wait(begun["id"], 100.0)
        if done.get("state") in ("done", "running", "waiting"):
            return how, done.get("result") or {}, ""
        return "", {}, str(done.get("error") or done.get("state"))

    def _propose(self, ref: fm.Ref, route: dict[str, Any], path: str, title: str, uri: str, body: dict[str, Any], changed: bool) -> tuple[str, dict[str, Any], str]:
        """The same call the new revision would make, left as a proposal of the app: nothing changes there until it is kept."""
        materials, step = self.hub.facet("materials"), route["steps"][-1]
        entry = next((e for a, e in materials.registry().accepts if a == ref.app and e["tool"] == step["tool"] and e["into"] == ref.kind), None)
        if entry is None:
            return "", {}, ""
        kept = self._keep_file(path, title)
        known = {"path": kept, "title": title, "uri": uri, "into": ref.id, "name": os.path.basename(kept), "type": step["takes"], "format": step["takes"].split("/")[-1],
                 "origin": {"uri": uri, "revision": str(body.get("revision") or "")}, "lang": body.get("lang")}
        try:
            sent = fm.fill(entry["args"], known)
        except KeyError:
            return "", {}, ""
        from .proposals import check_call
        app = self.hub.get(ref.app)
        es = self.lang() == "es"
        reason = ("Editada en Blender" if es else "Edited in Blender") + (("; la de aquí ha cambiado mientras tanto" if es else "; the one here changed meanwhile") if changed else "")
        refused, _sent = check_call(self.hub, app, step["tool"], {**sent, "_mode": "propose"})
        if refused is not None:
            return "", {}, str(refused.get("error") or "")

        def call(tool: str, arguments: dict[str, Any]) -> tuple[dict[str, Any], str]:
            got = self.hub.call_app(ref.app, tool, arguments, caller="hub", timeout=120, reason=reason, agent="blender", session=f"blender-{body.get('session') or ''}")
            inner = got.get("result") if isinstance(got.get("result"), dict) else got
            return inner, "" if got.get("ok") and inner.get("ok", True) is not False else str(got.get("error") or inner.get("error") or "")
        opened, error = call("proposal_open", {"uri": uri, "request": reason})
        ident = str(opened.get("id") or (opened.get("proposal") or {}).get("id") or "") if not error else ""
        if not ident:
            return "", {}, error or "the app did not open the proposal"
        _left, error = call(step["tool"], {**sent, "_mode": "propose", "_proposal": ident})
        if error:
            call("proposal_withdraw", {"proposal": ident})
            return "", {}, error
        call("proposal_ready", {"proposal": ident, "summary": reason})
        opener = self.hub.facet("open_uri")
        try:
            address = (opener.resolve(uri, lookup_memory=False) or {}).get("url") if opener else ""
        except Exception:  # noqa: BLE001 - the proposal is there all the same
            address = ""
        return "proposal", {"proposal": ident, "open": address or ""}, ""

    def _keep_file(self, path: str, title: str) -> str:
        folder = self.folder / "pieces" / uuid.uuid4().hex[:12]
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / (re.sub(r'[<>:|?*/\\"\x00-\x1f]+', " ", title).strip()[:80] + Path(path).suffix)
        shutil.copy2(path, target)
        return str(target)

    def _pictures(self, ident: str, materials: Any, uri: str, after: str) -> dict[str, Any]:
        """The before (as its app shows it) and the after (as Blender drew it), kept with the return."""
        folder = self.folder / "returns"
        folder.mkdir(parents=True, exist_ok=True)
        out = {}
        try:
            before = materials.thumb(uri)
            if isinstance(before, Reply) and before.body and before.content_type.startswith("image/") and "svg" not in before.content_type:
                (folder / f"{ident}-before").write_bytes(before.body)
                out["before_picture"] = f"{ROUTE}/returns/{ident}-before"
        except Exception:  # noqa: BLE001 - a picture is a nicety
            logger.debug("no picture of %s", uri, exc_info=True)
        if after and os.path.isfile(after):
            shutil.copy2(after, folder / f"{ident}-after")
            out["after_picture"] = f"{ROUTE}/returns/{ident}-after"
        return out

    # -- Faustus ------------------------------------------------------------------------------------------------------
    def ask(self, body: dict[str, Any]) -> dict[str, Any]:
        """What the person asked for in the panel: a turn of Faustus that works in the branch."""
        branch, text = str(body.get("branch") or ""), str(body.get("text") or "").strip()
        if not branch or not text:
            return {"ok": False, "status": 400, "error": "branch and text are required"}
        from ..copilot import copilot_data_space_id
        from .copilot import proxy_for
        proxy, chat = proxy_for(self.hub), str(body.get("chat") or "")
        context = {"origin": {"app_id": "hoardhub", "data_space_id": copilot_data_space_id(self.hub.config.data_dir, create=True), "surface": "blender", "app_name": "Blender"},
                   "active_objects": [{"type": "blender_branch", "id": branch, "objects": [o.get("name") for o in body.get("objects") or []]}],
                   "view": {"file": body.get("file") or "", "mm_per_unit": body.get("mm_per_unit")}}
        try:
            if not chat:
                made = self._faustus(proxy, "/api/hoard-copilot/conversations", {"context": context, "name": text[:80]})
                chat = str(made.get("session_id") or "")
                if not chat:
                    return {"ok": False, "status": 502, "error": "Faustus did not open the conversation"}
            stream = proxy.open("hub", {"path": "/api/chat_stream", "method": "POST", "body": {
                "session": chat, "message": self.brief(body, bool(body.get("chat"))), "mode": "agent", "hoard_context": context, "client_message_id": uuid.uuid4().hex}})
        except (OSError, ValueError) as exc:
            away = "Faustus está apagado" if self.lang() == "es" else "Faustus is off"
            return {"ok": False, "status": 503, "code": "faustus_unavailable", "error": f"{away}: {exc}" if isinstance(exc, ValueError) else away}
        if getattr(stream, "status", 200) >= 400:
            detail = stream.read()[:400].decode("utf-8", "replace")
            return {"ok": False, "status": 502, "error": f"Faustus: HTTP {stream.status} {detail}"}
        self._turns[branch] = {"chat": chat, "session": str(body.get("session") or ""), "ready": False}
        threading.Thread(target=self._follow, args=(branch, stream), name=f"blender-{branch}", daemon=True).start()
        return {"ok": True, "chat": chat, "chat_url": f"{proxy.resolve()}/studio?s={chat}"}

    @staticmethod
    def _faustus(proxy: Any, path: str, body: dict[str, Any]) -> dict[str, Any]:
        with proxy.open("hub", {"path": path, "method": "POST", "body": body}) as answer:
            got = json.loads(answer.read().decode("utf-8") or "{}")
            if answer.status >= 400:
                raise ValueError(str((got.get("detail") if isinstance(got, dict) else "") or f"HTTP {answer.status}")[:300])
            return got if isinstance(got, dict) else {}

    def brief(self, body: dict[str, Any], again: bool) -> str:
        """The request with what the agent needs to do it: the pieces, their size and how the branch works."""
        es, branch, text = str(body.get("lang") or self.lang()) == "es", body["branch"], str(body["text"]).strip()
        if again:
            return text + ("\n\nSigue en la misma rama de Blender: " if es else "\n\nGo on in the same Blender branch: ") + str(branch)
        rows = []
        for o in (body.get("objects") or [])[:40]:
            size = " × ".join(f"{v:g}" for v in o.get("size_mm") or [])
            rows.append(f"- {o.get('name')}: {size} mm, {o.get('vertices')} vertices, {o.get('faces')} faces"
                        + (f", materials {', '.join(o['materials'])}" if o.get("materials") else "") + (f", modifiers {', '.join(o['modifiers'])}" if o.get("modifiers") else ""))
        unit = float(body.get("mm_per_unit") or 1.0)
        lines = ["", "", "[Blender, rama " + str(branch) + "]" if es else "[Blender, branch " + str(branch) + "]",
                 "The person is modelling and asks for this about what they have chosen:" if rows else "Nothing is chosen: make what they ask for as new objects.", *rows,
                 f"One unit of the scene is {unit:g} mm: a length of 10 mm is {10 / unit:g}.",
                 f"Work with hub_blender_run {{branch: \"{branch}\", code}}: Python with bpy in a copy, in a Blender apart without a window. What they have open is not touched. "
                 "Objects keep their names. A run that fails leaves the branch as it was. Assign `result` to read a value back.",
                 f"Look at it with hub_blender_look {{branch: \"{branch}\"}} before you finish, and check the sizes in the answer. Change only what was asked.",
                 f"End with hub_blender_branch_ready {{branch: \"{branch}\", summary}}: one short sentence in " + ("Spanish" if es else "English") + " saying what changed. The person keeps or discards each change."]
        return text + "\n".join(lines)

    def _follow(self, branch: str, stream: Any) -> None:
        """Read the turn to its end. Without its own word, what it said last closes the branch."""
        said, error = "", ""
        try:
            with stream:
                for raw in stream:
                    line = raw.decode("utf-8", "replace").strip()
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        event = json.loads(data)
                    except ValueError:
                        continue
                    if not isinstance(event, dict):
                        continue
                    if isinstance(event.get("delta"), str):
                        said += event["delta"]
                    elif event.get("type") == "response_replace":
                        said = str(event.get("content") or event.get("text") or "")
                    elif event.get("type") in ("tool_start", "tool_call"):
                        said = ""                                # what it said before a tool is not its ending
                    elif event.get("type") == "error" or event.get("error"):
                        error = str(event.get("message") or event.get("error"))[:300]
        except (OSError, ValueError) as exc:
            error = str(exc)
        turn = self._turns.pop(branch, None) or {}
        if turn.get("ready") or turn.get("stopped") or self._closing:
            return
        if error:
            self.order("branch_state", session=turn.get("session") or "", branch=branch, state="failed", text=error)
        else:
            self.order("branch_ready", session=turn.get("session") or "", branch=branch, summary=re.sub(r"\s+", " ", re.sub(r"[*_`#>]", "", said)).strip()[:400])

    def stop_turn(self, body: dict[str, Any]) -> dict[str, Any]:
        turn = self._turns.get(str(body.get("branch") or ""))
        chat = str(body.get("chat") or (turn or {}).get("chat") or "")
        if turn:
            turn["stopped"] = True
        if chat:
            from .copilot import proxy_for
            try:
                self._faustus(proxy_for(self.hub), f"/api/chat/stop/{chat}", {})
            except (OSError, ValueError) as exc:
                return {"ok": False, "status": 502, "error": str(exc)}
        return {"ok": True}

    # -- tools and routes ---------------------------------------------------------------------------------------------
    def run(self, a: dict[str, Any]) -> dict[str, Any]:
        if not str(a.get("code") or "").strip():
            return {"ok": False, "status": 400, "error": "code is required"}
        limit = min(1800.0, max(5.0, float(a.get("timeout_s") or 300)))
        got = self.order("run", session=self._home_of(a), wait=limit + 20, code=str(a["code"]), branch=a.get("branch") or "", timeout_s=limit)
        got.pop("picture", None)
        return got

    def _home_of(self, a: dict[str, Any]) -> str:
        """The window an order is for: the one given or the one that holds the branch."""
        if a.get("session"):
            return str(a["session"])
        branch = str(a.get("branch") or "")
        if branch:
            turn = self._turns.get(branch)
            if turn and turn.get("session"):
                return turn["session"]
            return next((w["session"] for w in self.windows() if any(b.get("id") == branch for b in w.get("branches") or [])), "")
        return ""

    def look(self, a: dict[str, Any]) -> dict[str, Any]:
        got = self.order("look", session=self._home_of(a), wait=120, branch=a.get("branch") or "", objects=a.get("objects"), size=a.get("size") or 640)
        png = got.pop("png", None)
        got.pop("picture", None)
        if png:
            self.folder.mkdir(parents=True, exist_ok=True)
            path = self.folder / "looks" / f"{uuid.uuid4().hex[:12]}.png"
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(base64.b64decode(png))
            for old in sorted(path.parent.glob("*.png"), key=lambda p: p.stat().st_mtime)[:-40]:
                old.unlink(missing_ok=True)
            got["image_path"] = str(path)
            got["_images"] = [{"mimeType": "image/png", "data": png}]
        return got

    def ready(self, a: dict[str, Any]) -> dict[str, Any]:
        branch = str(a.get("branch") or "")
        got = self.order("branch_ready", session=self._home_of(a), wait=60, branch=branch, summary=str(a.get("summary") or ""))
        if got.get("ok") and branch in self._turns:
            self._turns[branch]["ready"] = True
        return got

    def post(self, req: Request) -> Optional[Any]:
        if not req.path.startswith(ROUTE + "/"):
            return None
        if denied := deny_anonymous(req):
            return denied
        body = req.body if isinstance(req.body, dict) else {}
        does = {
            "pulse": self.pulse, "answer": self.answer, "install": self.install, "uninstall": lambda b: self.install(b, "uninstall"), "bring": self.bring,
            "return": self.give_back, "ask": self.ask, "stop": self.stop_turn, "run": self.run, "look": self.look,
            "check": lambda b: self.order("check", session=self._home_of(b), wait=180, objects=b.get("objects"), options=b.get("options")),
            "decided": self._decided, "do": self._do,
        }.get(req.path[len(ROUTE) + 1:])
        return does(body) if does else None

    def _do(self, body: dict[str, Any]) -> dict[str, Any]:
        """The orders of the page and of the tools that need nothing else: ``{do, session?, ...}``."""
        do = str(body.get("do") or "")
        if do not in ("scene", "branch_open", "branch_ready", "branch_keep", "branch_discard", "swap", "back", "take", "tray"):
            return {"ok": False, "status": 400, "error": "unknown order"}
        return self.order(do, session=self._home_of(body), wait=60, **{k: v for k, v in body.items() if k not in ("do", "session", "wait", "id")})

    def _decided(self, body: dict[str, Any]) -> dict[str, Any]:
        self.hub.events.emit("blender.branch", {"branch": body.get("branch"), "state": body.get("state"),
                                                "kept": sum(1 for c in body.get("changes") or [] if c.get("status") == "kept")}, source="hub")
        return {"ok": True}

    def get(self, req: Request) -> Optional[Any]:
        if req.path != ROUTE and not req.path.startswith(ROUTE + "/"):
            return None
        if denied := deny_anonymous(req):
            return denied
        if req.path == ROUTE:
            return self.status()
        if req.path == ROUTE + "/addon.zip":
            return Reply(body=addon_zip(), content_type="application/zip", headers={"Content-Disposition": f'attachment; filename="{MODULE}-{addon_version()}.zip"'})
        found = re.fullmatch(re.escape(ROUTE) + r"/returns/([0-9a-f]{12}-(?:before|after))", req.path)
        if found:
            path = self.folder / "returns" / found[1]
            if path.is_file():
                body = path.read_bytes()
                return Reply(body=body, content_type="image/png" if body[:4] == b"\x89PNG" else "image/webp" if body[8:12] == b"WEBP" else "image/jpeg")
        return {"ok": False, "status": 404, "error": "not found"}

    @classmethod
    def tools(cls) -> list[dict[str, Any]]:
        def tool(name: str, description: str, props: dict[str, Any], required: tuple[str, ...] = (), read: bool = False) -> dict[str, Any]:
            return {"name": name, "description": description, **({"annotations": {"readOnlyHint": True}} if read else {}),
                    "inputSchema": {"type": "object", "properties": props, "additionalProperties": False, **({"required": list(required)} if required else {})}}
        text = {"type": "string"}
        names = {"type": "array", "items": text, "description": "Object names; without them, what is selected."}
        window = {"type": "string", "description": "The window, from hub_blender; the one used last when missing."}
        branch = {"type": "string", "description": "Id of a branch."}
        numbers = {"type": "array", "items": {"type": "integer"}, "description": "Numbers of the changes; all when missing."}
        return [
            tool("hub_blender", "The Blenders of this computer, whether the Mesa add-on is in each, and the windows open now: file, pieces of the family in the scene and "
                 "whether they are outdated or edited, branches waiting for a decision, last returns. Keywords: blender abierto, qué hay en blender.", {}, read=True),
            tool("hub_blender_install", "Put (or update) the Mesa add-on in the Blender versions of this computer, all or the given ones; remove takes it out. Keywords: instalar en blender.",
                 {"versions": {"type": "array", "items": text, "description": "Such as 5.2"}, "remove": {"type": "boolean"}}),
            tool("hub_blender_bring", "Put things of the family (hoard:// addresses: parts, pictures, colours, characters) or a local mesh file into the open Blender at their real size; "
                 "opens Blender when it is closed. Keywords: llévalo a blender, abrir en blender.",
                 {"uris": {"type": "array", "items": text}, "uri": text, "path": text, "title": text, "session": window, "wait_s": {"type": "number", "minimum": 0, "maximum": 180, "default": 60}}),
            tool("hub_blender_scene", "What the open Blender scene holds: objects with size in mm, materials, modifiers and origin, selection, units, branches and the last print check.",
                 {"session": window}, read=True),
            tool("hub_blender_branch", "Open a branch: a copy of the chosen objects in a Blender apart, to change them without touching what the person has open. Work in it with "
                 "hub_blender_run, end with hub_blender_branch_ready. Keywords: trabajar aparte en blender.",
                 {"request": {"type": "string", "description": "What is going to be done, in a few words; the person sees it."}, "objects": names, "session": window}, ("request",)),
            tool("hub_blender_run", "Run Python (bpy, math, json; assign `result`) in Blender. With branch, in its copy without a window: it answers the changes against the original "
                 "with sizes in mm, and a failed run leaves the branch as it was. Without branch it runs in the person's open scene, in one undo step: only when they ask for that.",
                 {"code": text, "branch": branch, "session": window, "timeout_s": {"type": "number", "minimum": 5, "maximum": 1800, "default": 300}}, ("code",)),
            tool("hub_blender_look", "A shaded picture of the objects, or of a branch, with their measures. Look before you say it is done.",
                 {"branch": branch, "objects": names, "session": window, "size": {"type": "integer", "minimum": 128, "maximum": 1024, "default": 640}}, read=True),
            tool("hub_blender_branch_ready", "The work of a branch is done: the person sees it in place and keeps or discards each change. summary: one short sentence with what changed.",
                 {"branch": branch, "summary": text}, ("branch", "summary")),
            tool("hub_blender_decide", "Keep or discard the changes of a branch, all or by number. Only when the person says so.",
                 {"branch": branch, "keep": numbers, "discard": numbers, "all": {"type": "string", "enum": ["keep", "discard"]}}, ("branch",)),
            tool("hub_blender_check", "Print check of the chosen objects: thin walls, overhangs, open borders and loose bodies, with their measure in mm, painted over the part. "
                 "Keywords: se puede imprimir, paredes finas, voladizos.",
                 {"objects": names, "wall_mm": {"type": "number", "minimum": 0.1, "maximum": 10}, "angle": {"type": "number", "minimum": 10, "maximum": 89}, "session": window}, read=True),
            tool("hub_blender_return", "Take a piece of the family that was edited in Blender back to its app, as a new revision or, with proposal, for the person to keep or discard there.",
                 {"uri": text, "proposal": {"type": "boolean"}, "session": window}, ("uri",)),
            tool("hub_blender_update_piece", "Put the current version of a piece where it is in the scene, keeping its place, modifiers and groups.", {"uri": text, "session": window}, ("uri",)),
        ]

    def handlers(self) -> dict[str, Any]:
        def decide(a: dict[str, Any]) -> dict[str, Any]:
            if a.get("all"):
                return self._do({"do": f"branch_{a['all']}", "branch": a["branch"]})
            out: dict[str, Any] = {"ok": False, "error": "keep, discard or all is required"}
            for what in ("keep", "discard"):
                if a.get(what):
                    out = self._do({"do": f"branch_{what}", "branch": a["branch"], "changes": a[what]})
                    if not out.get("ok"):
                        break
            return out
        return {
            "hub_blender": self.status,
            "hub_blender_install": lambda a: self.install(a, "uninstall" if a.get("remove") else "install"),
            "hub_blender_bring": lambda a: self.bring({"wait_s": 60, **a}),
            "hub_blender_scene": lambda a: self.order("scene", session=str(a.get("session") or ""), wait=30),
            "hub_blender_branch": lambda a: self._do({"do": "branch_open", **a}),
            "hub_blender_run": self.run,
            "hub_blender_look": self.look,
            "hub_blender_branch_ready": self.ready,
            "hub_blender_decide": decide,
            "hub_blender_check": lambda a: self.order("check", session=str(a.get("session") or ""), wait=180, objects=a.get("objects"),
                                                      options={k: a[k] for k in ("wall_mm", "angle") if a.get(k)} or None),
            "hub_blender_return": lambda a: self._do({"do": "back", **a}),
            "hub_blender_update_piece": lambda a: self._do({"do": "swap", **a}),
        }

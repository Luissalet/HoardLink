"""What everything here shares: the language, the folder on disk, the thread that asks, and the way back to Blender's own thread.

Nothing that waits (network, files, a second Blender) runs in the window's thread. ``do`` puts it in a queue; ``later`` hands
a result back, and a timer runs it between two frames."""

from __future__ import annotations

import hashlib
import json
import locale
import os
import queue
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from urllib.parse import quote, urlencode

import bpy

HERE = Path(__file__).resolve().parent
RELEASE = "1.0"


def build_of(folder):
    """The version of a copy of the add-on: its release and a mark of its files, whatever their line ends."""
    mark = hashlib.sha1()
    for path in sorted(Path(folder).glob("*.py")):
        mark.update(path.name.encode() + path.read_bytes().replace(b"\r\n", b"\n"))
    return "%s.%s" % (RELEASE, mark.hexdigest()[:8])


VERSION = build_of(HERE)
#: One per window, also after the add-on puts a new version of itself
SESSION = bpy.app.driver_namespace.setdefault("hoard_mesa_session", uuid.uuid4().hex[:12])


# ------------------------------------------------------------------------------------------------- folder and settings
def data_dir():
    explicit = os.environ.get("HOARD_BLENDER_DATA_DIR")
    if explicit:
        return Path(explicit)
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "Hoard" / "blender"
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "hoard" / "blender"


def read_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name("%s.%s.tmp" % (path.name, uuid.uuid4().hex[:8]))
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(temporary, path)


def prefs():
    addon = bpy.context.preferences.addons.get(__package__)
    return addon.preferences if addon else None


class State:
    """What the panel draws. Only the window's thread changes it."""

    def __init__(self):
        self.lang = ""
        self.online = None                 # None until the first answer
        self.apps = {}                     # id -> {name, url, token_file}: to ask an app itself while the Hub is off
        self.tray, self.tray_rev = [], ""
        self.things, self.heard = [], ""   # the list, and the version of it the Hub last spoke of
        self.direct = False                # the list came from the apps themselves
        self.query, self.kind, self.pages = "", "", 1
        self.busy = {}                     # key -> what is being done
        self.note = None                   # {text, kind, until, open}
        self.routes, self.routes_at = [], 0.0
        self.pieces = {}                   # uri -> what the scene holds of it
        self.known = {}                    # uri -> {revision, title} as the Hub says it is now
        self.latest = ""
        self.sent = []                     # the last things taken somewhere: {title, app, state, open, error}
        self.outbox = 0
        self.palettes = {}
        self.wants_routes = False


S = State()


def lang():
    chosen = getattr(prefs(), "language", "AUTO")
    if chosen in ("es", "en"):
        return chosen
    if S.lang in ("es", "en"):
        return S.lang
    said = str(getattr(bpy.app.translations, "locale", "") or "")
    if said and not said.startswith("en"):
        return "es" if said.startswith("es") else "en"
    try:
        system = locale.getlocale()[0] or ""
    except ValueError:
        system = ""
    return "es" if system.lower().startswith(("es", "spanish")) else "en"


def tr(es, en):
    return es if lang() == "es" else en


def of(both):
    """The text of a ``{es, en}`` in the language of the panel."""
    if isinstance(both, dict):
        return str(both.get(lang()) or both.get("es") or both.get("en") or "")
    return str(both or "")


def short(name):
    """An app by the name it goes by: «Vulcan», not «Vulcan's Hoard»."""
    return str(name or "").replace("’", "'").replace("'s Hoard", "").replace(" Hoard", "").strip()


def number(value, digits=1):
    text = ("%.*f" % (digits, value)).rstrip("0").rstrip(".") if digits else "%d" % round(value)
    return text.replace(".", ",") if lang() == "es" else text


def millimetres(size):
    return " × ".join(number(float(v), 1 if max(map(float, size)) < 1000 else 0) for v in size) + " mm"


# ------------------------------------------------------------------------------------------------------ the two threads
_back = queue.Queue()
_work = queue.Queue()
_threads = []
_alive = threading.Event()


def later(fn, *args):
    """Run ``fn`` in the window's thread, between two frames."""
    _back.put((fn, args))


def do(fn, *args, key=None, text=""):
    """Run ``fn`` in the background. ``key`` says on screen what is being done and lets one thing be asked only once."""
    if key is not None:
        if key in S.busy:
            return False
        S.busy[key] = text
        redraw()
    _work.put((fn, args, key))
    return True


def _worker():
    while _alive.is_set():
        try:
            fn, args, key = _work.get(timeout=1.0)
        except queue.Empty:
            continue
        try:
            fn(*args)
        except Exception as exc:  # noqa: BLE001 - whatever it was, it is told and the thread goes on
            later(say, "%s" % (exc,), "bad")
            if os.environ.get("HOARD_BLENDER_DEBUG"):
                import traceback
                traceback.print_exc()
        finally:
            if key is not None:
                later(_done, key)


def _done(key):
    S.busy.pop(key, None)
    redraw()


_every = []


def every(seconds, fn):
    """Call ``fn`` in the window's thread about every ``seconds``."""
    _every.append([seconds, 0.0, fn])


def drain():
    """What came back from the background, and the small regular chores. This is the timer."""
    until, ran = time.perf_counter() + 0.02, False
    while True:
        try:
            fn, args = _back.get_nowait()
        except queue.Empty:
            break
        ran = True
        try:
            fn(*args)
        except Exception as exc:  # noqa: BLE001
            say(str(exc) or type(exc).__name__, "bad")
            if os.environ.get("HOARD_BLENDER_DEBUG"):
                import traceback
                traceback.print_exc()
        if time.perf_counter() > until:
            break
    now = time.monotonic()
    for row in _every:
        if now - row[1] >= row[0]:
            row[1] = now
            try:
                row[2]()
            except Exception:  # noqa: BLE001 - a chore that fails is tried again on its next turn
                if os.environ.get("HOARD_BLENDER_DEBUG"):
                    import traceback
                    traceback.print_exc()
    if S.note and S.note["until"] and now > S.note["until"]:
        S.note = None
        ran = True
    if ran:
        redraw()
    return 0.05 if S.busy or not _back.empty() else 0.25


def redraw():
    try:
        for window in bpy.context.window_manager.windows:
            for area in window.screen.areas:
                if area.type == "VIEW_3D":
                    area.tag_redraw()
    except AttributeError:                                       # while a file opens there is no window manager
        pass


def say(text, kind="ok", seconds=9.0, open_=""):
    S.note = {"text": str(text)[:300], "kind": kind, "until": time.monotonic() + (seconds if kind == "ok" else 30.0), "open": open_}
    redraw()


def begin():
    _alive.set()
    remember_link()
    for i in range(3):
        thread = threading.Thread(target=_worker, name="mesa-%d" % i, daemon=True)
        thread.start()
        _threads.append(thread)
    if not bpy.app.timers.is_registered(drain):
        bpy.app.timers.register(drain, first_interval=0.3, persistent=True)


def finish():
    _alive.clear()
    _every.clear()
    _threads.clear()
    if bpy.app.timers.is_registered(drain):
        bpy.app.timers.unregister(drain)


# --------------------------------------------------------------------------------------------------------------- asking
class Away(Exception):
    """Nobody answers at that address."""


_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _link():
    """Where the Hub is and its token, read each time: the Hub may have moved since the last call."""
    saved = read_json(HERE / "link.json", {}) or {}
    chosen = str(getattr(prefs(), "hub_url", "") or "").strip()
    url = os.environ.get("HOARD_HUB_URL") or chosen or saved.get("hub") or "http://127.0.0.1:8810"
    token_file = os.environ.get("HOARD_HUB_TOKEN_FILE") or saved.get("token_file") or ""
    return url.rstrip("/"), token_file


_place = {"url": "", "token_file": ""}


def remember_link():
    """The address is worked out in the window's thread (it reads the preferences) and used in the others."""
    if _place["url"] and not (HERE / "link.json").is_file():     # the Hub is putting a new version this very moment
        return
    _place["url"], _place["token_file"] = _link()


def _token(path):
    try:
        return Path(path).read_text(encoding="utf-8").strip() if path else ""
    except OSError:
        return ""


def ask(base, token_file, method, path, body=None, timeout=20.0, raw=False):
    """``(status, answer)``: JSON as Python, or the bytes and their type with ``raw``. Raises ``Away``."""
    if not base:
        raise Away("")
    headers, token = {"User-Agent": "hoard-mesa-blender/" + VERSION, "Accept": "*/*"}, _token(token_file)
    if token:
        headers["Authorization"] = "Bearer " + token
    data = None
    if body is not None:
        data, headers["Content-Type"] = json.dumps(body, ensure_ascii=False).encode("utf-8"), "application/json"
    request = urllib.request.Request(base + path, data=data, headers=headers, method=method)
    try:
        with _opener.open(request, timeout=timeout) as answer:
            status, content, kind = answer.status, answer.read(), answer.headers.get_content_type()
    except urllib.error.HTTPError as exc:
        status, content, kind = exc.code, exc.read(), exc.headers.get_content_type()
    except (OSError, ValueError) as exc:
        raise Away(str(exc)) from None
    if raw and status == 200:
        return status, (content, kind)
    try:
        return status, json.loads(content.decode("utf-8"))
    except ValueError:
        return status, {"ok": False, "error": "HTTP %s" % status}


def hub(method, path, body=None, timeout=20.0, raw=False):
    return ask(_place["url"], _place["token_file"], method, path, body, timeout, raw)


def app(app_id, method, path, body=None, timeout=20.0, raw=False):
    row = S.apps.get(app_id)
    if not row:
        raise Away(app_id)
    return ask(row["url"].rstrip("/"), row.get("token_file"), method, path, body, timeout, raw)


def owner(uri):
    return uri.split("/")[2] if uri.startswith("hoard://") else ""


def relayed(uri, hub_path, app_path, timeout=30.0, raw=False):
    """Ask the Hub and, when it is off, the app that owns the thing."""
    try:
        return hub("GET", hub_path, timeout=timeout, raw=raw)
    except Away:
        return app(owner(uri), "GET", app_path, timeout=timeout, raw=raw)


def q(**values):
    return "?" + urlencode({k: v for k, v in values.items() if v not in (None, "")}, quote_via=quote)


def digest(*parts):
    return hashlib.sha1("|".join(str(p) for p in parts).encode("utf-8")).hexdigest()[:20]


# ----------------------------------------------------------------------------------------------------- a second Blender
def second_blender(job, folder, timeout=900):
    """Run ``worker.py`` on ``job`` in a Blender without a window, and its answer. Call it from the background."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / ("job-%s.json" % uuid.uuid4().hex[:10])
    write_json(path, job)
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTHONHOME")} if os.name == "nt" else dict(os.environ)
    extra = {"creationflags": 0x08000000 | 0x00004000} if os.name == "nt" else {}      # no window, below normal priority
    out = Path(str(path) + ".out.json")
    with open(str(path) + ".log", "wb") as log:
        done = subprocess.run([bpy.app.binary_path, "-b", "--factory-startup", "-noaudio", "-P", str(HERE / "worker.py"), "--", str(path)],
                              stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, timeout=timeout, env=env, **extra)
    answer = read_json(out)
    if answer is None:
        raise RuntimeError(tr("El segundo Blender no ha terminado (código %d)", "The second Blender did not finish (code %d)") % done.returncode)
    if not answer.get("ok"):
        raise RuntimeError(answer.get("error") or "worker")
    for leftover in (path, out, Path(str(path) + ".log")):
        try:
            leftover.unlink()
        except OSError:
            pass
    return answer


# --------------------------------------------------------------------------------------------------------------- units
def mm_per_unit(scene=None):
    """How many millimetres one unit of the scene is. A scene in metres whose parts measure tens of units is one modelled
    like an STL, with a unit per millimetre; the panel says which one it took and lets it be changed."""
    scene = scene or bpy.context.scene
    units = scene.unit_settings
    chosen = getattr(scene, "hoard_units", "AUTO")
    if chosen == "MM":
        return 1.0
    if chosen == "M":
        return (units.scale_length or 1.0) * 1000.0
    if units.system == "NONE":
        return 1.0
    if abs(units.scale_length - 1.0) > 1e-6:
        return units.scale_length * 1000.0
    longest = 0.0
    for i, obj in enumerate(scene.objects):
        if "hoard_mm" in obj:
            return float(obj["hoard_mm"])
        if obj.type == "MESH" and i < 3000 and not obj.hide_get():
            longest = max(longest, max(obj.dimensions))
    return 1.0 if longest >= 10.0 else 1000.0


def undo_step(text):
    if not bpy.app.background:
        try:
            bpy.ops.ed.undo_push(message=text)
        except RuntimeError:
            pass


def open_address(url):
    import webbrowser
    webbrowser.open(url if url.startswith("http") else _place["url"] + url)


def python_version():
    return "%d.%d" % sys.version_info[:2]

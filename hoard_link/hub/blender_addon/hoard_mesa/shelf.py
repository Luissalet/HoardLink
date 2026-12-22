"""The tray and the recent things of the family, their pictures and what changed: everything that comes from the Hub, and from
the apps themselves while the Hub is off."""

from __future__ import annotations

import threading
import time

import bpy

from . import core
from .core import S, tr

TYPES = "mesh,print,image,style,character,design"
KINDS = {"": ("Todo", "All"), "mesh": ("Piezas", "Parts"), "image": ("Imágenes", "Pictures"), "style": ("Colores", "Colours"),
         "character": ("Personajes", "Characters")}
MESHES = ("stl", "3mf", "glb", "gltf", "obj", "ply", "vox", "blend", "fbx")
PICTURES = ("png", "jpeg", "jpg", "webp")

_previews = None
_asked = set()
_stop = threading.Event()


# --------------------------------------------------------------------------------------------------------- what is usable
def usable(thing):
    """What of the thing Blender can take: ``mesh``, ``image``, ``style``, ``character`` or nothing."""
    base = str(thing.get("type") or "").split("/")[0]
    formats = thing.get("formats") or []
    if base in ("mesh", "print") or any(f.startswith("mesh/") for f in formats):
        return "mesh" if not formats or mesh_format(thing) or thing.get("path") else ""
    if base in ("style", "character"):
        return base
    if base == "image" or any(f.split("/")[-1] in PICTURES and f.startswith("image/") for f in formats):
        return "image"
    return ""


def mesh_format(thing):
    """The first format of the thing that can be read: the app lists its original first."""
    own = str(thing.get("type") or "")
    for f in list(thing.get("formats") or []) + ([own] if "/" in own else []):
        base, _, form = f.partition("/")
        if base in ("mesh", "print") and form in MESHES:
            return f
    return ""


def _light(row):
    kept = {k: row.get(k) for k in ("uri", "app", "app_name", "kind", "type", "title", "summary", "updated", "revision", "formats") if row.get(k) not in (None, "")}
    return {**kept, "app_name": core.short(row.get("app_name") or row.get("app"))}


# --------------------------------------------------------------------------------------------------------------- the list
def limit():
    """How many are shown: six pictures or twelve lines at a time."""
    return S.pages * (12 if getattr(bpy.context.window_manager, "mesa_list", False) else 6)


def ask_things():
    core.do(_things, S.query, S.kind, max(60, limit()), key="things", text="")


def _things(query, kind, most):
    wanted = {"": TYPES, "mesh": "mesh,print", "image": "image,design"}.get(kind, kind)
    cache = core.data_dir() / "things.json"
    try:
        status, got = core.hub("GET", "/api/things" + core.q(type=wanted, q=query, limit=most), timeout=12)
        if status != 200 or not isinstance(got.get("things"), list):
            raise RuntimeError(got.get("error") or "HTTP %s" % status)
        rows, direct = [_light(r) for r in got["things"]], False
        if not query and not kind:
            core.write_json(cache, {"things": rows[:200], "apps": S.apps})
    except core.Away:
        rows, direct = _from_apps(query, wanted), True
        if not rows:
            saved = (core.read_json(cache, {}) or {}).get("things") or []
            words = query.lower().split()
            rows = [r for r in saved if (not kind or usable(r) == kind) and all(w in str(r.get("title")).lower() for w in words)]
    rows = [r for r in rows if usable(r)]
    core.later(_set_things, rows, direct)


def _from_apps(query, wanted):
    """The recent things of each running app, without the Hub."""
    rows, lock = [], threading.Lock()

    def one(app_id):
        try:
            status, got = core.app(app_id, "GET", "/api/family/things" + core.q(q=query, limit=60), timeout=3)
        except core.Away:
            return
        if status == 200 and isinstance(got.get("things"), list):
            with lock:
                rows.extend({**_light(r), "app": app_id, "app_name": core.short(S.apps[app_id].get("name") or app_id)} for r in got["things"]
                            if str(r.get("type") or "").split("/")[0] in wanted.split(","))
    threads = [threading.Thread(target=one, args=(a,), daemon=True) for a in S.apps]
    for t in threads:
        t.start()
    for t in threads:
        t.join(4)
    return sorted(rows, key=lambda r: str(r.get("updated") or ""), reverse=True)


def _set_things(rows, direct):
    S.things, S.direct = rows, direct
    for r in rows:
        if r.get("uri") in S.pieces and r.get("revision"):
            S.known[r["uri"]] = {"revision": r["revision"], "title": r.get("title")}
    ask_pictures()


def thing_of(key):
    for row in S.tray + S.things:
        if key in (row.get("uri"), "tray:" + str(row.get("id"))):
            return row
    piece = S.pieces.get(key)
    return dict(piece) if piece else None


def key_of(thing):
    return thing.get("uri") or "tray:" + str(thing.get("id"))


# ------------------------------------------------------------------------------------------------------------- pictures
def picture_key(thing):
    return core.digest(key_of(thing), thing.get("revision") or thing.get("added") or "")


def icon(thing):
    """The picture of a thing as an icon number, or 0 while there is none."""
    key = picture_key(thing)
    if _previews is None or key not in _previews:
        return 0
    return _previews[key].icon_id


def ask_pictures():
    shown = [t for t in S.tray if usable(t)] + S.things[:limit()]
    for thing in shown:
        key = picture_key(thing)
        if _previews is None or key in _previews or key in _asked:
            continue
        _asked.add(key)
        core.do(_picture, dict(thing), key)


def _picture(thing, key):
    folder = core.data_dir() / "thumbs"
    found = next((p for p in folder.glob(key + ".*")), None) if folder.is_dir() else None
    if found is None:
        folder.mkdir(parents=True, exist_ok=True)
        got = None
        try:
            if thing.get("uri"):
                quoted = core.q(uri=thing["uri"])
                try:
                    status, got = core.hub("GET", "/api/things/thumb" + quoted, timeout=40, raw=True)
                except core.Away:
                    status, view = core.app(core.owner(thing["uri"]), "GET", "/api/family/things/preview" + quoted, timeout=20)
                    src = _first_picture(view)
                    status, got = core.app(core.owner(thing["uri"]), "GET", src, timeout=20, raw=True) if src else (404, None)
            elif str(thing.get("type") or "").startswith("image/"):
                status, got = core.hub("GET", "/api/tray/file/%s" % thing["id"], timeout=20, raw=True)
            else:
                status = 404
        except core.Away:
            _asked.discard(key)
            return
        body, kind = got if status == 200 and isinstance(got, tuple) else (b"", "")
        ending = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}.get(kind)
        if not ending:                                           # a drawing, or nothing: the piece draws itself when it comes
            return
        found = folder / ("%s.%s" % (key, ending))
        found.write_bytes(body)
    core.later(_load_picture, key, str(found))


def _first_picture(view):
    for block in (view or {}).get("blocks") or []:
        src = block.get("src") if block.get("as") == "image" else block.get("image") if isinstance(block.get("image"), str) else block.get("poster")
        if not src and block.get("as") == "gallery" and block.get("images"):
            src = block["images"][0].get("src")
        if src:
            return src
    return ""


def _load_picture(key, path):
    if _previews is not None and key not in _previews:
        _previews.load(key, path, "IMAGE")


def keep_picture(thing, path):
    """The picture a piece drew of itself while it came, for the ones whose app has none."""
    key = picture_key(thing)
    folder = core.data_dir() / "thumbs"
    if any(folder.glob(key + ".*")) if folder.is_dir() else False:
        return
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / (key + ".png")
    try:
        target.write_bytes(open(path, "rb").read())
    except OSError:
        return
    core.later(_load_picture, key, str(target))


# ----------------------------------------------------------------------------------------------------------- the pulse
_mine = {}


def note_scene():
    """What the Hub is told about this window; made in the window's thread, sent by the other."""
    from . import branch, pieces
    core.remember_link()
    active = bpy.context.view_layer.objects.active if bpy.context.view_layer else None
    _mine.update(session=core.SESSION, pid=__import__("os").getpid(), blender=bpy.app.version_string, addon=core.VERSION,
                 file=bpy.data.filepath, scene=bpy.context.scene.name, objects=len(bpy.context.scene.objects),
                 active=active.name if active else None, selected=[o.name for o in bpy.context.selected_objects][:50],
                 pieces=[{"uri": u, "revision": p["revision"], "title": p["title"], "edited": p["edited"]} for u, p in pieces.found().items()],
                 branches=branch.summary(), background=bpy.app.background)


def pulse_loop():
    """One long question to the Hub at a time: it answers when something is for this window or when time runs out."""
    wait, quick = 0, 0
    while not _stop.is_set():
        if not _mine:
            _stop.wait(0.3)
            continue
        body = {**_mine, "seen": {"tray": S.tray_rev, "things": S.heard}, "wait": wait}
        try:
            status, got = core.hub("POST", "/api/blender/pulse", body, timeout=wait + 15)
        except core.Away:
            core.later(_offline)
            wait, quick = 0, min(quick + 1, 6)
            _stop.wait((1, 2, 3, 5, 8, 12, 15)[quick])
            continue
        if status == 404:                                        # an older Hub: the tray and the list still work, asked now and then
            try:
                _s, tray = core.hub("GET", "/api/tray" + core.q(rev=S.tray_rev), timeout=10)
                got = {"ok": True, "tray": None if tray.get("same") else tray, "things_version": str(int(time.time() // 30))}
            except core.Away:
                got = {"ok": True}
            core.later(_heard, got)
            _stop.wait(4)
            continue
        if status != 200 or not got.get("ok"):
            core.later(_refused, str(got.get("error") or status))
            _stop.wait(15)
            continue
        quick = 0
        core.later(_heard, got)
        wait = 20
        if got.get("commands"):
            _stop.wait(0.05)


def _offline():
    if S.online is not False:
        S.online = False
        if not S.things:
            ask_things()
        core.redraw()


def _refused(error):
    S.online = False
    core.say(tr("El Hub no acepta a este Blender: %s", "The Hub does not accept this Blender: %s") % error, "bad")


def _heard(got):
    from . import remote, send
    first = S.online is not True
    S.online, S.latest = True, str(got.get("latest") or S.latest)
    if got.get("lang") in ("es", "en"):
        S.lang = got["lang"]
    if isinstance(got.get("apps"), list):
        S.apps = {a["id"]: a for a in got["apps"] if a.get("id") and a.get("url")}
    tray = got.get("tray")
    if isinstance(tray, dict) and isinstance(tray.get("items"), list):
        S.tray, S.tray_rev = [{**t, "app_name": core.short(t.get("app_name") or t.get("app"))} for t in tray["items"]], str(tray.get("rev") or "")
        ask_pictures()
    for uri, row in (got.get("revisions") or {}).items():
        S.known[uri] = row
    version = str(got.get("things_version") or "")
    if first or version != S.heard:
        S.heard = version
        ask_things()
    if first:
        send.ask_routes()
        send.flush_outbox()
    for command in got.get("commands") or []:
        remote.obey(command)
    core.redraw()


def begin():
    global _previews
    import bpy.utils.previews
    _previews = bpy.utils.previews.new()
    saved = core.read_json(core.data_dir() / "things.json", {}) or {}
    S.things = [r for r in saved.get("things") or [] if usable(r)]
    S.apps = saved.get("apps") or {}
    _stop.clear()
    core.every(1.0, note_scene)
    core.later(ask_pictures)
    threading.Thread(target=pulse_loop, name="mesa-pulse", daemon=True).start()


def finish():
    global _previews
    _stop.set()
    _mine.clear()
    _asked.clear()
    if _previews is not None:
        import bpy.utils.previews
        bpy.utils.previews.remove(_previews)
        _previews = None

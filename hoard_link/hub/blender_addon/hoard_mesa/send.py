"""Taking what is chosen to another app of the family, or back to the one it came from."""

from __future__ import annotations

import json
import time
import uuid
from pathlib import Path

import bpy
from mathutils import Matrix, Vector

from . import core, pieces, shelf
from .core import S, tr

STARTS = ("mesh/stl", "mesh/3mf", "mesh/glb", "mesh/obj")


# ------------------------------------------------------------------------------------------------------------ the ways
def ask_routes():
    core.do(_routes, key="routes", text="")


def _routes():
    """What the family can do with a mesh, whatever the file: one row per receiver, with the way for each format."""
    rows = {}
    for start in STARTS:
        try:
            status, got = core.hub("GET", "/api/materials/routes" + core.q(**{"from": start}), timeout=15)
        except core.Away:
            return
        for r in got.get("routes") or [] if status == 200 else []:
            last = r["steps"][-1]
            if any(s["app"] == "blender" for s in r["steps"]):   # it is already here
                continue
            key = (r["app"], last["tool"], r["to_type"])
            row = rows.setdefault(key, {"app": r["app"], "app_name": core.short(r["app_name"]), "to_label": r["to_label"], "does": r["does"], "steps": len(r["steps"]),
                                        "time": r["time"], "needs": r["needs"], "asks": r.get("asks") or [], "score": 0, "ways": {}, "to_type": r["to_type"]})
            row["ways"][start.split("/")[1]] = r["id"]
            row["steps"], row["score"] = min(row["steps"], len(r["steps"])), max(row["score"], r.get("score") or 0)
    found = sorted(rows.values(), key=lambda r: (r["steps"], -r["score"]))
    core.later(_set_routes, found)


def _set_routes(rows):
    S.routes, S.routes_at = rows, time.monotonic()


def name_of(route):
    return tr("%s en %s", "%s in %s") % (core.of(route["to_label"]), route["app_name"])


# --------------------------------------------------------------------------------------------------------- what is taken
def chosen(collection=""):
    if collection:
        found = bpy.data.collections.get(collection)
        return [o for o in found.all_objects if o.type in ("MESH", "CURVE", "SURFACE", "META", "FONT")] if found else []
    return [o for o in bpy.context.selected_objects if o.type in ("MESH", "CURVE", "SURFACE", "META", "FONT")]


def _title(objects):
    if len(objects) == 1:
        return objects[0].get("hoard_title") or objects[0].name
    homes = {c.name for o in objects for c in o.users_collection}
    names = {o.get("hoard_title") for o in objects}
    if len(names) == 1 and None not in names:
        return names.pop()
    if len(homes) == 1 and bpy.context.scene.collection.name not in homes:
        return homes.pop()
    active = bpy.context.view_layer.objects.active
    return active.name if active in objects else objects[0].name


def coloured(objects):
    """``texture``, ``colour`` or nothing: what a file has to be able to carry."""
    many = set()
    for o in objects:
        for slot in o.material_slots:
            m = slot.material
            if m is None:
                continue
            if m.node_tree and any(n.type == "TEX_IMAGE" and n.image for n in m.node_tree.nodes):
                return "texture"
            many.add(m.name)
    return "colour" if many else ""


def best_format(ways, objects):
    order = {"texture": ("glb", "obj", "3mf", "stl"), "colour": ("3mf", "glb", "obj", "stl"), "": ("stl", "3mf", "obj", "glb")}[coloured(objects)]
    return next((f for f in order if f in ways), next(iter(ways), ""))


def pack(objects):
    """The chosen objects as a .blend beside: quick, and it holds their modifiers and materials."""
    for o in objects:
        if o.mode == "EDIT":
            o.update_from_editmode()
    bpy.context.view_layer.update()
    folder = core.data_dir() / "out" / uuid.uuid4().hex[:12]
    folder.mkdir(parents=True, exist_ok=True)
    blend = folder / "scene.blend"
    bpy.data.libraries.write(str(blend), set(objects), path_remap="ABSOLUTE", fake_user=True, compress=False)
    return folder, str(blend)


def export(objects, form, title, frame=None):
    """What the background needs to write the file, taken now that the scene is at hand."""
    folder, blend = pack(objects)
    safe = "".join(c if c.isalnum() or c in " -_." else " " for c in title).strip()[:80] or "pieza"
    return {"op": "export", "blend": blend, "objects": [o.name for o in objects], "mm": core.mm_per_unit(), "format": form, "title": title,
            "path": str(folder / (safe + "." + form)), "picture": str(folder / "after.png"), "frame": [list(r) for r in frame] if frame is not None else None}, folder


def take(route, objects=None, answers=None):
    """Send the chosen pieces along one of the ways."""
    objects = objects or chosen()
    if not objects:
        core.say(tr("Elige una pieza", "Choose a part"), "bad")
        return False
    form, title = best_format(route["ways"], objects), _title(objects)
    job, folder = export(objects, form, title)
    row = {"title": title, "app": route["app_name"], "state": "running", "open": "", "error": "", "at": time.time(), "id": uuid.uuid4().hex}
    S.sent.insert(0, row)
    del S.sent[6:]
    origin = _origin(objects)
    body = {"title": title, "route": route["ways"][form], "args": answers or {}, "lang": core.lang(), **({"origin": origin} if origin else {})}
    core.do(_take, job, folder, body, row, route, key="send:" + row["id"], text=tr("Llevando %s a %s", "Taking %s to %s") % (title, row["app"]))
    return row


def _origin(objects):
    uris = {(o.get("hoard_uri"), o.get("hoard_revision")) for o in objects}
    if len(uris) == 1:
        uri, revision = uris.pop()
        if uri:
            return {"uri": uri, "revision": revision or "", "title": objects[0].get("hoard_title") or ""}
    return None


def _take(job, folder, body, row, route):
    core.second_blender(job, folder)
    try:
        _follow({**body, "path": job["path"]}, row)
    except core.Away:
        _keep_for_later({"body": {**body, "path": job["path"]}, "row": {k: row[k] for k in ("title", "app", "id")}})
        core.later(_mark, row, "waiting", "", tr("Sale en cuanto vuelva el Hub", "It leaves as soon as the Hub is back"))


def _follow(body, row):
    status, got = core.hub("POST", "/api/materials/convert", body, timeout=60)
    if status != 200 or not got.get("ok") or not got.get("id"):
        raise_ = got.get("error") or (tr("falta un dato: %s", "one detail is missing: %s") % ", ".join(core.of(a["label"]) for a in got.get("asks") or [])) or status
        core.later(_mark, row, "failed", "", str(raise_))
        return None
    until = time.monotonic() + 3 * 3600
    pause = 0.4
    while got["state"] in ("running", "waiting", "pending") and time.monotonic() < until:
        time.sleep(pause)
        pause = min(pause * 1.4, 5.0)
        status, got = core.hub("GET", "/api/materials/convert" + core.q(id=got["id"]), timeout=30)
        if status != 200:
            break
    result = got.get("result") or {}
    if got.get("state") == "done":
        core.later(_mark, row, "done", str(result.get("open") or ""), "")
    else:
        core.later(_mark, row, "failed", "", str(got.get("error") or got.get("state")))
    return got


def _mark(row, state, open_, error):
    row.update(state=state, open=open_, error=error)
    if state == "done":
        core.say(tr("%s, en %s", "%s, in %s") % (row["title"], row["app"]), "ok", open_=open_)
    elif state == "failed":
        core.say(tr("%s no ha llegado a %s: %s", "%s did not reach %s: %s") % (row["title"], row["app"], error), "bad")
    else:
        core.say(error)


# ------------------------------------------------------------------------------------------------ while the Hub is off
def _outbox():
    return core.data_dir() / "outbox.json"


def _keep_for_later(entry):
    rows = core.read_json(_outbox(), []) or []
    core.write_json(_outbox(), rows + [entry])
    core.later(_count, len(rows) + 1)


def _count(n):
    S.outbox = n


def flush_outbox():
    rows = core.read_json(_outbox(), []) or []
    if rows:
        core.do(_flush, rows, key="outbox", text=tr("Llevando lo que esperaba", "Taking what was waiting"))


def _flush(rows):
    """One at a time; each leaves the list when its app has answered, so what is not sent is still there next time."""
    for n, entry in enumerate(rows):
        row = next((r for r in S.sent if r.get("id") == entry["row"]["id"]), None) or {**entry["row"], "open": "", "error": "", "at": time.time()}
        row["state"] = "running"
        if Path(entry["body"]["path"]).is_file():
            try:
                if entry.get("to"):
                    status, got = core.hub("POST", entry["to"], entry["body"], timeout=200)
                    if status == 200 and got.get("ok"):
                        core.later(_returned, got, row, entry.get("names") or {})
                    else:
                        core.later(_mark, row, "failed", "", str(got.get("error") or status))
                else:
                    _follow(entry["body"], row)
            except core.Away:
                row["state"] = "waiting"
                return
        else:
            core.later(_mark, row, "failed", "", tr("el archivo que esperaba ya no está", "the file that was waiting is gone"))
        core.write_json(_outbox(), rows[n + 1:])
        core.later(_count, len(rows) - n - 1)


# ------------------------------------------------------------------------------------------------------- the way back
def frame_of(objects):
    """From the scene to the file the piece came in: the turn and the size given to it here count, the place does not."""
    first = objects[0]
    anchor, unit = first.get("hoard_anchor"), float(first.get("hoard_mm") or core.mm_per_unit())
    if anchor is None:
        return None
    still = Matrix.Translation(-first.matrix_world.translation)
    if pieces.turn_of(first) is None:                            # turned over the bed only: as it lies in its file
        still = first.matrix_world.to_3x3().to_4x4().inverted() @ still
    return Matrix.Translation(Vector(anchor) / unit) @ still


def give_back(uri, as_proposal=False):
    """The piece as it is here to the app it came from: a new revision there, or a proposal when it has changed there too."""
    found = S.pieces.get(uri) or pieces.found().get(uri)
    objects = [bpy.data.objects[n] for n in (found or {}).get("objects") or [] if n in bpy.data.objects and bpy.data.objects[n].type == "MESH"]
    if not objects:
        core.say(tr("Esa pieza ya no está en la escena", "That part is no longer in the scene"), "bad")
        return False
    title = found["title"]
    job, folder = export(objects, best_format({"stl": 1, "3mf": 1, "glb": 1}, objects), title, frame_of(objects))
    revision = found["revision"]
    row = {"title": title, "app": found["app_name"], "state": "running", "open": "", "error": "", "at": time.time(), "id": uuid.uuid4().hex, "uri": uri}
    S.sent.insert(0, row)
    del S.sent[6:]
    body = {"uri": uri, "revision": revision, "title": title, "proposal": bool(as_proposal), "lang": core.lang(), "session": core.SESSION, "file": bpy.data.filepath}
    core.do(_give_back, job, folder, body, row, {o.name: pieces.print_of(o) for o in objects}, key="back:" + uri, text=tr("Devolviendo %s a %s", "Returning %s to %s") % (title, row["app"]))
    return row


def _give_back(job, folder, body, row, names):
    facts = core.second_blender(job, folder)
    body = {**body, "path": job["path"], "after": {k: facts.get(k) for k in ("size_mm", "volume_mm3", "triangles")}, "picture": job["picture"]}
    try:
        status, got = core.hub("POST", "/api/blender/return", body, timeout=200)
    except core.Away:
        _keep_for_later({"body": body, "row": {k: row[k] for k in ("title", "app", "id", "uri")}, "names": names, "to": "/api/blender/return"})
        core.later(_mark, row, "waiting", "", tr("Vuelve en cuanto esté el Hub", "It goes back as soon as the Hub is on"))
        return
    if status != 200 or not got.get("ok"):
        core.later(_mark, row, "failed", "", str(got.get("error") or status))
        return
    core.later(_returned, got, row, names)


def _returned(got, row, names):
    row.update(state="done", open=str(got.get("open") or ""), how=got.get("how"), error="")
    for name, sent in names.items():
        obj = bpy.data.objects.get(name)
        if obj is None or obj.get("hoard_uri") != row.get("uri", obj.get("hoard_uri")):      # another scene since then
            continue
        if got.get("revision") and not got.get("changed_there"):  # changed there too: its new version is still to be seen here
            obj["hoard_revision"], obj["hoard_uri"] = got["revision"], got.get("uri") or obj["hoard_uri"]
            for home in obj.users_collection:
                if home.get("hoard_uri") == row.get("uri"):
                    home["hoard_uri"] = obj["hoard_uri"]
        if got.get("how") == "revision":
            pieces.returned(obj, sent)
    says = {"revision": tr("%s, versión nueva en %s", "%s, new version in %s"), "proposal": tr("%s, como propuesta en %s", "%s, as a proposal in %s"),
            "new": tr("%s, pieza nueva en %s", "%s, new part in %s"), "tray": tr("%s, en la bandeja: %s no recibe mallas", "%s, in the tray: %s takes no meshes")}
    core.say(says.get(got.get("how"), "%s, %s") % (row["title"], row["app"]), open_=row["open"])


def to_tray(objects=None):
    """What is chosen into the tray, as a file any app can take."""
    objects = objects or chosen()
    if not objects:
        core.say(tr("Elige una pieza", "Choose a part"), "bad")
        return False
    title = _title(objects)
    job, folder = export(objects, best_format({"stl": 1, "3mf": 1, "glb": 1}, objects), title)
    return core.do(_to_tray, job, folder, title, key="tray", text=tr("Dejando %s en la bandeja", "Leaving %s in the tray") % title)


def _to_tray(job, folder, title):
    core.second_blender(job, folder)
    try:
        status, got = core.hub("POST", "/api/tray/add", {"items": [{"path": job["path"], "title": title, "type": "mesh/" + job["format"]}]}, timeout=30)
    except core.Away:
        core.later(core.say, tr("El Hub no responde: el archivo está en %s", "The Hub does not answer: the file is at %s") % job["path"], "bad")
        return
    if status != 200 or not got.get("ok"):
        raise RuntimeError(got.get("error") or status)
    item = next((t for t in got.get("items") or [] if t.get("id") in (got.get("added") or [])), None)
    if item:
        shelf.keep_picture(item, job["picture"])
    core.later(core.say, tr("%s, en la bandeja", "%s, in the tray") % title)


def as_json():
    return json.loads(json.dumps([{k: r.get(k) for k in ("title", "app", "state", "open", "error", "how")} for r in S.sent]))

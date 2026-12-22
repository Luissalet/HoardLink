"""Things of the family inside the scene: how they come in, how the scene remembers where each one is from, and how a newer
revision takes its place without losing where it was put or its modifiers."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from pathlib import Path

import bpy
import numpy as np
from mathutils import Matrix, Vector

from . import core, shelf, signs
from .core import S, tr

MARKS = ("hoard_uri", "hoard_revision", "hoard_title", "hoard_app", "hoard_part", "hoard_anchor", "hoard_mm", "hoard_print",
         "hoard_previous", "hoard_previous_revision", "hoard_type", "hoard_turn", "hoard_stack")
_changed = set()                       # names of pieces whose surface moved since it was last looked at
_edited = {}                           # name -> bool


# ------------------------------------------------------------------------------------------------- what the scene holds
def fingerprint(obj):
    """Changes when the surface or its colours do, not when the piece moves."""
    mesh = obj.data
    points = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
    mesh.vertices.foreach_get("co", points)
    loops = np.empty(len(mesh.loops), dtype=np.int32)
    mesh.loops.foreach_get("vertex_index", loops)
    said = hashlib.sha1(points.tobytes() + loops.tobytes())
    if mesh.polygons and len(mesh.materials) > 1:
        slots = np.empty(len(mesh.polygons), dtype=np.int32)
        mesh.polygons.foreach_get("material_index", slots)
        said.update(slots.tobytes())
    for slot in obj.material_slots:
        m = slot.material
        node = next((n for n in m.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None) if m and m.node_tree else None
        colour = node.inputs["Base Color"].default_value if node else m.diffuse_color if m else ()
        said.update(json.dumps([round(float(c), 3) for c in colour]).encode())
    return said.hexdigest()[:20]


def turn_of(obj):
    """How it was turned and resized since it came, or None when it only moved over the bed: walking around a piece is how it
    is laid out here, not a change of it."""
    now = obj.matrix_world.to_3x3()
    flat = now[2][0] ** 2 + now[2][1] ** 2 + now[0][2] ** 2 + now[1][2] ** 2 < 1e-8
    same = abs(now[2][2] - 1) < 1e-4 and abs(now.determinant() - 1) < 1e-4 and abs(now[0][0] - now[1][1]) < 1e-4 and abs(now[0][1] + now[1][0]) < 1e-4
    return None if flat and same else now.to_4x4()


def _turned(obj):
    now, then = turn_of(obj), obj.get("hoard_turn")
    if now is None:
        return False
    return then is None or any(abs(now[r][c] - then[r * 3 + c]) > 1e-4 for r in range(3) for c in range(3))


def _stack(obj):
    return json.dumps([[m.type, signs.settings(m)] for m in obj.modifiers], default=str, sort_keys=True) if len(obj.modifiers) else ""


def edited(obj):
    return bool(_edited.get(obj.name)) or _turned(obj) or (bool(len(obj.modifiers)) or "hoard_stack" in obj) and core.digest(_stack(obj)) != obj.get("hoard_stack", core.digest(""))


def print_of(obj):
    return [fingerprint(obj), core.digest(_stack(obj))]


def returned(obj, sent=None):
    """What was sent, now or a while ago (``print_of``), is what its app has: what changed since then is an edit."""
    now = print_of(obj)
    obj["hoard_print"], obj["hoard_stack"] = sent or now
    turn = turn_of(obj)
    if turn is not None:
        obj["hoard_turn"] = [float(turn[r][c]) for r in range(3) for c in range(3)]
    elif "hoard_turn" in obj:
        del obj["hoard_turn"]
    _edited[obj.name] = obj["hoard_print"] != now[0]


def look_at_changes():
    """One changed piece per turn, so a scene full of them is never read in one go."""
    if not _changed or bpy.context.mode != "OBJECT":
        return
    obj = bpy.data.objects.get(_changed.pop())
    if obj is not None and obj.type == "MESH" and "hoard_print" in obj:
        _edited[obj.name] = fingerprint(obj) != obj["hoard_print"]


def look_again():
    """After opening a file or undoing: everything may be another."""
    _edited.clear()
    _changed.update(o.name for o in bpy.data.objects if "hoard_print" in o)


@bpy.app.handlers.persistent
def _depsgraph(_scene, graph):
    for update in graph.updates:
        if update.is_updated_geometry and isinstance(update.id, bpy.types.Object) and "hoard_print" in update.id:
            _changed.add(update.id.name)


@bpy.app.handlers.persistent
def _loaded(*_args):
    look_again()


def found():
    """The things of the family in this scene, by their address."""
    out = {}
    for obj in bpy.context.scene.objects:
        if "hoard_uri" not in obj:
            continue
        uri = obj["hoard_uri"]
        row = out.setdefault(uri, {"uri": uri, "title": obj.get("hoard_title") or obj.name, "app_name": core.short(obj.get("hoard_app") or core.owner(uri)),
                                   "revision": obj.get("hoard_revision") or "", "objects": [], "edited": False, "previous": False, "type": obj.get("hoard_type") or "mesh"})
        row["objects"].append(obj.name)
        row["edited"] |= edited(obj)
        row["previous"] |= obj.get("hoard_previous", "") in bpy.data.meshes
    for uri, row in out.items():
        now = S.known.get(uri) or {}
        row["newer"] = now.get("revision") if now.get("revision") and row["revision"] and now["revision"] != row["revision"] else ""
        row["gone"] = bool(now.get("gone"))
    S.pieces = out
    return out


# ---------------------------------------------------------------------------------------------------------- getting it
def _view(uri):
    if not uri:
        return {}
    try:
        status, got = core.relayed(uri, "/api/things/preview" + core.q(uri=uri), "/api/family/things/preview" + core.q(uri=uri))
    except core.Away:
        return {}
    return got if status == 200 and isinstance(got, dict) else {}


def file_of(thing, kind):
    """The thing as a file of ``kind`` (``mesh/stl``) on this computer: ``(path, kind, revision)``."""
    if thing.get("path") and os.path.isfile(thing["path"]):
        return thing["path"], kind or str(thing.get("type")), str(thing.get("revision") or "")
    uri = thing.get("uri")
    if not uri:
        status, got = core.hub("GET", "/api/tray/file/%s" % thing["id"], timeout=120, raw=True)
        if status != 200:
            raise RuntimeError(tr("Ya no está en la bandeja", "It is no longer in the tray"))
        name, body = thing.get("title") or "pieza", got[0]
        return _keep(name, body), kind, ""
    query = core.q(uri=uri, type=kind)
    status, got = core.relayed(uri, "/api/things/material" + query, "/api/family/material" + query, timeout=300)
    if status != 200 or not got.get("ok"):
        raise RuntimeError(tr("%s no la ha podido sacar: %s", "%s could not hand it over: %s") % (thing.get("app_name") or core.owner(uri), got.get("error") or got.get("reason") or status))
    kind = got.get("type") or kind
    if got.get("path") and os.path.isfile(got["path"]):
        return got["path"], kind, str(got.get("revision") or "")
    if got.get("json") is not None or got.get("text") is not None:
        body = got["text"].encode("utf-8") if got.get("text") is not None else json.dumps(got["json"]).encode("utf-8")
        return _keep(got.get("name") or "material.json", body), kind, str(got.get("revision") or "")
    status, raw = core.relayed(uri, "/api/things/material" + query + "&raw=1", "/api/family/material" + query + "&raw=1", timeout=300, raw=True)
    if status != 200:
        raise RuntimeError(tr("El archivo no ha llegado", "The file did not arrive"))
    return _keep(got.get("name") or "material." + kind.split("/")[-1], raw[0]), kind, str(got.get("revision") or "")


def _keep(name, body):
    safe = re.sub(r'[<>:|?*/\\"\x00-\x1f]+', " ", name).strip()[-80:] or "material"
    folder = core.data_dir() / "files" / core.digest(name, len(body), hashlib.sha1(body).hexdigest())
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / safe
    target.write_bytes(body)
    return str(target)


def converted(thing):
    """The piece as a .blend in millimetres, made once per revision: ``(path, facts)``."""
    kind = shelf.mesh_format(thing) or str(thing.get("type") or "")
    if kind.split("/")[-1] not in shelf.MESHES and thing.get("path"):
        kind = "mesh/" + Path(thing["path"]).suffix.lstrip(".").lower()
    title = thing.get("title") or tr("Pieza", "Part")
    folder = core.data_dir() / "pieces" / core.digest(shelf.key_of(thing), thing.get("revision") or thing.get("added") or "", kind, 4)
    facts, blend = core.read_json(folder / "piece.json"), folder / "piece.blend"
    if facts and blend.is_file() and (thing.get("uri") or thing.get("added")):
        os.utime(folder)
        return str(blend), facts
    view = _view(thing.get("uri"))
    size = next((b.get("size_mm") for b in view.get("blocks") or [] if b.get("as") == "mesh" and b.get("size_mm")), None)
    path, kind, revision = file_of(thing, kind)
    form = kind.split("/")[-1]
    folder.mkdir(parents=True, exist_ok=True)
    facts = core.second_blender({"op": "import", "path": path, "format": form, "title": title, "size_mm": size,
                                 "blend": str(blend), "picture": str(folder / "piece.png")}, folder)
    facts.update(revision=revision or thing.get("revision") or view.get("revision") or "", kind=kind)
    core.write_json(folder / "piece.json", facts)
    shelf.keep_picture(thing, folder / "piece.png")
    tidy()
    return str(blend), facts


def tidy(keep_bytes=4 << 30):
    """The least used pieces leave the disk when together they pass 4 GB."""
    root = core.data_dir() / "pieces"
    rows = []
    for folder in root.iterdir() if root.is_dir() else []:
        rows.append((folder.stat().st_mtime, sum(f.stat().st_size for f in folder.glob("*") if f.is_file()), folder))
    total = sum(r[1] for r in rows)
    for _when, size, folder in sorted(rows)[:-1]:
        if total <= keep_bytes:
            break
        shutil.rmtree(folder, ignore_errors=True)
        total -= size


# ----------------------------------------------------------------------------------------------------------- bringing in
def bring(thing, at=None, onto="", then=None):
    """Bring a thing in. ``at`` is a place of the scene (the 3D cursor by default); ``onto`` an object that a picture or a
    set of colours goes on."""
    thing = dict(thing)
    kind = shelf.usable(thing)
    title = thing.get("title") or tr("Pieza", "Part")
    if not kind:
        core.say(tr("Blender no puede usar «%s»", "Blender cannot use «%s»") % title, "bad")
        return False
    work = {"mesh": _bring_mesh, "image": _bring_image, "style": _bring_style, "character": _bring_character}[kind]
    if at is None:
        at = tuple(bpy.context.scene.cursor.location)
    return core.do(work, thing, tuple(at), onto, then, key="bring:" + shelf.key_of(thing), text=tr("Trayendo %s", "Bringing %s") % title)


def _bring_mesh(thing, at, _onto, then):
    blend, facts = converted(thing)
    core.later(place, thing, blend, facts, at, then)


def _collection(title):
    made = bpy.data.collections.new(title)
    bpy.context.scene.collection.children.link(made)
    return made


def place(thing, blend, facts, at, then=None):
    """The converted piece into the scene, at its real size, standing on ``at``."""
    unit = core.mm_per_unit()
    with bpy.data.libraries.load(blend) as (there, here):
        here.objects = list(there.objects)
    objects = [o for o in here.objects if o is not None]
    title = thing.get("title") or objects[0].name
    home = _collection(title)
    anchor, grow, spot = Vector(facts["anchor"]), 1.0 / unit, Vector(at)
    if facts.get("rigged"):
        for o in objects:
            home.objects.link(o)
        for o in objects:
            if o.parent is None:
                o.matrix_world = Matrix.Translation(spot) @ Matrix.Diagonal((grow, grow, grow, 1)) @ Matrix.Translation(-anchor) @ o.matrix_world
    else:
        move = Matrix.Diagonal((grow, grow, grow, 1)) @ Matrix.Translation(-anchor)
        for o in objects:
            home.objects.link(o)
            o.data.transform(move)
            o.location = spot
    bpy.context.view_layer.update()
    for o in bpy.context.selected_objects:
        o.select_set(False)
    for o in objects:
        mark(o, thing, facts, unit)
        o.select_set(True)
    first = next((o for o in objects if o.type == "MESH"), objects[0])
    bpy.context.view_layer.objects.active = first
    home["hoard_uri"], home["hoard_title"] = thing.get("uri") or "", title
    core.undo_step(tr("Traer %s", "Bring %s") % title)
    show(objects)
    found()
    core.say(tr("%s, %s", "%s, %s") % (title, core.millimetres(facts["size_mm"])))
    if then:
        then(objects)
    return objects


def mark(obj, thing, facts, unit):
    uri = thing.get("uri")
    obj["hoard_mm"] = unit
    if not uri:
        return
    obj["hoard_uri"], obj["hoard_revision"] = uri, str(facts.get("revision") or thing.get("revision") or "")
    obj["hoard_title"], obj["hoard_app"] = thing.get("title") or obj.name, core.short(thing.get("app_name") or core.owner(uri))
    obj["hoard_type"], obj["hoard_anchor"] = str(thing.get("type") or "mesh").split("/")[0], [float(v) for v in facts["anchor"]]
    if obj.type == "MESH":
        obj["hoard_print"] = fingerprint(obj)
        _edited[obj.name] = False
        _changed.discard(obj.name)


def show(objects):
    """Turn the view to what has just come only when it would not be seen where it is."""
    from bpy_extras.view3d_utils import location_3d_to_region_2d
    if bpy.app.background:
        return
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            region = next((r for r in area.regions if r.type == "WINDOW"), None) if area.type == "VIEW_3D" else None
            if region is None:
                continue
            rv3d = area.spaces.active.region_3d
            corners = [o.matrix_world @ Vector(c) for o in objects for c in o.bound_box]
            seen = [location_3d_to_region_2d(region, rv3d, c) for c in corners]
            if all(s is not None for s in seen):
                wide = max(max(s.x for s in seen) - min(s.x for s in seen), max(s.y for s in seen) - min(s.y for s in seen))
                middle = sum(seen, Vector((0, 0))) / len(seen)
                if wide > 60 and wide < region.width * 1.6 and 0 < middle.x < region.width and 0 < middle.y < region.height:
                    continue
            try:
                with bpy.context.temp_override(window=window, area=area, region=region):
                    bpy.ops.view3d.view_selected(use_all_regions=False)
                    rv3d.view_distance *= 1.45                   # with some air around, and clear of the panel
            except RuntimeError:
                pass
            return


# ------------------------------------------------------------------------------------------- pictures, colours, characters
def _bring_image(thing, at, onto, then):
    kind = next((f for f in thing.get("formats") or [] if f.startswith("image/") and f.split("/")[-1] in shelf.PICTURES), "") or str(thing.get("type") or "")
    path, _kind, revision = file_of(thing, kind if kind.startswith("image/") else "image/png")
    core.later(_add_image, thing, path, revision, at, onto, then)


def _load_image(path, title):
    image = bpy.data.images.load(path, check_existing=True)
    image.name = title
    return image


def _add_image(thing, path, revision, at, onto, then=None):
    title = thing.get("title") or Path(path).stem
    image = _load_image(path, title)
    target = bpy.data.objects.get(onto) if onto else None
    if target is not None and target.type == "MESH":
        wear(target, image)
        core.undo_step(tr("Imagen en %s", "Picture on %s") % target.name)
        core.say(tr("%s, en %s", "%s, on %s") % (title, target.name))
        return
    made = reference(image, title, at)
    if thing.get("uri"):
        for key, value in (("hoard_uri", thing["uri"]), ("hoard_revision", revision or thing.get("revision") or ""), ("hoard_title", title),
                           ("hoard_app", thing.get("app_name") or ""), ("hoard_type", "image")):
            made[key] = value
    core.undo_step(tr("Traer %s", "Bring %s") % title)
    core.say(title)
    if then:
        then([made])


def reference(image, title, at, home=None, height=None, shift=0.0):
    """A picture as a reference: behind what is being modelled, facing the view, as tall as the chosen piece."""
    empty = bpy.data.objects.new(title, None)
    (home or bpy.context.scene.collection).objects.link(empty)
    empty.empty_display_type = "IMAGE"
    empty.data = image
    active = bpy.context.view_layer.objects.active
    if height is None:
        height = max(active.dimensions) if active and active.type == "MESH" and max(active.dimensions) > 0 else 200.0 / core.mm_per_unit()
    w, h = image.size[0] or 1, image.size[1] or 1
    empty.empty_display_size = height * max(w, h) / h
    empty.empty_image_offset = (-0.5, 0.0)
    empty.use_empty_image_alpha, empty.color[3] = True, 0.6
    empty.empty_image_depth = "BACK"
    turn = Matrix.Rotation(np.pi / 2, 4, "X")                    # standing, seen from the front
    for area in (bpy.context.screen.areas if bpy.context.screen else ()):
        if area.type == "VIEW_3D" and area.spaces.active.region_3d.view_perspective == "ORTHO":
            turn = area.spaces.active.region_3d.view_rotation.to_matrix().to_4x4()
            break
    empty.matrix_world = Matrix.Translation(Vector(at)) @ turn @ Matrix.Translation(Vector((shift, 0, 0)))
    for o in bpy.context.selected_objects:
        o.select_set(False)
    empty.select_set(True)
    bpy.context.view_layer.objects.active = empty
    return empty


def wear(obj, image):
    """The picture as the colour of an object, on the map it has or on one made by projection."""
    if not obj.data.uv_layers:
        before = {o: o.select_get() for o in bpy.context.view_layer.objects}
        for o in before:
            o.select_set(o == obj)
        bpy.context.view_layer.objects.active = obj
        bpy.ops.object.mode_set(mode="EDIT")
        bpy.ops.mesh.select_all(action="SELECT")
        bpy.ops.uv.smart_project()
        bpy.ops.object.mode_set(mode="OBJECT")
        for o, was in before.items():
            o.select_set(was)
    m = bpy.data.materials.new(image.name)
    if not m.use_nodes:
        m.use_nodes = True
    tree = m.node_tree
    node, shader = tree.nodes.new("ShaderNodeTexImage"), next(n for n in tree.nodes if n.type == "BSDF_PRINCIPLED")
    node.image, node.location = image, (shader.location.x - 320, shader.location.y)
    tree.links.new(node.outputs["Color"], shader.inputs["Base Color"])
    if obj.material_slots:
        obj.material_slots[obj.active_material_index].material = m
    else:
        obj.data.materials.append(m)


def colours_of(view, data):
    """``[(name, #rrggbb)]`` from a preview and, when it shows none, from the style itself."""
    for block in (view or {}).get("blocks") or []:
        if block.get("as") == "colors":
            rows = [(str(i.get("name") or i.get("value")), str(i.get("value") or "")) for i in block.get("items") or []]
            rows = [(n, v.lower()[:7]) for n, v in rows if re.fullmatch(r"#[0-9a-fA-F]{6}([0-9a-fA-F]{2})?", v)]
            if rows:
                return rows
    out = []

    def walk(node, name=""):
        if isinstance(node, dict):
            label = str(node.get("name") or node.get("label") or name)
            for k, v in node.items():
                walk(v, k if k not in ("value", "hex", "color", "colour") else label)
        elif isinstance(node, list):
            for v in node:
                walk(v, name)
        elif isinstance(node, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", node.strip()):
            if node.strip().lower() not in [v for _n, v in out]:
                out.append((name or node, node.strip().lower()))
    walk(data)
    return out[:64]


def linear(hex_):
    return [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in (int(hex_[i:i + 2], 16) / 255 for i in (1, 3, 5))]


def _bring_style(thing, _at, _onto, then):
    view, data = _view(thing.get("uri")), None
    rows = colours_of(view, None)
    if not rows:
        path, _kind, _rev = file_of(thing, next((f for f in thing.get("formats") or [] if f.startswith("style/json")), "style/json"))
        rows = colours_of(None, core.read_json(path))
    if not rows:
        raise RuntimeError(tr("«%s» no trae colores", "«%s» has no colours") % thing.get("title"))
    core.later(_add_style, thing, rows, then)


def _add_style(thing, rows, then=None):
    title = thing.get("title") or tr("Colores", "Colours")
    palette = bpy.data.palettes.get(title) or bpy.data.palettes.new(title)
    palette.colors.clear()
    names = []
    for name, value in rows:
        rgb = linear(value)
        # A palette keeps what the picker shows; the material what the light sees.
        palette.colors.new().color = [int(value[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        label = name if not name.startswith("#") else "%s %s" % (title, value)
        m = bpy.data.materials.get(label)
        if m is None or m.get("hoard_uri") != (thing.get("uri") or title):
            m = bpy.data.materials.new(label)
            m["hoard_uri"] = thing.get("uri") or title
        if not m.use_nodes:
            m.use_nodes = True
        m.diffuse_color = (*rgb, 1)
        node = next((n for n in m.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if node:
            node.inputs["Base Color"].default_value = (*rgb, 1)
            node.inputs["Roughness"].default_value = 0.6
        m.use_fake_user, m["hoard_colour"] = True, value
        names.append(m.name)
    palette["hoard_materials"], palette["hoard_uri"] = json.dumps(names), thing.get("uri") or ""
    tools = bpy.context.scene.tool_settings
    for paint in (tools.vertex_paint, tools.image_paint):
        if paint is not None and paint.palette is None:
            paint.palette = palette
    core.undo_step(tr("Traer %s", "Bring %s") % title)
    core.say(tr("%s, %d colores", "%s, %d colours") % (title, len(rows)))
    if then:
        then([])


def paint(material, objects):
    """The colour on the chosen faces, or on the whole piece outside edit mode."""
    done = 0
    for obj in objects:
        if obj.type != "MESH":
            continue
        slot = next((i for i, s in enumerate(obj.material_slots) if s.material == material), None)
        if obj.mode == "EDIT":
            import bmesh
            if slot is None:
                obj.data.materials.append(material)
                slot = len(obj.material_slots) - 1
            bm = bmesh.from_edit_mesh(obj.data)
            for face in bm.faces:
                if face.select:
                    face.material_index = slot
            bmesh.update_edit_mesh(obj.data)
        elif obj.material_slots and len(obj.material_slots) == 1:
            obj.material_slots[0].material = material
        elif not obj.material_slots:
            obj.data.materials.append(material)
        else:
            if slot is None:
                obj.data.materials.append(material)
                slot = len(obj.material_slots) - 1
            obj.data.polygons.foreach_set("material_index", np.full(len(obj.data.polygons), slot, dtype=np.int32))
            obj.data.update()
        done += 1
    return done


def _bring_character(thing, at, _onto, then):
    """Their pictures side by side as references and what is written about them in a text of the file."""
    view = _view(thing.get("uri"))
    pictures, words = [], []
    for block in view.get("blocks") or []:
        if block.get("as") == "image":
            pictures.append((block.get("src"), block.get("alt") or ""))
        elif block.get("as") == "gallery":
            pictures += [(i.get("src"), i.get("alt") or "") for i in block.get("images") or []]
        elif block.get("as") == "text":
            words.append(str(block.get("text") or ""))
        elif block.get("as") == "facts":
            words.append("\n".join("%s: %s" % (core.of(i.get("label")), i.get("value")) for i in block.get("items") or []))
    files = []
    for src, alt in pictures[:8]:
        if not src:
            continue
        try:
            status, got = core.hub("GET", src, timeout=30, raw=True) if S.online else core.app(core.owner(thing["uri"]), "GET", src, timeout=30, raw=True)
        except core.Away:
            continue
        if status == 200 and got[1] in ("image/png", "image/jpeg", "image/webp"):
            files.append((_keep("%s.%s" % (alt or thing.get("title") or "retrato", got[1].split("/")[1]), got[0]), alt))
    core.later(_add_character, thing, files, "\n\n".join(w for w in words if w), at, then)


def _add_character(thing, files, words, at, then=None):
    title, made = thing.get("title") or tr("Personaje", "Character"), []
    text = bpy.data.texts.get(title) or bpy.data.texts.new(title)
    text.from_string(words or str(thing.get("summary") or title))
    text["hoard_uri"] = thing.get("uri") or ""
    if files:
        home, shift = _collection(title), 0.0
        height = 1800.0 / core.mm_per_unit() if core.mm_per_unit() >= 1000 else 180.0 / core.mm_per_unit()
        for path, alt in files:
            image = _load_image(path, "%s %s" % (title, alt) if alt and alt != title else title)
            wide = height * (image.size[0] or 1) / (image.size[1] or 1)
            one = reference(image, image.name, at, home, height, shift + wide / 2 if made else 0.0)
            shift = (shift if made else 0.0) + (wide if made else wide / 2) + height * 0.05
            for key, value in (("hoard_uri", thing.get("uri") or ""), ("hoard_revision", str(thing.get("revision") or "")), ("hoard_title", title),
                               ("hoard_app", thing.get("app_name") or ""), ("hoard_type", "character")):
                one[key] = value
            made.append(one)
        show(made)
    core.undo_step(tr("Traer %s", "Bring %s") % title)
    core.say(tr("%s: %d imágenes y su ficha en Textos", "%s: %d pictures, and their page under Texts") % (title, len(made)))
    if then:
        then(made)


# ------------------------------------------------------------------------------------------------- a newer revision
def newer(uri):
    """Bring the revision of now and put it where the piece is."""
    row = S.pieces.get(uri)
    if not row:
        return False
    known = S.known.get(uri) or {}
    listed = next((t for t in S.things + S.tray if t.get("uri") == uri), {})
    thing = {**listed, "uri": uri, "title": known.get("title") or row["title"], "app_name": row["app_name"], "type": listed.get("type") or row["type"],
             "revision": known.get("revision") or listed.get("revision") or "", "formats": known.get("formats") or listed.get("formats") or []}
    return core.do(_newer, thing, key="swap:" + uri, text=tr("Trayendo la versión de ahora de %s", "Bringing the current version of %s") % row["title"])


def _newer(thing):
    if thing["type"] in ("image", "character"):
        path, _k, revision = file_of(thing, next((f for f in thing["formats"] if f.startswith("image/")), "image/png"))
        core.later(_swap_image, thing, path, revision)
        return
    if not thing["formats"]:
        thing["formats"] = ["mesh/glb", "mesh/stl"]
    blend, facts = converted(thing)
    core.later(swap, thing, blend, facts)


def _swap_image(thing, path, revision):
    for obj in bpy.context.scene.objects:
        if obj.get("hoard_uri") == thing["uri"] and obj.type == "EMPTY":
            obj.data = _load_image(path, thing["title"])
            obj["hoard_revision"] = revision or thing["revision"]
    core.undo_step(tr("Cambiar %s", "Change %s") % thing["title"])
    found()


def swap(thing, blend, facts):
    """Each part of the piece takes the surface of the new revision and keeps its place, its name, its modifiers, its
    groups and, when they were changed here, its materials. The surface it had stays in the file to go back to it."""
    uri = thing["uri"]
    with bpy.data.libraries.load(blend) as (there, here):
        here.objects = list(there.objects)
    fresh = {o.get("hoard_part") or str(i): o for i, o in enumerate(here.objects) if o is not None and o.type == "MESH"}
    mine = [o for o in bpy.context.scene.objects if o.get("hoard_uri") == uri and o.type == "MESH"]
    if not mine or not fresh:
        raise RuntimeError(tr("Ya no hay nada que cambiar", "There is nothing left to change"))
    if len(fresh) == 1 and len({o.get("hoard_part") for o in mine}) == 1:
        only = next(iter(fresh.values()))                        # one body before and one now: it is the same one
        fresh = {mine[0].get("hoard_part") or "1": only}
    revision, ready, kept = str(facts.get("revision") or thing.get("revision") or ""), {}, []
    renamed = set()
    for obj in mine:
        part = obj.get("hoard_part") or "1"
        new = fresh.get(part)
        if new is None:
            continue
        unit = float(obj.get("hoard_mm") or core.mm_per_unit())
        anchor = Vector(obj.get("hoard_anchor") or facts["anchor"])
        old = obj.data
        if (part, unit) not in ready:
            mesh = new.data.copy()
            mesh.transform(Matrix.Diagonal((1 / unit, 1 / unit, 1 / unit, 1)) @ Matrix.Translation(-anchor))
            ready[(part, unit)] = mesh
        mesh = ready[(part, unit)]
        own = [s.material for s in obj.material_slots]
        repainted = bool(own) and _edited.get(obj.name) and _colours_changed(obj)
        if obj.vertex_groups:
            if mesh.users:
                mesh = mesh.copy()
            _groups(old, mesh, len(obj.vertex_groups))
        if own and (repainted or not len(mesh.materials)):
            mesh.materials.clear()
            for m in own:
                mesh.materials.append(m)
        obj.data = mesh
        if old.name not in renamed:                              # several copies of a piece share one surface
            name = old.name
            old.name = "%s (%s)" % (name, tr("antes", "before"))
            mesh.name = name
            old.use_fake_user = True
            renamed.add(old.name)
        obj["hoard_previous"], obj["hoard_previous_revision"] = old.name, obj.get("hoard_revision") or ""
        obj["hoard_revision"], obj["hoard_print"] = revision, fingerprint(obj)
        _edited[obj.name] = False
        kept.append(obj)
    placed = {o.get("hoard_part") or "1" for o in mine}
    added = [o for part, o in fresh.items() if part not in placed]
    if added:                                                    # a body the piece did not have: beside the others
        first = mine[0]
        unit, home = float(first.get("hoard_mm") or core.mm_per_unit()), first.users_collection[0]
        for o in added:
            home.objects.link(o)
            o.data.transform(Matrix.Diagonal((1 / unit, 1 / unit, 1 / unit, 1)) @ Matrix.Translation(-Vector(first.get("hoard_anchor") or facts["anchor"])))
            o.matrix_world = first.matrix_world
            mark(o, thing, {**facts, "anchor": list(first.get("hoard_anchor") or facts["anchor"])}, unit)
    for o in here.objects:
        if o is not None and not o.users_collection:
            data = o.data
            bpy.data.objects.remove(o)
            if data is not None and data.users == 0 and isinstance(data, bpy.types.Mesh):
                bpy.data.meshes.remove(data)
    gone = sorted(o.name for o in mine if (o.get("hoard_part") or "1") not in fresh)
    for name in gone:
        bpy.data.objects[name]["hoard_revision"] = revision
    core.undo_step(tr("Cambiar %s", "Change %s") % thing["title"])
    found()
    more = (tr(". Ya no trae %s", ". It no longer has %s") % ", ".join(gone)) if gone else ""
    core.say(tr("%s, al día%s", "%s, up to date%s") % (thing["title"], more))
    return kept


def _colours_changed(obj):
    """Whether the materials of the piece are others than the ones it came with."""
    return any(s.material and "hoard_colour" in s.material for s in obj.material_slots)


def _groups(old, new, count):
    """The weights of the old surface on the new one: the same vertex when it is the same surface, else the nearest."""
    rows = [[(g.group, g.weight) for g in v.groups] for v in old.vertices]
    if not any(rows):
        return
    if len(old.vertices) == len(new.vertices):
        source = range(len(rows))
    else:
        from mathutils.kdtree import KDTree
        tree = KDTree(len(old.vertices))
        for i, v in enumerate(old.vertices):
            tree.insert(v.co, i)
        tree.balance()
        source = [tree.find(v.co)[1] for v in new.vertices]
    carrier = bpy.data.objects.new("hoard groups", new)          # weights are written through an object
    groups = [carrier.vertex_groups.new(name=str(i)) for i in range(count)]
    for i, j in enumerate(source):
        for g, w in rows[j]:
            if g < count:
                groups[g].add((i,), w, "REPLACE")
    bpy.data.objects.remove(carrier)


def go_back(uri):
    """The surface each part had before the last change."""
    done = 0
    for obj in bpy.context.scene.objects:
        old = bpy.data.meshes.get(obj.get("hoard_previous", "")) if obj.get("hoard_uri") == uri else None
        if old is None:
            continue
        now, revision = obj.data, obj.get("hoard_revision") or ""
        obj.data, name = old, now.name
        now.name = "%s (%s)" % (name, tr("antes", "before"))
        old.name = name
        now.use_fake_user, old.use_fake_user = True, False
        obj["hoard_previous"], obj["hoard_revision"], obj["hoard_previous_revision"] = now.name, obj.get("hoard_previous_revision") or "", revision
        obj["hoard_print"] = fingerprint(obj)
        done += 1
    if done:
        core.undo_step(tr("Volver a la anterior", "Go back to the previous one"))
        found()
    return done


def begin():
    bpy.app.handlers.depsgraph_update_post.append(_depsgraph)
    for handlers in (bpy.app.handlers.load_post, bpy.app.handlers.undo_post, bpy.app.handlers.redo_post):
        handlers.append(_loaded)
    core.every(0.4, look_at_changes)
    core.later(look_again)


def finish():
    for handlers, fn in ((bpy.app.handlers.depsgraph_update_post, _depsgraph), (bpy.app.handlers.load_post, _loaded),
                         (bpy.app.handlers.undo_post, _loaded), (bpy.app.handlers.redo_post, _loaded)):
        if fn in handlers:
            handlers.remove(fn)

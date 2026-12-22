"""The print check on the chosen pieces, and what it finds painted over them. The meshes are not touched: the paint is an
overlay of the view, and it goes stale when a piece changes."""

from __future__ import annotations

import time

import bpy
import numpy as np
from mathutils import Matrix, Vector

from . import check, core
from .core import tr

COLOURS = {"wall": (0.93, 0.24, 0.20, 0.72), "overhang": (0.95, 0.62, 0.14, 0.62), "hole": (0.25, 0.80, 0.95, 1.0), "loose": (0.72, 0.42, 0.95, 0.62)}
NAMES = {"wall": ("Pared fina", "Thin wall"), "overhang": ("Voladizo", "Overhang"), "hole": ("Agujero", "Hole"), "loose": ("Suelta", "Loose")}
IN_THREAD = 40_000                     # triangles that are checked here; more go to a second Blender
LIVE = 60_000                          # and up to how many it is repeated by itself when the piece changes
MAX_LABELS = 14


class Result:
    """The last check: the rows of the list and the paint."""

    def __init__(self):
        self.rows, self.facts, self.objects, self.places, self.state = [], None, [], {}, ""
        self.hidden, self.chosen, self.batches, self.stale, self.asked, self.moved, self.again = set(), -1, None, False, 0, 0.0, None


R = Result()
_handles = []


# ------------------------------------------------------------------------------------------------------- gathering
def triangles(objects):
    """The evaluated surface of the objects in millimetres, and which object and face each triangle is from."""
    unit, graph = core.mm_per_unit(), bpy.context.evaluated_depsgraph_get()
    points, faces, origin, base = [], [], [], 0
    for number, obj in enumerate(objects):
        if obj.mode == "EDIT":
            obj.update_from_editmode()
        seen = obj.evaluated_get(graph)
        mesh = seen.to_mesh()
        if mesh is None or not len(mesh.polygons):
            continue
        mesh.calc_loop_triangles()
        n = len(mesh.loop_triangles)
        co = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
        tri, polygon = np.empty(n * 3, dtype=np.int32), np.empty(n, dtype=np.int32)
        mesh.vertices.foreach_get("co", co)
        mesh.loop_triangles.foreach_get("vertices", tri)
        mesh.loop_triangles.foreach_get("polygon_index", polygon)
        world = np.array(obj.matrix_world, dtype=np.float64)
        points.append((co.reshape(-1, 3) @ world[:3, :3].T + world[:3, 3]) * unit)
        tri = tri.reshape(-1, 3)
        faces.append((tri[:, ::-1] if np.linalg.det(world[:3, :3]) < 0 else tri).astype(np.int64) + base)
        same = len(mesh.polygons) == len(getattr(obj.data, "polygons", ())) if obj.type == "MESH" else False
        origin.append(np.stack([np.full(n, number), polygon if same else np.full(n, -1)], axis=1))
        base += len(co) // 3
        seen.to_mesh_clear()
    if not faces:
        return None
    return np.concatenate(points), np.concatenate(faces), np.concatenate(origin), unit


def chosen():
    return [o for o in bpy.context.selected_objects if o.type in ("MESH", "CURVE", "SURFACE", "META", "FONT")]


def start(objects=None, options=None):
    """Check the objects (the chosen ones by default). The answer comes by itself."""
    objects = objects or chosen()
    if not objects:
        core.say(tr("Elige una pieza", "Choose a part"), "bad")
        return False
    if "check" in core.S.busy:                                   # one at a time: this one starts when that one ends
        R.again = [o.name for o in objects]
        return True
    got = triangles(objects)
    if got is None:
        core.say(tr("Lo elegido no tiene superficie", "What is chosen has no surface"), "bad")
        return False
    vertices, faces, origin, unit = got
    scene = bpy.context.scene
    options = options or {"wall_mm": scene.hoard_wall, "angle": scene.hoard_angle}
    R.asked += 1
    R.moved = 0.0
    names = [o.name for o in objects]
    places = {o.name: o.matrix_world.copy() for o in objects}
    core.do(_work, vertices, faces, origin, unit, options, names, places, R.asked, key="check", text=tr("Comprobando la impresión", "Checking the print"))
    return True


def _work(vertices, faces, origin, unit, options, names, places, turn):
    # The surface is welded first: a body split along its edges is not an open one.
    from . import meshio
    points, tri, kept = meshio.welded(vertices, faces, 1e-3)
    if not len(tri):
        raise RuntimeError(tr("La malla no tiene superficie", "The mesh has no surface"))
    if len(tri) <= IN_THREAD:
        result = check.run(points, tri, options)
    else:
        folder = core.data_dir() / "work"
        folder.mkdir(parents=True, exist_ok=True)
        source, arrays = folder / ("mesh-%d.npz" % time.time_ns()), folder / ("found-%d.npz" % time.time_ns())
        np.savez(source, vertices=points, faces=tri)
        try:
            answer = core.second_blender({"op": "check", "mesh": str(source), "arrays": str(arrays), "options": options}, folder)
            with np.load(arrays) as found:
                result = check.unpacked(answer, {k: found[k] for k in found.files})
        finally:
            for path in (source, arrays):
                path.unlink(missing_ok=True)
    core.later(_done, result, points, tri, origin[kept], unit, names, places, turn)


def _done(result, points, tri, origin, unit, names, places, turn):
    if turn != R.asked:                                          # a newer one is on its way
        return
    R.facts, R.objects, R.places, R.stale, R.batches, R.chosen = result, names, places, False, None, -1
    R.rows = []
    scale = 1.0 / unit
    for issue in result["issues"]:
        row = {k: v for k, v in issue.items() if k not in ("faces", "loop", "at", "paint")}
        row["at"] = Vector([float(c) * scale for c in issue["at"]])
        if "faces" in issue:
            ids = np.asarray(issue["faces"])
            row["triangles"] = (np.asarray(issue["paint"] if "paint" in issue else points[tri[ids]]) * scale).astype(np.float32)
            row["origin"] = origin[ids]
        else:
            row["line"] = (points[np.asarray(issue["loop"])] * scale).astype(np.float32)
        R.rows.append(row)
    R.state = ""
    show(True)
    core.redraw()


# ------------------------------------------------------------------------------------------------------ what it says
def label(row):
    kind = row["kind"]
    if kind == "wall":
        return core.number(row["value"], 2) + " mm"
    if kind == "overhang":
        return "%d°" % row["value"]
    if kind == "hole":
        return "Ø " + core.number(row["value"], 1) + " mm"
    return core.number(row["value"], 1) + " mm"


def words(row):
    """One line of the list: what it is, its measure, and the detail that decides whether it matters."""
    kind = row["kind"]
    if kind == "wall":
        return tr("Pared de %s mm", "Wall of %s mm") % core.number(row["value"], 2)
    if kind == "overhang":
        lift = core.number(row["lift_mm"], 0)
        return tr("Voladizo de %d°, a %s mm de la cama", "Overhang of %d°, %s mm above the bed") % (row["value"], lift)
    if kind == "hole":
        return tr("Agujero de %s mm", "Hole of %s mm") % core.number(row["value"], 1)
    size = core.millimetres(row["size_mm"])
    return tr("Suelta y en el aire, %s", "Loose and in the air, %s") % size if row["flying"] else tr("Suelta, %s", "Loose, %s") % size


def summary():
    """The check as an agent reads it."""
    if not R.facts:
        return None
    return {**{k: v for k, v in R.facts.items() if k != "issues"}, "objects": R.objects, "outdated": R.stale,
            "issues": [{k: v for k, v in row.items() if k not in ("triangles", "origin", "line", "at", "size")} | {"at": [round(c, 4) for c in row["at"]], "says": words(row)}
                       for row in R.rows]}


# ---------------------------------------------------------------------------------------------------------- the paint
def _shift():
    """The pieces moved without turning: the paint goes with them. None when they did something else."""
    shift = None
    for name, before in R.places.items():
        obj = bpy.data.objects.get(name)
        if obj is None:
            return None
        now = obj.matrix_world
        if any(abs(before[r][c] - now[r][c]) > 1e-5 for r in range(3) for c in range(3)):
            return None
        step = now.translation - before.translation
        if shift is not None and (step - shift).length > 1e-5:
            return None
        shift = step
    # Up or down changes what rests on the bed only when it is one of several: the check takes the lowest point as the bed.
    return shift


def _batches():
    import gpu
    from gpu_extras.batch import batch_for_shader
    flat, line = gpu.shader.from_builtin("UNIFORM_COLOR"), gpu.shader.from_builtin("POLYLINE_UNIFORM_COLOR")
    made = []
    for row in R.rows:
        if "triangles" in row:
            tri = row["triangles"]
            normal = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
            length = np.linalg.norm(normal, axis=1, keepdims=True)
            normal = np.divide(normal, length, out=np.zeros_like(normal), where=length > 0)
            size = float(np.abs(tri).max() - np.abs(tri).min()) or 1.0
            lifted = tri + normal[:, None, :] * size * 4e-4      # a hair above the skin, so both do not fight for the pixel
            made.append((row, flat, batch_for_shader(flat, "TRIS", {"pos": lifted.reshape(-1, 3)})))
        else:
            ring = np.concatenate([row["line"], row["line"][:1]])
            made.append((row, line, batch_for_shader(line, "LINE_STRIP", {"pos": ring})))
    return made


def _draw():
    if not R.rows or not _shown():
        return
    import gpu
    if R.batches is None:
        R.batches = _batches()
    shift = _shift()
    if shift is None:
        shift, R.stale = Vector((0, 0, 0)), True
    gpu.state.blend_set("ALPHA")
    gpu.state.depth_test_set("LESS_EQUAL")
    gpu.state.face_culling_set("NONE")
    with gpu.matrix.push_pop():
        gpu.matrix.multiply_matrix(Matrix.Translation(shift))
        for i, (row, shader, batch) in enumerate(R.batches):
            if row["kind"] in R.hidden:
                continue
            r, g, b, a = COLOURS[row["kind"]]
            if R.stale:
                a *= 0.3
            elif R.chosen >= 0:
                a = min(1.0, a * 1.25) if i == R.chosen else a * 0.35
            shader.bind()
            shader.uniform_float("color", (r, g, b, a))
            if "line" in row:
                gpu.state.depth_test_set("ALWAYS")
                shader.uniform_float("viewportSize", gpu.state.viewport_get()[2:])
                shader.uniform_float("lineWidth", 5.0 if i == R.chosen else 3.0)
                batch.draw(shader)
                gpu.state.depth_test_set("LESS_EQUAL")
            else:
                batch.draw(shader)
    gpu.state.blend_set("NONE")
    gpu.state.depth_test_set("NONE")


def _shown():
    return getattr(bpy.context.scene, "hoard_paint", True)


def _labels():
    if not R.rows or not _shown() or R.stale:
        return
    import blf
    from bpy_extras.view3d_utils import location_3d_to_region_2d
    region, rv3d = bpy.context.region, bpy.context.region_data
    if region is None or rv3d is None:
        return
    shift = _shift() or Vector((0, 0, 0))
    scale = bpy.context.preferences.system.ui_scale
    taken = []
    order = ([R.chosen] if R.chosen >= 0 else []) + [i for i in range(len(R.rows)) if i != R.chosen]
    shown = 0
    for i in order:
        row = R.rows[i]
        if row["kind"] in R.hidden or shown >= MAX_LABELS:
            continue
        spot = location_3d_to_region_2d(region, rv3d, row["at"] + shift)
        if spot is None or not (0 < spot.x < region.width and 0 < spot.y < region.height):
            continue
        if any(abs(spot.x - x) < 62 * scale and abs(spot.y - y) < 17 * scale for x, y in taken):
            continue
        taken.append((spot.x, spot.y))
        shown += 1
        text = label(row)
        blf.size(0, 12.5 * scale) if bpy.app.version >= (4, 0, 0) else blf.size(0, int(12.5 * scale), 72)
        blf.enable(0, blf.SHADOW)
        blf.shadow(0, 5, 0, 0, 0, 0.95)
        blf.position(0, spot.x + 6 * scale, spot.y + 4 * scale, 0)
        blf.color(0, 1, 1, 1, 1)
        blf.draw(0, text)
        blf.disable(0, blf.SHADOW)


def show(on):
    if on and not _handles and not bpy.app.background:
        space = bpy.types.SpaceView3D
        _handles.append(space.draw_handler_add(_draw, (), "WINDOW", "POST_VIEW"))
        _handles.append(space.draw_handler_add(_labels, (), "WINDOW", "POST_PIXEL"))
    elif not on:
        while _handles:
            bpy.types.SpaceView3D.draw_handler_remove(_handles.pop(), "WINDOW")


def clear():
    R.__init__()
    show(False)
    core.redraw()


# ------------------------------------------------------------------------------------------------------ keeping it true
@bpy.app.handlers.persistent
def _depsgraph(_scene, graph):
    if not R.objects:
        return
    for update in graph.updates:
        if isinstance(update.id, bpy.types.Object) and update.id.name in R.objects and (update.is_updated_geometry or (update.is_updated_transform and _shift() is None)):
            R.moved = time.monotonic()
            R.stale = True
            return


def _again():
    """The check repeats itself once the hand stops, for pieces small enough not to be felt."""
    if R.again and "check" not in core.S.busy:
        names, R.again = R.again, None
        start([o for o in (bpy.data.objects.get(n) for n in names) if o is not None])
        return
    if R.stale and R.moved and time.monotonic() - R.moved > 0.7 and "check" not in core.S.busy and R.facts and R.facts["triangles"] <= LIVE:
        objects = [o for o in (bpy.data.objects.get(n) for n in R.objects) if o is not None and o.name in bpy.context.view_layer.objects]
        R.moved = 0.0
        if objects:
            start(objects)


@bpy.app.handlers.persistent
def _loaded(*_args):
    clear()


# --------------------------------------------------------------------------------------------------------- acting on it
def look(index):
    """Choose one of the list: it stands out, the view goes to it and its faces are left selected."""
    row = R.rows[index]
    R.chosen = index
    core.redraw()
    shift = _shift() or Vector((0, 0, 0))
    points = row["triangles"].reshape(-1, 3) if "triangles" in row else row["line"]
    low, high = Vector(points.min(axis=0).tolist()) + shift, Vector(points.max(axis=0).tolist()) + shift
    for area in bpy.context.screen.areas if bpy.context.screen else ():
        if area.type == "VIEW_3D":
            rv3d = area.spaces.active.region_3d
            rv3d.view_location = (low + high) / 2
            whole = max((Vector(p) for p in [bpy.data.objects[n].dimensions for n in R.objects if n in bpy.data.objects]), key=lambda v: v.length, default=Vector((1, 1, 1))).length
            rv3d.view_distance = max((high - low).length * 2.6, whole * 0.35)
            break


def select_faces(index):
    """The faces of one finding, selected in edit mode. False when a modifier makes them others than the ones of the mesh."""
    row = R.rows[index]
    if "origin" not in row or (row["origin"][:, 1] < 0).any():
        return False
    if bpy.context.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")
    numbers = np.unique(row["origin"][:, 0])
    objects = [bpy.data.objects.get(R.objects[int(n)]) for n in numbers]
    if any(o is None or o.type != "MESH" for o in objects):
        return False
    for o in bpy.context.selected_objects:
        o.select_set(False)
    for n, obj in zip(numbers, objects):
        mesh = obj.data
        for collection in (mesh.vertices, mesh.edges):
            collection.foreach_set("select", np.zeros(len(collection), dtype=bool))
        flags = np.zeros(len(mesh.polygons), dtype=bool)
        flags[row["origin"][row["origin"][:, 0] == n][:, 1]] = True
        mesh.polygons.foreach_set("select", flags)
        obj.select_set(True)
    bpy.context.view_layer.objects.active = objects[0]
    bpy.context.tool_settings.mesh_select_mode = (False, False, True)
    bpy.ops.object.mode_set(mode="EDIT")
    return True


def close_holes():
    """Fill the open borders of the checked pieces."""
    import bmesh
    closed = 0
    for name in R.objects:
        obj = bpy.data.objects.get(name)
        if obj is None or obj.type != "MESH" or obj.mode != "OBJECT":
            continue
        bm = bmesh.new()
        bm.from_mesh(obj.data)
        bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=1e-3 / core.mm_per_unit())
        edges = [e for e in bm.edges if e.is_boundary]
        if edges:
            before = len(edges)
            made = bmesh.ops.holes_fill(bm, edges=edges, sides=0)["faces"]
            bmesh.ops.triangulate(bm, faces=[f for f in made if len(f.verts) > 4])
            bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
            closed += before - sum(1 for e in bm.edges if e.is_boundary)
            bm.to_mesh(obj.data)
            obj.data.update()
        bm.free()
    return closed


def remove_loose(limit=None):
    """Take out the loose bodies of the last check, all or the ones up to ``limit`` millimetres."""
    import bmesh
    doomed, taken = {}, 0
    for row in R.rows:
        if row["kind"] != "loose" or (limit is not None and row["value"] > limit) or (row["origin"][:, 1] < 0).any():
            continue
        taken += 1
        for n in np.unique(row["origin"][:, 0]):
            doomed.setdefault(int(n), set()).update(row["origin"][row["origin"][:, 0] == n][:, 1].tolist())
    for n, faces in doomed.items():
        obj = bpy.data.objects.get(R.objects[n])
        if obj is None or obj.type != "MESH" or obj.mode != "OBJECT":
            continue
        bm = bmesh.new()
        bm.from_mesh(obj.data)
        bm.faces.ensure_lookup_table()
        bmesh.ops.delete(bm, geom=[bm.faces[i] for i in faces if i < len(bm.faces)], context="FACES")
        bm.to_mesh(obj.data)
        bm.free()
        obj.data.update()
    return taken


def rest():
    """Put the checked or chosen pieces on the bed, all together."""
    objects = chosen() or [o for o in (bpy.data.objects.get(n) for n in R.objects) if o is not None]
    got = triangles(objects) if objects else None
    if got is None:
        return False
    low = float(got[0][got[1]].reshape(-1, 3)[:, 2].min()) / got[3]
    tops = [o for o in objects if o.parent not in objects]
    for o in tops:
        o.matrix_world = Matrix.Translation((0, 0, -low)) @ o.matrix_world
    return True


def begin():
    bpy.app.handlers.depsgraph_update_post.append(_depsgraph)
    bpy.app.handlers.load_pre.append(_loaded)
    core.every(0.3, _again)


def finish():
    show(False)
    if _depsgraph in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.remove(_depsgraph)
    if _loaded in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.remove(_loaded)

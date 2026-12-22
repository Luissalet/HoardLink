"""The slow half, in a second Blender without a window: ``blender -b --factory-startup -P worker.py -- job.json``.

``import``  any mesh file -> a .blend with the piece in millimetres (one unit, one millimetre), its picture and its facts
``export``  a .blend with the chosen objects -> STL, 3MF, GLB or OBJ at their real size, with a picture
``check``   triangles (.npz) -> the print check

The answer goes to ``<job>.out.json`` next to the job. The open Blender only reads finished files, so its window never waits."""

import json
import os
import sys
import time
import traceback

import bpy
import numpy as np
from mathutils import Matrix, Vector

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import check  # noqa: E402
import meshio  # noqa: E402


def _clean():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def _srgb(hex_):
    rgb = [int(hex_[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    return [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]


def _hex(linear):
    out = []
    for c in list(linear)[:3]:
        c = min(max(float(c), 0.0), 1.0)
        out.append(round((c * 12.92 if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055) * 255))
    return "#%02x%02x%02x" % tuple(out)


def material(name, hex_):
    m = bpy.data.materials.new(name)
    colour = (*_srgb(hex_), 1.0)
    m.diffuse_color = colour
    if not m.use_nodes:
        m.use_nodes = True
    node = next((n for n in m.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if node:
        node.inputs["Base Color"].default_value = colour
        node.inputs["Roughness"].default_value = 0.6
    return m


def _object(part, name):
    mesh = bpy.data.meshes.new(name)
    n = len(part.faces)
    mesh.vertices.add(len(part.vertices))
    mesh.vertices.foreach_set("co", part.vertices.ravel())
    mesh.loops.add(n * 3)
    mesh.loops.foreach_set("vertex_index", part.faces.ravel())
    mesh.polygons.add(n)
    mesh.polygons.foreach_set("loop_start", np.arange(0, n * 3, 3, dtype=np.int32))
    if bpy.app.version < (4, 0, 0):
        mesh.polygons.foreach_set("loop_total", np.full(n, 3, dtype=np.int32))
    for label, hex_ in part.colours:
        mesh.materials.append(material(label or hex_, hex_))
    if part.colours and part.face_colour is not None:
        mesh.polygons.foreach_set("material_index", part.face_colour)
    mesh.polygons.foreach_set("use_smooth", np.zeros(n, dtype=bool))     # a file of triangles is what it is: flat
    mesh.update(calc_edges=True)
    mesh.validate()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def _native(path, kind):
    """What Blender's own importer brings, as a list of the new objects, in millimetres with Z up."""
    before = set(bpy.data.objects)
    if kind in ("glb", "gltf"):
        bpy.ops.import_scene.gltf(filepath=path)
        scale = 1000.0
    elif kind == "obj":
        bpy.ops.wm.obj_import(filepath=path, forward_axis="Y", up_axis="Z")
        scale = 1.0
    elif kind == "ply":
        (bpy.ops.wm.ply_import if hasattr(bpy.types, "WM_OT_ply_import") else bpy.ops.import_mesh.ply)(filepath=path)
        scale = 1.0
    elif kind == "fbx":
        bpy.ops.import_scene.fbx(filepath=path)
        scale = 1000.0
    elif kind == "blend":
        with bpy.data.libraries.load(path) as (there, here):
            here.objects = there.objects
        for o in here.objects:
            if o and not o.users_scene:
                bpy.context.scene.collection.objects.link(o)
        scale = 1000.0
    else:
        raise ValueError("no reader for " + kind)
    return [o for o in bpy.data.objects if o not in before], scale


def _parts_of(objects):
    """Evaluated triangles with the colour of their materials, in the units of the scene."""
    graph, out = bpy.context.evaluated_depsgraph_get(), []
    for obj in objects:
        if obj.type not in ("MESH", "CURVE", "SURFACE", "META", "FONT"):
            continue
        seen = obj.evaluated_get(graph)
        mesh = seen.to_mesh()
        if mesh is None or not len(mesh.polygons):
            continue
        mesh.calc_loop_triangles()
        n = len(mesh.loop_triangles)
        faces, slots = np.empty(n * 3, dtype=np.int32), np.empty(n, dtype=np.int32)
        points = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
        mesh.loop_triangles.foreach_get("vertices", faces)
        mesh.loop_triangles.foreach_get("material_index", slots)
        mesh.vertices.foreach_get("co", points)
        world = np.array(obj.matrix_world, dtype=np.float64)
        points = points.reshape(-1, 3) @ world[:3, :3].T + world[:3, 3]
        faces = faces.reshape(-1, 3)
        if np.linalg.det(world[:3, :3]) < 0:
            faces = faces[:, ::-1]
        colours = [(s.material.name, _hex(_base(s.material))) if s.material else ("", "#cccccc") for s in obj.material_slots]
        out.append(meshio.Part(obj.name, points, faces, colours, np.clip(slots, 0, max(len(colours) - 1, 0)) if colours else None))
        seen.to_mesh_clear()
    return out


def _base(mat):
    if mat.use_nodes and mat.node_tree:
        node = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if node and not node.inputs["Base Color"].is_linked:
            return node.inputs["Base Color"].default_value
        if node:
            image = next((n.image for n in mat.node_tree.nodes if n.type == "TEX_IMAGE" and n.image and n.image.size[0]), None)
            if image is not None:
                tiny = image.copy()
                tiny.scale(1, 1)
                linear = [((c + 0.055) / 1.055) ** 2.4 if c > 0.04045 else c / 12.92 for c in tiny.pixels[:3]]
                bpy.data.images.remove(tiny)
                return linear
    return mat.diffuse_color


def bring(job):
    _clean()
    path, kind, title = job["path"], job["format"], job.get("title") or "Pieza"
    if kind in meshio.READERS:
        parts = meshio.READERS[kind](path)
        objects = [_object(p, p.name or (title if len(parts) == 1 else "%s %d" % (title, i + 1))) for i, p in enumerate(parts)]
        scale = 1.0
    else:
        objects, scale = _native(path, kind)
    bpy.context.view_layer.update()
    rigged = any(o.type == "ARMATURE" for o in objects) or any(o.animation_data or (o.type == "MESH" and o.data.shape_keys) for o in objects)
    real = [float(v) for v in job.get("size_mm") or []]
    solid = [o for o in objects if o.type == "MESH" and len(o.data.polygons)]
    if not solid:
        raise ValueError("the file has no surface")
    corners = np.concatenate([np.array([o.matrix_world @ Vector(c) for c in o.bound_box]) for o in solid])
    size = (corners.max(axis=0) - corners.min(axis=0)) * scale
    if len(real) == 3 and max(real) > 0 and size.max() > 0:
        # What the app says it measures decides the scale: some files come in metres, others in units of nothing.
        ratios = [r / s for r, s in zip(sorted(real), sorted(size.tolist())) if s > size.max() * 0.02 and r > 0]
        if ratios and max(ratios) / min(ratios) < 1.06:
            factor = float(np.median(ratios))
            if abs(factor - 1) > 0.02:
                scale *= factor
                size = size * factor
    grow = Matrix.Diagonal((scale, scale, scale, 1.0))
    if rigged:
        for o in objects:
            if o.parent is None:
                o.matrix_world = grow @ o.matrix_world
    else:
        for o in solid:
            world = o.matrix_world.copy()
            if o.data.users > 1:
                o.data = o.data.copy()
            o.parent = None
            o.data.transform(grow @ world)
            if world.determinant() < 0:
                o.data.flip_normals()
            o.matrix_world = Matrix.Identity(4)
        for o in objects:
            if o not in solid:
                bpy.data.objects.remove(o, do_unlink=True)
        objects = solid
        if len(solid) == 1:
            solid[0].name = solid[0].data.name = title
    bpy.context.view_layer.update()
    names = {}
    for o in objects:                                            # the key that finds each part again in the next revision
        base = o.name.rsplit(".", 1)[0] if o.name[-4:-3] == "." and o.name[-3:].isdigit() else o.name
        names[base] = names.get(base, 0) + 1
        o["hoard_part"] = "%s#%d" % (base, names[base]) if len(solid) > 1 else "1"
    parts = _parts_of(solid)
    facts = meshio.measures(parts)
    low = np.min([p.vertices.min(axis=0) for p in parts], axis=0)
    high = np.max([p.vertices.max(axis=0) for p in parts], axis=0)
    bpy.data.libraries.write(job["blend"], set(objects), fake_user=False, compress=True)
    if job.get("picture"):
        meshio.png(job["picture"], meshio.picture(parts))
    return {**facts, "anchor": [round(float((low[0] + high[0]) / 2), 4), round(float((low[1] + high[1]) / 2), 4), round(float(low[2]), 4)],
            "objects": [o.name for o in objects], "materials": sum(len(o.material_slots) for o in solid), "rigged": rigged, "scaled": round(scale, 6)}


def send(job):
    """The objects of ``job["blend"]`` in ``job["format"]``; ``mm`` is how many millimetres one unit of their scene is."""
    _clean()
    with bpy.data.libraries.load(job["blend"]) as (there, here):
        here.objects = [n for n in there.objects]
    wanted = [o for o in here.objects if o and o.name in job["objects"]]
    for o in here.objects:
        if o:
            bpy.context.scene.collection.objects.link(o)
    bpy.context.view_layer.update()
    graph = bpy.context.evaluated_depsgraph_get()
    mm, frame = float(job["mm"]), Matrix(job["frame"]) if job.get("frame") else Matrix.Identity(4)
    move = Matrix.Diagonal((mm, mm, mm, 1.0)) @ frame
    baked = []
    for o in wanted:
        if o.type not in ("MESH", "CURVE", "SURFACE", "META", "FONT"):
            continue
        mesh = bpy.data.meshes.new_from_object(o.evaluated_get(graph), preserve_all_data_layers=True, depsgraph=graph)
        if mesh is None or not len(mesh.polygons):
            continue
        whole = move @ o.matrix_world
        mesh.transform(whole)
        if whole.determinant() < 0:
            mesh.flip_normals()
        if not len(mesh.materials):
            for slot in o.material_slots:
                mesh.materials.append(slot.material)
        baked.append((o.name, bpy.data.objects.new(o.name, mesh)))
    if not baked:
        raise ValueError("nothing chosen has a surface")
    for o in list(bpy.data.objects):                             # the originals leave their names to what goes out
        if all(o != new for _n, new in baked):
            bpy.data.objects.remove(o, do_unlink=True)
    for name, o in baked:
        bpy.context.scene.collection.objects.link(o)
        o.name = o.data.name = name
    bpy.context.view_layer.update()
    parts = _parts_of([o for _n, o in baked])
    for (name, _o), part in zip(baked, parts):
        part.name = name
    kind, target = job["format"], job["path"]
    if kind == "stl":
        meshio.write_stl(target, parts)
    elif kind == "3mf":
        meshio.write_3mf(target, [p if any(n for n, _ in p.colours) else meshio.Part(p.name, p.vertices, p.faces) for p in parts], job.get("title") or "")
    elif kind == "obj":
        bpy.ops.wm.obj_export(filepath=target, forward_axis="Y", up_axis="Z", export_selected_objects=False)
    elif kind == "glb":
        for _name, o in baked:
            o.data.transform(Matrix.Diagonal((0.001, 0.001, 0.001, 1.0)))
        bpy.ops.export_scene.gltf(filepath=target, export_format="GLB", use_selection=False, export_animations=False)
    elif kind == "blend":
        for _name, o in baked:
            o.data.transform(Matrix.Diagonal((0.001, 0.001, 0.001, 1.0)))
        bpy.data.libraries.write(target, {o for _n, o in baked}, fake_user=True, compress=True)
    else:
        raise ValueError("no writer for " + kind)
    if job.get("picture"):
        meshio.png(job["picture"], meshio.picture(parts))
    return {**meshio.measures(parts), "bytes": os.path.getsize(target)}


def inspect(job):
    data = np.load(job["mesh"])
    result, arrays = check.packed(check.run(data["vertices"], data["faces"], job.get("options")))
    np.savez(job["arrays"], **arrays)
    return result


def main(path):
    with open(path, encoding="utf-8") as fh:
        job = json.load(fh)
    started = time.perf_counter()
    try:
        answer = {"ok": True, **{"import": bring, "export": send, "check": inspect}[job["op"]](job)}
    except Exception as exc:  # noqa: BLE001 - the open Blender tells the person
        answer = {"ok": False, "error": str(exc) or type(exc).__name__, "trace": traceback.format_exc()}
    answer["worked_s"] = round(time.perf_counter() - started, 2)
    with open(path + ".part", "w", encoding="utf-8") as fh:
        json.dump(answer, fh)
    os.replace(path + ".part", path + ".out.json")


if __name__ == "__main__":
    main(sys.argv[sys.argv.index("--") + 1])

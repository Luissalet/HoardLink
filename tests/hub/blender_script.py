"""What ``test_blender_program.py`` runs inside Blender. Not a test module: it needs bpy."""

import json
import sys
import time
import traceback
from pathlib import Path

import bpy
import numpy as np

root, tmp = (Path(p) for p in sys.argv[sys.argv.index("--") + 1:])
sys.path.insert(0, str(root))
import hoard_mesa  # noqa: E402

hoard_mesa.register()
from hoard_mesa import branch, check, core, meshio, pieces, printing, send  # noqa: E402

told = {}


def step(fn):
    try:
        fn()
        told[fn.__name__] = "ok"
    except Exception:  # noqa: BLE001
        told[fn.__name__] = traceback.format_exc()[-1500:]


def until(ready, seconds=120):
    """There is no window here to turn the timers: this does it."""
    end = time.time() + seconds
    while time.time() < end:
        core.drain()
        got = ready()
        if got:
            return got
        time.sleep(0.05)
    raise AssertionError("it did not come: %s %s" % (core.S.busy, core.S.note))


def near(a, b, by=0.02):
    assert np.allclose(a, b, atol=by), (list(a), list(b))


def box(size, at=(0, 0, 0), inside_out=False):
    v = (np.array([[x, y, z] for x in (0, 1) for y in (0, 1) for z in (0, 1)], float) - [0.5, 0.5, 0]) * size + at
    f = np.array([[0, 1, 3], [0, 3, 2], [4, 6, 7], [4, 7, 5], [0, 4, 5], [0, 5, 1], [2, 3, 7], [2, 7, 6], [0, 2, 6], [0, 6, 4], [1, 5, 7], [1, 7, 3]])
    return v, f[:, ::-1] if inside_out else f


def join(*shapes):
    vs, fs, n = [], [], 0
    for v, f in shapes:
        vs.append(v)
        fs.append(f + n)
        n += len(v)
    return np.concatenate(vs), np.concatenate(fs)


def bring(path, title, **more):
    thing = {"id": title, "path": str(path), "title": title, "type": "mesh/" + Path(path).suffix[1:], "added": time.time(), "app_name": "Vulcan", **more}
    out = []
    assert pieces.bring(thing, at=(0, 0, 0), then=out.append)
    return until(lambda: out)[0]


def check_known_shapes():
    def totals(shape):
        return check.run(*shape)["totals"]
    assert totals(box((20, 20, 20))) == {"wall": 0, "overhang": 0, "hole": 0, "loose": 0}
    thin = check.run(*box((40, 30, 0.5)))
    assert thin["totals"]["wall"] == 1 and abs(thin["issues"][0]["value"] - 0.5) < 0.01
    table = check.run(*join(box((4, 4, 20)), box((40, 40, 3), (0, 0, 19.9))))
    assert table["totals"] == {"wall": 0, "overhang": 1, "hole": 0, "loose": 0} and table["issues"][0]["value"] == 90
    v, f = box((20, 20, 20))
    opened = check.run(v, f[2:])
    assert opened["totals"]["hole"] == 1 and abs(opened["issues"][0]["length_mm"] - 80) < 0.1
    apart = check.run(*join(box((20, 20, 20)), box((4, 4, 4), (0, 0, 30))))
    assert apart["totals"]["loose"] == 1 and next(i for i in apart["issues"] if i["kind"] == "loose")["flying"] is True
    shell = check.run(*join(box((30, 30, 30)), box((29, 29, 29), (0, 0, 0.5), inside_out=True)))
    assert shell["totals"]["wall"] == 1 and shell["totals"]["loose"] == 0                      # a cavity is not a loose body


def formats_in_and_out():
    v, f = box((60, 40, 30))
    colours, which = [("Rojo", "#c0392b"), ("Azul", "#2c5fc0")], np.array([0] * 6 + [1] * 6)
    meshio.write_3mf(tmp / "dos.3mf", [meshio.Part("Base", v, f, colours, which), meshio.Part("Tapa & más", *box((60, 40, 6), (0, 0, 30)), [("Verde", "#2e9e55")], np.zeros(12, int))], "Dos")
    objects = bring(tmp / "dos.3mf", "Dos")
    unit = core.mm_per_unit()
    assert sorted(o.name for o in objects) == ["Base", "Tapa & más"]
    base = bpy.data.objects["Base"]
    near(np.array(base.dimensions) * unit, (60, 40, 30))
    assert [s.material.name for s in base.material_slots] == ["Rojo", "Azul"] and len(base.data.vertices) == 8
    for form in ("stl", "3mf", "glb", "obj", "blend"):
        job, folder = send.export(objects, form, "Dos")
        facts = core.second_blender(job, folder)
        near(facts["size_mm"], (60, 40, 36))
        back = bring(job["path"], "Vuelta " + form)
        size = np.array([o.matrix_world @ o.data.vertices[i].co for o in back for i in range(len(o.data.vertices))])
        near((size.max(axis=0) - size.min(axis=0)) * unit, (60, 40, 36), 0.05)
        if form != "stl":
            assert len({s.material.name.split(".")[0] for o in back for s in o.material_slots}) == 3, form


def scale_follows_the_scene():
    scene = bpy.context.scene
    scene.hoard_units = "MM"
    v, f = box((60, 40, 30))
    meshio.write_stl(tmp / "bloque.stl", [meshio.Part("b", v, f)])
    near(bring(tmp / "bloque.stl", "Milímetros")[0].dimensions, (60, 40, 30))
    scene.hoard_units = "AUTO"


def a_newer_revision_in_place():
    for o in list(bpy.data.objects):
        bpy.data.objects.remove(o)
    v, f = box((60, 40, 30))
    meshio.write_stl(tmp / "r1.stl", [meshio.Part("b", v, f)])
    uri = "hoard://vulcan/model/1"
    obj = bring(tmp / "r1.stl", "Bloque", uri=uri, revision="r1")[0]
    unit = core.mm_per_unit()
    obj.name, obj.location, obj.rotation_euler.z = "Mi bloque", (0.05, 0.02, 0), 0.5
    obj.modifiers.new("Canto", "BEVEL").width = 0.5 / unit
    group = obj.vertex_groups.new(name="Pie")
    group.add([i.index for i in obj.data.vertices if i.co.z < 1e-4], 1.0, "REPLACE")
    pieces.look_again()
    until(lambda: not pieces._changed)
    assert pieces.found()[uri]["edited"] is True
    meshio.write_stl(tmp / "r2.stl", [meshio.Part("b", *box((60, 40, 45)))])
    thing = {"uri": uri, "title": "Bloque", "revision": "r2", "path": str(tmp / "r2.stl"), "type": "mesh/stl", "app_name": "Vulcan"}
    pieces.swap(thing, *pieces.converted(thing))
    bpy.context.view_layer.update()
    near([obj.location.x, obj.location.y, obj.rotation_euler.z], (0.05, 0.02, 0.5), 1e-5)
    assert obj.name == "Mi bloque" and [m.name for m in obj.modifiers] == ["Canto"] and obj["hoard_revision"] == "r2"
    top = max(i.co.z for i in obj.data.vertices) * unit
    near([top], [45])
    held = [i.co.z for i in obj.data.vertices if any(g.group == 0 and g.weight > 0.9 for g in i.groups)]
    assert len(held) == 4 and max(held) < 1e-4
    assert pieces.go_back(uri) == 1
    near([max(i.co.z for i in obj.data.vertices) * unit], [30])
    # what goes back is the piece as it lies in its file, with its modifiers, whatever its place here
    job, folder = send.export([obj], "stl", "Bloque", send.frame_of([obj]))
    part = (core.second_blender(job, folder), meshio.read_stl(job["path"])[0])[1]
    near(part.vertices.min(axis=0), (-30, -20, 0))
    assert len(part.faces) > 12
    # its app kept it as another part: the scene follows that one, and what changed while it travelled is still an edit
    sent = {obj.name: pieces.print_of(obj)}
    obj.data.vertices[0].co.z -= 1 / unit
    row = {"title": "Bloque", "app": "Vulcan", "uri": uri}
    send._returned({"how": "revision", "uri": "hoard://vulcan/model/9", "revision": "r3"}, row, sent)
    assert (obj["hoard_uri"], obj["hoard_revision"], row["state"]) == ("hoard://vulcan/model/9", "r3", "done")
    assert obj.users_collection[0]["hoard_uri"] == obj["hoard_uri"] and pieces.edited(obj) is True


def a_branch_apart():
    for o in list(bpy.data.objects):
        bpy.data.objects.remove(o)
    bpy.ops.mesh.primitive_cube_add(size=0.02)
    cube = bpy.context.object
    cube.name = "Cubo"
    work = branch.open_branch("Hazlo más alto", [cube])
    out = []

    def ask(code):
        out.clear()
        core.do(lambda: out.append(branch.run(work.id, code)))
        return until(lambda: out)[0]
    wrong = ask("bpy.data.objects['Cubo'].scale.z = 9\nraise ValueError('no')")
    assert wrong["ok"] is False and "ValueError" in wrong["error"]
    good = ask("o = bpy.data.objects['Cubo']\nfor v in o.data.vertices: v.co.z *= 2\nbpy.ops.mesh.primitive_cone_add(radius1=0.01, depth=0.01, location=(0, 0, 0.03))\nresult = len(bpy.data.objects)")
    assert good["ok"] and good["result"] == 2 and sorted(c["kind"] for c in good["changes"]) == ["changed", "new"], good
    changed = next(c for c in good["changes"] if c["kind"] == "changed")
    assert changed["fields"] == ["mesh"] and abs(changed["size_mm"][2] - 40) < 0.01                 # the run that failed left nothing
    near([cube.dimensions.z], [0.02], 1e-6)                                                         # and here nothing has moved yet
    assert branch.ready(work.id, "El doble de alto y con un cono")["ok"]
    until(lambda: work.about["state"] == "ready" and len(branch.home_of(work.id).objects) == 2)
    assert cube.hide_get()
    number = {c["kind"]: c["n"] for c in work.about["changes"]}
    assert branch.keep(work.id, [number["changed"]])["kept"] == [number["changed"]]
    bpy.context.view_layer.update()
    near([cube.dimensions.z], [0.04], 1e-6)
    assert not cube.hide_get() and work.about["state"] == "ready"
    assert branch.discard(work.id, [number["new"]])["state"] == "kept"
    assert branch.home_of(work.id) is None and [o.name for o in bpy.data.objects] == ["Cubo"]
    until(lambda: work.process is None)


def the_check_paints_and_fixes():
    v, f = box((20, 20, 20))
    meshio.write_stl(tmp / "mal.stl", [meshio.Part("b", *join((v, f[2:]), box((4, 4, 4), (0, 0, 30))))])
    obj = bring(tmp / "mal.stl", "Mal")[0]
    assert printing.start([obj])
    until(lambda: printing.R.facts and "check" not in core.S.busy)
    assert printing.R.facts["totals"]["hole"] == 1 and printing.R.facts["totals"]["loose"] == 1
    assert printing.remove_loose() == 1 and printing.close_holes() == 4
    printing.start([obj])
    until(lambda: "check" not in core.S.busy and not printing.R.again and printing.R.facts["totals"]["hole"] == 0)
    assert printing.R.facts["totals"] == {"wall": 0, "overhang": 0, "hole": 0, "loose": 0}, printing.R.facts["totals"]


for one in (check_known_shapes, formats_in_and_out, scale_follows_the_scene, a_newer_revision_in_place, a_branch_apart, the_check_paints_and_fixes):
    step(one)
hoard_mesa.unregister()
print("\n@DONE " + json.dumps(told))

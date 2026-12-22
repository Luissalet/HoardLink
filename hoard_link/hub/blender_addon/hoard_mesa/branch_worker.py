"""One branch, in a Blender without a window: ``blender -b --factory-startup -P branch_worker.py -- <folder>``.

It opens the copy of what was chosen, runs each piece of Python it is given and says what is different from the copy. The
file the person works on is another process: nothing here can touch it, and the window never waits for what runs here. Orders
come in by stdin, one JSON per line, and answers go out by stdout after a mark. A run that fails leaves the branch as it was."""

import contextlib
import io
import json
import math
import os
import sys
import traceback

import bpy

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import meshio  # noqa: E402
import signs  # noqa: E402
import worker  # noqa: E402

MARK = "\x1eMESA "
SOLID = ("MESH", "CURVE", "SURFACE", "META", "FONT")


def _objects():
    return [o for o in bpy.context.scene.objects if not o.get("hoard_context")]


class Branch:
    def __init__(self, folder):
        self.folder = folder
        with open(os.path.join(folder, "branch.json"), encoding="utf-8") as fh:
            self.about = json.load(fh)
        self.good = os.path.join(folder, "good.blend")
        self.base_path = os.path.join(folder, "base.json")
        if os.path.isfile(self.good) and os.path.isfile(self.base_path):
            bpy.ops.wm.open_mainfile(filepath=self.good, load_ui=False)
            with open(self.base_path, encoding="utf-8") as fh:
                self.base = json.load(fh)
        else:
            self._first()

    def _first(self):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        scene, units = bpy.context.scene, self.about.get("units") or {}
        scene.unit_settings.system = units.get("system") or "METRIC"
        scene.unit_settings.scale_length = units.get("scale_length") or 1.0
        home = bpy.data.collections.new("Rama")
        beside = bpy.data.collections.new("Contexto")
        scene.collection.children.link(home)
        if self.about["objects"]:
            with bpy.data.libraries.load(self.about["blend"]) as (there, here):
                here.objects = list(there.objects)
            wanted = set(self.about["objects"])
            for o in here.objects:
                if o is None:
                    continue
                if o.name in wanted:
                    home.objects.link(o)
                    o["hoard_of"] = o.name
                else:
                    if not beside.objects:
                        scene.collection.children.link(beside)
                    beside.objects.link(o)
                    o["hoard_context"] = True
        for m in bpy.data.materials:
            m["hoard_of"] = m.name
        layer = bpy.context.view_layer
        layer.update()
        layer.active_layer_collection = layer.layer_collection.children[home.name]
        self.base = {}
        for o in _objects():
            o.select_set(True)
            layer.objects.active = o
            self.base[o.name] = {**signs.sign(o), "counts": signs.counts(o), "size": signs.size(o)}
        with open(self.base_path, "w", encoding="utf-8") as fh:
            json.dump(self.base, fh)
        bpy.ops.wm.save_as_mainfile(filepath=self.good, check_existing=False)

    # ---- what is different
    def changes(self):
        bpy.context.view_layer.update()
        rows, seen = [], set()
        mm = float(self.about.get("mm") or 1.0)
        for o in _objects():
            origin = o.get("hoard_of")
            facts = {"counts": signs.counts(o), "size_mm": [round(v * mm, 3) for v in o.dimensions]}
            if origin in self.base and origin not in seen:
                seen.add(origin)
                before = self.base[origin]
                fields = signs.differ(before, signs.sign(o))
                if fields:
                    rows.append({"kind": "changed", "of": origin, "name": o.name, "fields": fields, **facts, "before": {
                        "counts": before["counts"], "size_mm": [round(v * mm, 3) for v in before["size"]]}})
            else:
                if origin is not None:
                    del o["hoard_of"]                            # a copy the agent made of a piece is a new one
                rows.append({"kind": "new", "of": None, "name": o.name, "fields": [], **facts, "type": o.type})
        rows += [{"kind": "removed", "of": name, "name": name, "fields": []} for name in self.base if name not in seen]
        return rows

    def out(self, rows):
        """The objects that are different, for the open Blender to show and take."""
        wanted = {o for o in _objects() if any(r["name"] == o.name and r["kind"] != "removed" for r in rows)}
        target = os.path.join(self.folder, "after.blend")
        if wanted:
            bpy.data.libraries.write(target + ".part", wanted, path_remap="ABSOLUTE", fake_user=True, compress=False)
            os.replace(target + ".part", target)
        elif os.path.isfile(target):
            os.remove(target)
        return target if wanted else ""

    def picture(self, only=None, size=320, path=None):
        path = path or os.path.join(self.folder, "after.png")
        shown = [o for o in _objects() if o.type in SOLID and (not only or o.name in only) and not o.hide_render]
        parts = worker._parts_of(shown)
        for p in parts:
            p.vertices = p.vertices * float(self.about.get("mm") or 1.0)
        meshio.png(path, meshio.picture(parts, size))
        return path, meshio.measures(parts)

    # ---- orders
    def run(self, order):
        scope = {"bpy": bpy, "math": math, "json": json, "result": None, "__name__": "__mesa_branch__"}
        told = io.StringIO()
        try:
            with contextlib.redirect_stdout(told), contextlib.redirect_stderr(told):
                exec(compile(order["code"], "<rama>", "exec"), scope)
            if bpy.context.mode != "OBJECT":
                bpy.ops.object.mode_set(mode="OBJECT")
            home = bpy.data.collections.get("Rama")
            if home is None:
                raise RuntimeError("the collection of the branch (Rama) is gone: keep it and work inside it")
            for o in bpy.context.scene.objects:                  # what was made elsewhere belongs to the branch too
                if not o.get("hoard_context") and home not in o.users_collection:
                    home.objects.link(o)
            rows = self.changes()
        except BaseException as exc:  # noqa: BLE001 - whatever the code did, the branch goes back to the last good state
            trace = traceback.format_exc()
            bpy.ops.wm.open_mainfile(filepath=self.good, load_ui=False)
            at = trace.find('File "<rama>"')
            return {"ok": False, "error": "%s: %s" % (type(exc).__name__, exc), "trace": trace[at if at >= 0 else 0:][-1500:], "stdout": told.getvalue()[-4000:],
                    "kept": "nothing of this run was kept"}
        bpy.ops.wm.save_as_mainfile(filepath=self.good, check_existing=False)
        after = self.out(rows)
        picture, facts = self.picture()
        value = scope.get("result")
        try:
            json.dumps(value)
        except (TypeError, ValueError):
            value = str(value)[:4000]
        return {"ok": True, "result": value, "stdout": told.getvalue()[-6000:], "changes": rows, "after": after, "picture": picture, "facts": facts}

    def look(self, order):
        path, facts = self.picture(order.get("objects"), int(order.get("size") or 512), os.path.join(self.folder, "look.png"))
        return {"ok": True, "picture": path, "facts": facts, "changes": self.changes()}

    def scene(self, _order):
        mm = float(self.about.get("mm") or 1.0)
        return {"ok": True, "mm_per_unit": mm, "objects": [{
            "name": o.name, "type": o.type, "in_branch": not o.get("hoard_context"), "size_mm": [round(v * mm, 3) for v in o.dimensions],
            "location": [round(v, 5) for v in o.location], "vertices": signs.counts(o)[0], "faces": signs.counts(o)[1],
            "materials": [s.material.name if s.material else None for s in o.material_slots], "modifiers": [[m.name, m.type] for m in o.modifiers]}
            for o in bpy.context.scene.objects]}


def main(folder):
    say = sys.stdout
    try:
        branch = Branch(folder)
        first = {"ok": True, "ready": True}
    except Exception as exc:  # noqa: BLE001
        branch, first = None, {"ok": False, "ready": True, "error": str(exc), "trace": traceback.format_exc()[-2000:]}
    say.write("\n" + MARK + json.dumps(first) + "\n")
    say.flush()
    while branch is not None:
        line = sys.stdin.readline()
        if not line:
            return
        try:
            order = json.loads(line)
        except ValueError:
            continue
        if order.get("do") == "end":
            return
        try:
            answer = {"run": branch.run, "look": branch.look, "scene": branch.scene}[order["do"]](order)
        except Exception as exc:  # noqa: BLE001
            answer = {"ok": False, "error": "%s: %s" % (type(exc).__name__, exc), "trace": traceback.format_exc()[-2000:]}
        answer["id"] = order.get("id")
        say.write("\n" + MARK + json.dumps(answer, default=str) + "\n")
        say.flush()


if __name__ == "__main__":
    main(sys.argv[sys.argv.index("--") + 1])

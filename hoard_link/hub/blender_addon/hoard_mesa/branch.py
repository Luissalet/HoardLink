"""Work asked to Faustus about what is chosen. It happens on a copy, in a Blender apart; what comes back is shown in its own
collection and each change is kept or discarded. The scene is not touched until something is kept."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path

import bpy
from mathutils import Matrix

from . import core, send, signs
from .core import S, tr

IDLE_S = 900
_open = {}                              # id -> Branch


class Branch:
    def __init__(self, ident, folder):
        self.id, self.folder = ident, Path(folder)
        self.process, self.lock, self.waiting, self.used = None, threading.Lock(), {}, time.monotonic()
        self.about = core.read_json(self.folder / "branch.json", {}) or {}

    # ---- on disk
    def save(self):
        core.write_json(self.folder / "branch.json", self.about)

    def note(self, **values):
        self.about.update(values)
        self.save()

    # ---- the Blender apart (from the background only)
    def _start(self):
        extra = {"creationflags": 0x08000000 | 0x00004000} if os.name == "nt" else {}
        log = open(self.folder / "worker.log", "ab")
        self.process = subprocess.Popen(
            [bpy.app.binary_path, "-b", "--factory-startup", "-noaudio", "-P", str(core.HERE / "branch_worker.py"), "--", str(self.folder)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log, **extra)
        log.close()
        self.waiting = {}
        ready = {"event": threading.Event(), "answer": None}
        self.waiting["ready"] = ready
        threading.Thread(target=self._read, args=(self.process, self.waiting), daemon=True, name="mesa-branch").start()
        if not ready["event"].wait(120) or not (ready["answer"] or {}).get("ok"):
            error = (ready["answer"] or {}).get("error") or "no answer"
            self.stop()
            raise RuntimeError(tr("La rama no se ha podido abrir: %s", "The branch could not be opened: %s") % error)

    @staticmethod
    def _read(process, waiting):
        for raw in process.stdout:
            line = raw.decode("utf-8", "replace")
            if not line.startswith("\x1eMESA "):
                continue
            try:
                answer = json.loads(line[6:])
            except ValueError:
                continue
            entry = waiting.pop("ready" if answer.get("ready") else answer.get("id"), None)
            if entry:
                entry["answer"] = answer
                entry["event"].set()
        for entry in list(waiting.values()):
            entry["event"].set()

    def order(self, do, timeout=600, **values):
        """One order to the Blender apart, and its answer."""
        with self.lock:
            self.used = time.monotonic()
            if self.process is None or self.process.poll() is not None:
                self._start()
            ident = uuid.uuid4().hex
            entry = self.waiting[ident] = {"event": threading.Event(), "answer": None}
            self.process.stdin.write((json.dumps({"id": ident, "do": do, **values}) + "\n").encode("utf-8"))
            self.process.stdin.flush()
            in_time = entry["event"].wait(timeout)
            self.used = time.monotonic()
            if not in_time:
                self.stop()
                return {"ok": False, "error": "it took more than %d s and was stopped; nothing of this run was kept" % timeout}
            if entry["answer"] is None:
                self.stop()
                return {"ok": False, "error": "the Blender of the branch closed; nothing of this run was kept"}
            return entry["answer"]

    def stop(self):
        process, self.process = self.process, None
        if process is not None and process.poll() is None:
            try:
                process.stdin.close()
                process.wait(3)
            except (OSError, subprocess.TimeoutExpired):
                process.kill()


# --------------------------------------------------------------------------------------------------- finding them again
def home_of(ident):
    return next((c for c in bpy.data.collections if c.get("hoard_branch") == ident), None)


def get(ident):
    found = _open.get(ident)
    if found is None:
        folder = core.data_dir() / "branches" / str(ident)
        if (folder / "branch.json").is_file():
            found = _open[ident] = Branch(ident, folder)
    return found


def shown():
    """The branches of this file, the last one first."""
    out = []
    for collection in bpy.data.collections:
        ident = collection.get("hoard_branch")
        if ident:
            out.append(get(ident) or Branch(ident, core.data_dir() / "branches" / ident))
    return sorted(out, key=lambda b: -float(b.about.get("created") or 0))


def _decided(home):
    """What was decided on each change. It is kept in the scene, so undoing in Blender undoes the decision too."""
    try:
        return {int(k): v for k, v in json.loads(home.get("hoard_decided") or "{}").items()} if home else {}
    except ValueError:
        return {}


def rows_of(branch, home=None):
    said = _decided(home or home_of(branch.id))
    return [{**r, "status": said.get(r["n"], "pending")} for r in branch.about.get("changes") or []]


def _decide(home, numbers, status):
    said = _decided(home)
    said.update({n: status for n in numbers})
    home["hoard_decided"] = json.dumps(said)


def summary():
    return [{"id": b.id, "request": b.about.get("request"), "state": b.about.get("state"), "summary": b.about.get("summary") or "", "chat": b.about.get("chat") or "",
             "changes": [{k: c.get(k) for k in ("n", "kind", "name", "of", "fields", "status")} for c in rows_of(b)]} for b in shown()]


# ------------------------------------------------------------------------------------------------------------ opening one
def open_branch(request, objects=None, agent="faustus"):
    """A branch with a copy of the chosen objects. In the window's thread: it reads the scene."""
    if objects is None:
        objects = [o for o in bpy.context.selected_objects if not o.get("hoard_branch_copy")]
    ident = "b" + uuid.uuid4().hex[:11]
    folder = core.data_dir() / "branches" / ident
    folder.mkdir(parents=True, exist_ok=True)
    branch = Branch(ident, folder)
    blend = ""
    if objects:
        packed, blend = send.pack(objects)
        shutil.move(blend, folder / "scene.blend")
        shutil.rmtree(packed, ignore_errors=True)
        blend = str(folder / "scene.blend")
    units = bpy.context.scene.unit_settings
    branch.about = {"id": ident, "request": " ".join(request.split())[:2000], "agent": agent, "created": time.time(), "state": "working", "blend": blend,
                    "objects": [o.name for o in objects], "base": {o.name: signs.sign(o) for o in objects}, "mm": core.mm_per_unit(),
                    "units": {"system": units.system, "scale_length": units.scale_length}, "file": bpy.data.filepath, "changes": [], "summary": ""}
    branch.save()
    _open[ident] = branch
    home = bpy.data.collections.new(tr("Rama: %s", "Branch: %s") % branch.about["request"][:40])
    home["hoard_branch"] = ident
    home.color_tag = "COLOR_03"
    bpy.context.scene.collection.children.link(home)
    core.undo_step(tr("Abrir una rama", "Open a branch"))
    return branch


def ask(text, ident=""):
    """Ask Faustus for something about what is chosen, or for something more in a branch that is open."""
    text = text.strip()
    if not text:
        core.say(tr("Escribe qué quieres que haga", "Write what you want done"), "bad")
        return None
    branch = get(ident) if ident else open_branch(text)
    branch.note(state="working", error="", asked=text)
    body = {"session": core.SESSION, "branch": branch.id, "text": text, "chat": branch.about.get("chat") or "", "mm_per_unit": branch.about["mm"],
            "file": bpy.data.filepath, "objects": [_about(bpy.data.objects[n], branch.about["mm"]) for n in branch.about["objects"] if n in bpy.data.objects], "lang": core.lang()}
    core.do(_ask, branch, body, key="ask:" + branch.id, text=tr("Preguntando a Faustus", "Asking Faustus"))
    return branch


def _about(obj, mm):
    return {"name": obj.name, "type": obj.type, "size_mm": [round(v * mm, 2) for v in obj.dimensions], "vertices": signs.counts(obj)[0], "faces": signs.counts(obj)[1],
            "materials": [s.material.name for s in obj.material_slots if s.material], "modifiers": [m.type for m in obj.modifiers],
            "from": {"uri": obj["hoard_uri"], "title": obj.get("hoard_title")} if obj.get("hoard_uri") else None}


def _ask(branch, body):
    try:
        status, got = core.hub("POST", "/api/blender/ask", body, timeout=60)
    except core.Away:
        status, got = 0, {"error": tr("El Hub no responde", "The Hub does not answer")}
    if status != 200 or not got.get("ok"):
        branch.note(state="failed", error=str(got.get("error") or status))
    else:
        branch.note(chat=got.get("chat") or "", chat_url=got.get("chat_url") or "")
    core.later(core.redraw)


# --------------------------------------------------------------------------------------------------------- what comes back
def run(ident, code, timeout=600):
    """Python inside the branch, from the background. The window only gets the result."""
    branch = get(ident)
    if branch is None:
        return {"ok": False, "error": "no such branch: %s" % ident}
    if branch.about.get("state") in ("kept", "discarded"):
        return {"ok": False, "error": "that branch is closed: the person has already decided on it"}
    answer = branch.order("run", timeout=timeout, code=code)
    if answer.get("ok"):
        rows = _numbered(branch, answer.get("changes") or [])
        branch.note(changes=rows, after=answer.get("after") or "", picture=answer.get("picture") or "", turn=int(branch.about.get("turn") or 0) + 1)
        core.later(_refresh, branch)
    return {k: v for k, v in answer.items() if k not in ("after", "id")}


def _numbered(branch, rows):
    """The same change keeps its number from run to run."""
    known = {(r["kind"], r.get("of") or r["name"]): r["n"] for r in branch.about.get("changes") or []}
    top = max(known.values(), default=0)
    out = []
    for r in rows:
        key = (r["kind"], r.get("of") or r["name"])
        if key not in known:
            top += 1
            known[key] = top
        out.append({**r, "n": known[key]})
    return sorted(out, key=lambda r: r["n"])


def ready(ident, words=""):
    """The work is done: what is different is put beside, and the person decides."""
    branch = get(ident)
    if branch is None or branch.about.get("state") in ("kept", "discarded"):
        return {"ok": False, "error": "no open branch: %s" % ident}
    branch.note(state="ready" if branch.about.get("changes") else "empty", summary=" ".join(str(words or "").split())[:600])
    core.later(_present, branch)
    return {"ok": True, "changes": len(branch.about.get("changes") or [])}


def state(ident, value, text=""):
    branch = get(ident)
    if branch is None or branch.about.get("state") in ("kept", "discarded", "ready"):
        return
    if value == "failed":
        branch.note(state="failed" if not branch.about.get("changes") else "ready", error=text[:400])
        if branch.about.get("changes"):
            core.later(_present, branch)
    core.redraw()


def _refresh(branch):
    """The picture of how it goes, in the panel."""
    path = branch.about.get("picture")
    if path and os.path.isfile(path) and not bpy.app.background:
        from . import shelf
        shelf._load_picture("%s-%s" % (branch.id, branch.about.get("turn")), path)
    core.redraw()


def icon(branch):
    from . import shelf
    key = "%s-%s" % (branch.id, branch.about.get("turn"))
    return shelf._previews[key].icon_id if shelf._previews is not None and key in shelf._previews else 0


def _present(branch):
    home = home_of(branch.id)
    if home is None:
        return
    _empty(home)
    after = branch.about.get("after")
    if after and os.path.isfile(after):
        with bpy.data.libraries.load(after) as (there, here):
            here.objects = list(there.objects)
        names = {r["name"]: r for r in branch.about["changes"] if r["kind"] != "removed"}
        for original, obj in zip(list(there.objects), here.objects):
            if obj is None:
                continue
            row = names.get(original)
            if row is None:                                      # something a modifier points at, not a change
                continue
            home.objects.link(obj)
            obj["hoard_branch_copy"] = row["n"]
            for key in ("hoard_uri", "hoard_print"):             # it is not another copy of the family's piece
                if key in obj:
                    del obj[key]
    _point(home)
    branch.note(state="ready" if branch.about.get("changes") else "empty")
    view(branch.id, "after")
    n = len(branch.about.get("changes") or [])
    core.undo_step(tr("Trabajo de Faustus", "Work by Faustus"))
    core.say(branch.about.get("summary") or (tr("Un cambio para decidir", "One change to decide on") if n == 1 else tr("%d cambios para decidir", "%d changes to decide on") % n))


def _empty(home):
    for obj in list(home.objects):
        data = obj.data
        bpy.data.objects.remove(obj, do_unlink=True)
        if data is not None and data.users - int(getattr(data, "use_fake_user", False)) <= 0:
            try:
                bpy.data.batch_remove([data])
            except (TypeError, RuntimeError):
                pass


def _copies(home):
    return {int(o["hoard_branch_copy"]): o for o in home.objects if "hoard_branch_copy" in o} if home else {}


def _repoint(obj, table):
    """What the object points at (parent, modifiers, constraints), moved from one object to another."""
    if obj.parent in table:
        world = obj.matrix_world.copy()
        obj.parent = table[obj.parent]
        obj.matrix_world = world
    for item in list(obj.modifiers) + list(obj.constraints):
        for prop in item.bl_rna.properties:
            if prop.type == "POINTER" and not prop.is_readonly:
                value = getattr(item, prop.identifier, None)
                if isinstance(value, bpy.types.Object) and value in table:
                    setattr(item, prop.identifier, table[value])
        if hasattr(item, "keys") and getattr(item, "type", "") == "NODES":
            for key in item.keys():
                if isinstance(item[key], bpy.types.Object) and item[key] in table:
                    item[key] = table[item[key]]


def _point(home):
    """What comes back brings along the things it points at: it is made to point at the ones of the scene."""
    table = {}
    for obj in bpy.data.objects:
        if obj.users_collection or obj.get("hoard_branch_copy"):
            continue
        name = obj.name.rsplit(".", 1)[0] if obj.name[-4:-3] == "." else obj.name
        original = bpy.data.objects.get(obj.get("hoard_of") or name)
        if original is not None and original != obj and original.users_collection:
            table[obj] = original
    for obj in home.objects:
        _repoint(obj, table)
    for obj in table:
        if not obj.users_collection:
            bpy.data.objects.remove(obj, do_unlink=True)


def _layer(home, root=None):
    root = root or bpy.context.view_layer.layer_collection
    if root.collection == home:
        return root
    return next((f for f in (_layer(home, c) for c in root.children) if f), None)


def view(ident, what):
    """``before`` the scene as it was, ``after`` with the changes in place, ``both`` one over the other."""
    branch, home = get(ident), home_of(ident)
    if branch is None or home is None:
        return
    layer = _layer(home)
    if layer:
        layer.hide_viewport = what == "before"
    for row in rows_of(branch, home):
        source = bpy.data.objects.get(row.get("of") or "")
        if source is not None and source.name in bpy.context.view_layer.objects and row["status"] == "pending":
            source.hide_set(what == "after")
    branch.about["view"] = what
    core.redraw()


# ---------------------------------------------------------------------------------------------------------------- deciding
def _material_back(copy):
    """The material of the scene a copy came from when it is the same, else the copy itself."""
    if copy is None:
        return None
    original = bpy.data.materials.get(copy.get("hoard_of") or "")
    return original if original is not None and signs.material(original) == signs.material(copy) else copy


def keep(ident, numbers="all"):
    """Put the chosen changes into the scene."""
    branch, home = get(ident), home_of(ident)
    if branch is None or home is None:
        return {"ok": False, "error": "no such branch"}
    if branch.about.get("state") == "working":
        return {"ok": False, "error": "it is still working on it / todavía está trabajando"}
    if bpy.context.mode != "OBJECT" and bpy.context.view_layer.objects.active is not None:
        bpy.ops.object.mode_set(mode="OBJECT")
    copies, done, clashes, every = _copies(home), [], [], rows_of(branch, home)
    warned = json.loads(home.get("hoard_warned") or "[]")
    rows = [r for r in every if r["status"] == "pending" and (numbers == "all" or r["n"] in numbers)]
    table = {copies[r["n"]]: bpy.data.objects[r["of"]] for r in every if r["kind"] == "changed" and r["n"] in copies and r["of"] in bpy.data.objects}
    first = next((bpy.data.objects[n] for n in branch.about["objects"] if n in bpy.data.objects), None)
    target = next((c for c in first.users_collection if not c.get("hoard_branch")), None) if first else None
    target = target or bpy.context.scene.collection
    for row in rows:
        copy = copies.get(row["n"])
        source = bpy.data.objects.get(row.get("of") or "")
        if row["kind"] == "removed":
            if source is not None:
                bpy.data.objects.remove(source, do_unlink=True)
        elif row["kind"] == "new":
            if copy is None:
                continue
            target.objects.link(copy)
            home.objects.unlink(copy)
            for key in [k for k in copy.keys() if k.startswith("hoard_branch") or k in ("hoard_of", "hoard_context")]:
                del copy[key]
            for slot in copy.material_slots:
                slot.material = _material_back(slot.material)
            _repoint(copy, table)
        else:
            if source is None or copy is None:                   # it is no longer in the scene: nowhere to put it
                clashes.append(row["name"])
                continue
            mine = signs.differ(branch.about["base"].get(source.name) or {}, signs.sign(source)) if branch.about["base"].get(source.name) else []
            crossed = [f for f in row["fields"] if f in mine]    # the person changed the same part meanwhile
            if crossed and row["n"] not in warned:               # it is said once; keeping it again takes this one
                home["hoard_warned"] = json.dumps(warned + [row["n"]])
                clashes.append(source.name)
                continue
            _apply(source, copy, row["fields"], table)
        row["status"] = "kept"
        done.append(row["n"])
    _decide(home, done, "kept")
    view(ident, branch.about.get("view") or "after")
    for row in rows:                                             # what was kept is seen from now on
        source = bpy.data.objects.get(row.get("of") or "")
        if row["status"] == "kept" and source is not None and source.name in bpy.context.view_layer.objects:
            source.hide_set(False)
            copy = copies.get(row["n"])
            if copy is not None and copy.name in bpy.data.objects:
                bpy.data.objects.remove(copy, do_unlink=True)
    _maybe_close(branch, home)
    core.undo_step(tr("Conservar", "Keep"))
    if clashes:
        core.say(tr("%s ha cambiado aquí mientras tanto. Conservar otra vez pone la de Faustus", "%s changed here meanwhile. Keep again takes the one by Faustus") % ", ".join(clashes), "bad")
    return {"ok": True, "kept": done, "changed_meanwhile": clashes, "state": branch.about["state"]}


def _apply(source, copy, fields, table):
    if "mesh" in fields:
        old, new = source.data, copy.data
        for i, m in enumerate(new.materials):
            new.materials[i] = _material_back(m)
        names = [g.name for g in copy.vertex_groups]
        if names != [g.name for g in source.vertex_groups]:
            source.vertex_groups.clear()
            for name in names:
                source.vertex_groups.new(name=name)
        name = old.name
        if old.users - int(old.use_fake_user) > 1:               # linked copies change together, as when it is edited by hand
            old.user_remap(new)
        else:
            source.data = new
        old.name = "%s (%s)" % (name, tr("antes", "before"))
        new.name = name
        new.use_fake_user = False
    elif "materials" in fields:
        wanted = [_material_back(s.material) for s in copy.material_slots]
        while len(source.material_slots) < len(wanted):
            source.data.materials.append(None)
        for slot, m in zip(source.material_slots, wanted):
            slot.material = m
    if "place" in fields:
        source.matrix_world = copy.matrix_world.copy()
    if "modifiers" in fields:
        _repoint(copy, table)
        others = {o: o.select_get() for o in bpy.context.view_layer.objects}
        hidden = source.hide_get()
        source.hide_set(False)
        for o in others:
            o.select_set(o in (source, copy))
        bpy.context.view_layer.objects.active = copy
        source.modifiers.clear()
        if copy.modifiers:
            with bpy.context.temp_override(active_object=copy, object=copy, selected_objects=[source, copy], selected_editable_objects=[source, copy]):
                bpy.ops.object.make_links_data(type="MODIFIERS")
        for o, was in others.items():
            o.select_set(was)
        source.hide_set(hidden)
        bpy.context.view_layer.objects.active = source


def discard(ident, numbers="all"):
    branch, home = get(ident), home_of(ident)
    if branch is None:
        return {"ok": False, "error": "no such branch"}
    if numbers == "all" and branch.about["state"] == "working":
        core.do(_stop_turn, dict(branch.about))
    copies, done = _copies(home), []
    for row in rows_of(branch, home):
        if row["status"] != "pending" or (numbers != "all" and row["n"] not in numbers):
            continue
        source, copy = bpy.data.objects.get(row.get("of") or ""), copies.get(row["n"])
        if source is not None and source.name in bpy.context.view_layer.objects:
            source.hide_set(False)
        if copy is not None:
            bpy.data.objects.remove(copy, do_unlink=True)
        done.append(row["n"])
    if home is not None:
        _decide(home, done, "discarded")
    _maybe_close(branch, home, whole=numbers == "all")
    core.undo_step(tr("Descartar", "Discard"))
    return {"ok": True, "discarded": done, "state": branch.about["state"]}


def _stop_turn(about):
    try:
        core.hub("POST", "/api/blender/stop", {"branch": about["id"], "chat": about.get("chat") or ""}, timeout=20)
    except core.Away:
        pass


def _maybe_close(branch, home, whole=False):
    rows = rows_of(branch, home)
    if not whole and any(r["status"] == "pending" for r in rows):
        core.redraw()
        return
    branch.note(state="kept" if any(r["status"] == "kept" for r in rows) else "discarded", closed=time.time())
    if home is not None:
        for name in branch.about["objects"]:
            source = bpy.data.objects.get(name)
            if source is not None and source.name in bpy.context.view_layer.objects:
                source.hide_set(False)
        _empty(home)
        bpy.data.collections.remove(home)
    core.do(_finish_one, branch, rows)
    core.redraw()


def _finish_one(branch, rows):
    branch.stop()
    try:
        core.hub("POST", "/api/blender/decided", {"branch": branch.id, "state": branch.about["state"], "changes": rows}, timeout=10)
    except core.Away:
        pass


@bpy.app.handlers.persistent
def _undone(*_args):
    """Undoing or doing again brings back or takes away the collection of a branch: its state follows."""
    here = {c.get("hoard_branch") for c in bpy.data.collections}
    for ident in here - {None}:
        branch = get(ident)
        if branch is not None and branch.about.get("state") in ("kept", "discarded"):
            branch.note(state="ready" if branch.about.get("changes") else "empty")
    for ident, branch in _open.items():
        if ident not in here and branch.about.get("state") in ("ready", "empty"):
            branch.note(state="discarded")


def _tidy():
    """The folders of the branches decided long ago."""
    root = core.data_dir() / "branches"
    for folder in root.iterdir() if root.is_dir() else ():
        about = core.read_json(folder / "branch.json", {}) or {}
        if about.get("state") in ("kept", "discarded") and time.time() - float(about.get("closed") or 0) > 3 * 86400:
            shutil.rmtree(folder, ignore_errors=True)


def _rest():
    """A branch nobody is working on gives its memory back; it opens again where it was."""
    for branch in list(_open.values()):
        if branch.process is not None and time.monotonic() - branch.used > IDLE_S and not branch.lock.locked():
            core.do(branch.stop)


def begin():
    core.every(30.0, _rest)
    for handlers in (bpy.app.handlers.undo_post, bpy.app.handlers.redo_post):
        handlers.append(_undone)
    core.do(_tidy)


def finish():
    for handlers in (bpy.app.handlers.undo_post, bpy.app.handlers.redo_post):
        if _undone in handlers:
            handlers.remove(_undone)
    for branch in list(_open.values()):
        branch.stop()
    _open.clear()

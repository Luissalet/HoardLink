"""What the Hub asks of this Blender for somebody else: a page of the family, Faustus or another agent. The orders arrive with
the pulse; the answers go back by themselves."""

from __future__ import annotations

import base64
import contextlib
import io
import json
import math
import os
import sys
import traceback

import bpy

from . import branch, core, pieces, printing, send
from .core import S


def obey(command):
    """One order. What needs the scene runs here, in the window's thread; what waits goes to the background."""
    do, ident = command.get("do"), command.get("id")
    try:
        work = {"bring": _bring, "scene": _scene, "run": _run, "look": _look, "check": _check, "swap": _swap, "back": _back, "take": _take, "tray": _tray,
                "branch_open": _branch_open, "branch_ready": _branch_ready, "branch_state": _branch_state, "branch_keep": _branch_keep,
                "branch_discard": _branch_discard, "say": _say, "update": _update}.get(do)
        if work is None:
            answer = {"ok": False, "error": "this Blender does not know how to do: %s (add-on %s)" % (do, core.VERSION)}
        else:
            answer = work(command)
    except Exception as exc:  # noqa: BLE001 - the one who asked is told
        answer = {"ok": False, "error": "%s: %s" % (type(exc).__name__, exc), "trace": traceback.format_exc()[-2000:]}
    if answer is not None and ident:
        reply(ident, answer)


def reply(ident, answer):
    core.do(_reply, ident, json.loads(json.dumps(answer, default=str)))


def _reply(ident, answer):
    try:
        core.hub("POST", "/api/blender/answer", {"session": core.SESSION, "id": ident, "answer": answer}, timeout=60)
    except core.Away:
        pass


def _objects(command):
    names = command.get("objects")
    if not names:
        return None
    missing = [n for n in names if n not in bpy.data.objects]
    if missing:
        raise ValueError("not in the scene: " + ", ".join(missing))
    return [bpy.data.objects[n] for n in names]


def _bring(command):
    def then(objects):
        reply(command["id"], {"ok": True, "objects": [o.name for o in objects], "file": bpy.data.filepath})
    thing = command["thing"]
    key = "bring:" + (thing.get("uri") or "tray:" + str(thing.get("id")))
    if not pieces.bring(thing, at=command.get("at"), onto=command.get("onto") or "", then=then):
        return {"ok": False, "error": "it is already on its way" if key in S.busy else "Blender cannot use that thing"}
    return None


def _scene(_command):
    scene = bpy.context.scene
    unit = core.mm_per_unit()
    rows = []
    for o in list(scene.objects)[:400]:
        rows.append({"name": o.name, "type": o.type, "size_mm": [round(v * unit, 2) for v in o.dimensions], "location": [round(v, 4) for v in o.location],
                     "selected": o.select_get(), "hidden": o.hide_get(), "collections": [c.name for c in o.users_collection],
                     "vertices": len(o.data.vertices) if o.type == "MESH" else None, "materials": [s.material.name for s in o.material_slots if s.material],
                     "modifiers": [m.type for m in o.modifiers], "from": o.get("hoard_uri")})
    return {"ok": True, "file": bpy.data.filepath, "blender": bpy.app.version_string, "scene": scene.name, "mode": bpy.context.mode, "mm_per_unit": unit,
            "objects": rows, "total": len(scene.objects), "pieces": list(pieces.found().values()), "branches": branch.summary(), "print_check": printing.summary(),
            "sent": send.as_json()}


def _run(command):
    if command.get("branch"):
        core.do(lambda: _reply(command["id"], branch.run(command["branch"], command["code"], min(float(command.get("timeout_s") or 300), 1800))))
        return None
    told, scope = io.StringIO(), {"bpy": bpy, "math": math, "json": json, "result": None, "__name__": "__mesa__"}
    try:
        with contextlib.redirect_stdout(told), contextlib.redirect_stderr(told):
            exec(compile(command["code"], "<mesa>", "exec"), scope)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": "%s: %s" % (type(exc).__name__, exc), "trace": traceback.format_exc()[-2000:], "stdout": told.getvalue()[-6000:]}
    core.undo_step("Faustus")
    return {"ok": True, "result": scope.get("result"), "stdout": told.getvalue()[-20000:]}


def _look(command):
    if command.get("branch"):
        def work():
            found = branch.get(command["branch"])
            answer = found.order("look", objects=command.get("objects"), size=command.get("size")) if found else {"ok": False, "error": "no such branch"}
            _reply(command["id"], _with_picture(answer))
        core.do(work)
        return None
    objects = _objects(command) or printing.chosen() or [o for o in bpy.context.scene.objects if o.type == "MESH" and not o.hide_get()]
    job, folder = send.export(objects, "stl", "vista")

    def work():
        facts = core.second_blender(job, folder)
        _reply(command["id"], _with_picture({"ok": True, "picture": job["picture"], "facts": facts, "objects": [o for o in job["objects"]]}))
    core.do(work)
    return None


def _with_picture(answer):
    path = answer.get("picture")
    if path and os.path.isfile(path):
        with open(path, "rb") as fh:
            answer = {**answer, "png": base64.b64encode(fh.read()).decode("ascii")}
    return answer


def _check(command):
    if not printing.start(_objects(command), command.get("options")):
        return {"ok": False, "error": "nothing with a surface is chosen"}

    def wait():
        if "check" in S.busy or printing.R.again:
            bpy.app.timers.register(wait, first_interval=0.2)
            return None
        reply(command["id"], {"ok": True, "check": printing.summary()} if printing.R.facts else {"ok": False, "error": (S.note or {}).get("text") or "it did not finish"})
        return None
    bpy.app.timers.register(wait, first_interval=0.2)
    return None


def _begun(row):
    """An order that goes on by itself, or why it could not start: the same words the panel shows."""
    return {"ok": True} if row not in (False, None) else {"ok": False, "error": (S.note or {}).get("text") or "it is already on its way"}


def _swap(command):
    if command["uri"] not in pieces.found():
        return {"ok": False, "error": "that part is not in the scene"}
    return _begun(pieces.newer(command["uri"]))


def _back(command):
    pieces.found()
    row = send.give_back(command["uri"], bool(command.get("proposal")))
    return _begun(row)


def _take(command):
    route = next((r for r in S.routes if command.get("to") in (r["app"], r["to_type"])), None)
    if route is None:
        return {"ok": False, "error": "no way there", "ways": [{"app": r["app"], "to": r["to_type"], "does": core.of(r["does"])} for r in S.routes]}
    row = send.take(route, _objects(command))
    return _begun(row)


def _tray(command):
    return _begun(send.to_tray(_objects(command)))


def _branch_open(command):
    made = branch.open_branch(command.get("request") or "", _objects(command), agent=command.get("agent") or "agent")
    return {"ok": True, "branch": made.id, "objects": made.about["objects"], "mm_per_unit": made.about["mm"]}


def _branch_ready(command):
    return branch.ready(command["branch"], command.get("summary") or "")


def _branch_state(command):
    branch.state(command["branch"], command.get("state"), command.get("text") or "")


def _numbers(command):
    given = command.get("changes")
    return "all" if given in (None, "all") else [int(n) for n in given]


def _branch_keep(command):
    return branch.keep(command["branch"], _numbers(command))


def _branch_discard(command):
    return branch.discard(command["branch"], _numbers(command))


def _say(command):
    core.say(command.get("text") or "")


def _update(_command):
    from . import update
    update.now()


def modules():
    """For code that comes from elsewhere: the parts of the add-on it may use."""
    return {name: sys.modules.get("%s.%s" % (__package__, name)) for name in ("branch", "pieces", "printing", "send")}

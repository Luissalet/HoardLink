"""The workshop in the Hub (facet ``workshop``): what each Spark is for now, sending agents to work on them and heavy jobs without one.

Prometheus moves the machines and runs the heavy jobs (it lives on a Spark, so it works with this computer off); the Hub adds what needs this
computer: the repositories, the agents of the Agora and bringing their work back.

* ``GET /api/workshop``: everything the page shows; ``GET /api/workshop/status``: the machines now, as Prometheus says; ``GET /api/workshop/providers``: who can be sent, with its models and quota left;
* ``POST /api/workshop/call`` ``{name, arguments}``: a ``workshop_*`` tool of Prometheus, for the shared part of the page;
* ``POST /api/workshop/files``, ``GET /api/workshop/file?u=``, ``/workshop/ui.js``, ``/workshop/ui.css``: streamed (``workshop_relay``);
* ``POST /api/workshop/orders``, ``/orders/<id>/<keep|discard|stop|continue|remove>``; ``GET /orders/<id>``, ``/orders/<id>/<worker>/shots/<file>``;
* ``POST /api/workshop/progress``, ``/deliver``: what the agents say through ``taller``; ``GET /api/workshop/brief``: the sheet, as text.

Tools: ``hub_workshop_*``. Its command line is ``taller`` (``scripts/taller.py``). See docs/facets/workshop.md."""

from __future__ import annotations

import logging
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import unquote

from . import workshop_brief, workshop_relay
from .facets import Facet, Reply, Request, deny_anonymous
from .workshop_orders import AgoraLauncher, Orders
from .workshop_shell import Shell, WorkshopError

logger = logging.getLogger("hoard_hub.workshop")
ROUTE = "/api/workshop"
RELAYED = re.compile(r"workshop_[a-z_]{2,40}")
PICTURES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}


class WorkshopFacet(Facet):
    id = "workshop"
    ui_scripts = ("workshop.js",)
    ui_deferred_tab = ("workshop", "Taller", "Workshop", 7)

    def __init__(self, hub: Any, *, shell: Optional[Shell] = None, launcher: Any = None):
        super().__init__(hub)
        self.shell = shell or Shell(hub.config.data_dir)
        self.orders = Orders(self.shell, launcher or AgoraLauncher(hub), workshop=self.status, hold=self._hold, release=self._release, open_=self._open_node, emit=self._emit, notify=self._notify, lang=self._lang)
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._seen: tuple[float, dict[str, Any]] = (0.0, {})
        self._learned = False

    def start(self) -> None:
        if getattr(self.hub.config, "isolated", False) or self._thread:
            return
        self._thread = threading.Thread(target=self._run, name="hub-workshop", daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        self._stop.wait(20)                          # the rest of the Hub first
        while not self._stop.is_set():
            try:
                if self.orders.active():
                    self.orders.tick()
            except Exception:  # noqa: BLE001 - the watch goes on
                logger.exception("workshop orders")
            self._stop.wait(8 if self.orders.active() else 30)

    # ------------------------------------------------------------------ Prometheus
    def base(self) -> str:
        """Where Prometheus answers now: this computer, or the Spark it was moved to."""
        app = self.hub.get("prometheus") if hasattr(self.hub, "get") else None
        if app is None:
            return ""
        try:
            return str(getattr(self.hub.reachable(app), "url", "") or "")
        except Exception:  # noqa: BLE001 - a placement being read is not a reason to fail
            return str(getattr(app, "url", "") or "")

    def prometheus(self, tool: str, arguments: Optional[dict[str, Any]] = None, timeout: float = 30.0) -> dict[str, Any]:
        return workshop_relay.ask(self.base(), tool, arguments or {}, timeout)

    def status(self, *, fresh: bool = False) -> Optional[dict[str, Any]]:
        """What Prometheus says of the Sparks, None while it does not answer. Asked again after three seconds."""
        at, data = self._seen
        if fresh or time.monotonic() - at > 3:
            data = self.prometheus("workshop_status", timeout=25)
            self._seen = (time.monotonic(), data)
            if data.get("sparks") and not self._learned:
                self.shell.learn_sparks(data["sparks"])
                self._learned = True
        return data if data.get("sparks") else None

    def _hold(self, **row: Any) -> None:
        res = self.prometheus("workshop_hold", {**{k: v for k, v in row.items() if v is not None}, "ttl_s": 900}, timeout=15)
        if res.get("ok") is False:
            logger.info("workshop hold %s: %s", row.get("key"), res.get("error"))

    def _open_node(self, node: str) -> dict[str, Any]:
        """A Spark without a model for an order that has none; nothing is unloaded for it."""
        return self.prometheus("workshop_open", {"nodes": [node], "by": "hub"}, timeout=60)

    def _release(self, key: str) -> None:
        self.prometheus("workshop_release", {"key": key}, timeout=15)

    def _emit(self, kind: str, data: dict[str, Any]) -> None:
        try:
            self.hub.events.emit(f"hub.workshop.{kind}", data)
        except Exception:  # noqa: BLE001 - an event is a courtesy
            logger.debug("workshop event", exc_info=True)

    def _notify(self, title: str, body: str, *, key: str = "") -> None:
        notify = self.hub.facet("notify") if hasattr(self.hub, "facet") else None
        try:
            if notify is not None:
                url = str(getattr(self.hub.config, "url", "") or "").rstrip("/")
                notify.send(title, body, app="hub", group="workshop", dedupe_key=key, url=f"{url}/#hub/workshop" if url else "")
        except Exception:  # noqa: BLE001
            logger.debug("workshop notice", exc_info=True)

    def _lang(self) -> str:
        from .config import system_language

        chosen = str(getattr(self.hub.config, "language", "auto") or "auto")
        return chosen if chosen in ("es", "en") else system_language()

    # ------------------------------------------------------------------ what the page and the agents read
    def overview(self) -> dict[str, Any]:
        status = self.status()
        return {"ok": True, "now": time.time(), "prometheus": status or {"ok": False, "code": self._seen[1].get("code") or "", "error": self._seen[1].get("error") or "Prometheus does not answer / Prometheus no contesta"}, "base": self.base(),
                "orders": self.orders.list(), "copies": list(self.shell.copies().values()), "repos": self.shell.recent()}

    def brief(self, copy: str = "", lang: str = "") -> str:
        lang = lang if lang in ("es", "en") else self._lang()
        row = self.shell.copy(copy) if copy else None
        return workshop_brief.general(self.status(), copy=row, repos=sorted(self.shell.repos()), lang=lang)

    # ------------------------------------------------------------------ routes
    def get(self, req: Request) -> Optional[Any]:
        if req.path != ROUTE and not req.path.startswith(ROUTE + "/"):
            return None
        denied = deny_anonymous(req)
        if denied:
            return denied
        return self._safe(lambda: self._get(req, req.path[len(ROUTE):].strip("/").split("/")))

    def _get(self, req: Request, rest: list[str]) -> Any:
        if rest == [""]:
            return self.overview()
        if rest == ["status"]:                               # reading is a GET: a window that cannot write still shows the machines
            return self.status(fresh=True) or self._seen[1]
        if rest == ["providers"]:
            return {"ok": True, "providers": self.orders.launcher.providers()}
        if rest == ["brief"]:
            return Reply(body=self.brief(str(req.q("copy") or ""), str(req.q("lang") or "")).encode("utf-8"), content_type="text/markdown; charset=utf-8")
        if len(rest) == 2 and rest[0] == "orders":
            return {"ok": True, "order": self.orders.view(self.orders.get(rest[1]))}
        if len(rest) == 5 and rest[0] == "orders" and rest[3] == "shots":
            order = self.orders.get(rest[1])
            worker = next((w for w in order["workers"] if w["key"] == rest[2]), None)
            name = unquote(rest[4])
            if worker and name in worker["shots"]:
                path = self.orders.folder(order, worker) / name
                return Reply(body=path.read_bytes(), content_type=PICTURES.get(path.suffix.lower(), "application/octet-stream"))
        return {"ok": False, "status": 404, "error": "not found"}

    def post(self, req: Request) -> Optional[Any]:
        if not req.path.startswith(ROUTE + "/"):
            return None
        denied = deny_anonymous(req)
        if denied:
            return denied
        return self._safe(lambda: self._post(req, req.path[len(ROUTE):].strip("/").split("/")))

    def _post(self, req: Request, rest: list[str]) -> Any:
        body = req.body or {}
        if rest == ["call"]:
            name = str(body.get("name") or "")
            if not RELAYED.fullmatch(name):
                return {"ok": False, "status": 404, "error": "only the workshop tools"}
            return self.prometheus(name, body.get("arguments") if isinstance(body.get("arguments"), dict) else {}, timeout=900 if name.endswith(("_open", "_close")) else 60)
        if rest == ["orders", "plan"]:
            return {"ok": True, **self.orders.plan(str(body.get("goal") or ""), int(body.get("agents") or 1))}
        if rest == ["orders"]:
            return {"ok": True, "order": self.orders.create(body, by=str(req.caller() or ""), person=req.caller() == "ui")}
        if len(rest) == 3 and rest[0] == "orders":
            if rest[2] == "remove":
                return self.orders.remove(rest[1])
            return {"ok": True, "order": self.orders.decide(rest[1], rest[2], worker=str(body.get("worker") or ""), message=str(body.get("message") or ""))}
        if rest == ["progress"]:
            return self.orders.progress(str(body.get("copy") or ""), body.get("percent"), str(body.get("doing") or ""))
        if rest == ["deliver"]:
            return self.orders.deliver(str(body.get("copy") or ""), str(body.get("text") or ""), [str(s) for s in body.get("shots") or []], str(body.get("tests") or ""))
        return {"ok": False, "status": 404, "error": "not found"}

    @staticmethod
    def _safe(what: Callable[[], Any]) -> Any:
        try:
            return what()
        except WorkshopError as exc:
            return {"ok": False, "status": {"not_found": 404, "invalid": 400}.get(exc.code, 409), "code": exc.code, "error": str(exc), **exc.details}

    # ------------------------------------------------------------------ tools
    @classmethod
    def tools(cls) -> list[dict[str, Any]]:
        return TOOLS

    def handlers(self) -> dict[str, Any]:
        def safe(call: Callable[[dict[str, Any]], Any]) -> Callable[[dict[str, Any]], Any]:
            return lambda args: self._safe(lambda: call(args or {}))

        return {f"hub_workshop_{name}": safe(call) for name, call in {
            "status": self._t_status, "brief": lambda a: {"ok": True, "brief": self.brief(str(a.get("copy") or ""), str(a.get("lang") or ""))}, "open": self._t_open, "close": self._t_close, "copy": self._t_copy,
            "run": self._t_run, "bring": self._t_bring, "send": self._t_send, "orders": self._t_orders, "decide": self._t_decide, "report": self._t_report, "job": self._t_job}.items()}

    def _t_status(self, a: dict[str, Any]) -> dict[str, Any]:
        status = self.status(fresh=True)
        if not status:
            return {"ok": False, "code": "prometheus_unavailable", "error": self._seen[1].get("error")}
        sparks = [{"id": s["id"], "name": s["name"], "mode": s["mode"], "working": s.get("working"), "reserved": (s.get("reserved") or {}).get("en"), "agents": s.get("agents"), "free_gb": round(((s.get("memory") or {}).get("available") or 0) / 1e9),
                   "cpu": s.get("cpu"), "gpu": s.get("gpu"), "temp_c": s.get("temp_c"), "work": s.get("work"), "model": (s.get("model") or {}).get("title"), "doing": [{k: d.get(k) for k in ("kind", "name", "what", "progress")} for d in s["doing"][:12]]} for s in status["sparks"]]
        op = status.get("operation") or {}
        return {"ok": True, "mode": status["mode"], "sparks": sparks, "returns": status.get("returns"), "demand": status.get("demand"), "limits": status.get("limits"),
                "operation": {k: op.get(k) for k in ("kind", "state", "progress", "left_s", "error", "answer")} if op else None, "model": {k: (status.get("model") or {}).get(k) for k in ("recipe", "title", "state", "load_s")},
                "jobs": [{k: t.get(k) for k in ("id", "kind", "title", "state", "progress", "node_name", "waiting")} for t in (status.get("tasks") or {}).get("active") or []],
                "orders": [{"id": o["id"], "title": o["title"], "state": o["state"], "agents": [{k: w.get(k) for k in ("key", "state", "node_name", "progress", "doing")} for w in o["workers"]]} for o in self.orders.list(limit=12)]}

    def _t_open(self, a: dict[str, Any]) -> dict[str, Any]:
        returns = {k: a[k] for k in ("at", "idle", "idle_min", "demand") if a.get(k) not in (None, "", False)}
        if a.get("preview"):
            return self.prometheus("workshop_plan", {"action": "open", "nodes": a.get("nodes"), "rest": a.get("rest") or ""}, timeout=60)
        return self.prometheus("workshop_open", {"nodes": a.get("nodes"), "rest": a.get("rest") or "", "returns": returns or None, "by": "hub", "wait": bool(a.get("wait"))}, timeout=3600 if a.get("wait") else 60)

    def _t_close(self, a: dict[str, Any]) -> dict[str, Any]:
        grace = {"grace_s": a["grace_s"]} if a.get("grace_s") is not None else {}
        if a.get("nodes"):                                   # only those, and nothing is loaded: a Prometheus that cannot do it refuses the plan
            plan = self.prometheus("workshop_plan", {"action": "leave", "nodes": a["nodes"], **grace}, timeout=60)
            if a.get("preview") or plan.get("ok") is False or plan.get("error"):
                return plan
            return self.prometheus("workshop_close", {"load": False, "nodes": a["nodes"], **grace, "by": "hub", "wait": bool(a.get("wait"))}, timeout=3600 if a.get("wait") else 90)
        args = {"recipe": a.get("recipe") or "", **grace}
        if a.get("preview"):
            return self.prometheus("workshop_plan", {"action": "close", **args}, timeout=60)
        return self.prometheus("workshop_close", {**args, "by": "hub", "wait": bool(a.get("wait"))}, timeout=3600 if a.get("wait") else 90)

    def _t_copy(self, a: dict[str, Any]) -> dict[str, Any]:
        if a.get("action") == "drop":
            gone = self.shell.drop(str(a.get("copy") or ""), force=bool(a.get("force")))
            if gone.get("ok"):
                self._release(str(a["copy"]).lstrip("@"))
            return gone
        if a.get("action") == "align":
            return self.shell.catch_up(str(a.get("copy") or ""))
        row = self.shell.carry(str(a.get("repo") or ""), str(a.get("copy") or ""), a.get("node") or None, by=str(a.get("who") or ""))
        self._hold(key=row["copy"], node=row["spark"], who=str(a.get("who") or row["copy"]), what=str(a.get("what") or ""))
        return {"ok": True, **{k: row[k] for k in ("copy", "repo", "spark", "spark_name", "folder", "branch", "ports", "data", "new", "pc_tip", "pc_dirty", "ahead", "behind")},
                "how": "hub_workshop_run {copy, command}; hub_workshop_bring {copy, tests} when it is ready; hub_workshop_brief {copy} explains everything."}

    def _t_run(self, a: dict[str, Any]) -> dict[str, Any]:
        copy = self.shell.copy(str(a["copy"])) if a.get("copy") else None
        node = copy["spark"] if copy else self.shell.spark(a.get("node"))["id"]
        if a.get("name"):
            if not copy:
                raise WorkshopError("Something left running belongs to a copy: give copy.", "invalid")
            op = "stop" if a.get("stop") else "start" if a.get("command") else "look"
            return {"ok": True, **self.shell.ask(node, op, copy=copy["copy"], name=str(a["name"]), command=str(a.get("command") or ""), port=a.get("port"), wait_s=20 if a.get("port") else 3)}
        if not str(a.get("command") or "").strip():
            raise WorkshopError("command is missing", "invalid")
        done = self.shell.run(node, str(a["command"]), copy=copy, timeout=min(max(float(a.get("timeout_s") or 600), 5), 3600))
        out, most = done.out, 16000
        return {"ok": done.ok, "rc": done.rc, "output": out if len(out) <= most else out[:4000] + f"\n[… {len(out) - most} characters …]\n" + out[-(most - 4000):]}

    def _t_bring(self, a: dict[str, Any]) -> dict[str, Any]:
        return self.shell.integrate(str(a.get("copy") or ""), tests=str(a.get("tests") or ""), dist=a.get("dist"))

    def _t_report(self, a: dict[str, Any]) -> dict[str, Any]:
        copy = str(a.get("copy") or "")
        if a.get("delivery"):
            return self.orders.deliver(copy, str(a["delivery"]), [str(s) for s in a.get("shots") or []], str(a.get("tests") or ""))
        return self.orders.progress(copy, a.get("percent"), str(a.get("doing") or ""))

    def _t_send(self, a: dict[str, Any]) -> dict[str, Any]:
        if a.get("providers"):
            return {"ok": True, "providers": self.orders.launcher.providers()}
        order = self.orders.create(a, by="agent")
        return {"ok": True, "order": order["id"], "title": order["title"], "agents": [{"key": w["key"], "part": w["part"], "state": w["state"]} for w in order["workers"]], "follow": "hub_workshop_orders {id}"}

    def _t_orders(self, a: dict[str, Any]) -> dict[str, Any]:
        if a.get("id"):
            return {"ok": True, "order": self.orders.view(self.orders.get(str(a["id"])))}
        return {"ok": True, "orders": self.orders.list(limit=int(a.get("limit") or 20))}

    def _t_decide(self, a: dict[str, Any]) -> dict[str, Any]:
        return {"ok": True, "order": self.orders.decide(str(a.get("id") or ""), str(a.get("decision") or ""), worker=str(a.get("worker") or ""), message=str(a.get("message") or ""), wait=bool(a.get("wait")))}

    def _t_job(self, a: dict[str, Any]) -> dict[str, Any]:
        action = a.get("action") or ("start" if a.get("kind") else "get" if a.get("id") else "list")
        if action == "kinds":
            return self.prometheus("workshop_kinds")
        if action == "start":
            inputs = []
            for item in a.get("inputs") or []:
                path = Path(str(item)) if isinstance(item, str) else None
                inputs.append(self._upload(path) if path is not None and path.is_file() else item)
            return self.prometheus("workshop_task_start", {"kind": a.get("kind"), "inputs": inputs, "params": a.get("params") or {}, "node": a.get("node") or "", "title": a.get("title") or "", "by": "hub"}, timeout=120)
        if action == "list":
            return self.prometheus("workshop_tasks", {"limit": int(a.get("limit") or 20)})
        res = self.prometheus({"get": "workshop_task_get", "cancel": "workshop_task_cancel", "retry": "workshop_task_retry", "remove": "workshop_task_remove"}.get(action, "workshop_task_get"), {"task": a.get("id")}, timeout=60)
        if action == "get" and a.get("save_to") and res.get("state") == "done":
            res["saved"] = self._download(res, Path(str(a["save_to"])))
        return res

    def _upload(self, path: Path) -> str:
        from ..workshop import upload

        return upload(self.base(), path)

    def _download(self, task: dict[str, Any], folder: Path) -> list[str]:
        from ..workshop import download

        return [str(p) for p in download(self.base(), task, folder)]


_TEXT, _FLAG, _LIST = {"type": "string"}, {"type": "boolean"}, {"type": "array", "items": {"type": "string"}}


def _tool(name: str, description: str, /, required: tuple[str, ...] = (), read: bool = False, **properties: Any) -> dict[str, Any]:
    row = {"name": f"hub_workshop_{name}", "description": description, "inputSchema": {"type": "object", "properties": properties, "additionalProperties": False, **({"required": list(required)} if required else {})}}
    return {**row, "annotations": {"readOnlyHint": True}} if read else row


TOOLS: list[dict[str, Any]] = [
    _tool("status", "What each Spark is for now (the language model or a workshop), what runs there, orders and heavy jobs / modo taller, estado de las Sparks.\n"
          "mode: model, loading, unloading, workshop, preparing, closing, free, offline; all measured. Keywords: taller, sparks libres, encargos, agentes en marcha.", read=True),
    _tool("brief", "Everything needed to work in the workshop, written now: machines with room, commands, limits and rules / instrucciones completas del taller.\n"
          "Read it first when you are asked to work on the Sparks: nobody has to explain anything else. copy: the sheet of that copy.", read=True, copy=_TEXT, lang={**_TEXT, "enum": ["es", "en"]}),
    _tool("open", "Turn Sparks into a workshop: unload the model and get them ready / pasar a taller, descargar el modelo.\n"
          "preview=true first: it says who is using the model and what is unloaded; tell the person. The model comes back at a time (07:00), when idle, on demand, or when closed. rest: recipe for the other Sparks.",
          nodes=_LIST, preview=_FLAG, at={**_TEXT, "description": "HH:MM the model comes back"}, idle=_FLAG, idle_min={"type": "number"}, demand=_FLAG, rest=_TEXT, wait=_FLAG),
    _tool("close", "Load the model again: warns, stops what is left in the workshop, frees the memory, loads and checks it answers / volver al modelo, cargarlo otra vez.\n"
          "preview=true says what would be stopped and how long it takes. nodes: close only the workshop of those Sparks and load nothing / cerrar un taller sin cargar el modelo.", nodes=_LIST, recipe=_TEXT, grace_s={"type": "number"}, preview=_FLAG, wait=_FLAG),
    _tool("copy", "Your own copy of a repository on a Spark, with its branch, a hundred ports and a data folder / llevar código al taller.\n"
          "Again with the same copy: the newest code of the PC in its branch pc. action align: puts it under your commits; drop: deletes the copy (force if it has unsaved commits). Then hub_workshop_run.",
          repo={**_TEXT, "description": "hub, writer, prometheus…"}, copy={**_TEXT, "description": "its name; use yours: writer-notes"}, node={**_TEXT, "description": "spark2; empty = the one with fewer copies"}, who=_TEXT, what=_TEXT,
          action={**_TEXT, "enum": ["carry", "align", "drop"]}, force=_FLAG),
    _tool("run", "Run a bash script on a Spark, in a copy, and give its output / ejecutar en el taller.\n"
          "In a copy it has $COPIA, $PUERTO (first of its ports) and $DATOS. With name it is left running: name + command starts it, name alone shows its log, name + stop ends it. Heavy commands go behind `pesado`.",
          copy=_TEXT, node=_TEXT, command=_TEXT, timeout_s={"type": "number"}, name=_TEXT, port={"type": "integer"}, stop=_FLAG),
    _tool("bring", "Take the commits of a copy to the PC's main branch and to GitHub: aligns, tests and only then moves it / integrar, traer al PC.\n"
          "Stops, changing nothing, on a conflict or when tests fail. dist: built folders that are not in git (client/dist).", required=("copy",), copy=_TEXT, tests={**_TEXT, "description": "bash command that must pass"}, dist=_LIST),
    _tool("send", "Send agents to work on the Sparks / mandar agentes al taller, encargo.\n"
          "goal: what is wanted; each line that begins with «- » is one agent's part. repos: ids. They get their copy, ports and instructions, and hand in a branch for the person to keep or discard. Without a workshop, a Spark that has no model is opened for it. "
          "providers=true lists who can be sent, with models and quota left.",
          goal=_TEXT, repos=_LIST, agents={"type": "integer", "minimum": 1, "maximum": 24, "description": "without parts: how many do the same, to choose"}, provider={**_TEXT, "enum": ["claude", "codex", "cursor", "faustus"]}, model=_TEXT, effort=_TEXT,
          until={**_TEXT, "description": "HH:MM"}, tests={**_TEXT, "description": "bash command that must pass before keeping"}, title=_TEXT, node=_TEXT, providers=_FLAG),
    _tool("orders", "Orders of the workshop and how their agents are doing; id: one whole, with commits and delivery / encargos en marcha.", read=True, id=_TEXT, limit={"type": "integer"}),
    _tool("decide", "Keep, discard, stop or continue what an order's agents did / conservar o descartar un encargo.\n"
          "Only when the person said it. keep: tests, commits to the PC's main branch and GitHub. continue: the same agent goes on with message.", required=("id", "decision"), id=_TEXT,
          decision={**_TEXT, "enum": ["keep", "discard", "stop", "continue"]}, worker={**_TEXT, "description": "only that agent"}, message=_TEXT, wait=_FLAG),
    _tool("report", "For an agent of an order: say how it goes, or hand it in / avance y entrega de un encargo.\n"
          "percent and doing are what the person sees on the page. delivery: what was done, tested and is missing, in Markdown; with it the work ends.", required=("copy",), copy=_TEXT, percent={"type": "number"}, doing=_TEXT,
          delivery=_TEXT, shots={**_LIST, "description": "pictures on this PC"}, tests={**_TEXT, "description": "what the tests said"}),
    _tool("job", "Heavy work without an agent: 3D mesh from a picture, pictures, transcription, video, Blender render, slicing, a script / trabajo pesado en la GPU.\n"
          "action kinds lists what each takes. kind + inputs (a file of this PC, spark2:/path or a URL) + params starts one; id shows it; save_to brings its files. Also cancel, retry, remove.",
          action={**_TEXT, "enum": ["kinds", "start", "get", "list", "cancel", "retry", "remove"]}, kind=_TEXT, inputs=_LIST, params={"type": "object"}, node=_TEXT, title=_TEXT, id=_TEXT, save_to=_TEXT, limit={"type": "integer"}),
]

FACET = WorkshopFacet
__all__ = ["WorkshopFacet"]

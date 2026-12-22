"""Orders of the workshop: something wanted of one or more repositories, given to agents that work on the Sparks, until the person keeps it or not.

An order becomes one **worker** per part (each line of the goal that begins with a dash) or, without parts, as many agents as asked doing the same
to choose from. Each worker gets a Spark with room, its own copy of every repository with ports and data, and a sheet with only what it needs
(``workshop_brief.assignment``). The agent itself is started by the Agora's console, with the provider, model and way of working the person already
uses there. It says how it goes and hands in with ``taller``; a worker that ends without handing in is collected as it is.

* **keep**: the newest code of the PC goes under its commits, the tests of the order run, and its commits go to the PC's branch and to GitHub.
* **discard**: its session stops and its copies are deleted.

State in ``<data>/workshop/orders.json``; deliveries and pictures in ``<data>/workshop/orders/<order>/<copy>/``."""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import threading
import time
from pathlib import Path
from typing import Any, Callable, Optional

from ..ids import new_id
from . import workshop_brief
from .workshop_shell import Shell, WorkshopError, slug

logger = logging.getLogger("hoard_hub.workshop")
MAX_AGENTS, KEEP = 24, 200
LIVE = ("waiting", "preparing", "working")
CURSOR = r"E:\Development\IA\Agents\cursor\runtime\dist-package"            # where the Agora runs it from
SIGN_IN = {"claude": {"es": "Abre Claude Code en el PC e inicia sesión con /login", "en": "Open Claude Code on the PC and sign in with /login"},
           "codex": {"es": "En una consola del PC: codex login", "en": "In a console of the PC: codex login"},
           "cursor": {"es": rf"En una consola del PC: {CURSOR}\node.exe {CURSOR}\index.js login", "en": rf"In a console of the PC: {CURSOR}\node.exe {CURSOR}\index.js login"},
           "faustus": {"es": "Abre Faustus y carga o elige un modelo", "en": "Open Faustus and load or choose a model"}}
OVER = ("kept", "discarded", "stopped", "failed")
HOLD_EVERY_S = 240.0
PART = re.compile(r"^\s*(?:[-*•–]|\d{1,2}[.)])\s+(.{3,})$")


def parts_of(goal: str) -> tuple[str, list[str]]:
    """``(what is common, the parts)``: every line that begins with a dash or a number is one agent's; fewer than two are just text."""
    rows, parts = goal.replace("\r\n", "\n").split("\n"), []
    common = []
    for line in rows:
        m = PART.match(line)
        if m:
            parts.append(m[1].strip())
        elif parts and line.startswith(("  ", "\t")) and line.strip():
            parts[-1] += "\n" + line.strip()              # a line further in goes on with the part above
        else:
            common.append(line)
    return ("\n".join(common).strip(), parts) if len(parts) > 1 else (goal.strip(), [])


class Orders:
    def __init__(self, shell: Shell, launcher: Any, *, workshop: Callable[[], Optional[dict[str, Any]]], hold: Callable[..., None] = lambda **k: None, release: Callable[[str], None] = lambda key: None,
                 open_: Callable[[str], dict[str, Any]] = lambda node: {"ok": False},
                 emit: Callable[[str, dict[str, Any]], None] = lambda kind, data: None, notify: Callable[..., None] = lambda *a, **k: None, clock: Callable[[], float] = time.time, lang: Callable[[], str] = lambda: "es"):
        self.shell, self.launcher, self.workshop = shell, launcher, workshop
        self.hold, self.release, self.emit, self.notify, self.clock, self.lang = hold, release, emit, notify, clock, lang
        self.open, self._open_again = open_, 0.0
        self.path = shell.folder / "orders.json"
        self._lock = threading.RLock()
        self._busy: set[str] = set()
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raw = {}
        self.orders: dict[str, dict[str, Any]] = {o["id"]: o for o in raw.get("orders") or []}
        for o in self.orders.values():
            for w in o["workers"]:
                if w["state"] == "preparing":
                    w["state"] = "waiting"
                w["moving"] = ""

    def _save(self) -> None:
        with self._lock:
            rows = sorted(self.orders.values(), key=lambda o: -o["created"])[:KEEP]
            self.orders = {o["id"]: o for o in rows}
            self.shell._keep("orders.json", {"orders": rows})

    # ------------------------------------------------------------------ asking
    def plan(self, goal: str, agents: int = 1) -> dict[str, Any]:
        common, parts = parts_of(goal)
        return {"parts": parts, "agents": len(parts) or max(1, min(int(agents or 1), MAX_AGENTS)), "common": common}

    def create(self, args: dict[str, Any], *, by: str = "", person: bool = False) -> dict[str, Any]:
        goal = str(args.get("goal") or "").strip()
        if len(goal) < 8:
            raise WorkshopError("Say what is wanted. / Di qué se quiere.", "invalid")
        repos = [self.shell.repo(str(r))[0] for r in args.get("repos") or []]
        if not repos:
            raise WorkshopError("Choose at least one repository. / Elige al menos un repositorio.", "invalid")
        plan = self.plan(goal, int(args.get("agents") or 1))
        if plan["agents"] > MAX_AGENTS:
            raise WorkshopError(f"At most {MAX_AGENTS} agents in one order. / Como mucho, {MAX_AGENTS} agentes por encargo.", "invalid")
        provider, model, effort = (str(args.get(k) or "").strip() for k in ("provider", "model", "effort"))
        provider = provider.lower() or "claude"
        problem = self.launcher.problem(provider, model, effort, person=person)
        if problem:
            raise WorkshopError(problem, "unavailable")
        if args.get("node"):
            self.shell.spark(args["node"])
        title = str(args.get("title") or "").strip() or re.split(r"(?<=[.!?:])\s|\n", plan["common"] or plan["parts"][0])[0].rstrip(".:")[:90]
        until = args.get("until")
        order = {"id": new_id("wo"), "title": title, "goal": plan["common"] or title, "repos": list(dict.fromkeys(repos)), "provider": provider, "model": model, "effort": effort,
                 "until": self._until(until), "tests": str(args.get("tests") or "").strip()[:400], "node": str(args.get("node") or ""), "by": by[:80], "person": bool(person), "created": self.clock(), "workers": []}
        base, taken = slug(title)[:22].strip("-") or "encargo", set(self.shell.copies()) | {w["key"] for o in self.orders.values() for w in o["workers"]}
        for i in range(plan["agents"]):
            part = plan["parts"][i] if plan["parts"] else ""
            stem = (slug(part)[:22].strip("-") if part else base) or base
            key, n = stem if plan["parts"] or plan["agents"] == 1 else f"{stem}-{i + 1}", 2
            while key in taken or any(f"{r}-{key}" in taken for r in order["repos"]):
                key, n = f"{stem}-{n}", n + 1
            taken.add(key)
            order["workers"].append({"key": key, "name": key, "part": part, "state": "waiting", "why": None, "node": "", "copies": [], "worker": "", "session": "", "progress": None, "doing": "", "at": self.clock(),
                                     "started": None, "ended": None, "commits": [], "stat": "", "delivery": "", "shots": [], "error": "", "moving": "", "dirty": 0})
        with self._lock:
            self.orders[order["id"]] = order
            self._save()
        self.emit("order.created", {"id": order["id"], "title": title, "agents": len(order["workers"]), "repos": order["repos"]})
        threading.Thread(target=self.tick, name="workshop-orders", daemon=True).start()
        return self.view(order)

    def _until(self, value: Any) -> Optional[float]:
        if value in (None, ""):
            return None
        if isinstance(value, (int, float)):
            return float(value)
        m = re.fullmatch(r"(\d{1,2}):(\d{2})", str(value).strip())
        if not m:
            raise WorkshopError("until is HH:MM. / hasta es HH:MM.", "invalid")
        now = time.localtime(self.clock())
        at = time.mktime((now.tm_year, now.tm_mon, now.tm_mday, int(m[1]), int(m[2]), 0, 0, 0, -1))
        return at if at > self.clock() else time.mktime((now.tm_year, now.tm_mon, now.tm_mday + 1, int(m[1]), int(m[2]), 0, 0, 0, -1))

    def get(self, order_id: str) -> dict[str, Any]:
        order = self.orders.get(str(order_id or ""))
        if not order:
            raise WorkshopError(f"There is no order {order_id!r}. / No hay un encargo {order_id!r}.", "not_found")
        return order

    def _find(self, key: str) -> tuple[dict[str, Any], dict[str, Any]]:
        """A worker by its key or by the name of one of its copies."""
        for order in self.orders.values():
            for w in order["workers"]:
                if key == w["key"] or key in w["copies"]:
                    return order, w
        raise WorkshopError(f"No order has {key!r}. / Ningún encargo tiene {key!r}.", "not_found")

    # ------------------------------------------------------------------ where
    def place(self, order: dict[str, Any], status: Optional[dict[str, Any]]) -> tuple[Optional[str], Optional[dict[str, str]]]:
        """The Spark a worker goes to now, or why it waits."""
        if not status or not status.get("sparks"):
            return None, {"es": "Prometheus no contesta", "en": "Prometheus does not answer"}
        most = (status.get("limits") or {}).get("agents") or 16
        coming: dict[str, int] = {}
        for o in self.orders.values():
            for w in o["workers"]:
                if w["state"] == "preparing":
                    coming[w["node"]] = coming.get(w["node"], 0) + 1
        want = self.shell.spark(order["node"])["id"] if order.get("node") else ""
        shops = [s for s in status["sparks"] if s["mode"] == "workshop" and not s.get("reserved") and (not want or s["id"] == want)]
        op = status.get("operation") or {}
        if not shops:
            if op.get("state") == "running" and op.get("kind") == "open":
                return None, {"es": "Se prepara la Spark", "en": "The Spark is getting ready"}
            if want and not any(s["id"] == want and s["mode"] == "free" for s in status["sparks"]) or not self.loose(status):
                return None, {"es": "Espera a que haya una Spark sin modelo: pásala a taller", "en": "Waiting for a Spark without a model: turn one into a workshop"}
            return None, {"es": "Se prepara la Spark", "en": "The Spark is getting ready"}
        room = [s for s in shops if (s.get("agents") or 0) + coming.get(s["id"], 0) < most]
        if not room:
            return None, {"es": f"Las Sparks en taller ya tienen {most} agentes cada una", "en": f"The Sparks of the workshop already have {most} agents each"}
        free = [s for s in room if ((s.get("memory") or {}).get("available") or 99e9) > 6e9]
        if not free:
            return None, {"es": "Falta memoria libre en las Sparks en taller", "en": "The Sparks of the workshop are short of memory"}
        return min(free, key=lambda s: ((s.get("agents") or 0) + coming.get(s["id"], 0), s["id"]))["id"], None

    @staticmethod
    def loose(status: Optional[dict[str, Any]], want: str = "") -> list[str]:
        """Sparks without a model that nobody made a workshop, the freest first. An order opens one by itself: nothing is unloaded, so there is nobody to ask."""
        free = [s for s in (status or {}).get("sparks") or [] if s["mode"] == "free" and not s.get("reserved") and (not want or s["id"] == want)]
        return [s["id"] for s in sorted(free, key=lambda s: (s.get("working") or 0, -((s.get("memory") or {}).get("available") or 0), s["id"]))]

    def _open_one(self, order: dict[str, Any], status: Optional[dict[str, Any]]) -> Optional[dict[str, str]]:
        """No open Spark takes this order: open one that has no model. What it says when it cannot, None when there is nothing to open."""
        if not status or ((status.get("operation") or {}).get("state") == "running"):
            return None
        want = self.shell.spark(order["node"])["id"] if order.get("node") else ""
        loose = self.loose(status, want)
        if not loose or self.clock() < self._open_again:
            return None
        self._open_again = self.clock() + 60
        res = self.open(loose[0])
        if res.get("ok") is False or res.get("error"):
            self._open_again = self.clock() + 300
            said = str(res.get("error") or "")[:200]
            return {"es": f"No se ha podido preparar la Spark: {said}", "en": f"The Spark could not be prepared: {said}"}
        status["operation"] = {"kind": "open", "state": "running", "nodes": [loose[0]]}
        return None

    # ------------------------------------------------------------------ the clock
    def active(self) -> bool:
        return any(w["state"] in LIVE for o in self.orders.values() for w in o["workers"])

    def tick(self) -> None:
        with self._lock:
            waiting = [(o, w) for o in sorted(self.orders.values(), key=lambda o: o["created"]) for w in o["workers"] if w["state"] == "waiting"]
            working = [(o, w) for o in self.orders.values() for w in o["workers"] if w["state"] == "working"]
        if waiting:
            status, stuck = self.workshop(), []
            for order, w in waiting:
                with self._lock:
                    if w["state"] != "waiting":
                        continue
                    if order.get("until") and self.clock() > order["until"]:
                        w.update(state="stopped", error="", ended=self.clock(), why={"es": "Se acabó el plazo antes de empezar", "en": "The time ran out before it began"})
                        continue
                    node, why = self.place(order, status)
                    w["why"] = why
                    if not node:
                        stuck.append((order, w))
                        continue
                    w.update(state="preparing", node=node, why=None)
                threading.Thread(target=self._launch, args=(order, w, status), name=f"workshop-{w['key']}", daemon=True).start()
            for order, w in stuck:                                   # outside the lock: Prometheus is asked
                w["why"] = self._open_one(order, status) or w["why"]
            self._save()
        for order, w in working:
            self._follow(order, w)

    def _launch(self, order: dict[str, Any], w: dict[str, Any], status: Optional[dict[str, Any]]) -> None:
        try:
            copies = []
            for repo in order["repos"]:
                w["doing"] = f"{repo}…"
                copies.append(self.shell.carry(repo, f"{repo}-{w['key']}", w["node"], by=w["name"]))
                w["copies"] = [c["copy"] for c in copies]
                if w["state"] != "preparing":                    # stopped meanwhile
                    return
            lang = self.lang()
            sheet = workshop_brief.assignment(order, w, copies, self.workshop() or status, lang=lang)
            folder = self.folder(order, w)
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "ENCARGO.md").write_text(sheet, encoding="utf-8")
            done = self.launcher.start(provider=order["provider"], model=order["model"], effort=order["effort"], name=f"{order['provider']}-{w['key']}"[:41].rstrip("-."), task=sheet, person=order.get("person"))
            if not done.get("ok"):
                raise WorkshopError(str(done.get("error") or "the agent did not start"), "launch")
            with self._lock:
                w.update(state="working", worker=done["worker"], session=done.get("session") or "", started=self.clock(), doing="", at=self.clock(), held=0.0)
                self._save()
            self.emit("order.started", {"id": order["id"], "worker": w["key"], "node": w["node"]})
            self._keep_hold(order, w)
        except Exception as exc:  # noqa: BLE001 - the page says why it did not start
            logger.info("workshop order %s: %s", w["key"], exc)
            with self._lock:
                w.update(state="failed", error=str(exc)[:500], ended=self.clock(), doing="")
                self._save()

    def folder(self, order: dict[str, Any], w: dict[str, Any]) -> Path:
        return self.shell.folder / "orders" / order["id"] / w["key"]

    def _keep_hold(self, order: dict[str, Any], w: dict[str, Any]) -> None:
        w["held"] = self.clock()
        self.hold(key=(w["copies"] or [w["key"]])[0], node=w["node"], who=w["name"], what=w.get("doing") or w.get("part") or order["title"], progress=w.get("progress"), until=order.get("until"))

    def _follow(self, order: dict[str, Any], w: dict[str, Any]) -> None:
        now = self.launcher.state(w["worker"])
        if now is None:
            return
        w["session"] = now.get("session") or w["session"]
        if now["active"]:
            if order.get("until") and self.clock() > order["until"] + 300:
                self.launcher.stop(w["worker"])                  # five minutes of courtesy over the hour given
                self._collect(order, w, {"es": "Se acabó el plazo", "en": "The time ran out"})
            elif self.clock() - (w.get("held") or 0) > HOLD_EVERY_S:
                self._keep_hold(order, w)
            return
        self._collect(order, w, None, detail=now.get("detail") or "", result=now.get("result") or "")

    def _collect(self, order: dict[str, Any], w: dict[str, Any], why: Optional[dict[str, str]], *, detail: str = "", result: str = "") -> None:
        """The session ended without handing in: what is in its copies is the delivery, or the reason why there is none."""
        with self._lock:
            if w["state"] != "working":
                return
            w["state"] = "collecting"
        try:
            self._gather(w)
        except WorkshopError as exc:
            logger.info("collect %s: %s", w["key"], exc)
        with self._lock:
            w["delivery"] = w["delivery"] or result[:20000]
            w.update(state="delivered" if w["commits"] or w["delivery"] else "failed", ended=self.clock(), why=why, error="" if w["commits"] or w["delivery"] else detail[:500])
            self._save()
        self._told(order, w)

    def _gather(self, w: dict[str, Any]) -> None:
        commits, stats, dirty = [], [], 0
        for copy in w["copies"]:
            row = self.shell.copy(copy)
            got = self.shell.ask(row["spark"], "handover", copy=copy)
            commits += [{**c, "copy": copy, "repo": row["repo"]} for c in got["commits"]]
            stats.append(got["stat"])
            dirty += got["dirty"]
            w["delivery"] = w["delivery"] or got.get("delivery") or ""
        w.update(commits=commits, stat="\n".join(s for s in stats if s), dirty=dirty)

    def _told(self, order: dict[str, Any], w: dict[str, Any]) -> None:
        self.release((w["copies"] or [w["key"]])[0])
        self.emit(f"order.{w['state']}", {"id": order["id"], "worker": w["key"], "title": order["title"], "commits": len(w["commits"])})
        if all(x["state"] not in LIVE and x["state"] != "collecting" for x in order["workers"]):
            done = sum(x["state"] == "delivered" for x in order["workers"])
            es = self.lang() == "es"
            self.notify(order["title"], (f"{done} de {len(order['workers'])} entregados: conservar o descartar" if es else f"{done} of {len(order['workers'])} handed in: keep or discard") if len(order["workers"]) > 1 else
                        (("Entregado: conservar o descartar" if es else "Handed in: keep or discard") if done else (w["error"] or ("No ha entregado nada" if es else "It handed in nothing"))), key=f"workshop:{order['id']}")

    # ------------------------------------------------------------------ what the agents say (through ``taller``)
    def progress(self, copy: str, percent: Optional[float], doing: str) -> dict[str, Any]:
        order, w = self._find(copy)
        with self._lock:
            if percent is not None:
                w["progress"] = max(0.0, min(1.0, float(percent) / 100 if float(percent) > 1 else float(percent)))
            w.update(doing=doing.strip()[:300] or w["doing"], at=self.clock())
            self._save()
        if w["state"] == "working":
            self._keep_hold(order, w)
        return {"ok": True, "order": order["id"], "worker": w["key"], "until": order.get("until")}

    def deliver(self, copy: str, text: str, shots: Optional[list[str]] = None, tests: str = "") -> dict[str, Any]:
        order, w = self._find(copy)
        self._gather(w)
        kept, folder = [], self.folder(order, w)
        folder.mkdir(parents=True, exist_ok=True)
        for shot in (shots or [])[:20]:
            if Path(shot).is_file() and Path(shot).suffix.lower() in (".png", ".jpg", ".jpeg", ".webp"):
                target = folder / f"{len(kept) + 1:02d}-{Path(shot).name}"
                shutil.copyfile(shot, target)
                kept.append(target.name)
        (folder / "ENTREGA.md").write_text(text, encoding="utf-8")
        with self._lock:
            w.update(delivery=text[:40000], shots=kept or w["shots"], tests=tests[:2000], state="delivered", progress=1.0, doing="", ended=self.clock(), at=self.clock(), error="", why=None)
            self._save()
        self._told(order, w)
        return {"ok": True, "order": order["id"], "commits": len(w["commits"]), "dirty": w["dirty"], "shots": len(kept),
                **({"warning": f"{w['dirty']} files are not committed: they do not count. / Hay {w['dirty']} ficheros sin commit: no cuentan."} if w["dirty"] else {})}

    # ------------------------------------------------------------------ what the person decides
    def decide(self, order_id: str, decision: str, *, worker: str = "", message: str = "", wait: bool = False) -> dict[str, Any]:
        order = self.get(order_id)
        rows = [w for w in order["workers"] if not worker or worker == w["key"]]
        if not rows:
            raise WorkshopError(f"{order['title']} has no {worker!r}. / {order['title']} no tiene {worker!r}.", "not_found")
        if decision == "keep":
            rows = [w for w in rows if w["state"] in ("delivered", "conflict", "tests_failed") and not w["moving"]]
            act = self._keep_worker
        elif decision == "discard":
            rows = [w for w in rows if w["state"] not in ("kept", "discarded") and not w["moving"]]
            act = self._discard_worker
        elif decision == "stop":
            rows = [w for w in rows if w["state"] in LIVE]
            act = self._stop_worker
        elif decision == "continue":
            rows = [w for w in rows if w["state"] not in (*LIVE, "kept", "discarded", "collecting") and w["worker"]]
            act = lambda o, w: self._continue_worker(o, w, message)  # noqa: E731
        else:
            raise WorkshopError("decision is keep, discard, stop or continue.", "invalid")
        if not rows:
            raise WorkshopError("There is nothing to do that to. / No hay a qué hacérselo.", "invalid")
        for w in rows:
            w["moving"] = decision

        def run() -> None:
            for w in rows:                                       # one after another: each one goes on top of the one before
                try:
                    act(order, w)
                except Exception as exc:  # noqa: BLE001 - shown on the page
                    w["error"] = str(exc)[:600]
                    if isinstance(exc, WorkshopError) and exc.code in ("conflict", "tests_failed"):
                        w["state"] = exc.code
                finally:
                    w["moving"] = ""
                    self._save()

        thread = threading.Thread(target=run, name=f"workshop-{decision}", daemon=True)
        thread.start()
        if wait:
            thread.join(1800)
        return self.view(order)

    def _keep_worker(self, order: dict[str, Any], w: dict[str, Any]) -> None:
        w["error"], brought = "", []
        for copy in w["copies"]:
            if not any(c["copy"] == copy for c in w["commits"]) and w["commits"]:
                continue                                         # a repository it did not need to touch
            done = self.shell.integrate(copy, tests=order.get("tests") or "")
            if done.get("step") == "tests":
                raise WorkshopError(f"The tests do not pass. / Las pruebas no pasan.\n{done['output'][-500:]}", "tests_failed")
            if not done["ok"]:
                files = ", ".join(done.get("files") or [row[3:] for row in done.get("dirty_files") or []])
                raise WorkshopError(f"It clashes with the newest code in {files}. / Choca con lo nuevo del PC en {files}." if done.get("code") == "conflict" else f"There are files without a commit: {files}. / Hay ficheros sin commit: {files}.", "conflict")
            brought += done["commits"]
        for copy in list(w["copies"]):
            self.shell.drop(copy, force=True)
        w.update(state="kept", brought=brought, decided=self.clock())
        self.emit("order.kept", {"id": order["id"], "worker": w["key"], "title": order["title"], "commits": len(brought)})

    def _discard_worker(self, order: dict[str, Any], w: dict[str, Any]) -> None:
        self._stop_session(w)
        for copy in list(w["copies"]):
            if copy in self.shell.copies():
                self.shell.drop(copy, force=True)
        w.update(state="discarded", decided=self.clock(), error="")
        self.release((w["copies"] or [w["key"]])[0])

    def _stop_session(self, w: dict[str, Any]) -> None:
        if w["worker"]:
            now = self.launcher.state(w["worker"])
            if now and now["active"]:
                self.launcher.stop(w["worker"])

    def _stop_worker(self, order: dict[str, Any], w: dict[str, Any]) -> None:
        was = w["state"]
        self._stop_session(w)
        if was == "working":
            self._collect(order, w, {"es": "Lo has parado tú", "en": "You stopped it"})
        else:
            w.update(state="stopped", ended=self.clock())

    def _continue_worker(self, order: dict[str, Any], w: dict[str, Any], message: str) -> None:
        """The same session goes on: with what the person says, or with what stopped it."""
        text = message.strip() or w["error"] and w["error"] + ("\n\nLleva tu copia a lo último (`git rebase pc`, y resuelve el choque), prueba y entrega otra vez." if self.lang() == "es" else
                                                              "\n\nTake your copy to the newest code (`git rebase pc`, and solve the clash), test and hand in again.") or ("Sigue con el encargo y entrega." if self.lang() == "es" else "Go on with the assignment and hand in.")
        done = self.launcher.say(w["worker"], text[:3900])
        if not done.get("ok"):
            raise WorkshopError(str(done.get("error") or "the session does not go on"), "launch")
        w.update(state="working", worker=done.get("worker") or w["worker"], started=self.clock(), ended=None, error="", why=None, held=0.0, delivery="")
        self._keep_hold(order, w)

    def remove(self, order_id: str) -> dict[str, Any]:
        """Forget an order that is over, with its deliveries. Its commits, if they were kept, are in the repositories."""
        order = self.get(order_id)
        if any(w["state"] not in OVER for w in order["workers"]):
            raise WorkshopError("It still has something to decide. / Aún tiene algo por decidir.", "busy")
        for w in order["workers"]:
            for copy in w["copies"]:
                if copy in self.shell.copies():
                    self.shell.drop(copy, force=True)
        shutil.rmtree(self.shell.folder / "orders" / order["id"], ignore_errors=True)
        with self._lock:
            self.orders.pop(order["id"], None)
            self._save()
        return {"ok": True, "removed": order["id"]}

    # ------------------------------------------------------------------ views
    def view(self, order: dict[str, Any], *, whole: bool = True) -> dict[str, Any]:
        states = [w["state"] for w in order["workers"]]
        state = "working" if any(s in (*LIVE, "collecting") for s in states) else "review" if any(s in ("delivered", "conflict", "tests_failed") for s in states) else \
            "kept" if "kept" in states else "failed" if "failed" in states else states[0] if states else "kept"
        names = {s["id"]: s["name"] for s in self.shell.sparks()}
        rows = []
        for w in order["workers"]:
            row = {**w, "node_name": names.get(w["node"], w["node"]), "seconds": round((w["ended"] or self.clock()) - w["started"]) if w.get("started") else None}
            if not whole:
                row = {k: v for k, v in row.items() if k not in ("delivery", "stat", "commits", "tests")} | {"commits": len(w["commits"]), "has_delivery": bool(w["delivery"])}
            rows.append(row)
        return {**order, "state": state, "workers": rows}

    def list(self, *, whole: bool = False, limit: int = 40) -> list[dict[str, Any]]:
        with self._lock:
            rows = sorted(self.orders.values(), key=lambda o: -o["created"])[:limit]
        return [self.view(o, whole=whole) for o in rows]


class AgoraLauncher:
    """Agents started by the Agora's console: the providers, models, accounts and permissions the person already uses there."""

    def __init__(self, hub: Any):
        self.hub = hub

    def console(self) -> Any:
        console = self.hub.facet("agora_console")
        if console is None:
            raise WorkshopError("The Agora is not running in this Hub. / El Ágora no está en marcha en este Hub.", "unavailable")
        return console

    def providers(self) -> list[dict[str, Any]]:
        """``[{id, name, ready, why, model, effort, left, models: [{id, name, efforts, effort}]}]``; ``left``: percent of its tightest quota."""
        out = []
        data = self.console().overview()
        pools = {str(p.get("provider_id") or "").lower(): p for p in data.get("quota_pools") or [] if isinstance(p, dict)}
        for row in data.get("leaders") or []:
            catalog = row.get("catalog") or []
            left, out_of = _left(pools.get(row["id"])), row.get("auth_state") in ("logged_out", "expired")
            ready = bool(catalog) and not out_of
            out.append({"id": row["id"], "name": row["name"], "ready": ready, "why": "" if ready else str(row.get("detail") or "")[:200], "step": None if ready else SIGN_IN.get(row["id"]), "model": row.get("model") or "", "effort": row.get("effort") or "",
                        "left": left,
                        "models": [{"id": m.get("id"), "name": m.get("name") or m.get("id"), "efforts": m.get("efforts") or [], "effort": m.get("default_effort") or ""} for m in catalog if m.get("id")][:60]})
        return out

    def problem(self, provider: str, model: str, effort: str, *, person: bool = False) -> str:
        row = next((p for p in self.providers() if p["id"] == provider), None)
        if row is None:
            return f"There is no provider {provider!r}. / No hay un proveedor {provider!r}."
        if not row["ready"]:
            return f"{row['name']} cannot start agents now: {row['why'] or 'open it once and sign in'}. / {row['name']} no puede lanzar agentes ahora: {row['why'] or 'ábrelo una vez e inicia sesión'}."
        if model and not any(m["id"] == model for m in row["models"]) and not (person and provider == "claude"):
            return f"{row['name']} does not offer {model!r}. / {row['name']} no ofrece {model!r}."
        if row["left"] is not None and row["left"] <= 0:
            return f"{row['name']} has no quota left now. / A {row['name']} no le queda cuota ahora."
        return ""

    def start(self, *, provider: str, model: str, effort: str, name: str, task: str, person: bool = False) -> dict[str, Any]:
        console = self.console()
        args = {"action": "create", "leader_id": provider, "model": model, "effort": effort, "task": task, "name": name, "template": "workshop"}
        res = console.worker(args, console.person_id if person else "hub")
        if res.get("code") == "worker_name_in_use":
            res = console.worker({**args, "name": f"{name[:35].rstrip('-.')}-{int(time.time()) % 10000}"}, console.person_id if person else "hub")
        worker = res.get("worker") or {}
        if not res.get("ok") or worker.get("state") in ("unavailable", "failed"):
            return {"ok": False, "error": res.get("error") or res.get("warning") or worker.get("detail")}
        return {"ok": True, "worker": worker["id"], "session": worker.get("session_id") or ""}

    def state(self, worker_id: str) -> Optional[dict[str, Any]]:
        from .agora_console import ACTIVE_WORKER_STATES

        row = next((w for w in self.console()._worker_rows() if w["id"] == worker_id), None)
        if row is None:
            return None
        return {"active": row["state"] in (*ACTIVE_WORKER_STATES, "starting", "queued"), "state": row["state"], "detail": row.get("detail") or "", "result": row.get("result") or "", "session": row.get("session_id") or ""}

    def stop(self, worker_id: str) -> dict[str, Any]:
        return self.console().worker({"action": "stop", "worker_id": worker_id}, "hub")

    def say(self, worker_id: str, message: str) -> dict[str, Any]:
        res = self.console().worker({"action": "continue", "worker_id": worker_id, "message": message}, "hub")
        return {**res, "worker": (res.get("worker") or {}).get("id") or worker_id}


def _left(provider: Optional[dict[str, Any]]) -> Optional[int]:
    """Percent left in the best of its accounts, each one by its tightest window; None when nobody has measured it lately."""
    best = []
    for pool in (provider or {}).get("pools") or []:
        left = [float(w["remaining_percent"]) for w in pool.get("windows") or [] if w.get("remaining_percent") is not None and not w.get("stale")]
        if left:
            best.append(min(left))
    return round(max(best)) if best else None


__all__ = ["AgoraLauncher", "Orders", "parts_of"]

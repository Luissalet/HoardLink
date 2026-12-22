"""The trip itself: take the Hub and the chosen apps to a Spark, and bring them back.

It runs in a process of its own, because half of the way there is no Hub: ``python -m hoard_link.hub.travel_run <data>``.
The Hub writes what has to travel in ``<data>/travel/trip.json`` and starts it; everything it does is in ``job.json``, step
by step, so the page can show it and a new start can go on after a power cut.

**Out.** Everything is made ready on the Spark first, with the PC working as always. Then each app is closed, copied and
checked on both sides. Then the Hub. One write in the PC's record hands all of it over (``travel_state.py``), and only then
does the Spark start. An app that cannot be closed, copied or checked stays on the PC, whole, and is started again. If the
Hub does not come up over there, everything comes back by itself.

**Back.** The Spark stops and keeps holding. What changed is brought next to the PC's copy and checked; only then does it
take its place, and what was there is kept. The Spark signs the handover, and the PC starts. If anything fails before the
signature, the PC gets its files back as they were and the Spark goes on. An app whose copy on the PC was used meanwhile
waits for the person to say which of the two counts; the other one is kept too.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import logging
import os
import shutil
import signal
import subprocess
import sys
import tarfile
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, Optional

from .._process import popen_hidden, run_hidden
from . import travel_apps, travel_carry as carry, travel_paths as paths
from .travel_link import LinkError, Node
from .travel_state import FOLDER, HUB, Record

log = logging.getLogger("hoard_hub.travel")

#: Written again by an app each time it starts: alone, they do not mean that somebody worked with it.
TRIVIAL = ("mcp-token", "scheduler.json", "copilot-space-id", "mopple-shadow.jsonl", "agent-clients", "Local State", "Preferences")
SIDE_BY_SIDE = 3


def _t(es: str, en: str) -> dict[str, str]:
    return {"es": es, "en": en}


def _says(exc: BaseException) -> dict[str, str]:
    if os.name == "nt" and isinstance(exc, PermissionError) and exc.filename:      # Windows: somebody has that file open
        name = str(exc.filename).replace("/", "\\").rpartition("\\")[2]
        return _t(f"otro programa tiene abierto {name}", f"another program has {name} open")
    text = str(exc) or type(exc).__name__
    if " / " in text:
        en, es = text.split(" / ", 1)
        return _t(es, en)
    return _t(text, text)


class Stays(RuntimeError):
    """One app does not make the trip; the rest goes on."""


class Cancelled(RuntimeError):
    """The person changed their mind before anything had changed hands."""


class Conflict(RuntimeError):
    def __init__(self, files: list[str]):
        super().__init__(", ".join(files[:5]))
        self.files = files


# ============================================================================================ the journal
class Job:
    def __init__(self, folder: Path):
        self.path = folder / "job.json"
        self._lock = threading.RLock()
        self._written = 0.0
        saved = carry.read_json(self.path)
        self.data: dict[str, Any] = saved if isinstance(saved, dict) else {}

    def begin(self, kind: str, items: Iterable[dict[str, Any]], **values: Any) -> None:
        with self._lock:
            self.data = {"kind": kind, "state": "running", "phase": "prepare", "started": time.time(), "finished": None, "pid": os.getpid(), "error": None,
                         "apps": {item["id"]: {"name": item["name"], "state": "waiting", "done": 0, "total": 0, "why": None} for item in items}, "log": [], **values}
            self.save()

    def save(self, *, soon: bool = False) -> None:
        with self._lock:
            if soon and time.monotonic() - self._written < 0.4:
                return
            self._written = time.monotonic()
            carry.write_json(self.path, self.data)

    def set(self, **values: Any) -> None:
        with self._lock:
            self.data.update(values)
            self.save()

    def app(self, app: str, *, soon: bool = False, **values: Any) -> None:
        with self._lock:
            self.data["apps"].setdefault(app, {"name": app}).update(values)
            self.save(soon=soon)

    def say(self, es: str, en: str) -> None:
        log.info("%s", en)
        with self._lock:
            self.data["log"] = [*self.data.get("log", [])[-120:], {"at": time.time(), "es": es, "en": en}]
            self.save()

    def end(self, state: str, error: Optional[dict[str, str]] = None, **values: Any) -> None:
        self.set(state=state, error=error, finished=time.time(), **values)

    def alive(self) -> bool:
        if self.data.get("state") != "running":
            return False
        pid = self.data.get("pid")
        if pid == os.getpid():
            return True
        from . import procs
        return isinstance(pid, int) and procs.pid_running(pid)


# ============================================================================================ the Hub of this PC, over HTTP
class LocalHub:
    def __init__(self, data_dir: Path, port: int):
        self.url, self.token_file = f"http://127.0.0.1:{port}", data_dir / "mcp-token"
        self.port = port

    def ask(self, path: str, body: Any = None, timeout: float = 120) -> dict[str, Any]:
        token = self.token_file.read_text(encoding="utf-8").strip()
        request = urllib.request.Request(self.url + path, data=None if body is None else json.dumps(body).encode(), method="GET" if body is None else "POST",
                                         headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
        try:
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=timeout) as answer:
                data = json.loads(answer.read() or b"{}")
        except urllib.error.HTTPError as exc:
            try:
                data = json.loads(exc.read() or b"{}")
            except ValueError:
                data = {}
            data.setdefault("ok", False)
        except (OSError, ValueError) as exc:
            return {"ok": False, "error": str(exc), "unreachable": True}
        return data if isinstance(data, dict) else {"ok": True, "value": data}

    def up(self) -> bool:
        return self.ask("/api/health", timeout=3).get("service") == "hoard-hub"

    def wait(self, up: bool, seconds: float) -> bool:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if self.up() is up:
                return True
            time.sleep(0.3)
        return False


# ============================================================================================ the trip
class Trip:
    def __init__(self, data_dir: str | Path, *, port: int = 8810):
        self.data_dir, self.port = Path(data_dir), port
        self.folder = self.data_dir / FOLDER
        self.record, self.job, self.hub = Record.of_pc(data_dir), Job(self.folder), LocalHub(self.data_dir, port)
        self.plan: dict[str, Any] = carry.read_json(self.folder / "trip.json", {}) or {}
        held = self.record.read()                     # on a trip, the record knows better than the last plan where the data is
        node = (held.get("node") if held["hub"] == "node" or "node" in held["apps"].values() else None) or self.plan.get("node") or {}
        self.node = Node(node.get("ssh") or "", name=node.get("name") or "")
        self.stand: Any = None                        # the stand-in on the Hub's port, while the Hub is not here
        self._cancelled = threading.Event()

    # -- changing one's mind
    @contextlib.contextmanager
    def _can_cancel(self) -> Iterator[None]:
        """Until the handover the person can call it off: ``<data>/travel/cancel`` (written by the page's button) stops the copies."""
        flag, over = self.folder / "cancel", threading.Event()
        flag.unlink(missing_ok=True)

        def look() -> None:
            while not over.wait(0.3):
                if flag.exists():
                    self._cancelled.set()
                    self.job.set(cancel=True)
                    self.node.stop()
                    return
        threading.Thread(target=look, name="travel-cancel", daemon=True).start()
        try:
            yield
        finally:
            over.set()
            flag.unlink(missing_ok=True)
            self.node.go_on()

    def _still_going(self) -> None:
        if (self.folder / "cancel").exists():
            self._cancelled.set()
        if self._cancelled.is_set():
            raise Cancelled("Cancelled / Cancelado")

    def _called_off(self, exc: BaseException) -> None:
        self.job.end("cancelled" if self._cancelled.is_set() else "failed", None if self._cancelled.is_set() else _says(exc))

    # -- small things
    def items(self, ids: Optional[Iterable[str]] = None) -> list[dict[str, Any]]:
        rows = list(self.plan.get("apps") or [])
        return rows if ids is None else [row for row in rows if row["id"] in set(ids)]

    def luggage(self, app: str) -> dict[str, Any]:
        """What was written down about ``app`` the day it left: later plans do not change how it comes back."""
        return carry.read_json(self.folder / "left" / f"{app}.json", {}) or {}

    @property
    def hub_item(self) -> dict[str, Any]:
        return self.plan["hub"]

    def _together(self, items: list[dict[str, Any]], work: Callable[[dict[str, Any]], Any]) -> dict[str, BaseException]:
        """``work`` for every item, a few at a time; what went wrong with which."""
        wrong: dict[str, BaseException] = {}

        def one(item: dict[str, Any]) -> None:
            try:
                work(item)
            except BaseException as exc:  # noqa: BLE001 - each app answers for itself
                wrong[item["id"]] = exc
                if not isinstance(exc, (Stays, Conflict, LinkError, carry.CarryError, carry.Moved)):
                    log.exception("%s", item["id"])
        with ThreadPoolExecutor(SIDE_BY_SIDE) as pool:
            list(pool.map(one, items))
        return wrong

    def _progress(self, app: str, base: int = 0, total: int = 0) -> Callable[[int, int], None]:
        def step(done: int, of: int) -> None:
            self.job.app(app, soon=done != of, done=base + done, total=max(total, base + of))
        return step

    # ---------------------------------------------------------------------------------------- ready on the Spark
    def prepare(self, *, only: Optional[Iterable[str]] = None) -> dict[str, BaseException]:
        """Code, packages and a trial start of everything that is not ready yet. The PC goes on working meanwhile."""
        info = self.node.hello()
        ready = info.get("ready") or {}
        self.job.say(f"Preparando {self.node.name}", f"Preparing {self.node.name}")
        self.node.call("tools", timeout=2400, said=lambda row: self.job.say(f"{self.node.name}: {row['say']}", f"{self.node.name}: {row['say']}"))
        items = [self.hub_item, *self.items(only)]
        wrong = self._together(items, lambda item: self._ready(item, ready.get(item["id"]) or {}))
        for app, exc in wrong.items():
            self.job.app(app, state="failed", why=_says(exc))
        return wrong

    def _ready(self, item: dict[str, Any], have: dict[str, Any]) -> None:
        app, fresh = item["id"], False
        self._still_going()
        if have.get("code") != item["revision"]:
            self.job.app(app, state="code")
            keep = [part["into"].split("/")[0] for part in item["parts"]]
            with self.node.pipe("code", app, item["revision"], ",".join(keep)) as process:
                travel_apps.write_code(item["folder"], process.stdin, app)
                process.stdin.close()
                answer = json.loads(process.stdout.read().decode("utf-8", "replace").strip().splitlines()[-1])
            if not answer.get("ok"):
                raise Stays(answer.get("error") or "code")
            fresh = True
        if have.get("key") != item["packages"]["key"]:
            self.job.app(app, state="packages")
            answer = self.node.call("install", app, body=item["packages"], timeout=5400, tries=2)
            if answer.get("left"):
                self.job.app(app, missing=[row["package"] for row in answer["left"]])
            fresh = True
        if item.get("trial") and (fresh or not (have.get("probe") or {}).get("ok")):
            self.job.app(app, state="trial")
            answer = self.node.call("probe", app, body=item["trial"], timeout=420, tries=1)
            self.job.app(app, memory_mb=answer.get("memory_mb"))
        self.job.app(app, state="ready")

    # ---------------------------------------------------------------------------------------- out
    def go(self) -> bool:
        self.job.begin("go", [self.hub_item, *self.items()], node=self.node.name, trip=self.plan["id"])
        with self._can_cancel():
            if not self._copy_all():
                return False
        return self.arrive()

    def _copy_all(self) -> bool:
        apps = self.items()
        try:
            info = self.node.hello()
            held = info["record"]
            if held["hub"] == "node" or any(held["apps"].get(item["id"]) == "node" for item in apps):
                raise RuntimeError("There is data on the Spark from another trip that has not come back / En la Spark hay datos de otro viaje sin traer")
            self._placed()
            wrong = self.prepare()
            self._still_going()
            if HUB in wrong:
                raise wrong[HUB]
            apps = [item for item in apps if item["id"] not in wrong]
            if self.plan.get("bundles"):
                self._bundles()
            self.job.set(phase="copy")
            self.job.say("Cerrando y copiando las apps", "Closing and copying the apps")
            wrong = self._together(apps, self._carry_app)
            self._still_going()
            for app, exc in wrong.items():
                self.job.app(app, state="stays", why=_says(exc))
                self.job.say(f"{app} se queda en el PC: {_says(exc)['es']}", f"{app} stays on the PC: {_says(exc)['en']}")
                self._start_again(next(item for item in apps if item["id"] == app))
            apps = [item for item in apps if self.job.data["apps"][item["id"]]["state"] == "copied"]
        except BaseException as exc:  # noqa: BLE001 - nothing has changed hands: the PC goes on
            for item in self.items():
                if self.job.data["apps"].get(item["id"], {}).get("state") in ("copied", "stopping", "copying", "checking"):
                    self._start_again(item)
            self._called_off(exc)
            return False
        return self._leave(apps)

    def _placed(self) -> None:
        """Faustus, Hermes and Prometheus go first when they are still here (``placement.py`` moves them)."""
        if not self.plan.get("place_first"):
            return
        self.job.say("Llevando Faustus, Hermes y Prometheus", "Taking Faustus, Hermes and Prometheus")
        started = self.hub.ask("/api/placement/switch", {"to": "sparks", "node": self.node.name})
        if not started.get("ok"):
            raise RuntimeError(str(started.get("error")))
        while True:
            time.sleep(3)
            job = self.hub.ask("/api/placement").get("job") or {}
            if not job.get("running"):
                if job.get("ok") is False:
                    raise RuntimeError(str(job.get("error")))
                return

    def _bundles(self) -> None:
        """Icons, and what each app that stays at home says of itself, so the Hub over there still knows it."""
        for name, files in self.plan["bundles"].items():
            with self.node.pipe("bundle", name) as process:
                with tarfile.open(fileobj=process.stdin, mode="w|") as tar:
                    for rel, source in files.items():
                        if isinstance(source, str):
                            if os.path.isfile(source):
                                tar.add(source, arcname=rel, recursive=False)
                        else:
                            import io
                            raw = json.dumps(source, ensure_ascii=False).encode("utf-8")
                            member = tarfile.TarInfo(rel)
                            member.size = len(raw)
                            tar.addfile(member, io.BytesIO(raw))
                process.stdin.close()
                process.stdout.read()

    def _stop(self, item: dict[str, Any]) -> None:
        app = item["id"]
        self.job.app(app, state="stopping")
        if item.get("window") and item.get("pid"):
            self._close_window(item)
        answer = self.hub.ask(f"/api/apps/{app}/stop", {})
        if not answer.get("ok"):
            raise Stays(f"it did not stop: {answer.get('error')} / no se ha parado: {answer.get('error')}")
        self._quiet(item)

    @staticmethod
    def _quiet(item: dict[str, Any]) -> None:
        for part in item["parts"]:
            for attempt in range(20):
                held = carry.in_use(part["path"], part["patterns"])
                if not held:
                    break
                time.sleep(0.5)
            else:
                raise Stays(f"another program has {held[0]} open / otro programa tiene abierto {held[0]}")

    @staticmethod
    def _close_window(item: dict[str, Any]) -> None:
        """Ask its window to close, as the person would, so it saves what it was doing; never by force. The window can belong to
        a child of the process that the Hub started."""
        from . import procs
        if os.name == "nt":
            run_hidden(["taskkill", "/T", "/PID", str(item["pid"])], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20)
        else:
            with contextlib.suppress(ProcessLookupError):
                os.kill(int(item["pid"]), signal.SIGTERM)
        for _ in range(60):
            if not procs.pid_running(int(item["pid"])):
                return
            time.sleep(0.5)
        raise Stays(f"{item['name']} is still open. Close it and try again / {item['name']} sigue abierto. Ciérralo y vuelve a intentarlo")

    def _start_again(self, item: dict[str, Any]) -> None:
        if (self.job.data["apps"].get(item["id"]) or {}).get("state") in ("stopping", "copying", "checking", "copied"):
            self.job.app(item["id"], state="stays")           # the Hub refuses to start an app that is being copied
        if item.get("running"):
            self.hub.ask(f"/api/apps/{item['id']}/start", {}, timeout=180)

    def _carry_app(self, item: dict[str, Any]) -> None:
        self._still_going()
        self._stop(item)
        self._carry(item)

    def _carry(self, item: dict[str, Any]) -> None:
        """Copy a closed app and check it at both ends. The PC's folder is only read (and its databases closed properly)."""
        app, listings = item["id"], {}
        self.job.app(app, state="copying")
        for turn in range(5):
            for part in item["parts"]:
                carry.fold_journals(part["path"], part["patterns"])
                listings[part["into"]] = carry.manifest(part["path"], part["patterns"])
            try:
                for part in item["parts"]:
                    self._send(app, part, listings[part["into"]])
                break
            except carry.Moved:                         # somebody looked at one of its databases: that alone brings a journal and takes it away
                if turn == 4:
                    raise
                time.sleep(1.0 + turn)
                self._quiet(item)
        total = sum(carry.size(listing) for listing in listings.values())
        self.job.app(app, state="checking", done=total, total=total, bytes=total)
        ask = {"pairs": self.plan["pairs"] if app != HUB else [], "patterns": item["parts"][0]["patterns"]}
        try:
            self.node.call("arrive", app, body=ask, timeout=3600)
        except LinkError as exc:
            bad = exc.answer.get("bad") or {}
            mine = carry.check_databases(item["parts"][0]["path"], only=list(bad)) if bad else {}
            if not bad or set(bad) - set(mine):
                raise
            # It was already like that here: it travels as it is, and the page says so.
            self.job.app(app, damaged=sorted(mine))
            self.node.call("arrive", app, body={**ask, "accept": sorted(mine)}, timeout=3600)
        carry.write_json(self.folder / "left" / f"{app}.json", {
            "trip": self.plan["id"], "at": time.time(), "parts": listings, "item": {k: v for k, v in item.items() if k not in ("trial", "packages")},
            **({"hub_json": self.plan["configure"]["files"]["hub/data/hub.json"]} if app == HUB else {})})
        self.job.app(app, state="copied")

    def _send(self, app: str, part: dict[str, Any], listing: dict[str, Any]) -> None:
        for attempt in (1, 2, 3):
            try:
                self.node.send(app, part, listing, self._progress(app))
                return
            except LinkError as exc:
                if not exc.dropped or attempt == 3:
                    raise
                time.sleep(3 * attempt)

    def _leave(self, apps: list[dict[str, Any]]) -> bool:
        """The Hub closes, travels, and everything is handed over at once."""
        from .travel_stand import StandIn

        ids = [item["id"] for item in apps]
        self.job.set(phase="hub")
        self.job.say("Cerrando el Hub del PC", "Closing the PC's Hub")
        try:
            answer = self.hub.ask("/api/travel/leave", {}, timeout=30)
            if not answer.get("ok"):
                raise RuntimeError(str(answer.get("error")))
            if not self.hub.wait(False, 90):
                raise RuntimeError("The PC's Hub did not close / El Hub del PC no se ha cerrado")
            self.stand = StandIn(self)
            self.stand.open()
            for _ in range(120):
                held = carry.in_use(self.data_dir, self.hub_item["parts"][0]["patterns"])
                if not held:
                    break
                time.sleep(0.5)
            else:
                raise RuntimeError(f"Another program has {held[0]} open / Otro programa tiene abierto {held[0]}")
            self._carry(self.hub_item)
            self.node.call("configure", body=self._settings(ids), timeout=120)
            self._still_going()
        except BaseException as exc:  # noqa: BLE001 - still before the handover
            self._home(apps)
            self._called_off(exc)
            return False
        now = self.record.read()
        self.record.hand_over("node", ids, hub=True, trip=self.plan["id"], node=self.plan["node"], url=self.plan["url"],
                              urls={i: u for i, u in (self.plan.get("urls") or {}).items() if i in ids}, running=[i["id"] for i in apps if i.get("running")],
                              names={item["id"]: item["name"] for item in apps}, before=now["epoch"], nodes=self.plan.get("nodes") or [])
        for item in [self.hub_item, *apps]:
            self.job.app(item["id"], state="there")
        return True

    def _settings(self, ids: list[str]) -> dict[str, Any]:
        """The Spark's own settings, with only the apps that made it."""
        spec = json.loads(json.dumps(self.plan["configure"]))
        hub_json = spec["files"]["hub/data/hub.json"]
        hub_json["launch_overrides"] = {k: v for k, v in hub_json.get("launch_overrides", {}).items() if k in ids}
        spec["front"]["routes"] = [r for r in spec["front"]["routes"] if r["app"] == HUB or r["app"] in ids]
        spec["files"]["hub/data/running-apps.json"] = {"apps": ids, "at": time.time()}
        return spec

    def arrive(self) -> bool:
        """After the handover: start the Spark and make sure that it answers. Can be asked again as many times as needed."""
        record = self.record.read()
        self.job.set(phase="start", state="running", pid=os.getpid(), error=None)
        self.job.say(f"Arrancando en {self.node.name}", f"Starting on {self.node.name}")
        reason: Optional[BaseException] = None
        try:
            ids = [app for app, where in record["apps"].items() if where == "node"]
            self.node.call("activate", body={"epoch": record["epoch"], "trip": record["trip"], "apps": ids}, timeout=240, tries=5)
            self._answers(240)
        except BaseException as exc:  # noqa: BLE001
            reason = exc
        if reason is not None:
            if isinstance(reason, LinkError) and reason.dropped:
                # Nobody knows whether it started. The data is the Spark's now; asking again is safe, copying back blindly is not.
                self.job.end("asks", _says(reason), ask="arrive")
                return False
            self.job.say(f"No ha arrancado en {self.node.name}: lo traigo todo de vuelta", f"It did not start on {self.node.name}: bringing everything back")
            with contextlib.suppress(LinkError):
                self.job.set(there_log=self.node.call("log", "hub").get("lines"))
            self.back(because=_says(reason))
            return False
        self.job.set(phase="publish")
        try:
            taken, unpublished = self.node.call("publish", timeout=300).get("taken") or [], None
        except LinkError as exc:                                  # it runs, but the phone has no address: said, and asked again with «retry»
            taken, unpublished = [], _says(exc)
        self.job.set(phase="away", taken=taken, unpublished=unpublished)
        reached = self._reached(record["url"])
        self.job.end("done", reached=reached)
        self.job.say(f"Todo corre en {self.node.name}", f"Everything runs on {self.node.name}")
        return True

    def _answers(self, seconds: float) -> None:
        end, last = time.monotonic() + seconds, {}
        while time.monotonic() < end:
            last = self.node.call("status", timeout=45)
            if (last.get("hub") or {}).get("ok"):
                return
            if last["services"].get("hub") in ("failed", "inactive") or int(last.get("restarts") or 0) >= 3:
                break
            time.sleep(2)
        lines = self.node.call("log", "hub").get("lines") or []
        raise RuntimeError(f"The Hub does not answer on {self.node.name}: {' '.join(lines[-3:])[-400:]} / "
                           f"El Hub no contesta en {self.node.name}: {' '.join(lines[-3:])[-400:]}")

    @staticmethod
    def _reached(url: str) -> bool:
        """The address of the phone, tried from this PC when it is on the same private network."""
        for _ in range(5):
            with contextlib.suppress(OSError, ValueError):
                with urllib.request.urlopen(url.rstrip("/") + "/api/health", timeout=8) as answer:
                    if json.loads(answer.read()).get("service") == "hoard-hub":
                        return True
            time.sleep(2)
        return False

    # ---------------------------------------------------------------------------------------- the Hub of the PC again
    def _home(self, apps: Iterable[dict[str, Any]] = ()) -> bool:
        if self.stand is not None:
            self.stand.close()
            self.stand = None
        self.job.set(phase="home")                      # from here on a Hub that starts is right to do so
        if not self.hub.up():
            self._start_hub()
        if not self.hub.wait(True, 120):
            self.job.say("El Hub del PC no ha arrancado; ábrelo con su icono", "The PC's Hub did not start; open it with its icon")
            return False
        for item in apps:
            self._start_again(item)
        return True

    def _start_hub(self) -> None:
        command = json.loads(os.environ.get("HOARD_TRAVEL_HUB_COMMAND") or "null")
        if command:
            popen_hidden(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=os.name != "nt")
            return
        from . import watchdog
        watchdog._spawn(watchdog.extra_args(self.port if self.port != 8810 else None, None, None))

    # ---------------------------------------------------------------------------------------- back
    def back(self, *, because: Optional[dict[str, str]] = None, decisions: Optional[dict[str, str]] = None, only: Optional[list[str]] = None) -> bool:
        """Bring back what the Spark holds: the Hub and every app, or just ``only``. ``decisions``: ``{app: "pc" | "node"}`` for the
        ones that changed on both sides."""
        record = self._holder(self.record.read())
        hub = record["hub"] == "node"
        ids = [app for app, where in record["apps"].items() if where == "node" and (only is None or app in only)]
        items = [item for app in [*([HUB] if hub else []), *ids] if (item := self.luggage(app).get("item"))]
        earlier = self.job.data
        self.job.begin("back", items, node=self.node.name, trip=record.get("trip"), because=because, decisions=decisions or {}, only=only)
        if earlier.get("there_log"):
            self.job.set(there_log=earlier["there_log"])
        if not items:
            self.job.end("done")
            return True
        for attempt in (1, 2):
            done = self._back_once(record, items, hub, decisions or {})
            if done is not None:
                break
        if not done:
            return False
        if hub:
            self._home([item for item in items if item["id"] in (record.get("running") or []) and item["id"] in self.job.data["returned"]])
        elif self.hub.up():
            self.hub.ask("/api/travel/refresh", {})
            for item in items:
                if item["id"] in (record.get("running") or []) and item["id"] in self.job.data["returned"]:
                    self._start_again(item)
        with contextlib.suppress(LinkError):
            if self.record.read()["hub"] == "pc":
                self.node.call("retire", timeout=240)
        self._tidy()
        waiting = [app for app, row in self.job.data["apps"].items() if row["state"] in ("conflict", "failed")]
        self.job.end("asks" if waiting else "done", because, ask="decide" if waiting else None)
        return True

    def _holder(self, record: dict[str, Any]) -> dict[str, Any]:
        """The Spark of the trip may have died and another one gone on with it: the highest number of this trip is the one that counts."""
        others = [row for row in record.get("nodes") or [] if row.get("ssh") and row["ssh"] != self.node.ssh]
        if record["hub"] != "node" or not others:
            return record

        def ask(row: dict[str, Any]) -> Optional[tuple[int, dict[str, Any], Node]]:
            try:
                other = Node(row["ssh"], name=row.get("name") or "")
                there = other.call("status", timeout=20, tries=1)["record"]
            except Exception:  # noqa: BLE001 - it has never been on a trip, or it is off
                return None
            ours = there.get("trip") == record.get("trip") and there["hub"] == "node" and there.get("phase") != "moved" and int(there["epoch"]) > int(record["epoch"])
            return (int(there["epoch"]), row, other) if ours else None
        with ThreadPoolExecutor(len(others)) as pool:
            found = [answer for answer in pool.map(ask, others) if answer]
        if not found:
            return record
        epoch, row, self.node = max(found, key=lambda answer: answer[0])
        self.job.say(f"{self.node.name} siguió con el viaje: vuelve desde allí", f"{self.node.name} went on with the trip: coming back from there")
        return self.record.change(node={**(record.get("node") or {}), **row}, epoch=epoch)

    def _back_once(self, record: dict[str, Any], items: list[dict[str, Any]], hub: bool, decisions: dict[str, str]) -> Optional[bool]:
        """One try. None: the Spark went on by itself meanwhile and it has to be started over."""
        quiet, settled = threading.Event(), []
        self.job.set(phase="back", settled=[], returned=[])
        try:
            self.node.publish()
            begun = self.node.call("begin-return", str(record["epoch"]), timeout=300, tries=4)
        except BaseException as exc:  # noqa: BLE001
            self.job.end("failed", _says(exc))
            return False
        if begun.get("home"):
            if int(begun["record"]["epoch"]) > int(record["epoch"]):
                self.job.end("asks", _t("La Spark dice que ya lo ha devuelto todo", "The Spark says it has already given everything back"), ask="home")
                return False
            # It never took over: what is here is still what counts, and from now on it cannot take over with that number.
            self.job.say("La Spark no había empezado: todo sigue como estaba en el PC", "The Spark had not started: everything is as it was on the PC")
            ids = [item["id"] for item in items if item["id"] != HUB]
            self._signed({"epoch": int(record["epoch"]) + 1}, ids, hub)
            return True
        ticket = begun["pass"]
        self.job.set(ticket=ticket)

        def renew() -> None:
            while not quiet.wait(45):
                with contextlib.suppress(Exception):
                    self.node.call("renew", ticket, tries=1)
        threading.Thread(target=renew, daemon=True).start()
        try:
            wrong = self._together(items, lambda item: self._bring(item, decisions.get(item["id"])))
            for app, exc in wrong.items():
                if isinstance(exc, Conflict):
                    self.job.app(app, state="conflict", files=exc.files[:40], why=_t("Ha cambiado en los dos sitios", "It changed on both sides"))
                else:
                    self.job.app(app, state="failed", why=_says(exc))
            if HUB in wrong:
                raise wrong[HUB]
            good = [item for item in items if item["id"] not in wrong]
            self.job.set(phase="settle", settling=[item["id"] for item in good])
            for item in good:
                try:
                    settled.append(item)
                    self._settle(item)
                except BaseException as exc:  # noqa: BLE001 - this one stays over there, whole; its folder here is as it was
                    self._unsettle(item)
                    settled.remove(item)
                    self.job.app(item["id"], state="failed", why=_says(exc))
                    if item["id"] == HUB:
                        raise
        except BaseException as exc:  # noqa: BLE001 - nothing signed yet
            quiet.set()
            for item in settled:
                self._unsettle(item)
            with contextlib.suppress(LinkError):
                self.node.call("cancel-return", ticket, timeout=120)
            conflict = isinstance(exc, Conflict)
            self.job.end("asks" if conflict else "failed", _says(exc) if not conflict else None, ask="decide" if conflict else None)
            return False
        ids = [item["id"] for item in settled if item["id"] != HUB]
        self.job.set(phase="sign", settled=[item["id"] for item in settled])
        answer = self._sign(ticket, ids, hub)
        quiet.set()
        if answer is None:
            for item in settled:
                self._unsettle(item)
            return None
        self._signed(answer, ids, hub)
        return True

    def _sign(self, ticket: str, ids: list[str], hub: bool) -> Optional[dict[str, Any]]:
        """The Spark's signature. Until it answers yes or no, neither side may act on a guess: ask until it does."""
        told = False
        while True:
            try:
                return self.node.call("commit-return", ticket, body={"apps": ids, "hub": hub}, timeout=45, tries=1)
            except LinkError as exc:
                if exc.answer.get("code") == "pass":
                    return None
                if not exc.dropped:
                    raise
                if not told:
                    self.job.say(f"Sin conexión con {self.node.name} para cerrar la vuelta; sigo llamando",
                                 f"No connection to {self.node.name} to close the return; still calling")
                    told = True
                time.sleep(4)

    def _signed(self, answer: dict[str, Any], ids: list[str], hub: bool) -> None:
        data = self.record.read()
        self.record.write({**data, "epoch": answer["epoch"], "hub": "pc" if hub else data["hub"], "apps": {**data["apps"], **{app: "pc" for app in ids}},
                           "returned": time.time()})
        if hub:
            self._merge_settings()
        for app in [*([HUB] if hub else []), *ids]:
            self.job.app(app, state="back")
        self.job.set(returned=ids)

    def take_home(self) -> bool:
        """The Spark says that it already gave everything back, and this PC does not remember: what is here is what counts."""
        there, record = self.node.call("status")["record"], self.record.read()
        if there["hub"] == "node" or "node" in there["apps"].values():
            raise RuntimeError("The Spark still holds the data / La Spark sigue teniendo los datos")
        self._signed({"epoch": there["epoch"]}, [app for app, where in record["apps"].items() if where == "node"], True)
        self._home([item for app in record.get("running") or [] if (item := self.luggage(app).get("item"))])
        self.job.end("done")
        return True

    def _staged(self, app: str, into: str) -> Path:
        return self.folder / "incoming" / app / into

    def _kept(self, app: str, into: str) -> Path:
        """Where the replaced files of the PC go. The ones of a conflict are somebody's work: they are not cleaned up later."""
        trip = str(self.luggage(app).get("trip"))
        if (self.job.data["apps"].get(app) or {}).get("decision") == "node":
            return self.folder / "kept" / f"{app}-{trip}-pc" / into
        return self.folder / "previous" / trip / app / into

    def _bring(self, item: dict[str, Any], decision: Optional[str]) -> None:
        """What the Spark has different, next to the PC's folder and checked. The folder itself is not touched yet."""
        app, staged = item["id"], {}
        self.job.app(app, state="comparing")
        left = self.luggage(app).get("parts") or {}
        names = carry.portable if os.name == "nt" else (lambda rel: rel)
        record = self.node.call("paths", app).get("paths") or {}
        mine, touched = {}, []
        for part in item["parts"]:
            if carry.in_use(part["path"], part["patterns"]):
                raise Stays(f"{item['name']} is open on the PC / {item['name']} está abierta en el PC")
            mine[part["into"]] = carry.manifest(part["path"], part["patterns"])
            moved = carry.differences(left.get(part["into"], {}), mine[part["into"]])
            touched += [rel for rel in moved if rel.split("/")[-1] not in TRIVIAL and not rel.startswith("skills/")]
        if touched and decision is None:
            raise Conflict(touched)
        aside = self.folder / "kept" / f"{app}-{time.strftime('%Y%m%d-%H%M%S')}"
        for part in item["parts"]:
            into = part["into"]
            self.job.app(app, state="copying")
            whole = decision == "pc"
            target = aside.with_name(aside.name + "-spark") / into if whole else self._staged(app, into)
            for attempt in (1, 2, 3):
                try:
                    got = self.node.fetch(app, part, target, {} if whole else mine[into], exact=bool(touched), names=names, progress=self._progress(app))
                    break
                except LinkError as exc:
                    if not exc.dropped or attempt == 3:
                        raise
                    time.sleep(3 * attempt)
            files, gone = [names(rel) for rel in got["changed"]], [] if whole else got["extra"]
            self.job.app(app, state="checking")
            bad = carry.check_databases(target, only=files)
            if bad:
                raise RuntimeError(f"it did not arrive whole: {bad} / no ha llegado entera: {bad}")
            changed = paths.write_back(target, record, files) if into == "data" else {}
            bad = carry.check_databases(target, only=list(changed))
            if bad:
                raise RuntimeError(f"its paths could not be put back: {bad} / no se han podido poner sus rutas: {bad}")
            expected = {names(rel): meta for rel, meta in got["manifest"].items() if names(rel) not in changed}
            staged[into] = {"files": [] if whole else files, "gone": gone, "new": [] if whole else [names(rel) for rel in got["new"]],
                            "turned": sorted(changed), "renamed": got["renamed"]}
            if not whole:
                carry.write_json(self.folder / "incoming" / f"{app}.{into.replace('/', '+')}.expected.json", expected)
        self.job.app(app, state="brought", staged=staged, decision=decision, changes=sum(len(row["files"]) + len(row["gone"]) for row in staged.values()))

    def _settle(self, item: dict[str, Any]) -> None:
        app = item["id"]
        self.job.app(app, state="settling")
        for part in item["parts"]:
            row = self.job.data["apps"][app]["staged"][part["into"]]
            carry.settle(part["path"], self._staged(app, part["into"]), self._kept(app, part["into"]), row["files"], row["gone"])
            if self.job.data["apps"][app].get("decision") == "pc":
                continue
            expected = carry.read_json(self.folder / "incoming" / f"{app}.{part['into'].replace('/', '+')}.expected.json", {})
            now = carry.manifest(part["path"], part["patterns"])
            wrong = [rel for rel, meta in expected.items() if not carry.same(meta, now.get(rel))]
            extra = [rel for rel in now if rel not in expected and rel not in row["turned"]]
            if wrong or extra:
                raise RuntimeError(f"the PC's copy does not match: {', '.join([*wrong, *extra][:5])} / la copia del PC no coincide: {', '.join([*wrong, *extra][:5])}")
        self.job.app(app, state="settled")

    def _unsettle(self, item: dict[str, Any]) -> None:
        """The PC's folder as it was before this return."""
        for part in item["parts"]:
            row = ((self.job.data["apps"].get(item["id"]) or {}).get("staged") or {}).get(part["into"])
            if row:
                carry.unsettle(part["path"], self._kept(item["id"], part["into"]), row["files"], row["gone"], row["new"])
                shutil.rmtree(self._kept(item["id"], part["into"]), ignore_errors=True)
        self.job.app(item["id"], state="waiting")

    def _merge_settings(self) -> None:
        """Preferences changed on the Spark (language, person, rules of the Hub's page…) come home; paths and programs do not."""
        from .config import _changed_fields
        try:
            before = self.luggage(HUB)["hub_json"]
            after = self.node.call("read", "hub/data/hub.json").get("json") or {}
            own = ("roots", "icon_dirs", "launch_overrides", "repos", "backup", "browser", "window_engine", "faustus_dir", "faustus_python", "agent_watch",
                   "apps", "fleet", "port")
            now = carry.read_json(self.data_dir / "hub.json", {}) or {}
            merged = _changed_fields(now, {k: v for k, v in before.items() if k not in own}, {k: v for k, v in after.items() if k not in own})
            if merged != now:
                carry.write_json(self.data_dir / "hub.json", merged)
        except Exception:  # noqa: BLE001 - a preference is not worth a return
            log.exception("settings of the Spark were not merged")

    def _tidy(self) -> None:
        shutil.rmtree(self.folder / "incoming", ignore_errors=True)
        for name, keep in (("previous", 2),):
            folder = self.folder / name
            rows = sorted((p for p in folder.iterdir() if p.is_dir()), key=lambda p: p.stat().st_mtime) if folder.is_dir() else []
            for old in rows[:-keep]:
                shutil.rmtree(old, ignore_errors=True)

    # ---------------------------------------------------------------------------------------- after a cut
    def resume(self) -> bool:
        """The PC starts while the Hub is away, or half of a trip was left undone: finish what was under way."""
        job, record = self.job.data, self.record.read()
        if job.get("state") != "running" or self.job.alive() and job.get("pid") != os.getpid():
            return False
        self.job.set(pid=os.getpid())
        if job.get("kind") == "go" and record["hub"] == "node":
            self.arrive()
            return True
        if job.get("kind") == "back":
            decisions, only = job.get("decisions") or {}, job.get("only")
            rows = {app: self.luggage(app)["item"] for app in job.get("apps") or {} if self.luggage(app).get("item")}
            if job.get("phase") == "sign":
                ids = [app for app in job.get("settled") or [] if app != HUB]
                answer = self._sign(job["ticket"], ids, HUB in (job.get("settled") or []))
                if answer is not None:
                    self._signed(answer, ids, HUB in job["settled"])
                    if HUB in job["settled"]:
                        self._home([rows[app] for app in record.get("running") or [] if app in ids])
                    with contextlib.suppress(LinkError):
                        self.node.call("retire", timeout=240)
                    self._tidy()
                    self.job.end("done")
                    return True
                settled = job.get("settled") or []
            else:
                settled = job.get("settling") or []
            for app in settled:
                if (job["apps"].get(app) or {}).get("staged"):
                    self._unsettle(rows[app])
            self.back(decisions=decisions, only=only)
            return True
        return False


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="hoard-travel")
    parser.add_argument("data_dir")
    parser.add_argument("--port", type=int, default=8810)
    parser.add_argument("--do", default="go", choices=["go", "back", "prepare", "resume", "stand"])
    parser.add_argument("--decide", default="{}")
    args = parser.parse_args(argv)
    from .hub_logging import configure
    configure(logging.INFO, os.path.join(args.data_dir, "logs"), to_file=sys.stderr is None)
    trip = Trip(args.data_dir, port=args.port)
    if args.do == "prepare":
        trip.job.begin("prepare", [trip.hub_item, *trip.items()], node=trip.node.name)
        with trip._can_cancel():
            try:
                wrong = trip.prepare()
                trip._still_going()
                trip.job.end("done" if HUB not in wrong else "failed", _says(wrong[HUB]) if HUB in wrong else None)
            except BaseException as exc:  # noqa: BLE001
                trip._called_off(exc)
                return 1
        return 0
    if args.do == "resume":
        trip.resume()
        return 0
    if args.do == "back":
        decisions = json.loads(args.decide)
        trip.back(decisions=decisions, only=list(decisions) or None)
        return 0
    if args.do == "go":
        try:
            trip.go()
        except BaseException as exc:  # noqa: BLE001 - whatever happened, somebody has to answer on the Hub's port
            log.exception("travel")
            trip.job.end("asks" if trip.record.away() else "failed", _says(exc), ask="arrive" if trip.record.away() else None)
        if trip.record.away() and trip.stand is not None:
            trip.stand.wait()
        return 0
    from .travel_stand import StandIn
    stand = trip.stand = StandIn(trip)
    stand.open()
    stand.work(trip.resume)
    stand.wait()
    return 0


if __name__ == "__main__":
    sys.exit(main())

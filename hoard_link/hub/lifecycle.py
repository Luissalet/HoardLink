"""Cooperative shutdown of the current headless server only."""
import logging
import threading
import uuid

from . import watchdog


def blockers(hub):
    busy = []
    integration = hub.facet("integration")
    if integration and integration.active:
        busy.append("integration")
    executor = hub.facet("executors")
    if executor and any(r["status"] == "running" for r in executor.runs()["runs"]):
        busy.append("executors")
    console = hub.facet("agora_console")
    if console and console.busy_for_shutdown():
        busy.append("agora_console")
    restore = hub.facet("app_restore")
    if restore and restore._run_lock.locked():
        busy.append("app_restore")
    if any(row["running"] for row in hub.jobs.list()):
        busy.append("jobs")
    if hub.link.gate.active or hub.link.gate.waiting:
        busy.append("chat")
    leases = hub.leases.status()
    if leases["leases"] or leases["queue"]:
        busy.append("gpu")
    return busy


class Lifecycle:
    def __init__(self, hub):
        self.hub = hub
        self.generation = uuid.uuid4().hex
        self.lock = threading.Lock()
        self.ready = threading.Event()
        self.action = None
        self.error = None
        self.posts = 0

    def admit_post(self):
        with self.lock:
            if self.action:
                return False
            self.posts += 1
            return True

    def finish_post(self):
        with self.lock:
            self.posts -= 1

    def request(self, action):
        if action not in ("status", "start", "restart", "stop"):
            return {"ok": False, "status": 400, "error": "Unknown Hub action"}
        with self.lock:
            result = {"ok": True, "generation": self.generation, "state": self.action or "running",
                      "last_error": self.error, "available": True}
            if action in ("status", "start"):
                return result
            if self.action:
                return dict(result, ok=False, status=409, error="Hub already closing")
            busy = ["http"] if self.posts > 1 else blockers(self.hub)
            if busy:
                return dict(result, ok=False, status=409, blockers=busy, error="Hub busy - " + ", ".join(busy))
            self.action = action
            self.error = None
            # Let the caller receive the acknowledgement before the HTTP loop ends.
            threading.Timer(0.6, self.ready.set).start()
            return dict(result, state=action, last_error=None)

    def wait(self):
        while True:
            self.ready.wait()
            with self.lock:
                self.ready.clear()
                try:
                    busy = ["http"] if self.posts else blockers(self.hub)
                    if not busy:
                        if self.action == "stop":
                            watchdog.mark_closed(self.hub.config.data_dir)
                        return self.action
                    self.error = "Hub busy - " + ", ".join(busy)
                except Exception as exc:
                    self.error = str(exc)
                logging.getLogger("hoard_hub").warning("Shutdown cancelled: %s", self.error)
                self.action = None


def operate(hub, action):
    control = getattr(hub, "lifecycle", None)
    if control is None:
        return {"ok": action in ("status", "start"), "available": False, "state": "running",
                "error": "Lifecycle control requires a non-isolated headless Hub"}
    return control.request(action)

"""Bring back, when the Hub starts, the local apps that were running before.

The Hub remembers which local apps the person had running (the keep-alive facet keeps that set in
``<data>/running-apps.json``): an app joins it when someone starts it (the page, a tool, an agent) or when it is
seen answering, and leaves it only when someone stops it on purpose. An app that falls on its own, or that the
PC takes down when it restarts, stays in it.

When the serving Hub comes up it waits a short settle (``HOARD_HUB_RESTORE_SETTLE_S``, 10 s) and then, for every
remembered app and every app on the keep-alive list:

* an app that already answers is **adopted** (the Hub alone restarted: the apps kept running);
* an app that is down is **started** without a window, through the Hub's own start (one lock per app, so a manual
  start at the same moment never spawns a second copy), waiting for its health and trying once more when the first
  attempt fails;
* first the apps others need (the central memory, the owners of the family services, the apps another manifest
  ``uses`` and the ones whose manifest says ``"service": true``), then the rest, at most three at a time; one
  failure never holds back the others;
* an app hosted inside another (``x-family.absorbed_by``) brings back its host; apps placed on another machine,
  apps that only start by hand (``auto_start: false``), apps that open their own window and apps on the
  ``never_restore`` list are skipped and named in the report.

``hub.json`` ``apps.restore_on_start`` (``"on"`` by default, ``"off"``) turns the boot pass off;
``apps.never_restore`` lists apps it must leave alone. ``hub_restore_apps`` runs the same pass on demand
(idempotent: running apps are adopted, a pass already under way is not started twice) and ``hub_restore_status``
reads the last report, also at ``GET /api/app-restore``.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Optional

from ..atomic import read_json, write_json_atomic
from . import procs
from .facets import Facet, Request, deny_anonymous, deny_unless_hub
from .isolation import passive_error
from .knowledge_status import absorbed_host

logger = logging.getLogger("hoard_hub.app_restore")

CENTRAL_MEMORY = "mopple"
CONCURRENCY = 3
RETRY_PAUSE_S = 3.0
DEFAULT_SETTLE_S = 10.0
REPORT_FILE = "app-restore-last.json"
#: Plain health wait for an app whose launch hint names no readiness URL.
HEALTH_WAIT_S = 30.0

#: Why an app was not started, in both languages of the page.
REASONS: dict[str, tuple[str, str]] = {
    "unknown": ("Ya no está en el catálogo.", "No longer in the catalogue."),
    "host_unknown": ("Su anfitriona no está en el catálogo.", "Its host app is not in the catalogue."),
    "never": ("Está en la lista «nunca restaurar».", "It is on the never-restore list."),
    "manual_only": ("Solo se arranca a mano.", "It is only started by hand."),
    "window": ("Abre su propia ventana: se arranca a mano.", "It opens its own window: start it by hand."),
    "not_launchable": ("El Hub no sabe arrancarla.", "The Hub cannot start it."),
    "placed": ("Está colocada en otra máquina.", "It is placed on another machine."),
    "stopped_by_hand": ("Se paró a mano: se arranca a mano.", "It was stopped by hand: start it by hand."),
    "port_taken": ("Otro programa ocupa su puerto.", "Another program holds its port."),
    "not_ready": ("No respondió a tiempo.", "It did not answer in time."),
    "start_failed": ("No arrancó.", "It did not start."),
}


#: Why an app that runs now is not in the remembered set (``not_remembered`` in the status), in both languages.
NOT_REMEMBERED: dict[str, tuple[str, str]] = {
    "manual_only": ("Su manifiesto pide que solo se arranque a mano (auto_start: false): no se recuerda.",
                    "Its manifest says it only starts by hand (auto_start: false): it is not remembered."),
    "never_builtin": ("El Hub nunca la mantiene ni la restaura: se arranca a mano.",
                      "The Hub never keeps or restores it: it is started by hand."),
    "not_launchable": ("El Hub no sabe arrancarla: no tiene orden de arranque.",
                       "The Hub cannot start it: it has no launch command."),
    "hosted": ("Vive dentro de su anfitriona: se recuerda y se restaura la anfitriona.",
               "It lives inside its host: the host is what is remembered and restored."),
    "placed": ("Está colocada en otra máquina.", "It is placed on another machine."),
    "not_local": ("No corre en este PC.", "It does not run on this PC."),
    "health_excluded": ("Su salud no se comprueba (directory_health_excluded_apps).",
                        "Its health is not checked (directory_health_excluded_apps)."),
    "stopped_by_hand": ("Se paró a mano y volvió a arrancar antes de la parada.",
                        "It was stopped by hand and the process answering predates the stop."),
    "watch_off": ("La vigilancia de apps en marcha está apagada en este Hub.",
                  "The running-apps watch is off on this Hub."),
    "not_seen_yet": ("Arrancó fuera del Hub y la vigilancia aún no la ha visto: se recordará en la próxima pasada.",
                     "It started outside the Hub and the watch has not sampled it yet: the next pass remembers it."),
}


def _flag(value: Any, default: bool = True) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.strip().lower() in ("on", "true", "yes", "1"):
        return True
    if isinstance(value, str) and value.strip().lower() in ("off", "false", "no", "0"):
        return False
    return default


def settings_of(config: Any) -> dict[str, Any]:
    """``hub.json`` ``apps`` as ``{restore_on_start: "on"|"off", never_restore: [ids]}``."""
    raw = getattr(config, "apps", None)
    raw = raw if isinstance(raw, dict) else {}
    never = raw.get("never_restore")
    never = [str(a).strip() for a in never if isinstance(a, str) and a.strip()] if isinstance(never, list) else []
    return {"restore_on_start": "on" if _flag(raw.get("restore_on_start"), True) else "off",
            "never_restore": sorted(dict.fromkeys(never))}


def critical_ids(apps: Iterable[Any], service_owners: Iterable[str] = ()) -> set[str]:
    """The apps other apps need: the central memory, the family service owners, every app another manifest
    ``uses`` and every app whose manifest declares ``"service": true`` (or ``"role": "service"``)."""
    out = {CENTRAL_MEMORY, *(o for o in service_owners if o and o != "hub")}
    for app in apps:
        family = getattr(app, "family", None) or {}
        uses = family.get("uses")
        if isinstance(uses, list):
            out.update(u.strip() for u in uses if isinstance(u, str) and u.strip())
        if family.get("service") is True or family.get("role") == "service":
            out.add(app.id)
    return out


@dataclass
class PlanItem:
    app: str                       # the app the pass acts on (the host for an app hosted inside another)
    name: str = ""
    tier: int = 1                  # 0: needed by others, started first
    skip: Optional[str] = None     # a REASONS key when the pass leaves it alone
    via: list[str] = field(default_factory=list)  # remembered apps this one brings back (hosted ones)

    def to_dict(self) -> dict[str, Any]:
        return {"app": self.app, "name": self.name or self.app, "tier": self.tier, "skip": self.skip,
                "via": list(self.via)}


def build_plan(wanted: Iterable[str], resolve: Callable[[str], Any], *, critical: Iterable[str] = (),
               never: Iterable[str] = (), placed: Callable[[str], Any] = lambda _id: None,
               stopped: Callable[[str], bool] = lambda _id: False,
               manual_only: Callable[[Any], bool] = lambda app: app.family.get("auto_start") is False) -> list[PlanItem]:
    """What a restore pass does, in order: tier 0 (the central memory first) before tier 1, each by id; skipped
    apps last. Pure: everything it needs about the Hub comes in as arguments."""
    critical, never = set(critical), set(never)
    items: dict[str, PlanItem] = {}
    for wanted_id in dict.fromkeys(str(a).strip() for a in wanted if str(a).strip()):
        app = resolve(wanted_id)
        if app is None:
            items.setdefault(wanted_id, PlanItem(wanted_id, wanted_id, skip="unknown"))
            continue
        target, via = app, []
        host_id = absorbed_host(app.family)
        if host_id and host_id != app.id:
            target = resolve(host_id)
            via = [app.id]
            if target is None:
                items.setdefault(app.id, PlanItem(app.id, getattr(app, "name", app.id), skip="host_unknown"))
                continue
        item = items.get(target.id)
        if item is not None:
            item.via.extend(v for v in via if v not in item.via)
            continue
        item = PlanItem(target.id, getattr(target, "name", target.id), tier=0 if target.id in critical else 1, via=via)
        if target.id in never or any(v in never for v in via):
            item.skip = "never"
        elif manual_only(target):
            item.skip = "manual_only"
        elif getattr(target, "kind", "app") == "window-app":
            item.skip = "window"
        elif not target.launchable:
            item.skip = "not_launchable"
        elif placed(target.id):
            item.skip = "placed"
        elif stopped(target.id):
            item.skip = "stopped_by_hand"
        items[target.id] = item
    return sorted(items.values(), key=lambda i: (i.skip is not None, i.tier, i.app != CENTRAL_MEMORY, i.app))


def execute(plan: list[PlanItem], restore_one: Callable[[PlanItem], dict[str, Any]], *,
            concurrency: int = CONCURRENCY, stop: Optional[threading.Event] = None) -> list[dict[str, Any]]:
    """Run ``restore_one`` over the plan: tier 0 all done before tier 1 begins, ``concurrency`` at a time. An item
    that raises is reported as failed; the others carry on. Skipped items are reported as such."""
    results: list[dict[str, Any]] = []

    def guarded(item: PlanItem) -> dict[str, Any]:
        if stop is not None and stop.is_set():
            return {**item.to_dict(), "action": "skipped", "reason": "hub_closing"}
        t0 = time.monotonic()
        try:
            row = restore_one(item)
        except Exception as exc:  # noqa: BLE001 - one app never costs the others their restore
            logger.exception("Could not restore %s", item.app)
            row = {"action": "failed", "reason": "start_failed", "detail": f"{type(exc).__name__}: {exc}"}
        return {**item.to_dict(), "seconds": round(time.monotonic() - t0, 1), **row}

    for tier in (0, 1):
        batch = [i for i in plan if i.skip is None and i.tier == tier]
        if not batch:
            continue
        with ThreadPoolExecutor(max_workers=max(1, min(int(concurrency), len(batch))),
                                thread_name_prefix="hoard-hub-restore") as pool:
            results.extend(pool.map(guarded, batch))
    results.extend({**i.to_dict(), "action": "skipped", "reason": i.skip} for i in plan if i.skip is not None)
    return results


def _reason_text(code: Optional[str]) -> dict[str, str]:
    es, en = REASONS.get(code or "", ("", ""))
    return {"es": es, "en": en}


def settle_seconds(env: Optional[dict[str, str]] = None) -> float:
    try:
        return max(0.0, float((env if env is not None else os.environ).get("HOARD_HUB_RESTORE_SETTLE_S", DEFAULT_SETTLE_S)))
    except ValueError:
        return DEFAULT_SETTLE_S


class AppRestoreFacet(Facet):
    id = "app_restore"
    ui_scripts = ("app_restore.js",)

    def __init__(self, hub: Any):
        super().__init__(hub)
        self.path = os.path.join(hub.config.data_dir, REPORT_FILE)
        self._lock = threading.RLock()
        self._run_lock = threading.Lock()
        self._stop = threading.Event()
        self._current: Optional[dict[str, Any]] = None
        last = read_json(self.path)
        self._last: Optional[dict[str, Any]] = last if isinstance(last, dict) else None

    def close(self) -> None:
        self._stop.set()

    # -- settings ---------------------------------------------------------------------------------------------------
    def settings(self) -> dict[str, Any]:
        return settings_of(self.hub.config)

    def set_settings(self, body: dict[str, Any]) -> dict[str, Any]:
        if getattr(self.hub.config, "isolated", False):
            return passive_error()
        current = self.settings()
        on = current["restore_on_start"] == "on"
        never = list(current["never_restore"])
        if "restore_on_start" in body:
            on = _flag(body.get("restore_on_start"), on)
        if isinstance(body.get("never_restore"), list):
            never = [str(a).strip() for a in body["never_restore"] if isinstance(a, str) and a.strip()]
        app_id = str(body.get("app") or "").strip()
        if app_id and "never" in body:
            app = self.hub.get(app_id)
            app_id = app.id if app is not None else app_id
            never = [a for a in never if a != app_id] + ([app_id] if _flag(body.get("never"), False) else [])
        raw = self.hub.config.apps if isinstance(getattr(self.hub.config, "apps", None), dict) else {}
        updated = {**raw, "restore_on_start": "on" if on else "off", "never_restore": sorted(dict.fromkeys(never))}
        with self._lock:
            self.hub.config.apps = updated
            try:
                self.hub.config.save()
            except OSError as exc:
                return {"ok": False, "error": f"could not save hub.json: {exc}"}
        return {"ok": True, "settings": self.settings()}

    # -- one app -----------------------------------------------------------------------------------------------------
    def _remember(self, app_id: str) -> None:
        watch = self.hub.facet("keepalive")
        if watch is not None:
            watch.record_running(app_id)

    def _healthy_within(self, app: Any, seconds: float) -> bool:
        deadline = time.monotonic() + seconds
        while True:
            if procs.health(app).state == "healthy":
                return True
            if time.monotonic() >= deadline or self._stop.wait(0.5):
                return False

    def restore_one(self, item: PlanItem) -> dict[str, Any]:
        """Adopt the app when it answers, else start it (no window) and wait for its health; one retry."""
        app = self.hub.get(item.app)
        if app is None:
            return {"action": "skipped", "reason": "unknown"}
        health = procs.health(app)
        if health.state == "healthy":
            self._remember(app.id)
            return {"action": "adopted", "pid": self.hub._running_pid(app), "attempts": 0}
        if health.state == "foreign":
            return {"action": "failed", "reason": "port_taken", "detail": health.detail, "attempts": 0}
        last: dict[str, Any] = {}
        for attempt in (1, 2):
            res = self.hub.start(app.id, wait=True, automatic=True)
            last = res
            if res.get("ok"):
                waited = 2.0 if app.launch is not None and app.launch.readiness_url else HEALTH_WAIT_S
                if res.get("ready") or self._healthy_within(app, waited):
                    # "already": someone else's start (a click, a tool) got there first under the same app lock.
                    return {"action": "adopted" if res.get("already") else "started", "pid": res.get("pid"),
                            "attempts": attempt}
            elif res.get("placement"):
                return {"action": "skipped", "reason": "placed", "attempts": attempt}
            elif "manually stopped" in str(res.get("error") or ""):
                return {"action": "skipped", "reason": "stopped_by_hand", "attempts": attempt}
            if attempt == 1 and self._stop.wait(RETRY_PAUSE_S):
                break
        foreign = procs.health(app).state == "foreign"
        reason = "port_taken" if foreign else "not_ready" if last.get("ok") else "start_failed"
        return {"action": "failed", "reason": reason, "attempts": 2,
                "detail": str(last.get("error") or last.get("detail") or ""), "pid": last.get("pid"),
                "log_tail": [str(line) for line in (last.get("log_tail") or [])][-6:]}

    # -- a pass ------------------------------------------------------------------------------------------------------
    def plan(self, only: Optional[list[str]] = None) -> list[PlanItem]:
        from ..service_contracts import OWNERS
        from .keepalive import NEVER

        watch = self.hub.facet("keepalive")
        if only is not None:
            wanted = list(only)
        else:
            wanted = [*(watch.remembered() if watch is not None else []), *(watch.apps() if watch is not None else [])]
        return build_plan(
            wanted, self.hub.get, critical=critical_ids(self.hub.apps, OWNERS.values()),
            never=self.settings()["never_restore"], placed=self.hub.placement.local_block,
            stopped=self.hub.automation_blocked,
            manual_only=lambda app: app.family.get("auto_start") is False or app.id in NEVER)

    def run(self, trigger: str = "manual", *, only: Optional[list[str]] = None, wait: bool = True) -> dict[str, Any]:
        """One restore pass. Idempotent: running apps are adopted, and a pass already under way is reported
        instead of starting a second one."""
        if getattr(self.hub.config, "isolated", False):
            return passive_error()
        if not self._run_lock.acquire(blocking=False):
            return {"ok": True, "already_running": True, "report": self._snapshot()}
        if wait:
            try:
                return {"ok": True, "report": self._run_locked(trigger, only)}
            finally:
                self._run_lock.release()

        def background() -> None:
            try:
                self._run_locked(trigger, only)
            finally:
                self._run_lock.release()

        threading.Thread(target=background, name="hoard-hub-restore", daemon=True).start()
        return {"ok": True, "started": True, "report": self._snapshot()}

    def retry_failed(self, *, wait: bool = True) -> dict[str, Any]:
        last = self._snapshot() or {}
        failed = [row["app"] for row in last.get("items", []) if row.get("action") == "failed"]
        if not failed:
            return {"ok": True, "nothing_to_retry": True, "report": last or None}
        return self.run("retry", only=failed, wait=wait)

    def boot(self) -> Optional[dict[str, Any]]:
        """The serving Hub's pass, after the settle (the keep-alive watch calls this)."""
        if getattr(self.hub.config, "isolated", False):
            return None
        if self.settings()["restore_on_start"] != "on":
            report = {"trigger": "boot", "enabled": False, "running": False, "started_at": time.time(),
                      "finished_at": time.time(), "duration_s": 0.0, "items": [], "counts": {}}
            self._save(report)
            return report
        return self.run("boot")["report"]

    def _run_locked(self, trigger: str, only: Optional[list[str]]) -> dict[str, Any]:
        started = time.time()
        plan = self.plan(only)
        report: dict[str, Any] = {"trigger": trigger, "enabled": True, "running": True, "started_at": started,
                                  "finished_at": None, "duration_s": None, "concurrency": CONCURRENCY,
                                  "planned": [i.to_dict() for i in plan], "items": [], "counts": {}}
        with self._lock:
            self._current = report
        rows = execute(plan, self.restore_one, concurrency=CONCURRENCY, stop=self._stop)
        for row in rows:
            row["reason_text"] = _reason_text(row.get("reason"))
        counts: dict[str, int] = {}
        for row in rows:
            counts[row["action"]] = counts.get(row["action"], 0) + 1
        finished = time.time()
        report.update(running=False, finished_at=finished, duration_s=round(finished - started, 1), items=rows,
                      counts=counts)
        report.pop("planned", None)
        self._save(report)
        with self._lock:
            self._current = None
        invalidate = getattr(self.hub, "invalidate_snapshot", None)
        if invalidate:
            invalidate()          # the Applications page shows the apps as they are now, not as they were at boot
        self.hub._safe_emit("hub.apps.restored", {"trigger": trigger, **counts,
                                                  "failed_apps": [r["app"] for r in rows if r["action"] == "failed"]})
        logger.info("app restore (%s): %s", trigger, counts)
        return report

    def _save(self, report: dict[str, Any]) -> None:
        with self._lock:
            self._last = report
        try:
            write_json_atomic(self.path, report)
        except OSError:
            logger.exception("Could not save the restore report")

    def _snapshot(self) -> Optional[dict[str, Any]]:
        with self._lock:
            current = self._current or self._last
            return dict(current) if current else None

    # -- views ---------------------------------------------------------------------------------------------------------
    def status(self) -> dict[str, Any]:
        watch = self.hub.facet("keepalive")
        remembered = watch.remembered() if watch is not None else []
        return {"ok": True, "settings": self.settings(), "running": self._current is not None,
                "remembered": remembered, "not_remembered": self.not_remembered(remembered),
                "keep_alive": watch.apps() if watch is not None else [],
                "settle_s": settle_seconds(), "concurrency": CONCURRENCY,
                "last": self._snapshot(), "file": self.path}

    def not_remembered(self, remembered: Iterable[str]) -> list[dict[str, Any]]:
        """Every app running now that is not in the remembered set, with why: ``[{app, name, reason, text}]``."""
        from .keepalive import NEVER, disabled_by_env

        try:
            rows = self.hub.snapshot().get("apps") or []
        except Exception:  # noqa: BLE001 - the status never fails for this
            return []
        remembered = set(remembered)
        watch = self.hub.facet("keepalive")
        excluded = set(getattr(self.hub.config, "directory_health_excluded_apps", None) or [])
        out = []
        for row in rows:
            app_id = row.get("id") if isinstance(row, dict) else None
            if not app_id or row.get("state") != "running" or app_id in remembered or row.get("alias_of"):
                continue
            app = self.hub.get(app_id)
            if app is None:
                continue
            if absorbed_host(app.family):
                reason = "hosted"
            elif app.id in NEVER:
                reason = "never_builtin"
            elif app.family.get("auto_start") is False:
                reason = "manual_only"
            elif not app.launchable:
                reason = "not_launchable"
            elif row.get("where") or self.hub.placement.local_block(app.id):
                reason = "placed"
            elif app.port is None or app.host not in ("localhost", "127.0.0.1", "::1"):
                reason = "not_local"
            elif app.id in excluded:
                reason = "health_excluded"
            elif self.hub.automation_blocked(app.id):
                reason = "stopped_by_hand"
            elif watch is None or getattr(self.hub.config, "isolated", False) or disabled_by_env():
                reason = "watch_off"
            else:
                reason = "not_seen_yet"
            es, en = NOT_REMEMBERED[reason]
            out.append({"app": app.id, "name": app.name, "reason": reason, "text": {"es": es, "en": en}})
        return sorted(out, key=lambda r: r["app"])

    def get(self, req: Request) -> Optional[Any]:
        if req.path == "/api/app-restore":
            return deny_anonymous(req) or self.status()
        return None

    def post(self, req: Request) -> Optional[Any]:
        if req.path in ("/api/app-restore", "/api/app-restore/settings"):
            denied = deny_unless_hub(req)
            if denied:
                return denied
        if req.path == "/api/app-restore":
            wait = bool(req.body.get("wait", False))
            return self.retry_failed(wait=wait) if req.body.get("only_failed") else self.run("manual", wait=wait)
        if req.path == "/api/app-restore/settings":
            return self.set_settings(req.body if isinstance(req.body, dict) else {})
        return None

    @classmethod
    def tools(cls) -> list[dict[str, Any]]:
        return [
            {"name": "hub_restore_status",
             "description": "Read the last restore of local apps: which apps the Hub remembers as running, which ones the "
                            "last pass started, adopted (already running), skipped or could not start and why, with times, "
                            "the apps running now that are not remembered and why (not_remembered: [{app, reason}]), "
                            "and the apps.restore_on_start setting. Keywords: restaurar apps, arranque, reinicio del PC, "
                            "restore apps at startup.",
             "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
             "annotations": {"readOnlyHint": True}},
            {"name": "hub_restore_apps",
             "description": "Bring back the local apps the person had running: adopt those already up and start the rest "
                            "without a window, needed apps first, three at a time, one retry each. Idempotent; a pass "
                            "already under way is reported instead of started twice. only_failed=true retries only the "
                            "apps the last pass could not start. Keywords: restaurar apps, volver a arrancar, restore apps.",
             "inputSchema": {"type": "object", "properties": {
                 "only_failed": {"type": "boolean", "description": "Retry only the apps that failed last time."},
                 "wait": {"type": "boolean", "description": "Wait for the pass to finish (default true)."}},
                 "additionalProperties": False}},
        ]

    def handlers(self) -> dict[str, Any]:
        def restore(args: dict[str, Any]) -> dict[str, Any]:
            wait = bool(args.get("wait", True))
            return self.retry_failed(wait=wait) if args.get("only_failed") else self.run("tool", wait=wait)

        return {"hub_restore_status": lambda args: self.status(), "hub_restore_apps": restore}

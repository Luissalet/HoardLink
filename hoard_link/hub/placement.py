"""Where Faustus, Hermes and Prometheus run: on this PC or on a Spark, never on both at once.

The switch is a job that stops the three apps on one side, copies their code and data to the other side, fixes the
settings that hold machine paths, and starts them there. While they live on the Spark the Hub refuses to start them on
this PC (by hand, automatically or from "start all"), and Faustus's own launcher on the PC refuses too (a marker in
``<faustus>/data/runtime/placement.json``), so the PC can be switched off and the stack keeps working on the Spark,
reachable from the tailnet. Coming back reverses every step.

State lives in ``<hub data>/placement.json``. Data transfers use size, modification time and SQLite checksums to send
only changes, streamed over SSH. Files the PC would lose when data comes back are moved to
``<hub data>/placement-trash/<when>/``. Code and built UI are staged on the Spark before replacing the active code.
The Spark keeps one runtime per app under ``~/faustus-stack``, run by systemd user services. ``placement_remote.py`` is the half that runs
on the Spark (standard library only).
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shlex
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import urlsplit

from .._process import popen_hidden, run_hidden
from ..atomic import read_json
from ..mail_helper import INSTALLATION_FILE
from ..proc import kill_tree, pid_alive
from . import placement_remote as pr
from .travel_state import node_home

logger = logging.getLogger("hoard_hub.placement")
APPS = ("faustus", "hermes", "prometheus")
STACK = "~/faustus-stack"
SPARK_HOME = "/home/luissalet"
SPARK_STACK = f"{SPARK_HOME}/faustus-stack"
SPARK_KEY = "~/.ssh/id_ed25519_dsv41_fabric"       # the key every Spark of the cluster accepts
REMOTE_HELPER = f"{STACK}/placement_remote.py"
PUBLISH_HELPER = """import hashlib, os, sys, tempfile
from pathlib import Path

destination = Path(sys.argv[1]).expanduser()
data = sys.stdin.buffer.read()
if hashlib.sha256(data).hexdigest() != sys.argv[2]:
    sys.exit("incomplete helper upload")
fd, pending = tempfile.mkstemp(prefix=".placement-helper-", dir=destination.parent)
try:
    with os.fdopen(fd, "wb") as stream:
        stream.write(data)
    os.replace(pending, destination)
finally:
    Path(pending).unlink(missing_ok=True)
"""
THREAD_NAME = "placement-switch"
MIN_FREE_GB = 4.0
PORTS = {"faustus": 7000, "hermes": 5221, "prometheus": 5205}
HEALTH = {"faustus": "/", "hermes": "/api/health", "prometheus": "/api/health"}
HEALTH_EXCLUDED_APPS = frozenset({"baird"})
HEALTH_EXCLUDED_PORTS = frozenset({5232})
SSH_OPTS = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=3",
            "-o", "TCPKeepAlive=yes"]
REMOTE_HEALTH_TTL_S = 30.0       # how old the "are they up on the Spark?" answer may be before it is asked again
SERVE_STATUS_TIMEOUT_S = 10.0    # asking tailscale what it already publishes is a quick question
SERVE_TIMEOUT_S = 15.0           # publishing a port must never hold the switch: a hung serve is a warning, not a failure
SSH_STEP_TIMEOUT_S = 20.0        # a step that only asks or writes a line answers in seconds, or it is hung
SSH_STEP_ATTEMPTS = 3            # ssh to a Spark hangs now and then; the same command answers at once on the next try
SSH_STEP_RETRY_MAX_S = 120.0     # a step allowed to take longer than this is real work: a timeout there is not a hang
# What a hung or dropped ssh connection looks like in its own error text (a real command failure is not retried).
SSH_TRANSIENT = ("connection timed out", "connection reset", "connection closed", "broken pipe", "no route to host",
                 "kex_exchange_identification", "not responding", "timed out")
PAUSED_ON_SPARK = [
    "Hermes: la vigilancia de ventanas abiertas de tu navegador («Mi ventana abierta»); necesita Windows y tu navegador",
    "Faustus: el control de tu navegador real y del escritorio de Windows",
    "Faustus: los modelos de Ollama de este PC y los conectores de sus apps cuando el PC o el enlace del Hub están apagados",
]
# Caches and per-machine browser profiles stay on each side; everything else is the app's state and moves with it.
COMMON_EXCLUDES = ["*.placement-tmp", "*/browser-profile", "browser-profile", "placement-elsewhere.json",
                   "*.tmp", "*.tmp.*", "*.lock"]           # atomic-write leftovers and locks are never state
DATA = {
    # WhatsApp's session travels with Faustus (it may run in one place only); its process record stays per machine.
    "faustus": ("data", ["fastembed_cache", "desktop-profile", "desktop-profile-apps", "reach-browser", "logs", "runtime",
                         "whatsapp/bridge.json", "voice-comparison-test", INSTALLATION_FILE]),
    "hermes": ("data", ["legacy-material", "logs", "cache", "*/cache"]),
    "prometheus": ("data", ["cache", "logs"]),
}
EXTRA_UNTRACKED = {"faustus": ["static/studio", "studio/embed/dist"]}   # built UI and the embeddable panel, not in git
# Hermes settings rewritten while it runs on the Spark (database, key, value there; "{faustus}" = the Faustus folder there),
# saved beforehand and restored on the way back. Off Windows the toast and the Hub's bus reach nobody, so the parcel
# notices of Shipments also go by e-mail there (from "medium": on the way, out for delivery, delivered, problems).
HERMES_KEYS = [("data/native/products/data/tantalus.db", "notify.email.faustus_dir", "{faustus}"),
               ("data/native/shipments/data/phileas.db", "mail.faustus_dir", "{faustus}"),
               ("data/native/shipments/data/phileas.db", "notify.email.enabled", "1"),
               ("data/native/shipments/data/phileas.db", "notify.email.min_severity", "medium")]
HERMES_PATH_KEYS = [(db, key) for db, key, _ in HERMES_KEYS]
PROMETHEUS_PATH_KEYS = ["recipes_dir"]
# Another Spark may have gone on with the apps while this one was off (Prometheus, docs/RELAY.md). Its folder says who is in charge.
RELAY_STATUS = "python3 ~/.local/share/prometheus-house/relay/post.py status 2>/dev/null || true"
RELAYED = ("faustus", "hermes")         # the ones another Spark goes on with; Prometheus stays with its own
MARKER = "placement-elsewhere.json"
NO_NODE = "No hay una Spark de destino configurada. / No target Spark is configured."
REMOTE_COPY = ("La Spark conserva la copia vigente. El PC sigue parado hasta completar el retorno de los datos. "
               "/ The Spark holds the current copy. PC apps stay stopped until the data returns.")


def _flags() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


def remote_health_targets(urls: Any = None) -> dict[str, tuple[int, str]]:
    """Known backend routes and the loopback ports and paths of additional placements."""
    targets = {app: (PORTS[app], HEALTH[app]) for app in APPS}
    if not isinstance(urls, dict):
        return targets
    for app, url in urls.items():
        if app in targets or app in HEALTH_EXCLUDED_APPS or not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", app):
            continue
        if not isinstance(url, str):
            continue
        try:
            endpoint = urlsplit(url)
            port = endpoint.port
        except ValueError:
            continue
        if (endpoint.scheme not in ("http", "https") or not endpoint.hostname
                or endpoint.username is not None or endpoint.password is not None
                or endpoint.query or endpoint.fragment or port == 0 or port in HEALTH_EXCLUDED_PORTS):
            continue
        targets[app] = (port or (443 if endpoint.scheme == "https" else 80), endpoint.path or "/")
    return targets


class PlacementError(RuntimeError):
    pass


class Placement:
    def __init__(self, hub: Any, *, runner: Optional[Callable[..., subprocess.CompletedProcess]] = None):
        self.hub = hub
        self.path = Path(hub.config.data_dir) / "placement.json"
        self.trash_root = Path(hub.config.data_dir) / "placement-trash"
        self.recipes_pc = Path(os.path.expanduser("~")) / "Desktop" / "Proyectos independientes" / "Sparks cluster" / "recipes"
        # On a trip the Hub itself runs on a Spark: that machine is this one, and it is asked without SSH.
        self.here = node_home() is not None
        self._run = runner or run_hidden
        self._lock = threading.RLock()
        self._thread: Optional[threading.Thread] = None
        # Faustus on the Spark keeps reaching this Hub (Agora, rooms, council) through a tunnel; started by the Hub's main.
        from .placement_link import HubLink
        self.link = HubLink(self)
        seed = read_json(self.path.with_name("placement-default.json"))
        self._default_node = seed if self._valid_node(seed) else None
        data = self.state()
        migrated = data["node"] is None and self._default_node is not None
        if migrated:
            data["node"] = self._default_node
        interrupted = (data.get("job") or {}).get("running")
        if interrupted:        # the Hub stopped mid-switch: say so instead of looking busy forever
            error = "el Hub se cerró a mitad del traslado; vuelve a pulsar el botón para terminarlo"
            if data.get("activation_pending"):
                error = f"{REMOTE_COPY} {error}"
            data["job"].update(running=False, ok=False, step="error", error=error)
        if migrated or interrupted:
            self._save(data)

    # ================================================================================= state
    @staticmethod
    def _valid_node(node: Any) -> bool:
        return (isinstance(node, dict) and isinstance(node.get("name"), str) and bool(node["name"].strip())
                and isinstance(node.get("ssh"), str) and bool(node["ssh"].strip()))

    def state(self) -> dict[str, Any]:
        saved = read_json(self.path)
        data = saved if isinstance(saved, dict) else {}
        data.setdefault("location", "pc")
        if not self._valid_node(data.get("node")):
            data["node"] = None
        data.setdefault("job", {"running": False})
        return data

    def _save(self, data: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        # Readers (the status route, the health poll) open the file without the lock. On Windows a replace over a file
        # somebody has open is refused for that instant: wait for the read to end instead of failing the whole move.
        for attempt in range(40):
            try:
                os.replace(tmp, self.path)
                return
            except PermissionError:
                if attempt == 39:
                    raise
                time.sleep(0.05)

    def _update(self, **changes: Any) -> dict[str, Any]:
        with self._lock:
            data = self.state()
            data.update(changes)
            self._save(data)
            return data

    def _log(self, line: str, step: Optional[str] = None) -> None:
        with self._lock:
            data = self.state()
            job = data.get("job") or {}
            job.setdefault("log", []).append(f"{time.strftime('%H:%M:%S')} {line}")
            job["log"] = job["log"][-80:]
            if step:
                job["step"] = step
            data["job"] = job
            self._save(data)

    def status(self) -> dict[str, Any]:
        data = self.state()
        node = data["node"]
        remote = node is not None and data["location"] == "sparks" and not (data.get("job") or {}).get("running")
        if self.here:
            return {"ok": True, "location": data["location"], "node": node["name"] if node else None, "since": data.get("since"), "job": {"running": False},
                    "apps": list(APPS), "urls": self._own_urls(data), "paused_on_spark": PAUSED_ON_SPARK, "nodes": [node["name"]] if node else [],
                    "remote": self.remote_health(), "travelling": True}
        if remote and not data.get("urls"):
            self._refresh_urls_later()
        out = {"ok": True, "location": data["location"], "node": node["name"] if node else None, "since": data.get("since"),
               "job": data.get("job"), "apps": list(APPS), "urls": data.get("urls") or {},
               "paused_on_spark": PAUSED_ON_SPARK, "nodes": list(self._placement_nodes(node))}
        if remote:
            out["remote"] = self.remote_health()
            out["hub_link"] = self.link.status()
        else:
            link = self.link.status()
            if link.get("up") or link.get("error"):
                out["hub_link"] = link                # a link that is failing is worth seeing even while a move runs
        return out

    @staticmethod
    def _own_urls(data: dict[str, Any]) -> dict[str, str]:
        """The three seen from their own machine: the page gets the addresses of the private network from the trip's door."""
        out = {}
        for app, url in (data.get("urls") or {}).items():
            out[app] = f"http://127.0.0.1:{PORTS[app]}{urlsplit(url).path if app != 'faustus' else ''}" if app in PORTS else url
        return out

    # ================================================================================= are they up on the Spark?
    def remote_health(self, *, since: float = 0) -> dict[str, Any]:
        """Is each of Faustus, Hermes and Prometheus up on the Spark (its user service and its HTTP answer)? The last answer,
        refreshed in the background after ``REMOTE_HEALTH_TTL_S`` or when it predates the requested placement timestamp.
        The Hub page polls every few seconds and does not wait for SSH."""
        with self._lock:
            cached = self.__dict__.get("_remote_health") or {"checked": None, "ok": None, "apps": {}, "error": ""}
            checked = float(cached.get("checked") or 0)
            if (checked < since or time.time() - checked > REMOTE_HEALTH_TTL_S) and not getattr(self, "_remote_refreshing", False):
                self._remote_refreshing = True
                threading.Thread(target=self._refresh_remote_health, name="placement-health", daemon=True).start()
        return cached

    @staticmethod
    def _health_command(targets: Optional[dict[str, tuple[int, str]]] = None) -> str:
        targets = remote_health_targets() if targets is None else targets
        return "; ".join(
            f"echo {app} $(systemctl --user is-active {app}.service 2>/dev/null) "
            f"$(curl -s -o /dev/null -w '%{{http_code}}' --max-time 4 "
            f"{shlex.quote(f'http://127.0.0.1:{port}{path}')} || true)"
            for app, (port, path) in targets.items()
        )

    @staticmethod
    def _parse_health(text: str, expected=APPS) -> dict[str, dict[str, Any]]:
        apps: dict[str, dict[str, Any]] = {}
        for line in (text or "").splitlines():
            parts = line.split()
            if not parts or parts[0] not in expected:
                continue
            service = parts[1] if len(parts) > 1 else "unknown"
            code = parts[2] if len(parts) > 2 else "000"
            apps[parts[0]] = {"service": service, "http": code,
                              "healthy": code.startswith(("2", "3")) or code in ("401", "403")}
        return apps

    def read_remote_health(self, targets: dict[str, tuple[int, str]], *, timeout: float = 30) -> dict[str, Any]:
        """Read only the selected services, leaving the shared snapshot alone."""
        try:
            out = self._ssh(self._health_command(targets), timeout=timeout) if targets else ""
            return {"checked": time.time(), "ok": True, "apps": self._parse_health(out, targets), "error": ""}
        except Exception as exc:  # noqa: BLE001 - an unreachable Spark is an answer too
            return {"checked": time.time(), "ok": False, "apps": {}, "error": str(exc)[-300:]}

    def _with_relay(self, state: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]:
        """``result`` with Faustus and Hermes as they are on the Spark that went on with them while theirs was off, and which one
        it is (``relay``). Without that, or while nobody says so, ``result`` as it came."""
        sparks = self.hub.facet("sparks") if hasattr(self.hub, "facet") else None
        if self.here or sparks is None or not state.get("node"):
            return result
        try:
            relay = sparks.relay()
        except Exception:  # noqa: BLE001 - what the node itself says still counts
            logger.debug("relay", exc_info=True)
            return result
        if not relay or sparks.key(relay["holder"]) == sparks.key(state["node"]["name"]):
            return result
        targets = {app: target for app, target in remote_health_targets().items() if app in RELAYED}
        try:
            there = self._parse_health(self._ssh(self._health_command(targets), timeout=20, node=relay["ssh"]), RELAYED) if relay["ssh"] else {}
        except Exception as exc:  # noqa: BLE001 - it says it is in charge and SSH does not reach it
            there = {}
            relay = {**relay, "error": str(exc)[-300:]}
        apps = dict(result["apps"])
        for app in RELAYED:
            here = apps.get(app) or {}
            # Its own Spark, once back, passes on what arrives at its address: the usual links work again.
            apps[app] = {"service": "relay", "http": "000", "healthy": False, **{k: v for k, v in (there.get(app) or {}).items() if k != "service"},
                         "where": relay["holder"], "door": bool(here.get("healthy"))}
        return {**result, "apps": apps, "relay": {k: v for k, v in relay.items() if k != "ssh"}}

    def _refresh_remote_health(self) -> None:
        state = self.state()
        result = self._with_relay(state, self.read_remote_health(remote_health_targets(state.get("urls"))))
        current = self.state()
        with self._lock:
            if (not (current.get("job") or {}).get("running")
                    and all(state.get(key) == current.get(key) for key in ("location", "since", "node", "urls"))):
                self._remote_health = result
            self._remote_refreshing = False
        try:
            self.hub.invalidate_snapshot()
        except Exception:  # noqa: BLE001
            pass

    def remote_app(self, app_id: str) -> Optional[dict[str, Any]]:
        """How the Hub should show ``app_id`` while it runs on the Spark (None when it runs here, or is not part of the stack):
        its state there, where, and the address that reaches it there."""
        if app_id not in APPS:
            return None
        data = self.state()
        if data["location"] != "sparks" or (data.get("job") or {}).get("running"):
            return None
        if data["node"] is None:
            return {"state": "down", "where": "Spark", "url": (data.get("urls") or {}).get(app_id) or "",
                    "detail": NO_NODE, "checked": None}
        node = data["node"]["name"]
        health = self.remote_health()
        app = (health.get("apps") or {}).get(app_id)
        relay = health.get("relay") if app and app.get("where") else None
        if health.get("checked") is None:
            state, detail = "starting", f"Comprobando en {node}…"
        elif relay:
            return self._relayed_app(app_id, app, relay, health, data)
        elif not health.get("ok"):
            state, detail = "down", f"No se pudo consultar {node}: {health.get('error') or 'sin respuesta'}"
        elif app and app["healthy"]:
            state, detail = "running", f"En marcha en {node} (servicio {app['service']}, HTTP {app['http']})"
        elif app and app["service"] in ("active", "activating", "reloading"):
            state, detail = "starting", f"Arrancando en {node} (servicio {app['service']}, HTTP {app['http']})"
        else:
            state, detail = "down", f"Parado en {node} (servicio {(app or {}).get('service', 'desconocido')})"
        urls = self._own_urls(data) if self.here else data.get("urls") or {}
        return {"state": state, "where": node, "url": urls.get(app_id) or "", "detail": detail, "checked": health.get("checked")}

    @staticmethod
    def _relayed_app(app_id: str, app: dict[str, Any], relay: dict[str, Any], health: dict[str, Any], data: dict[str, Any]) -> dict[str, Any]:
        """Faustus or Hermes on the Spark that went on with it: up, on its way or not, there; and the address that reaches it now."""
        usual, door = (data.get("urls") or {}).get(app_id) or "", urlsplit(relay.get("url") or "")
        url, parts = usual, urlsplit(usual)
        if door.hostname and not app.get("door"):          # its own Spark is off: the address of the one that went on
            url = f"{door.scheme}://{door.hostname}{f':{parts.port}' if parts.port else ''}{parts.path}"
        since = time.strftime("%H:%M", time.localtime(float(relay.get("since") or 0)))
        where = relay["holder"]
        if app["healthy"]:
            state, detail = "running", f"En marcha en {where} desde las {since} (HTTP {app['http']})"
        elif relay.get("failed"):
            state, detail = "down", f"{where} intentó seguir y no pudo"
        elif relay.get("error") or relay.get("ready"):
            state, detail = "down", f"No responde en {where}: {relay.get('error') or 'HTTP ' + app['http']}"
        else:
            state, detail = "starting", f"Arrancando en {where}"
        return {"state": state, "where": where, "url": url, "detail": detail, "checked": health.get("checked")}

    def local_block(self, app_id: str) -> Optional[str]:
        """Why ``app_id`` must not start on this PC now (None = it may). The switch itself is always allowed."""
        if app_id not in APPS or threading.current_thread().name == THREAD_NAME:
            return None
        data = self.state()
        if data["location"] == "sparks":
            if data["node"] is None:
                return NO_NODE
            if data.get("activation_pending"):
                return REMOTE_COPY
            return f"{app_id} se está ejecutando en {data['node']['name']}; cámbialo desde el Hub (Ejecutar en: PC)."
        if (data.get("job") or {}).get("running"):
            return f"{app_id} se está trasladando ahora mismo; espera a que termine el cambio de ubicación."
        return None

    # ================================================================================= ssh plumbing
    def _node(self) -> str:
        node = self.state()["node"]
        if node is None:
            raise PlacementError(NO_NODE)
        return node["ssh"]

    def _ssh(self, command: str, timeout: float = 120, input: Optional[str] = None, *, node: Optional[str] = None) -> str:
        # Bytes both ways: text mode on Windows would turn every "\n" sent into "\r\n" and read the Spark's UTF-8 as cp1252.
        # With nothing to send, ssh's own stdin is /dev/null: the remote command sees end-of-input at once instead of
        # waiting on a pipe that never closes, which is what left "sshd: …@notty" sessions behind on the Spark.
        r = self._run(["bash", "-c", command] if self.here and node is None else ["ssh", *SSH_OPTS, node or self._node(), command], capture_output=True, timeout=timeout,
                      input=input.encode("utf-8") if input is not None else None,
                      stdin=None if input is not None else subprocess.DEVNULL, creationflags=_flags())
        out = (r.stdout or b"").decode("utf-8", errors="replace")
        if r.returncode != 0:
            err = (r.stderr or b"").decode("utf-8", errors="replace")
            raise PlacementError(f"ssh {node or self._node()}: {(err or out).strip()[-400:]}")
        return out

    def _ssh_step(self, command: str, timeout: float = SSH_STEP_TIMEOUT_S, input: Optional[str] = None,
                  what: str = "") -> str:
        """A short ssh step (ask something, write a line): a hung or dropped connection is retried, a real failure is not.
        ssh to a Spark hangs now and then — the same command answers in under a second on the next try — and one hang used
        to end a whole move."""
        reason = ""
        attempts = SSH_STEP_ATTEMPTS if timeout <= SSH_STEP_RETRY_MAX_S else 1
        for attempt in range(1, attempts + 1):
            try:
                return self._ssh(command, timeout=timeout, input=input)
            except subprocess.TimeoutExpired:
                reason = f"sin respuesta en {timeout:.0f} s"
            except PlacementError as exc:
                if not any(mark in str(exc).lower() for mark in SSH_TRANSIENT):
                    raise
                reason = str(exc)[-200:]
            if attempt < attempts:
                self._log(f"aviso: ssh {self._node()} {what or 'en un paso corto'} falló ({reason}); reintento "
                          f"{attempt + 1}/{attempts}")
                time.sleep(2 * attempt)
        raise PlacementError(f"ssh {self._node()} {what or 'en un paso corto'}: {reason} tras "
                             f"{attempts} intento{'s' if attempts > 1 else ''}")

    def _put_text(self, remote: str, text: str) -> None:
        self._ssh_step(f"cat > {remote}", input=text, timeout=60, what=f"escribiendo {remote}")

    def _remote(self, args: str, timeout: float = 600) -> Any:
        out = self._ssh_step(f"python3 {REMOTE_HELPER} {args}", timeout=timeout, what=f"paso remoto «{args.split()[0]}»")
        return json.loads(out.strip().splitlines()[-1]) if out.strip() else None

    def _service(self, action: str, names=APPS) -> None:
        result = self._remote(f"svc {action} {' '.join(names)}")
        if isinstance(result, dict) and result.get("rc") == "0":
            return
        detail = (result.get("error") or f"rc={result.get('rc')}") if isinstance(result, dict) else "sin respuesta / no response"
        raise PlacementError(f"servicios en la Spark ({action}) / Spark services ({action}): {detail}")

    def _recover_services(self, *actions: str) -> list[str]:
        failures = []
        for action in actions:
            try:
                self._service(action)
            except Exception as exc:  # noqa: BLE001 - attempt both operations even if the first one fails
                failures.append(str(exc))
                self._log(f"ERROR: {exc}")
        return failures

    def _service_snapshot(self) -> dict[str, dict[str, str]]:
        result = self._remote(f"svc snapshot {' '.join(APPS)}")
        if not isinstance(result, dict) or set(result) != set(APPS) or any(
                not isinstance(unit, dict) or set(unit) != {"enabled", "active"}
                or any(not isinstance(value, str) or not value for value in unit.values())
                for unit in result.values()):
            raise PlacementError("estado de servicios de la Spark sin confirmar / Spark service state unconfirmed")
        return result

    def _restore_service_snapshot(self, before: dict[str, dict[str, str]]) -> list[str]:
        current = self._service_snapshot()
        failures = []
        for field, value, action in (("enabled", "enabled", "enable"),
                                     ("enabled", "enabled-runtime", "enable-runtime"),
                                     ("enabled", "disabled", "disable"),
                                     ("active", "active", "start"),
                                     ("active", "inactive", "stop")):
            names = [app for app in APPS if before[app][field] == value and current[app][field] != value]
            if names:
                try:
                    self._service(action, names)
                except Exception as exc:  # noqa: BLE001 - attempt recovery for the remaining units
                    failures.append(str(exc))
        if self._service_snapshot() != before:
            failures.append("estado anterior de los servicios sin confirmar / previous service state unconfirmed")
        return failures

    def _upload_helper(self) -> None:
        from .. import _process

        self._check_relay()                                 # the first step of every move, refresh and return
        self._ssh_step(f"mkdir -p {STACK}", what="creando la carpeta del stack")
        publish = f"python3 -c {shlex.quote(PUBLISH_HELPER)}"
        for path, source in ((f"{STACK}/placement_process.py", _process.__file__), (REMOTE_HELPER, pr.__file__)):
            text = Path(source).read_text(encoding="utf-8")
            digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
            self._ssh_step(f"{publish} {shlex.quote(path)} {digest}", input=text, timeout=60,
                           what="publicando el ayudante remoto")
        try:
            version = self._remote("version", timeout=60)
        except (PlacementError, ValueError) as exc:
            raise PlacementError(f"versión del ayudante remoto sin confirmar / remote helper version unconfirmed: "
                                 f"{exc}") from exc
        if version != {"protocol": pr.HELPER_PROTOCOL}:
            raise PlacementError(f"ayudante remoto incompatible / incompatible remote helper "
                                 f"(protocol {pr.HELPER_PROTOCOL} required, received {version!r})")

    def _upload_mail_helper(self) -> None:
        mail = Path(__file__).resolve().parent.parent / "mail_helper.py"
        destination = f"{STACK}/mail_helper.py"
        pending = f"{destination}.placement-tmp"
        self._ssh_step(f"cat > {pending} && mv -f {pending} {destination}", input=mail.read_text(encoding="utf-8"),
                       timeout=60, what="escribiendo el ayudante de correo")

    def _stream(self, command: str) -> subprocess.Popen:
        return popen_hidden(["ssh", *SSH_OPTS, self._node(), command], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, creationflags=_flags())

    # ================================================================================= what lives where on the PC
    def local_dirs(self) -> dict[str, Path]:
        root, _python = self.hub.faustus_runtime.installation()
        out: dict[str, Optional[Path]] = {"faustus": Path(root) if root else None}
        for app_id in ("hermes", "prometheus"):
            app = self.hub.get(app_id)
            out[app_id] = Path(app.folder) if app is not None and getattr(app, "folder", None) else None
        missing = [k for k, v in out.items() if v is None or not v.is_dir()]
        if missing:
            raise PlacementError("no encuentro en este PC: " + ", ".join(missing))
        return out  # type: ignore[return-value]

    # ================================================================================= code
    def _deploy_code(self, app_id: str, folder: Path, deployed: dict[str, Any]) -> None:
        yesterday = self.hub.facet("yesterday") if hasattr(self.hub, "facet") else None
        if yesterday is not None and yesterday.holds(app_id):
            self._log(f"{app_id}: se queda en la versión de ayer, como pediste; no envío el código nuevo")
            return
        revision = run_hidden(["git", "rev-parse", "HEAD"], cwd=folder, capture_output=True, text=True,
                              creationflags=_flags())
        head = revision.stdout.strip()
        if revision.returncode or not head:
            raise PlacementError(f"git rev-parse {app_id}: {(revision.stderr or '').strip()[-300:]}")
        extra = [p for p in EXTRA_UNTRACKED.get(app_id, []) if (folder / p).exists()]
        stamp = head + "|" + "|".join(f"{p}:{max((f.stat().st_mtime_ns for f in (folder / p).rglob('*') if f.is_file()), default=0)}"
                                      for p in extra)
        active = f"{STACK}/{app_id}"
        reconciled = self._remote(f"reconcile-code {active}")
        if not isinstance(reconciled, dict) or not isinstance(reconciled.get("revision"), str):
            raise PlacementError(f"{app_id}: conciliación de código sin confirmar / code reconciliation unconfirmed")
        if reconciled["revision"] == stamp:
            if deployed.get(app_id) != stamp:
                # The previous installer completed but its acknowledgement did not reach this Hub.
                deployed[app_id] = stamp
                deployed[app_id + ":restart"] = True
            self._log(f"{app_id}: el código ya está al día en la Spark ({head[:8]})")
            return

        if yesterday is not None:
            try:
                yesterday.before_deploy(app_id, self._node(), self._log)
            except Exception as exc:  # noqa: BLE001 - whatever it is, the data there has no copy yet
                raise PlacementError(f"{app_id}: {getattr(exc, 'es', None) or exc}") from exc
        self._log(f"{app_id}: enviando el código {head[:8]}", step=f"código de {app_id}")
        archive = run_hidden(["git", "archive", "--format=tar", head], cwd=folder, capture_output=True, creationflags=_flags())
        if archive.returncode != 0:
            raise PlacementError(f"git archive {app_id}: {archive.stderr.decode(errors='replace').strip()[-300:]}")

        stage = f"{STACK}/.{app_id}-code-{uuid.uuid4().hex}"
        incoming = f"{stage}/next"
        publishing = False
        try:
            proc = self._stream(f"mkdir -p {incoming} && tar -xf - -C {incoming}")
            try:
                _out, err = proc.communicate(archive.stdout, timeout=1800)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.communicate()
                raise
            if proc.returncode != 0:
                raise PlacementError(f"código de {app_id}: {err.decode(errors='replace').strip()[-300:]}")
            for rel in extra:
                files = [p.relative_to(folder).as_posix() for p in (folder / rel).rglob("*") if p.is_file()]
                command = f"rm -rf {incoming}/{shlex.quote(rel)} && tar -xf - -C {incoming}"
                self._send_files(command, folder, files, f"{rel} de {app_id}", timeout=1800)
            self._put_text(f"{incoming}/{pr.CODE_REVISION}", stamp)
            publishing = True
            if self._remote(f"install-code {active} {stage}") != {"installed": True}:
                raise PlacementError(f"{app_id}: instalación de código sin confirmar / code installation unconfirmed")
        finally:
            # Once promotion is requested, only the helper can know whether its backup is safe to remove.
            if not publishing:
                try:
                    self._ssh_step(f"rm -rf {stage}", what=f"retirando la copia provisional de {app_id}")
                except PlacementError as exc:
                    self._log(f"aviso: {exc}")
        deployed[app_id] = stamp
        # The new code on disk still needs a successful restart.
        deployed[app_id + ":restart"] = True

    def _ensure_runtime(self, app_id: str, folder: Path, deployed: dict[str, Any]) -> None:
        # The committed requirements: that is what git archive sent (uncommitted edits stay on the PC).
        req = run_hidden(["git", "show", "HEAD:requirements.txt"], cwd=folder, capture_output=True, creationflags=_flags())
        digest = hashlib.sha256(req.stdout).hexdigest()[:16] if req.returncode == 0 else ""
        key = app_id + ":requirements"
        if deployed.get(key) == digest and self._ssh_step(f"test -x {STACK}/{app_id}/venv/bin/python && echo ok || true",
                                                          what=f"comprobando el venv de {app_id}").strip() == "ok":
            return
        self._log(f"{app_id}: instalando dependencias en la Spark (la primera vez tarda unos minutos)", step=f"dependencias de {app_id}")
        self._ssh(f"cd {STACK}/{app_id} && (test -x venv/bin/python || python3 -m venv venv) && venv/bin/pip install -q --upgrade pip"
                  f" && venv/bin/pip install -q -r requirements.txt", timeout=2400)
        if app_id == "hermes":
            self._ssh(f"cd {STACK}/hermes && venv/bin/python -m playwright install chromium >/dev/null 2>&1;"
                      f" sudo -n venv/bin/python -m playwright install-deps chromium >/dev/null 2>&1; true", timeout=2400)
        deployed[key] = digest

    def _ensure_node_runtime(self) -> None:
        """Node.js for Faustus's WhatsApp bridge (the Spark has no system Node): the current LTS unpacked under
        ``~/faustus-stack/node``, where Faustus looks for it. Nothing to do when a Node is already there or on PATH."""
        out = self._ssh_step(f"if command -v node >/dev/null 2>&1 || test -x {STACK}/node/bin/node; then echo ok; fi",
                             what="comprobando Node.js").strip()
        if out == "ok":
            return
        self._log("instalando Node.js en la Spark para el puente de WhatsApp", step="Node.js")
        self._ssh(f"set -e; arch=$(uname -m); case $arch in aarch64|arm64) a=arm64;; x86_64) a=x64;; *) a=$arch;; esac;"
                  f" base=https://nodejs.org/dist/latest-v22.x;"
                  f" name=$(curl -fsSL $base/SHASUMS256.txt | awk '{{print $2}}' | grep \"linux-$a.tar.xz$\" | head -1);"
                  f" test -n \"$name\"; rm -rf {STACK}/node.tmp && mkdir -p {STACK}/node.tmp;"
                  f" curl -fsSL $base/$name | tar -xJ -C {STACK}/node.tmp --strip-components=1;"
                  f" rm -rf {STACK}/node && mv {STACK}/node.tmp {STACK}/node; {STACK}/node/bin/node -v", timeout=900)

    @staticmethod
    def _bridge_identity(faustus_dir: Path) -> tuple[Optional[int], Optional[float]]:
        rec = read_json(faustus_dir / "data" / "whatsapp" / "bridge.json", {})
        try:
            pid = int(rec.get("pid") or 0)
        except (AttributeError, ValueError, TypeError):
            return None, None
        created = rec.get("spawned_at")
        if type(created) not in (int, float) or not 0 < created < float('inf'):
            created = None
        return (pid, created) if pid > 0 else (None, None)

    @staticmethod
    def _bridge_pid(faustus_dir: Path) -> Optional[int]:
        return Placement._bridge_identity(faustus_dir)[0]

    def _stop_local_whatsapp(self, faustus_dir: Path) -> None:
        """Stop the verified local bridge before moving its session and encryption keys."""
        pid, created = self._bridge_identity(faustus_dir)
        if pid is None:
            return
        if os.name != "nt" and created is None:
            if not pid_alive(pid):
                return
            raise PlacementError("no se pudo verificar la identidad del puente local de WhatsApp")
        if not kill_tree(pid, created_at=created, grace_s=0):
            raise PlacementError("no se pudo verificar o parar el puente local de WhatsApp")
        self._log("WhatsApp: puente parado en el PC (su sesión viaja con Faustus)")

    def _ensure_node(self) -> list[str]:
        """Services survive logout (linger), Prometheus reaches every Spark (itself included) with the key the Sparks share,
        units written. Returns the services whose unit file changed."""
        self._ssh_step(f"sudo -n loginctl enable-linger $USER >/dev/null 2>&1; mkdir -p ~/.ssh {STACK}/prometheus-ssh;"
                       f" touch ~/.ssh/authorized_keys;"
                       f" if [ -f {SPARK_KEY}.pub ]; then grep -qF \"$(cat {SPARK_KEY}.pub)\" ~/.ssh/authorized_keys"
                       f" || cat {SPARK_KEY}.pub >> ~/.ssh/authorized_keys; fi", what="preparando los servicios")
        self._put_text(f"{STACK}/prometheus-ssh/config", self._prometheus_ssh_config())
        return list(self._remote(f"units {STACK}") or [])

    def _configured_sparks(self) -> list[dict[str, str]]:
        app = self.hub.get("prometheus")
        if app is None or not getattr(app, "folder", None):
            return []
        try:
            data = json.loads((Path(app.folder) / "data" / "settings.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        nodes = data.get("nodes") if isinstance(data, dict) else None
        return [node for node in nodes if isinstance(node, dict)] if isinstance(nodes, list) else []

    def _placement_nodes(self, current: Optional[dict[str, str]]) -> dict[str, dict[str, str]]:
        default = self._default_node
        choices = {default["name"]: default} if default else {}
        for node in self._configured_sparks():
            alias = str(node.get("ssh") or "").strip()
            name = str(node.get("name") or alias).strip()
            if re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", alias) and name:
                choices[name] = {"name": name, "ssh": alias, "host": str(node.get("host") or "").strip()}
        if current is not None:
            choices[current["name"]] = current
        return choices

    def spark_hosts(self) -> set[str]:
        """Network addresses and aliases from the Sparks inventory."""
        nodes = [self._default_node or {}, *self._configured_sparks(), self.state()["node"] or {}]
        return {
            value.strip().rstrip(".").casefold()
            for node in nodes
            for value in (node.get("api_host"), node.get("host"), node.get("ssh"))
            if isinstance(value, str) and value.strip()
        }

    def spark_at(self, address: str) -> str:
        """The name of the Spark with this address, «Spark 3», or nothing."""
        for node in (*self._configured_sparks(), self._default_node or {}, self.state()["node"] or {}):
            if address and address in (node.get("host"), node.get("api_host")):
                return re.sub(r"(?i)^spark[\s_-]*(\d)", r"Spark \1", str(node.get("name") or node.get("ssh") or ""))
        return ""

    def _prometheus_ssh_config(self) -> str:
        """Write Prometheus's own SSH configuration without changing ~/.ssh/config on the Spark."""
        lines = ["# written by the Hoard Hub (placement): how Prometheus reaches the Sparks from here", ""]
        for node in self._configured_sparks():
            alias, host = str(node.get("ssh") or "").strip(), str(node.get("host") or "").strip()
            if alias and host and " " not in alias:
                lines += [f"Host {alias}", f"  Hostname {host}", ""]
        lines += ["Host *", f"  User {SPARK_HOME.rsplit('/', 1)[-1]}", f"  IdentityFile {SPARK_KEY.replace('~', SPARK_HOME)}",
                  "  IdentitiesOnly yes", ""]
        return "\n".join(lines)

    # ================================================================================= data
    def _excludes_file(self, excludes: list[str]) -> str:
        path = f"{STACK}/excludes.json"
        self._put_text(path, json.dumps(excludes))
        return path

    def _push_dir(self, local: Path, remote: str, excludes: list[str],
                  checks: Optional[list[Callable[[], None]]] = None) -> dict[str, int]:
        mine = pr.manifest(str(local), excludes)
        if not mine:
            raise PlacementError(f"{local} está vacío en el PC; no lo copio")
        theirs = self._remote(f"manifest {remote} {self._excludes_file(excludes)}") or {}
        changed, deleted = pr.diff(mine, theirs)
        big = [r for r in changed if r in theirs and pr.sqlite_base(r) is None
               and mine[r][0] >= pr.BIG_FILE and theirs[r][0] >= pr.BIG_FILE]
        sent = sum(self._push_blocks(local / r, f"{remote}/{shlex.quote(r)}", mine[r]) for r in big)
        changed = [r for r in changed if r not in big]
        what = f"copiando {local.name}"
        if changed or deleted:
            self._put_text(f"{STACK}/deleted.json", json.dumps(deleted))
            out = self._send_files(f"python3 {REMOTE_HELPER} apply {remote} - {STACK}/deleted.json", local, changed, what)
            try:
                receipt = json.loads(out)
            except (ValueError, UnicodeError) as exc:
                raise PlacementError(f"{what}: acuse de copia inválido / invalid transfer receipt") from exc
            self._check_transfer(receipt, changed, deleted, what)
        self._check_sqlite_source(mine, lambda: pr.manifest(str(local), excludes), what, checks)
        return {"copied": len(changed) + len(big), "removed": len(deleted),
                "bytes": sum(mine[r][0] for r in changed) + sent}

    @staticmethod
    def _check_sqlite_source(before: dict, read_source: Callable[[], Any], what: str,
                             checks: Optional[list[Callable[[], None]]]) -> None:
        before = {name: meta for name, meta in before.items() if pr.sqlite_base(name) is not None}

        def verify() -> None:
            # A database skipped by diff can still change while other files transfer.
            after = read_source()
            if not isinstance(after, dict):
                raise PlacementError(f"{what}: manifiesto SQLite sin confirmar / SQLite manifest unconfirmed")
            if before != {name: meta for name, meta in after.items() if pr.sqlite_base(name) is not None}:
                raise PlacementError(f"{what}: SQLite cambió durante la copia / SQLite changed during transfer")

        if checks is None:
            verify()
        else:
            checks.append(verify)

    def _send_files(self, command: str, folder: Path, files: list[str], what: str, timeout: int = 3600) -> bytes:
        proc = self._stream(command)
        try:
            with proc.stdin:
                pr.pack_to(str(folder), files, proc.stdin)
            proc.stdin = None
            out, err = proc.communicate(timeout=timeout)
        except (OSError, subprocess.TimeoutExpired) as exc:
            proc.kill()
            proc.wait()
            raise PlacementError(f"{what}: {exc}") from exc
        if proc.returncode != 0:
            raise PlacementError(f"{what}: {err.decode(errors='replace').strip()[-300:]}")
        return out

    @staticmethod
    def _check_transfer(receipt: Any, files: list[str], deleted: list[str], what: str) -> None:
        if not isinstance(receipt, dict):
            raise PlacementError(f"{what}: acuse de copia inválido / invalid transfer receipt")
        if (receipt.get("extracted") != len(files) or receipt.get("removed") != len(deleted)
                or receipt.get("skipped") != 0):
            skipped = ", ".join(receipt.get("skipped_files") or [])
            raise PlacementError(f"{what}: copia incompleta / incomplete transfer "
                                 f"({receipt.get('extracted')}/{len(files)} + {receipt.get('removed')}/{len(deleted)})"
                                 + (f": {skipped}" if skipped else ""))

    def _push_blocks(self, local: Path, remote_file: str, meta: list[int]) -> int:
        """Send only the 4 MB blocks of a big file that differ from the Spark's copy. Returns the bytes sent."""
        theirs = self._remote(f"hashes {remote_file}") or []
        indices = pr.changed_blocks(pr.block_hashes(str(local)), theirs)
        proc = self._stream(f"python3 {REMOTE_HELPER} writeblocks {remote_file} {meta[0]} {meta[1]}")
        try:
            sent = pr.send_blocks(str(local), indices, proc.stdin)
            proc.stdin.close()
        except OSError as exc:
            proc.kill()
            raise PlacementError(f"copiando {local.name}: {exc}") from exc
        _out, err = proc.communicate(timeout=3600)
        if proc.returncode != 0:
            raise PlacementError(f"copiando {local.name}: {err.decode(errors='replace').strip()[-300:]}")
        return sent

    def _pull_blocks(self, local: Path, remote_file: str, meta: list[int]) -> int:
        """Bring only the blocks of a big file that differ from this PC's copy. Returns the bytes received."""
        theirs = self._remote(f"hashes {remote_file}") or []
        indices = pr.changed_blocks(theirs, pr.block_hashes(str(local)))
        self._put_text(f"{STACK}/blocks.json", json.dumps(indices))
        proc = popen_hidden(["ssh", *SSH_OPTS, self._node(), f"python3 {REMOTE_HELPER} readblocks {remote_file} {STACK}/blocks.json"],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=_flags())
        try:
            got = pr.receive_blocks(str(local), proc.stdout, meta[0], meta[1])
        finally:
            _out, err = proc.communicate(timeout=3600)
        if proc.returncode != 0:
            raise PlacementError(f"trayendo {local.name}: {err.decode(errors='replace').strip()[-300:]}")
        return got

    def _pull_dir(self, name: str, local: Path, remote: str, excludes: list[str], trash: Path,
                  checks: Optional[list[Callable[[], None]]] = None) -> dict[str, int]:
        excludes_path = self._excludes_file(excludes)
        theirs = self._remote(f"manifest {remote} {excludes_path}") or {}

        def read_source() -> Any:
            # Deferred checks run after other directories have reused the exclusions file.
            path = excludes_path if checks is None else self._excludes_file(excludes)
            return self._remote(f"manifest {remote} {path}")

        mine = pr.manifest(str(local), excludes)
        if mine and len(theirs) < max(3, len(mine) // 3):
            raise PlacementError(f"en la Spark solo hay {len(theirs)} ficheros de {name} (aquí {len(mine)}); no traigo nada para no perder datos")
        changed, deleted = pr.diff(theirs, mine)
        big = [r for r in changed if r in mine and pr.sqlite_base(r) is None
               and mine[r][0] >= pr.BIG_FILE and theirs[r][0] >= pr.BIG_FILE]
        got = sum(self._pull_blocks(local / r, f"{remote}/{shlex.quote(r)}", theirs[r]) for r in big)
        changed = [r for r in changed if r not in big]
        what = f"trayendo {name}"
        res = {"extracted": 0, "removed": 0, "skipped": 0, "skipped_files": []}
        if changed or deleted:
            self._put_text(f"{STACK}/files.json", json.dumps(changed))
            proc = popen_hidden(
                ["ssh", *SSH_OPTS, self._node(), f"python3 {REMOTE_HELPER} pack {remote} {STACK}/files.json -"],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=_flags(),
            )
            try:
                res = pr.apply_from(str(local), proc.stdout, deleted, str(trash / name))
            finally:
                _out, err = proc.communicate(timeout=3600)
                if proc.returncode != 0:
                    # The sender's error explains a truncated archive, including a rejected SQLite copy.
                    raise PlacementError(f"{what}: {err.decode(errors='replace').strip()[-300:]}")
            self._check_transfer(res, changed, deleted, what)
        self._check_sqlite_source(theirs, read_source, what, checks)
        return {"copied": res["extracted"] + len(big), "bytes": sum(theirs[r][0] for r in changed) + got, **res}

    def _pairs(self, dirs: dict[str, Path]) -> list[tuple[str, Path, str, list[str]]]:
        pairs = []
        for app_id in APPS:
            sub, excludes = DATA[app_id]
            pairs.append((app_id, dirs[app_id] / sub, f"{STACK}/{app_id}/{sub}", COMMON_EXCLUDES + excludes))
        if self.recipes_pc.is_dir():
            pairs.append(("recetas", self.recipes_pc, f"{STACK}/recipes", list(COMMON_EXCLUDES)))
        return pairs

    # ================================================================================= settings that hold paths
    @staticmethod
    def _read_local_paths(dirs: dict[str, Path]) -> dict[str, Any]:
        import sqlite3
        saved: dict[str, Any] = {"hermes": {}, "prometheus": {}}
        for db, key in HERMES_PATH_KEYS:
            path = dirs["hermes"] / db
            value = None
            if path.is_file():
                con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
                try:
                    row = con.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
                    value = row[0] if row else None
                except sqlite3.Error:
                    pass
                finally:
                    con.close()
            if value and key.endswith("_dir") and not Path(value).is_dir():
                value = None                     # a folder that no longer exists here: come back to "not set" (auto)
            saved["hermes"][f"{db}|{key}"] = value
        try:
            data = json.loads((dirs["prometheus"] / "data" / "settings.json").read_text(encoding="utf-8"))
            saved["prometheus"] = {k: data.get(k) for k in PROMETHEUS_PATH_KEYS}
        except (OSError, ValueError):
            pass
        return saved

    @staticmethod
    def _patches(dirs: dict[str, Path], side: str, saved: dict[str, Any]) -> dict[str, Any]:
        """The settings to write on ``side`` ("sparks": Spark paths; "pc": the values saved before leaving)."""
        out: dict[str, Any] = {"sqlite": [], "json": []}
        for db, key, there in HERMES_KEYS:
            if side == "sparks":
                out["sqlite"].append({"db": f"{SPARK_STACK}/hermes/{db}", "table": "settings", "key": key,
                                      "value": there.replace("{faustus}", f"{SPARK_STACK}/faustus")})
            elif f"{db}|{key}" in (saved.get("hermes") or {}):
                out["sqlite"].append({"db": str(dirs["hermes"] / db), "table": "settings", "key": key, "value": saved["hermes"][f"{db}|{key}"]})
        prom = "data/settings.json"
        if side == "sparks":
            out["json"].append({"file": f"{SPARK_STACK}/prometheus/{prom}", "path": ["recipes_dir"], "value": f"{SPARK_STACK}/recipes"})
        else:
            for key in PROMETHEUS_PATH_KEYS:
                if key in (saved.get("prometheus") or {}):
                    out["json"].append({"file": str(dirs["prometheus"] / prom), "path": [key], "value": saved["prometheus"][key]})
        return out

    def _spark_mail_policy(self) -> dict[str, Any]:
        spheres = self.hub.facet("spheres")
        return {
            "file": f"{SPARK_STACK}/faustus/data/{INSTALLATION_FILE}",
            "hermes_data": f"{SPARK_STACK}/hermes/data",
            "apps": [{"id": app.id, "name": app.name} for app in self.hub.apps if app.id != "hub"],
            "spheres": [{key: sphere[key] for key in ("id", "mail_accounts", "apps")}
                        for sphere in spheres.list()] if spheres is not None else [],
        }

    def _remote_patch(self, spec: dict[str, Any]) -> None:
        self._put_text(f"{STACK}/patch.json", json.dumps(spec))
        self._log("ajustes de la Spark: " + ", ".join(self._remote(f"patch {STACK}/patch.json") or []))

    # ================================================================================= markers the apps' own launchers read
    @staticmethod
    def _markers(dirs: dict[str, Path], where: Optional[dict[str, Any]]) -> None:
        paths = [dirs["faustus"] / "data" / "runtime" / "placement.json",
                 dirs["hermes"] / "data" / MARKER, dirs["prometheus"] / "data" / MARKER]
        for marker in paths:
            if where is None:
                marker.unlink(missing_ok=True)
            else:
                marker.parent.mkdir(parents=True, exist_ok=True)
                marker.write_text(json.dumps(where, ensure_ascii=False), encoding="utf-8")

    # ================================================================================= notices
    def _mail(self, subject: str, text: str, *, on_spark: bool) -> None:
        try:
            payload = json.dumps({"action": "send", "subject": subject, "text": text, "from_name": "Hoard Hub",
                                  "caller": {"app": "hub", "token": self.hub.token}})
            if on_spark:
                # The switch's regular poke comes after this notice. Open the link now, or wait for a look already in flight.
                link = self.link.tick()
                deadline = time.monotonic() + 10.0
                while not link["up"] and not link["error"] and time.monotonic() < deadline:
                    time.sleep(0.25)
                    link = self.link.status()
                if not link["up"]:
                    raise PlacementError(link["error"] or "el enlace al Hub aún no está disponible")
                command = f"cd {STACK}/faustus && venv/bin/python {STACK}/mail_helper.py {STACK}/faustus"
                out = self._ssh(command, input=payload, timeout=90)
            else:
                root, python = self.hub.faustus_runtime.installation()
                helper = Path(__file__).resolve().parent.parent / "mail_helper.py"
                env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
                r = self._run([str(python), str(helper), str(root)], input=payload, capture_output=True, encoding="utf-8",
                              timeout=90, cwd=str(root), env=env, creationflags=_flags())
                out = r.stdout
            answer = json.loads(out.strip().splitlines()[-1]) if out.strip() else {}
            self._log("aviso por correo enviado" if answer.get("ok") else f"no he podido enviar el aviso: {answer.get('error')}")
        except Exception as exc:  # noqa: BLE001 - a notice never breaks the switch
            self._log(f"no he podido enviar el aviso: {exc}")

    # ================================================================================= the switch
    def switch(self, to: str, node: str = "") -> dict[str, Any]:
        if to not in ("pc", "sparks"):
            return {"ok": False, "error": "destino desconocido (pc | sparks)"}
        if self.here:
            return {"ok": False, "error": "El Hub está de viaje: se mueven desde el PC, a la vuelta."}
        with self._lock:
            data = self.state()
            if (data.get("job") or {}).get("running"):
                return {"ok": False, "error": "ya hay un traslado en marcha", "job": data["job"]}
            if node and to != "sparks":
                return {"ok": False, "error": "solo se puede elegir una Spark al mover los servicios a una Spark"}
            current = data["node"]
            if node:
                target = self._placement_nodes(current).get(node)
                if target is None:
                    return {"ok": False, "error": f"Spark no configurada: {node}"}
                if current is None or target["ssh"] != current["ssh"]:
                    if data["location"] == "sparks":
                        return {"ok": False, "error": "vuelve al PC antes de elegir otra Spark"}
                    data.update(node=target, deployed={}, urls={})
                    self._remote_health = None
            if data["location"] == to == "pc" and (data.get("job") or {}).get("ok", True):
                return {"ok": True, "already": True, "location": to}
            if data["node"] is None:
                return {"ok": False, "error": NO_NODE}
            # Already on the Spark: "move there" again brings the PC's newer code (and dependencies) over and restarts
            # only the apps whose code changed. Their data stays where it is.
            data["job"] = {"running": True, "to": to, "started": time.time(), "step": "preparando", "log": [], "error": ""}
            if to == "sparks":
                data["job"]["node"] = data["node"]["name"]
            self._save(data)
        self._thread = threading.Thread(target=self._run_switch, args=(to,), name=THREAD_NAME, daemon=True)
        self._thread.start()
        return {"ok": True, "started": True, "to": to}

    def _run_switch(self, to: str) -> None:
        try:
            if to == "sparks" and self.state()["location"] == "sparks":
                self._refresh_sparks()
            else:
                (self._to_sparks if to == "sparks" else self._to_pc)()
            self._finish(ok=True)
        except Exception as exc:  # noqa: BLE001 - the job records failures after recovery has been attempted
            self._log(f"ERROR: {exc}")
            self._finish(ok=False, error=str(exc)[:500])
        self.link.poke()                                   # open or close the tunnel now, not at its next look
        try:
            self.hub.invalidate_snapshot()
            self.hub.emit("hub.placement.changed", {"location": self.state()["location"], "ok": self.state()["job"].get("ok")})
        except Exception:  # noqa: BLE001
            pass

    def _finish(self, ok: bool, error: str = "") -> None:
        with self._lock:
            data = self.state()
            job = data.get("job") or {}
            job.update(running=False, ok=ok, error=error, finished=time.time(), step="hecho" if ok else "error")
            data["job"] = job
            self._save(data)

    def _stop_local(self) -> None:
        self._log("parando Faustus, Hermes y Prometheus en el PC", step="parando en el PC")
        for app_id in ("hermes", "prometheus"):
            res = self.hub.stop(app_id)
            if not res.get("ok"):
                self._log(f"{app_id}: {res.get('error') or res.get('detail')}")
        res = self.hub.faustus_stop()
        if not res.get("ok"):
            raise PlacementError(f"no he podido parar Faustus en el PC: {res.get('error')}")
        time.sleep(2)
        still = [a for a in ("hermes", "prometheus") if self.hub.get(a) is not None and self._listening(PORTS[a])]
        if self._listening(PORTS["faustus"]):
            still.append("faustus")
        if still:
            raise PlacementError("siguen en marcha en el PC: " + ", ".join(still))

    @staticmethod
    def _listening(port: int) -> bool:
        import socket
        with socket.socket() as s:
            s.settimeout(0.5)
            return s.connect_ex(("127.0.0.1", port)) == 0

    def _start_local(self) -> None:
        self._log("arrancando Faustus, Hermes y Prometheus en el PC", step="arrancando en el PC")
        failures = []
        for app_id in ("faustus", "prometheus", "hermes"):
            try:
                result = self.hub.faustus_start() if app_id == "faustus" else self.hub.start(app_id, wait=True)
                if result.get("ok"):
                    continue
                detail = result.get("error") or result.get("detail") or "sin respuesta / no response"
            except Exception as exc:  # noqa: BLE001 - attempt the other apps before reporting the failure
                detail = str(exc)
            failures.append(f"{app_id}: {detail}")
            self._log(failures[-1])
        if failures:
            raise PlacementError("falló el arranque en el PC / PC start failed: " + "; ".join(failures))

    def _check_node(self) -> None:
        free = self._ssh_step("awk '/MemAvailable/ {print $2}' /proc/meminfo", what="leyendo la memoria libre").strip()
        gb = int(free or 0) / 1024 / 1024
        self._log(f"{self.state()['node']['name']}: {gb:.1f} GB de memoria libre")
        if gb < MIN_FREE_GB:
            raise PlacementError(f"la Spark solo tiene {gb:.1f} GB libres (hacen falta {MIN_FREE_GB:.0f}); no muevo nada")

    def _wait_remote_health(self, timeout: float = 300) -> dict[str, bool]:
        deadline = time.monotonic() + timeout
        ok = {a: False for a in APPS}
        while time.monotonic() < deadline and not all(ok.values()):
            health = self._parse_health(self._ssh_step(self._health_command(), timeout=30, what="preguntando por las apps"))
            ok = {app_id: bool(health.get(app_id, {}).get("healthy")) for app_id in APPS}
            if not all(ok.values()):
                time.sleep(5)
        return ok

    def _check_relay(self) -> None:
        """The node holds the current data unless another Spark went on with it: then nothing is taken from here, nor sent."""
        try:
            said = json.loads((self._ssh_step(RELAY_STATUS, what="preguntando quién manda").strip().splitlines() or ["{}"])[-1])
            term, me = said.get("term") or {}, said.get("me")
        except (ValueError, AttributeError):
            return                                          # no relay there
        holder = term.get("holder")
        if me and holder and holder not in (me, "-"):
            since = time.strftime("%d-%m %H:%M", time.localtime(float(term.get("since") or 0)))
            raise PlacementError(f"Faustus y Hermes están en la {holder} desde el {since}: ahí está lo último. Tráelos antes a la {me} "
                                 f"(Prometheus, Vigilancia, Copias). / Faustus and Hermes are on {holder}: bring them back to {me} first.")

    def _to_sparks(self) -> None:
        dirs = self.local_dirs()
        self._upload_helper()
        self._check_node()
        deployed = dict(self.state().get("deployed") or {})
        self._log("preparando la Spark", step="preparando la Spark")
        self._ensure_node()
        self._ensure_node_runtime()
        for app_id in APPS:                                      # code and venvs first: the PC keeps running meanwhile
            self._deploy_code(app_id, dirs[app_id], deployed)
            self._update(deployed=deployed)                      # the restart it owes survives a failure in the next step
            self._ensure_runtime(app_id, dirs[app_id], deployed)
            self._update(deployed=deployed)
        saved = self._read_local_paths(dirs)
        self._update(saved_paths=saved)
        self._stop_local()
        try:
            checks = []
            self._stop_local_whatsapp(dirs["faustus"])
            for name, local, remote, excludes in self._pairs(dirs):
                self._log(f"copiando datos de {name} a la Spark", step=f"datos de {name}")
                res = self._push_dir(local, remote, excludes, checks)
                self._log(f"{name}: {res['copied']} ficheros ({res['bytes'] / 1e6:.0f} MB), {res['removed']} borrados")
            spec = self._patches(dirs, "sparks", saved)
            spec["mail_installation"] = self._spark_mail_policy()
            self._remote_patch(spec)
            self._upload_mail_helper()
            for verify in checks:
                verify()
            self._log("arrancando en la Spark", step="arrancando en la Spark")
            # Record where the only possible writer is before a remote activation whose reply may be lost.
            since = time.time()
            where = {"location": "sparks", "node": self.state()["node"]["name"], "since": since, "urls": {}}
            self._markers(dirs, where)
            self._update(location="sparks", since=since, urls={}, activation_pending=True)
            self._service("enable")
            self._service("restart")
            health = self._wait_remote_health()
            if not all(health.values()):
                raise PlacementError("no responden en la Spark: " + ", ".join(a for a, v in health.items() if not v))
            for app_id in APPS:                              # they run the code on disk now: nothing owes a restart
                deployed.pop(app_id + ":restart", None)
            self._update(deployed=deployed, activation_pending=False)
        except Exception as exc:
            if self.state()["location"] == "sparks":
                failures = self._recover_services("disable", "stop")
                detail = "; parada remota sin confirmar / remote shutdown unconfirmed: " + "; ".join(failures) if failures else ""
                raise PlacementError(f"{REMOTE_COPY} {exc}{detail}") from exc
            self._log("vuelvo a arrancar en el PC: el traslado no terminó")
            try:
                self._markers(dirs, None)
                self._start_local()
            except Exception as recovery_error:  # noqa: BLE001 - preserve the original error in the job
                self._log(f"ERROR: {recovery_error}")
            raise
        urls = self._tailnet_urls()
        self._markers(dirs, dict(where, urls=urls))
        self._update(urls=urls)
        link = urls.get("faustus") or "(Tailscale aún no está activo en la Spark)"
        self._mail("Faustus, Hermes y Prometheus corren ahora en " + self.state()["node"]["name"],
                   "Ya puedes apagar el PC: los tres siguen funcionando en la Spark.\n\n"
                   f"Faustus: {link}\nHermes: {urls.get('hermes', '-')}\nPrometheus: {urls.get('prometheus', '-')}\n\n"
                   "En pausa hasta que vuelvan al PC:\n- " + "\n- ".join(PAUSED_ON_SPARK) +
                   "\n\nPara volver: Hoard Hub, Ejecutar en: PC.", on_spark=True)
        self._log("listo: Faustus, Hermes y Prometheus corren en la Spark; ya puedes apagar el PC")

    def _refresh_sparks(self) -> None:
        """On the Spark already: send the code that changed on the PC since, install new dependencies, restart those apps."""
        dirs = self.local_dirs()
        self._upload_helper()
        # Existing services may launch a vendored helper during refresh. Publish the policy first.
        self._remote_patch({"mail_installation": self._spark_mail_policy()})
        self._upload_mail_helper()
        deployed = dict(self.state().get("deployed") or {})
        before = dict(deployed)
        units_changed = self._ensure_node()
        if units_changed:
            # The next attempt sees the updated units on disk even if this attempt never restarts them.
            for app_id in units_changed:
                deployed[app_id + ":restart"] = True
            self._update(deployed=deployed)
        self._ensure_node_runtime()
        changed = []
        for app_id in APPS:
            self._deploy_code(app_id, dirs[app_id], deployed)
            self._update(deployed=deployed)                      # the restart it owes survives a failure in the next step
            self._ensure_runtime(app_id, dirs[app_id], deployed)
            if (deployed.get(app_id) != before.get(app_id)
                    or deployed.get(app_id + ":requirements") != before.get(app_id + ":requirements")
                    or deployed.get(app_id + ":restart")):
                changed.append(app_id)
            self._update(deployed=deployed)
        # Settings the Spark needs may have grown since the move (a newer Hub): write them again; Hermes reads them at start.
        saved = self.state().get("saved_paths") or {}
        self._remote_patch(self._patches(dirs, "sparks", saved))
        if self.state().get("activation_pending"):
            # A failed move can leave these units disabled and stopped, with current data on this node.
            self._service("enable")
            changed = list(APPS)
        elif "hermes" not in changed:
            changed.append("hermes")
        if changed:
            self._log("reiniciando en la Spark: " + ", ".join(changed), step="reiniciando en la Spark")
            self._service("restart", changed)
            health = self._wait_remote_health()
            yesterday = self.hub.facet("yesterday") if hasattr(self.hub, "facet") else None
            back = [a for a in changed if not health[a] and yesterday is not None and yesterday.placed_failed(a, self._log)]
            if back:                                         # each one ends well by itself, on the version it had
                health.update(dict.fromkeys(back, True))
            if not all(health.values()):
                raise PlacementError("no responden en la Spark: " + ", ".join(a for a, v in health.items() if not v))
            for app_id in changed:                           # restarted: the code on disk is what runs now
                deployed.pop(app_id + ":restart", None)
            self._update(deployed=deployed, activation_pending=False)
        urls = self._tailnet_urls() or self.state().get("urls") or {}
        self._update(urls=urls)
        self._log("listo: el código de la Spark está al día" + ("" if changed else " (no había cambios)"))

    def _to_pc(self) -> None:
        dirs = self.local_dirs()
        if self.state()["location"] == "sparks":
            self._upload_helper()
            self._log("parando en la Spark", step="parando en la Spark")
            trash = self.trash_root / time.strftime("%Y%m%d-%H%M%S")
            before = self._service_snapshot()
            for app, unit in before.items():
                enabled, active = unit["enabled"], unit["active"]
                if (enabled not in ("enabled", "enabled-runtime", "disabled", "masked", "masked-runtime",
                                    "static", "indirect") or active not in ("active", "inactive", "failed")
                        or (enabled in ("masked", "masked-runtime") and active == "active")):
                    raise PlacementError(f"{app}: estado de servicio no restaurable / service state cannot be restored: "
                                         f"{enabled}, {active}")
            try:
                # Failed units are already down. Stopping them would clear their failed state.
                stoppable = [app for app in APPS if before[app]["active"] != "failed"]
                if stoppable:
                    self._service("stop", stoppable)
                enabled_units = [app for app in APPS if before[app]["enabled"] in ("enabled", "enabled-runtime")]
                if enabled_units:
                    self._service("disable", enabled_units)
                checks = []
                for name, local, remote, excludes in self._pairs(dirs):
                    self._log(f"trayendo los datos de {name}", step=f"datos de {name}")
                    res = self._pull_dir(name, local, remote, excludes, trash, checks)
                    self._log(f"{name}: {res['copied']} ficheros ({res['bytes'] / 1e6:.0f} MB), {res['removed']} apartados")
                pr.patch(self._patches(dirs, "pc", self.state().get("saved_paths") or {}))
                for verify in checks:
                    verify()
                self._update(location="pc", since=time.time(), urls={}, activation_pending=False)
            except Exception as exc:
                self._log("la Spark conserva los datos: restauro el estado anterior de sus servicios")
                try:
                    failures = self._restore_service_snapshot(before)
                except Exception as recovery_error:  # noqa: BLE001 - preserve both errors
                    failures = [str(recovery_error)]
                if failures:
                    raise PlacementError("restauración de servicios sin confirmar / service restoration unconfirmed: "
                                         + "; ".join(failures) + f". {exc}") from exc
                raise
        # The PC owns the copied state now. Retrying after a local failure only removes markers and starts the apps.
        self._markers(dirs, None)
        self._start_local()
        self._prune_trash()
        self._mail("Faustus, Hermes y Prometheus vuelven a correr en el PC",
                   "Todo lo que pausé mientras corrían en la Spark vuelve a funcionar.", on_spark=False)
        self._log("listo: vuelven a correr en el PC")

    def _prune_trash(self, keep: int = 3) -> None:
        if not self.trash_root.is_dir():
            return
        for old in sorted(p for p in self.trash_root.iterdir() if p.is_dir())[:-keep]:
            shutil.rmtree(old, ignore_errors=True)

    # ================================================================================= remote access
    def _tailnet_urls(self) -> dict[str, str]:
        """Publish the three apps on the Spark's tailnet name (HTTPS, only for the person's own devices) and return the
        links; {} while the Spark is not logged in to Tailscale yet."""
        try:
            raw = self._ssh_step("tailscale status --json 2>/dev/null || true", timeout=30, what="leyendo Tailscale")
            status = json.loads(raw) if raw.strip() else {}
        except (PlacementError, ValueError):
            return {}
        dns = (status.get("Self") or {}).get("DNSName", "").rstrip(".")
        if status.get("BackendState") != "Running" or not dns:
            return {}
        served = self._served_ports()
        for https, port in ((443, PORTS["faustus"]), (PORTS["hermes"], PORTS["hermes"]), (PORTS["prometheus"], PORTS["prometheus"])):
            self._serve_tailnet(https, port, served)
        return {"faustus": f"https://{dns}", "hermes": f"https://{dns}:{PORTS['hermes']}/products/",
                "prometheus": f"https://{dns}:{PORTS['prometheus']}/"}

    @staticmethod
    def _parse_served(text: str) -> set[int]:
        """The HTTPS ports ``tailscale serve status`` says are already published (443 when the line carries no port)."""
        ports: set[int] = set()
        for line in (text or "").splitlines():
            match = re.match(r"\s*https://[^\s:/]+(?::(\d+))?", line)
            if match:
                ports.add(int(match.group(1) or 443))
        return ports

    def _served_ports(self) -> set[int]:
        """What the Spark already publishes; empty when it cannot be asked, so the caller tries to publish again."""
        try:
            return self._parse_served(self._ssh_step("tailscale serve status 2>/dev/null || true",
                                                     timeout=SERVE_STATUS_TIMEOUT_S, what="leyendo tailscale serve"))
        except Exception:  # noqa: BLE001 - not knowing is the same as "not served": the serve step decides
            return set()

    def _serve_tailnet(self, https: int, port: int, served: Optional[set[int]] = None) -> bool:
        """Publish 127.0.0.1:port at https://<node>:https, unless it is already served. Never fatal: the apps answering is
        what makes the move succeed, so a serve that fails or hangs only leaves a warning in the job log."""
        if https in (self._served_ports() if served is None else served):
            self._log(f"tailscale serve: el puerto {https} ya estaba publicado")
            return True
        try:
            self._ssh_step(f"sudo -n tailscale serve --bg --https={https} http://127.0.0.1:{port} >/dev/null 2>&1 || true",
                           timeout=SERVE_TIMEOUT_S, what=f"publicando el puerto {https}")
            return True
        except Exception as exc:  # noqa: BLE001 - a port that will not publish is a warning, not a failed move
            self._log(f"aviso: no he podido publicar el puerto {https} en la tailnet ({str(exc)[-200:]}); sigo")
            return False

    def _refresh_urls_later(self) -> None:
        """On the Spark without links yet (Tailscale was approved after the move): look again, at most once a minute."""
        now = time.time()
        if now - getattr(self, "_urls_tried", 0.0) < 60:
            return
        self._urls_tried = now

        def run() -> None:
            urls = self._tailnet_urls()
            if urls and self.state()["location"] == "sparks":
                self._update(urls=urls)
        threading.Thread(target=run, name="placement-urls", daemon=True).start()

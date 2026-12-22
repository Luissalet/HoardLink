"""Travel mode: the whole family on a Spark with the PC off, and back again.

This facet is what the page and the agents talk to. It works out what can travel (:mod:`travel_apps`), how much it is and
whether it fits, writes the trip down and starts the process that makes it (:mod:`travel_run`). On the Spark the same facet
says that the family is travelling and can wake the PC.

``GET /api/travel`` where everything is and the move under way · ``GET /api/travel/plan?node=&fresh=1`` what can go, sizes,
memory, phone and power · ``POST /api/travel/prepare|go {apps, orders?}`` · ``POST /api/travel/return {decisions?}`` ·
``POST /api/travel/wake`` · ``POST /api/travel/power-off|power-cancel`` (once everything is over there) ·
``POST /api/travel/phone {open}`` the same address for the phone with the PC on, moving nothing (:mod:`travel_phone`)
"""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Iterable, Optional
from urllib.parse import urlsplit

from ..atomic import read_json
from . import procs, travel_apps, travel_carry as carry, travel_power, travel_serve
from .config import REPO_DIR
from .facets import Facet, Reply, Request, deny_anonymous, deny_unless_hub
from .isolation import passive_error
from .live_map import short_name
from .travel_phone import Phone
from .travel_run import Job, Trip
from .travel_state import FOLDER, HUB, Record, node_home

log = logging.getLogger("hoard_hub.travel")

MODEL_MB = 110 * 1024              # what the language model takes of each Spark while it is loaded
SYSTEM_MB = 2600
GUESS_MB = {"python": 170, "node": 110, "writer": 950, "none": 110}
HUB_MB = 420
SIZES_TTL_S = 3600.0
PLAN_TTL_S = 900.0
ONLY_HERE = ("roots", "icon_dirs", "launch_overrides", "repos", "backup", "browser", "window_engine", "faustus_dir", "faustus_python", "agent_watch", "apps",
             "fleet", "port", "faustus_urls", "directory_health_excluded_apps", "resources", "lease")


def _t(es: str, en: str) -> dict[str, str]:
    return {"es": es, "en": en}


def view(data_dir: str | Path, *, stand_in: bool = False) -> dict[str, Any]:
    """Where everything is and what is under way. Files only: it answers in the Hub and in its stand-in alike."""
    home = node_home()
    if home is not None:
        data = Record.of_node(home).read()
        trip = read_json(home / "trip.json", {}) or {}
        return {"ok": True, "here": "node", "place": "node", "node": trip.get("node"), "since": data.get("since"), "url": trip.get("url"), "phase": data.get("phase"),
                "apps": [{"id": app, "name": (trip.get("names") or {}).get(app, app), "at": where} for app, where in sorted(data["apps"].items())],
                "stayed": trip.get("stayed") or [], "loses": trip.get("loses") or {}, "wake": bool((trip.get("power") or {}).get("mac")), "power": trip.get("power"),
                "job": None, "url_phone": trip.get("url")}
    folder = Path(data_dir) / FOLDER
    data, job = Record.of_pc(data_dir).read(), Job(folder)
    names = data.get("names") or {}
    left = [app for app, where in data["apps"].items() if where == "node"]
    row = dict(job.data) or None
    if row is not None:
        row["alive"] = job.alive()
        if row.get("state") == "running" and not row["alive"]:
            row.update(state="cut", error=row.get("error") or _t("Se cortó antes de terminar", "It was cut before it ended"))
    away = data[HUB] == "node"
    return {"ok": True, "here": "pc", "stand_in": stand_in, "place": "node" if away else "pc", "node": (data.get("node") or {}).get("name"),
            "since": data.get("since"), "url": data.get("url"), "urls": data.get("urls") or {},
            "apps": [{"id": app, "name": names.get(app, app), "at": "node"} for app in sorted(left)], "job": row}


def cancel(data_dir: str | Path) -> dict[str, Any]:
    """Call off what is under way, while everything is still the PC's."""
    folder = Path(data_dir) / FOLDER
    job = Job(folder)
    if not job.alive() or job.data.get("kind") not in ("go", "prepare") or job.data.get("phase") not in ("prepare", "copy", "hub") or Record.of_pc(data_dir).away():
        return {"ok": False, "status": 409, "error": "Ya no se puede cancelar. Cuando termine, tráelo de vuelta."}
    (folder / "cancel").touch()
    return {"ok": True}


def qr(url: str) -> bytes:
    from ..codes import qr_matrix, svg
    return svg(qr_matrix(url or "about:blank"), title=url).encode("utf-8")


class TravelFacet(Facet):
    id = "travel"
    ui_scripts = ("travel.js",)
    ui_deferred_tab = ("travel", "Viaje", "Travel", 35)

    def __init__(self, hub: Any):
        super().__init__(hub)
        self.home = node_home()
        self.folder = Path(hub.config.data_dir) / FOLDER
        self.record = Record.of_pc(hub.config.data_dir)
        self._lock = threading.RLock()
        self._plan: dict[str, Any] = {}
        self._early: dict[str, Any] = {}                          # what is known while the plan is worked out
        self._planning = False
        self._error: Optional[dict[str, str]] = None
        self.phone = Phone(hub, self.folder, self._also)

    # ---------------------------------------------------------------------------------------- what core.py asks
    def elsewhere(self, app_id: str) -> Optional[dict[str, Any]]:
        """The app's data is on a Spark although this Hub runs here (it has not come back yet): its state, for the lists."""
        if self.home is not None:
            return None
        data = self.record.read()
        if data["apps"].get(app_id) != "node":
            return None
        name = (data.get("node") or {}).get("name") or "Spark"
        return {"state": "down", "where": name, "url": "", "detail": f"Sus datos están en {name} y aún no han vuelto.", "checked": None}

    def blocks(self, app_id: str) -> Optional[str]:
        """Why this app must not start here now."""
        if self.home is not None:
            return None
        if threading.current_thread().name.startswith("travel"):
            return None
        there = self.elsewhere(app_id)
        if there is not None:
            return f"{there['detail']} Tráela desde Viaje."
        job = Job(self.folder)
        if job.data.get("kind") == "go" and job.data.get("phase") in ("copy", "hub") and app_id in (job.data.get("apps") or {}) and job.alive():
            state = job.data["apps"][app_id].get("state")
            if state in ("stopping", "copying", "checking", "copied"):
                return "Se está copiando a la Spark; espera a que termine."
        return None

    def at_home(self, app: Any) -> bool:
        """On the Spark: an app that stayed on the PC."""
        travel = app.family.get("travel") if isinstance(app.family, dict) else None
        return self.home is not None and isinstance(travel, dict) and travel.get("at_home") is True

    # ---------------------------------------------------------------------------------------- the Sparks
    def nodes(self) -> list[dict[str, str]]:
        """The one where Faustus runs comes first: the Hub belongs next to it."""
        placement = self.hub.placement
        state = placement.state()
        current = state.get("node")
        rows = list(placement._placement_nodes(current).values())
        return sorted(rows, key=lambda row: (not (current and row["name"] == current["name"] and state["location"] == "sparks"), row["name"]))

    def _node(self, name: str = "") -> dict[str, str]:
        rows = self.nodes()
        for row in rows:
            if not name or row["name"] == name:
                return row
        raise LookupError("No hay ninguna Spark configurada en Prometheus.")

    # ---------------------------------------------------------------------------------------- the plan
    def plan(self, node: str = "", fresh: bool = False) -> dict[str, Any]:
        with self._lock:
            old = self._plan
            stale = not old or time.time() - old["at"] > PLAN_TTL_S or (node and old["node"]["name"] != node)
            if (fresh or stale) and not self._planning:
                self._planning, self._error = True, None
                self._early = self._draft(node)
                threading.Thread(target=self._work_out, args=(node,), name="travel-plan", daemon=True).start()
            if (self._planning or self._error) and self._early and (not old or old["node"]["name"] != self._early.get("node", {}).get("name")):
                old = self._early                                 # another Spark, or the first time: what is known so far
            return {"ok": True, "busy": self._planning, "error": self._error, **({k: v for k, v in old.items() if k != "raw"} if old else {}),
                    "nodes": [row["name"] for row in self.nodes()]}

    def _draft(self, name: str) -> dict[str, Any]:
        """What is known at once, while the rest is worked out: which apps can go, what stays and why, and how much each one held the
        last time. ``draft``: nothing can be decided with it yet."""
        try:
            node, sizes = self._node(name), (read_json(self.folder / "sizes.json", {}) or {}).get("rows") or {}
            rows = []
            for item in self._bags():
                row = self._row(item)
                if item.stays is None:
                    row.update(bytes=(sizes.get(item.app.id) or {}).get("bytes"), ready=None, missing=[], memory_mb=None, measured=False, held=False)
                rows.append(row)
        except (LookupError, OSError, ValueError, RuntimeError):
            return {}
        return {"draft": True, "at": time.time(), "node": {"name": node["name"]}, "apps": sorted(rows, key=self._order),
                "hub": {"bytes": (sizes.get(HUB) or {}).get("bytes"), "orders_bytes": 0, "ready": None}, "memory": {"hub_mb": HUB_MB}}

    @staticmethod
    def _row(item: Any) -> dict[str, Any]:
        return {"id": item.app.id, "name": item.app.name, "can": item.stays is None, "why": item.stays, "loses": item.loses, "suggested": item.suggested, "kind": item.kind}

    @staticmethod
    def _order(row: dict[str, Any]) -> tuple[Any, ...]:
        return not row["can"], not row["suggested"], row["name"].lower()

    def _work_out(self, name: str) -> None:
        try:
            plan = self._now(self._node(name))
            with self._lock:
                self._plan = plan
        except Exception as exc:  # noqa: BLE001 - said on the page
            log.exception("travel plan")
            text = str(exc)
            en, _, es = text.partition(" / ")
            self._error = _t(es or text, en)
        finally:
            self._planning = False

    def _now(self, node: dict[str, str]) -> dict[str, Any]:
        from .travel_link import Node

        there = Node(node["ssh"], name=node["name"])
        info = there.hello()
        power = threading.Thread(target=travel_power.look, name="travel-power", daemon=True)      # a slow question to Windows, meanwhile
        power.start()
        sizes, bags = self._sizes(), self._bags()
        ready, rows = info.get("ready") or {}, []
        running = {a["id"]: a["state"] for a in self.hub.snapshot()["apps"]}
        for item in bags:
            row = {**self._row(item), "running": running.get(item.app.id) == "running", "hosted": bool(self._hosted(item.app))}
            if item.stays is None:
                have = ready.get(item.app.id) or {}
                probe = have.get("probe") or {}
                row.update(sizes[item.app.id], ready=self._is_ready(item, have), missing=[p["package"] for p in have.get("left") or []], tried=probe.get("ok"),
                           memory_mb=probe.get("memory_mb") or GUESS_MB[item.kind], measured=bool(probe.get("memory_mb")), held=info["record"]["apps"].get(item.app.id) == "node")
            rows.append(row)
        rows.sort(key=self._order)
        model = info["memory"]["available_mb"] < 40 * 1024
        free = info["memory"]["available_mb"] if model else max(0, info["memory"]["total_mb"] - MODEL_MB - SYSTEM_MB - int(info.get("stack_mb") or 0))
        phones = [d for d in info["tailnet"].get("devices") or [] if str(d.get("os")).lower() in ("android", "ios")]
        return {"at": time.time(), "node": {**node, "home": info["home"], "arch": info["arch"], "disk_free": info["disk_free"], "tailnet": info["tailnet"].get("name") or "",
                                            "tailnet_state": info["tailnet"]["state"], "linger": info["linger"], "free_mb": info["memory"]["available_mb"],
                                            "total_mb": info["memory"]["total_mb"]},
                "memory": {"model_loaded": model, "free_mb": free, "hub_mb": HUB_MB}, "speed_mb_s": self._speed(there), "apps": rows,
                "hub": {**sizes[HUB], "orders_bytes": sizes["orders"]["bytes"], "ready": (ready.get(HUB) or {}).get("code") == self._hub_revision()},
                "phones": phones, "power": travel_power.look(), "held": info["record"][HUB] == "node", "user_home": info.get("user_home") or "",
                "rig": bool(os.environ.get("HOARD_TRAVEL_PUBLIC"))}

    def _hosted(self, app: Any) -> bool:
        from .app_host import declared
        said = declared(app)
        return bool(said["ok"] and said["sleep"])

    def _is_ready(self, item: Any, have: dict[str, Any]) -> bool:
        try:
            return have.get("code") == travel_apps.revision(item.app.folder, item.app.id) and have.get("key") == travel_apps.packages(item)["key"]
        except (RuntimeError, OSError, ValueError):
            return False

    def _hub_revision(self) -> str:
        try:
            return travel_apps.revision(str(REPO_DIR), HUB)
        except (RuntimeError, OSError):
            return "?"

    def _speed(self, there: Any) -> float:
        """What this PC really sends through to that Spark, with a few megabytes that nobody keeps."""
        data = os.urandom(1 << 20) * 24
        started = time.monotonic()
        try:
            there.raw("cat > /dev/null", data, 60)
        except Exception:  # noqa: BLE001
            return 0.0
        return round(24 / max(time.monotonic() - started - 0.3, 0.05), 1)

    def _bags(self) -> list[Any]:
        placed = [app for app in ("faustus", "hermes", "prometheus")]
        return travel_apps.travellers(self.hub.apps, placed=placed)

    def _parts(self, item: Any) -> list[dict[str, Any]]:
        return [{"into": part.into, "path": str(part.path), "patterns": part.patterns, "env": part.env} for part in item.parts]

    def _hub_parts(self, orders: bool) -> list[dict[str, Any]]:
        return [{"into": "data", "path": str(Path(self.hub.config.data_dir)), "patterns": [*travel_apps.HUB_LEFT, *([] if orders else [travel_apps.HUB_ORDERS])], "env": ""}]

    def _sizes(self) -> dict[str, dict[str, int]]:
        path = self.folder / "sizes.json"
        saved = read_json(path)
        if isinstance(saved, dict) and time.time() - float(saved.get("at") or 0) < SIZES_TTL_S:
            rows = saved["rows"]
            if all(item.app.id in rows for item in self._bags() if item.stays is None) and HUB in rows:
                return rows
        orders = Path(self.hub.config.data_dir) / travel_apps.HUB_ORDERS
        asked = {**{item.app.id: self._parts(item) for item in self._bags() if item.stays is None}, HUB: self._hub_parts(False),
                 "orders": [{"path": str(orders), "patterns": []}]}
        rows: dict[str, dict[str, int]] = {}
        shown = {row["id"]: row for row in self._early.get("apps") or []} | ({HUB: self._early["hub"]} if self._early else {})

        def one(app: str) -> None:
            rows[app] = _measure(asked[app])
            if app in shown:
                shown[app]["bytes"] = rows[app]["bytes"]                 # the page sees each one as soon as it is known
        with ThreadPoolExecutor(6) as pool:
            list(pool.map(one, asked))
        carry.write_json(path, {"at": time.time(), "rows": rows})
        return rows

    # ---------------------------------------------------------------------------------------- writing the trip down
    def _public(self, plan: dict[str, Any], port: int, taken: Iterable[int] = ()) -> tuple[int, str]:
        """``(the port the door listens on, the address of the phone)``."""
        own = {int(self.hub.config.port), *(app.port for app in self.hub.apps if app.port), *taken}
        listen = travel_serve.door(port, own.__contains__)
        base = os.environ.get("HOARD_TRAVEL_PUBLIC")              # a rig without a private network
        return listen, f"{base}:{listen}" if base else f"https://{plan['node']['tailnet']}:{port}"

    def write_trip(self, plan: dict[str, Any], chosen: list[str], *, orders: bool = False) -> dict[str, Any]:
        """``trip.json``: everything :mod:`travel_run` needs, worked out here where the catalogue is."""
        home, port = plan["node"]["home"], int(self.hub.config.port)
        bags = {item.app.id: item for item in self._bags()}
        going = [bags[app] for app in chosen if app in bags and bags[app].stays is None]
        rows = travel_apps.pairs(going, home)
        self.hub.invalidate_snapshot()                            # what runs now decides what gets closed
        states = {a["id"]: a for a in self.hub.snapshot()["apps"]}
        apps, overrides, routes, urls, taken = [], {}, [], {}, {}
        listen, url = self._public(plan, port)
        taken[listen] = HUB
        routes.append({"app": HUB, "name": "Hoard Hub", "port": port, "listen": listen, "public": url, "health": "/api/health", "data": [f"{home}/hub/data"]})
        for item in going:
            app, state = item.app, states.get(item.app.id) or {}
            start = travel_apps.launch(item, home, rows)
            overrides[app.id] = {k: v for k, v in start.items() if k != "left"}
            if app.port:
                listen, address = self._public(plan, app.port, taken)
                taken[listen] = app.id
                routes.append({"app": app.id, "name": short_name(app.id, app.name), "port": app.port, "listen": listen, "public": address, "health": app.health_path,
                               "data": [f"{travel_apps.place(home, app.id)}/{part.into}" for part in item.parts],
                               **({"screen": travel_apps.WRITER_SCREEN} if item.kind == "writer" else {})})
                urls[app.id] = address
            apps.append({"id": app.id, "name": app.name, "kind": item.kind, "folder": app.folder, "parts": self._parts(item), "port": app.port,
                         "running": state.get("state") == "running", "alone": item.alone, "window": app.kind == "window-app",
                         "pid": (state.get("process") or {}).get("pid"), "revision": travel_apps.revision(app.folder, app.id), "packages": travel_apps.packages(item),
                         "trial": travel_apps.trial(item, home, rows), "launch": start})
        placement, also = self.hub.placement.state(), self._also()
        going_ids = {item.app.id for item in going}
        inside = {app.id for app in self.hub.apps if isinstance(app.family.get("absorbed_by"), dict) and app.family["absorbed_by"].get("id") in going_ids}
        staying = [app for app in self.hub.apps if app.id not in going_ids | inside | {"hub", "hoardhub", "hermes", "prometheus", "faustus"}
                   and not (isinstance(app.family.get("absorbed_by"), dict) and app.family["absorbed_by"].get("id") in ("hermes", "prometheus"))]
        roots = [f"{home}/apps/{item.app.id}/compatibility" for item in going if (Path(item.app.folder) / "compatibility").is_dir()]
        roots += [f"{home}/apps", f"{home}/at-home"]
        if plan.get("user_home"):
            roots += [f"{plan['user_home']}/faustus-stack/hermes/compatibility", f"{plan['user_home']}/faustus-stack"]
        ours = read_json(Path(self.hub.config.data_dir) / "hub.json", {}) or {}
        hub_json = {**{k: v for k, v in ours.items() if k not in ONLY_HERE}, "port": port, "roots": roots, "icon_dirs": [f"{home}/icons"], "launch_overrides": overrides,
                    "apps": {"restore_on_start": "on", "never_restore": []}, "agent_watch": {"enabled": False}, "jobs_enabled": True}
        needs = sum(self._weight(row) for row in plan["apps"] if row["id"] in going_ids) + HUB_MB
        trip = {"id": time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4], "written": time.time(), "node": {k: plan["node"][k] for k in ("name", "ssh", "host") if k in plan["node"]},
                "nodes": [{k: row[k] for k in ("name", "ssh") if k in row} for row in self.nodes()],
                "home": home, "port": port, "url": url.rstrip("/") + "/", "urls": urls, "pairs": rows, "apps": apps,
                "hub": {"id": HUB, "name": "Hoard Hub", "folder": str(REPO_DIR), "parts": self._hub_parts(orders), "revision": self._hub_revision(),
                        "packages": self._hub_packages(), "trial": None},
                "place_first": placement["location"] == "pc" and bool(self._has_stack()),
                "bundles": {"icons": self._icons([*staying, *(item.app for item in going)]), "at-home": {f"{app.id}/faustus-plugin.json": _stub(app) for app in staying}},
                "configure": {
                    "files": {"hub/data/hub.json": hub_json, "hub/data/app-host.json": {"enabled": True, "port": port + 3, "idle_minutes": 10, "off": []},
                              "hub/data/keep-alive.json": {"apps": [item.app.id for item in going if item.alone]}, "hub/data/manual-stops.json": {"stopped": []},
                              "trip.json": {"node": plan["node"]["name"], "url": url.rstrip("/") + "/", "names": {item.app.id: item.app.name for item in going},
                                            "stayed": [{"id": app.id, "name": app.name} for app in staying if not isinstance(app.family.get("absorbed_by"), dict)],
                                            "loses": {item.app.id: item.loses for item in going if item.loses}, "power": plan.get("power"), "left": time.time()}},
                    "gone": ["hub/data/leases.json", "hub/data/browser-lanes.json", "hub/data/resource-claims.json", "hub/data/app-ports.json"],
                    "front": {"routes": routes, "also": also,
                              "hub": {"port": port, "token_file": f"{home}/hub/data/mcp-token", "launch_file": f"{home}/hub/data/hub-ui-launch-token"}},
                    "env": self._env(home, going, port), "memory_max_mb": max(3072, int(needs * 2)), "node": self._node_settings(port)}}
        carry.write_json(self.folder / "trip.json", trip)
        return trip

    def _also(self) -> dict[str, str]:
        """The apps that already live on a Spark with an address of their own: Faustus, Hermes and Prometheus."""
        from .placement import PORTS
        out = {}
        for app, address in (self.hub.placement.state().get("urls") or {}).items():
            parts = urlsplit(address)
            if app in PORTS and parts.netloc:
                out[f"http://127.0.0.1:{PORTS[app]}"] = f"{parts.scheme}://{parts.netloc}"
        return out

    def _node_settings(self, port: int) -> dict[str, Any]:
        given = {k: v for k, v in json.loads(os.environ.get("HOARD_TRAVEL_NODE") or "{}").items() if k != "env"}
        return {"hub_port": port, "link_port": port + 1, **given}

    def _env(self, home: str, going: list[Any], port: int) -> dict[str, str]:
        env = {"PATH": f"{home}/tools/node/bin:{home}/tools/bin:/usr/local/bin:/usr/bin:/bin", "PLAYWRIGHT_BROWSERS_PATH": f"{home}/tools/browsers",
               "HOARD_HUB_WATCHDOG": "0", "LANG": "es_ES.UTF-8" if (self.hub.config.language or "auto") != "en" else "en_US.UTF-8"}
        if any(item.app.id == "writer" for item in going):
            env.update(WH_USER_DATA_DIR=f"{home}/apps/writer/data", WH_HEADLESS="1", WH_ELECTRON_ARGS=travel_apps.WRITER_SWITCHES)
        if port != 8810:
            env["HOARD_HUB_PORT"] = str(port)
        return {**env, **(json.loads(os.environ.get("HOARD_TRAVEL_NODE") or "{}").get("env") or {})}

    @staticmethod
    def _hub_packages() -> dict[str, Any]:
        spec: dict[str, Any] = {"kind": "python", "python": "3.13", "requirements": ["httpx>=0.27,<1.0", "psutil>=5.9", "openpyxl>=3.1", "pillow>=10"], "project": False}
        import hashlib
        return {**spec, "key": hashlib.sha256(json.dumps(spec, sort_keys=True).encode()).hexdigest()[:16]}

    def _has_stack(self) -> bool:
        return self.hub.get("hermes") is not None and self.hub.faustus_runtime.available()

    @staticmethod
    def _icons(apps: Iterable[Any]) -> dict[str, str]:
        return {f"{app.name.replace('/', ' ')}{os.path.splitext(app.icon_path)[1]}": app.icon_path for app in apps if app.icon_path}

    @staticmethod
    def _weight(row: dict[str, Any]) -> int:
        """What the app takes while nobody uses it: one that the app host puts to sleep takes nothing."""
        return 12 if row.get("hosted") else int(row.get("memory_mb") or 150)

    # ---------------------------------------------------------------------------------------- doing it
    def _chosen(self, args: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
        plan = self._plan
        if not plan:
            raise LookupError("Todavía se está mirando qué puede ir; espera un momento.")
        asked = args.get("apps")
        can = {row["id"] for row in plan["apps"] if row["can"]}
        if asked in (None, "suggested"):
            asked = [row["id"] for row in plan["apps"] if row["can"] and row["suggested"]]
        elif asked == "all":
            asked = sorted(can)
        wrong = [app for app in asked if app not in can]
        if wrong:
            why = {row["id"]: (row.get("why") or {}).get("es") for row in plan["apps"]}
            raise ValueError("; ".join(f"{app}: {why.get(app) or 'no está en el catálogo'}" for app in wrong))
        return plan, list(dict.fromkeys(asked))

    def refuse(self, plan: dict[str, Any], chosen: list[str], orders: bool) -> Optional[str]:
        """What would make the trip fail, said before anything is closed."""
        node, rows = plan["node"], [row for row in plan["apps"] if row["id"] in chosen]
        if not os.environ.get("HOARD_TRAVEL_PUBLIC") and node["tailnet_state"] != "ready":
            return f"{node['name']} no está en tu red privada (Tailscale): el móvil no podría entrar."
        needed = sum(row["bytes"] for row in rows) + plan["hub"]["bytes"] + (plan["hub"]["orders_bytes"] if orders else 0)
        if needed * 1.2 + (4 << 30) > node["disk_free"]:
            return f"En {node['name']} no hay sitio: hacen falta {needed / 1e9:.1f} GB."
        weight = sum(self._weight(row) for row in rows) + HUB_MB + max([row.get("memory_mb") or 0 for row in rows if row.get("hosted")], default=0)
        room = plan["memory"]["free_mb"] if plan["memory"]["model_loaded"] else max(plan["memory"]["free_mb"], int(node["free_mb"]) - SYSTEM_MB)
        if weight > room:
            return (f"No cabe todo en la memoria de {node['name']}: hacen falta {weight / 1024:.1f} GB y quedan {room / 1024:.1f}. Quita alguna app.")
        if plan.get("held"):
            return f"En {node['name']} hay un viaje sin terminar."
        return None

    def begin(self, what: str, args: dict[str, Any]) -> dict[str, Any]:
        """``prepare`` or ``go``."""
        if Job(self.folder).alive():
            return {"ok": False, "status": 409, "error": "Ya hay un traslado en marcha."}
        try:
            plan, chosen = self._chosen(args)
        except (LookupError, ValueError) as exc:
            return {"ok": False, "status": 409, "error": str(exc)}
        orders = bool(args.get("orders"))
        if what == "go":
            waiting = [app for app, where in self.record.read()["apps"].items() if where == "node"]
            if waiting:
                return {"ok": False, "status": 409, "error": "Antes hay que traer lo que quedó en la Spark: " + ", ".join(waiting)}
            if refusal := self.refuse(plan, chosen, orders):
                return {"ok": False, "status": 409, "error": refusal}
        trip = self.write_trip(plan, chosen, orders=orders)
        self._run("--do", what)
        return {"ok": True, "trip": trip["id"], "apps": chosen}

    def _run(self, *words: str) -> None:
        """The process of the trip, on its own: it has to outlive this Hub."""
        os.makedirs(self.hub.config.logs_dir, exist_ok=True)
        before = Job(self.folder).data.get("started")
        python = sys.executable
        env = {**os.environ, "PYTHONPATH": str(REPO_DIR) + (os.pathsep + os.environ["PYTHONPATH"] if os.environ.get("PYTHONPATH") else "")}
        with open(os.path.join(self.hub.config.logs_dir, "travel.log"), "ab") as out:
            procs.spawn_detached([python, "-m", "hoard_link.hub.travel_run", self.hub.config.data_dir, "--port", str(self.hub.config.port), *words], cwd=str(REPO_DIR),
                                 env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, close_fds=True, **procs._detached_kwargs(service=True))
        for _ in range(100):                       # the page asks at once: it must find this move, not the one before
            if Job(self.folder).data.get("started") != before:
                return
            time.sleep(0.1)

    def bring(self, decisions: dict[str, Any]) -> dict[str, Any]:
        """Apps whose data stayed over there after the Hub came back."""
        waiting = [app for app, where in self.record.read()["apps"].items() if where == "node"]
        if not waiting:
            return {"ok": True, "already": True}
        if Job(self.folder).alive():
            return {"ok": False, "status": 409, "error": "Ya hay un traslado en marcha."}
        clean = {app: keep for app, keep in (decisions or {}).items() if app in waiting and keep in ("pc", "node")}
        self._run("--do", "back", *(["--decide", json.dumps(clean)] if clean else []))
        return {"ok": True, "apps": sorted(clean) or waiting}

    def leave(self) -> dict[str, Any]:
        """The process of the trip asks this Hub to close, whatever it is doing: the person has already said go."""
        job = Job(self.folder)
        if not job.alive() or job.data.get("kind") != "go" or job.data.get("phase") != "hub":
            return {"ok": False, "status": 409, "error": "No hay ningún viaje que lo pida."}
        control = getattr(self.hub, "lifecycle", None)
        return control.request("stop", force=True) if control is not None else {"ok": False, "status": 409, "error": "Este Hub no se puede cerrar así."}

    def show_window(self) -> dict[str, Any]:
        """Writer, open on the PC since before the phone's door: closed as the person would close it, and opened so that it can be seen."""
        app = self.hub.get("writer")
        if app is None:
            return {"ok": False, "status": 404, "error": "Writer no está instalado."}
        procs.forget_listeners()                                   # started a moment ago, perhaps
        window = procs.find_app_process(app)
        try:
            if window is not None:
                Trip._close_window({"name": short_name(app.id, app.name), "pid": window.pid})
        except RuntimeError as exc:
            return {"ok": False, "status": 409, "error": str(exc).rpartition(" / ")[2]}
        self.hub.invalidate_snapshot()
        return self.hub.start(app.id, wait=True)

    def wake_pc(self) -> dict[str, Any]:
        if self.home is None:
            return {"ok": False, "status": 409, "error": "El PC es este."}
        power = (read_json(self.home / "trip.json", {}) or {}).get("power") or {}
        return travel_power.wake(str(power.get("mac") or ""))

    def start(self) -> None:
        """A trip that was cut before the handover: say so, and start again what it had closed."""
        if self.home is not None or getattr(self.hub.config, "isolated", False):
            return
        self.phone.start()
        job = Job(self.folder)
        if job.data.get("state") != "running" or job.alive() or self.record.away():
            return
        (self.folder / "cancel").unlink(missing_ok=True)
        if job.data.get("kind") == "back":                 # apps that were coming back one by one, with the Hub already here
            self._run("--do", "resume")
        elif job.data.get("kind") == "prepare":
            job.end("failed", _t("Se cortó antes de terminar.", "It was cut before it ended."))
        else:
            closed = [app for app, row in (job.data.get("apps") or {}).items() if row.get("state") in ("stopping", "copying", "checking", "copied")]
            job.end("failed", _t("Se cortó antes de terminar: todo sigue en el PC, como estaba.", "It was cut before it ended: everything is still on the PC, as it was."))
            trip = read_json(self.folder / "trip.json", {}) or {}
            again = [item["id"] for item in trip.get("apps") or [] if item["id"] in closed and item.get("running")]
            threading.Thread(target=lambda: [self.hub.start(app) for app in again], name="travel-again", daemon=True).start()

    def close(self) -> None:
        self.phone.close()

    # ---------------------------------------------------------------------------------------- HTTP
    def look(self) -> dict[str, Any]:
        """Where everything is; on the PC, also whether the phone reaches it."""
        return view(self.hub.config.data_dir) if self.home is not None else {**view(self.hub.config.data_dir), "phone": self.phone.view()}

    def get(self, req: Request) -> Optional[Any]:
        if req.path == "/api/travel":
            return deny_anonymous(req) or self.look()
        if req.path == "/api/travel/qr.svg":
            now = self.look()
            url = now.get("url") if now["place"] == "node" else (now.get("phone") or {}).get("url")
            return deny_anonymous(req) or Reply(body=qr(str(url or "")), content_type="image/svg+xml")
        if req.path == "/api/travel/plan":
            if self.home is not None:
                return {"ok": False, "status": 409, "error": "Ya estás de viaje."}
            return deny_anonymous(req) or self.plan(str(req.q("node") or ""), req.q_bool("fresh"))
        return None

    def post(self, req: Request) -> Optional[Any]:
        if not req.path.startswith("/api/travel/"):
            return None
        if refusal := deny_unless_hub(req):
            return refusal
        if getattr(self.hub.config, "isolated", False):
            return passive_error()
        what, body = req.path.removeprefix("/api/travel/"), req.body if isinstance(req.body, dict) else {}
        if self.home is not None:
            return self.wake_pc() if what == "wake" else {"ok": False, "status": 409, "error": "La vuelta se pulsa en el PC."}
        if what in ("prepare", "go"):
            return self.begin(what, body)
        if what == "phone":
            return self.phone.login(body["login"]) if isinstance(body.get("login"), bool) else self.phone.set(body.get("open") is not False)
        if what == "window":
            return self.show_window()
        if what == "return":
            return self.bring(body.get("decisions") or {})
        if what == "leave":
            return self.leave()
        if what == "cancel":
            return cancel(self.hub.config.data_dir)
        if what == "refresh":
            self.hub.invalidate_snapshot()
            return {"ok": True}
        return {"ok": False, "status": 404, "error": "unknown"}

    # ---------------------------------------------------------------------------------------- tools
    @classmethod
    def tools(cls) -> list[dict[str, Any]]:
        apps = {"description": "App ids, \"suggested\" or \"all\"", "anyOf": [{"type": "array", "items": {"type": "string"}}, {"type": "string"}]}
        return [
            {"name": "hub_travel_status", "description": "Travel mode: whether the Hub and the apps run on this PC or on a Spark, since when, the address for the phone, and the move "
                                                        "under way with the state of each app. Keywords: modo viaje, vacaciones, apagar el PC.",
             "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}, "annotations": {"readOnlyHint": True}},
            {"name": "hub_travel_plan", "description": "What can travel to a Spark so the PC can be switched off: size, memory, what stays and why, what stops working, speed, whether "
                                                       "the phone is on the private network and whether the PC can be woken from far away. Worked out in the background: ask again while busy.",
             "inputSchema": {"type": "object", "properties": {"node": {"type": "string"}, "fresh": {"type": "boolean"}}, "additionalProperties": False},
             "annotations": {"readOnlyHint": True}},
            {"name": "hub_travel_prepare", "description": "Get the Spark ready for a trip without moving any data or closing anything: code, packages for its processor and a trial "
                                                          "start of each app. The trip itself is started by the person, on the Hub's page.",
             "inputSchema": {"type": "object", "properties": {"apps": apps}, "additionalProperties": False}},
            {"name": "hub_phone_access", "description": "Use this PC from the phone, moving nothing: whether the Hub and the apps have their address on the person's private network "
                                                        "(Tailscale), and which. With open: true or false, open it or close it; with login, whether the Hub comes back by itself when "
                                                        "it falls or the person signs in to Windows. Change them only when the person asks. Keywords: móvil, desde fuera, acceso remoto.",
             "inputSchema": {"type": "object", "properties": {"open": {"type": "boolean"}, "login": {"type": "boolean"}}, "additionalProperties": False}},
        ]

    def handlers(self) -> dict[str, Any]:
        def strip(answer: dict[str, Any]) -> dict[str, Any]:
            answer.pop("status", None)
            return answer
        def phone(args: dict[str, Any]) -> dict[str, Any]:
            if self.home is not None:
                return {"ok": False, "error": "travelling"}
            done = self.phone.login(bool(args["login"])) if "login" in (args or {}) else {"ok": True, **self.phone.view()}
            return self.phone.set(bool(args["open"])) if done["ok"] and "open" in (args or {}) else done
        return {"hub_travel_status": lambda _a: self.look(), "hub_phone_access": phone,
                "hub_travel_plan": lambda a: self.plan(str(a.get("node") or ""), bool(a.get("fresh"))) if self.home is None else {"ok": False, "error": "travelling"},
                "hub_travel_prepare": lambda a: strip(self.begin("prepare", a or {})) if self.home is None else {"ok": False, "error": "travelling"}}


def _measure(parts: list[dict[str, Any]]) -> dict[str, int]:
    total = files = 0
    for part in parts:
        patterns = [*carry.ALWAYS_LEFT, *part["patterns"]]
        for folder, dirs, names in os.walk(part["path"]):
            where = os.path.relpath(folder, part["path"]).replace(os.sep, "/")
            prefix = "" if where == "." else where + "/"
            dirs[:] = [d for d in dirs if not carry.left_out(prefix + d, patterns)]
            for name in names:
                if not carry.left_out(prefix + name, patterns):
                    try:
                        total += os.stat(os.path.join(folder, name)).st_size
                        files += 1
                    except OSError:
                        continue
    return {"bytes": total, "files": files}


def _stub(app: Any) -> dict[str, Any]:
    """What an app that stays says of itself, without a way to start it."""
    raw = read_json(app.manifest_path, {}) or {}
    block = dict(raw.get("app") or {})
    block.pop("launch_hint", None)
    family = {k: v for k, v in (raw.get("x-family") or {}).items() if k not in ("absorbed_by",)}
    url = app.url if re.match(r"^https?://", app.url or "") else "http://127.0.0.1:9"
    return {**{k: v for k, v in raw.items() if k not in ("mcp", "servers")}, "id": app.id, "name": app.name, "app": {**block, "url_default": url},
            "x-family": {**family, "travel": {"at_home": True}, "auto_start": False}}


__all__ = ["TravelFacet", "view", "Trip"]

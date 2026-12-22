"""The phone with the PC on: the Hub and every app of this PC at one address of the person's private network, moving nothing.

It is the same door that the Spark opens on a trip (``travel_front.py``), here inside the Hub. The person opens it and closes
it from the page of the trip; it stays as it was left when the Hub starts again. While it is open the PC does not go to sleep
by itself (the screen does), and a desktop app that starts can be seen from the phone (``travel_screen.py``).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import socket
import sys
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlsplit

from ..atomic import read_json
from . import DEFAULT_PORT, autostart, travel_apps, travel_carry as carry, travel_front, travel_serve, watchdog
from .live_map import short_name
from .travel_state import HUB

log = logging.getLogger("hoard_hub.travel")

LOOK_S = 20.0
#: How often the addresses are looked at again: something else on the PC may have closed them, and nobody is there to notice.
AGAIN_S = 300.0
#: So that the phone sees a window of the PC that is behind others, or with the session locked.
WINDOW_SWITCHES = (f"--remote-debugging-port={travel_apps.WRITER_SCREEN} --disable-features=CalculateNativeWinOcclusion "
                   "--disable-backgrounding-occluded-windows --disable-renderer-backgrounding")
SWITCHES_ENV = "WH_ELECTRON_ARGS"


def _t(es: str, en: str) -> dict[str, str]:
    return {"es": es, "en": en}


class Phone:
    def __init__(self, hub: Any, folder: Path, also: Any):
        self.hub, self.folder, self._also = hub, folder, also
        self.saved, self.ports = folder / "phone.json", folder / "phone-ports.json"
        self._lock = threading.RLock()
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._row: dict[str, Any] = {}
        self._routes: tuple[float, dict[str, Any]] = (0.0, {})
        self._listens: dict[int, int] = {}
        self._login: tuple[float, dict[str, bool]] = (0.0, {})

    # ---------------------------------------------------------------------------------------- what the page sees
    @property
    def wanted(self) -> bool:
        return bool((read_json(self.saved, {}) or {}).get("open"))

    def view(self) -> dict[str, Any]:
        row = dict(self._row) if self._thread is not None and self._thread.is_alive() else {}
        return {"login": self._comes_back(), "open": self.wanted, "state": row.get("state") or ("closed" if not self.wanted else "opening"), "url": row.get("url") or "", "error": row.get("error"),
                "taken": row.get("taken") or [], "done": row.get("done") or 0, "total": row.get("total") or 0, "reached": row.get("reached"), "phones": row.get("phones") or []}

    def address(self, url: str) -> str:
        """An address of this PC as the phone reaches it; the same one while the PC is not open to the phone."""
        parts = urlsplit(url)
        if parts.hostname not in ("127.0.0.1", "localhost") or self.view()["state"] != "open":
            return url
        public = next((urlsplit(r["public"]) for r in self._routes[1].get("routes") or [] if r["port"] == parts.port), None)
        return parts._replace(scheme=public.scheme, netloc=public.netloc).geturl() if public else url

    def set(self, wanted: bool) -> dict[str, Any]:
        with self._lock:
            carry.write_json(self.saved, {"open": bool(wanted), "at": time.time()})
            if wanted:
                self.start()
            else:
                self.close(forget=True)
        return {"ok": True, **self.view()}

    def login(self, wanted: bool) -> dict[str, Any]:
        """The Hub comes back by itself, without its window: when the person signs in to Windows and, once it runs, whenever it falls."""
        port, data = int(self.hub.config.port), str(self.hub.config.data_dir)
        if wanted:
            done = watchdog.install(port, watchdog.extra_args(None if port == DEFAULT_PORT else port, data, None))
        else:
            done = watchdog.uninstall(port)
            if done.get("ok"):
                done = autostart.uninstall()
        self._login = (0.0, {})
        return {**self.view(), "ok": bool(done.get("ok")), **({} if done.get("ok") else {"error": str(done.get("error") or "")})}

    def _comes_back(self) -> dict[str, bool]:
        """Whether something starts the Hub when the person signs in: its own task or the Startup folder."""
        at, last = self._login
        if not last or time.monotonic() - at > LOOK_S * 3:
            login = autostart.status()
            last = {"can": bool(login["supported"]), "on": bool(login["installed"] or watchdog.status(int(self.hub.config.port))["installed"])}
            self._login = (time.monotonic(), last)
        return last

    # ---------------------------------------------------------------------------------------- life
    def start(self) -> None:
        with self._lock:
            if self.wanted and (self._thread is None or not self._thread.is_alive()):
                self._stop, self._row = threading.Event(), {"state": "opening"}
                self._thread = threading.Thread(target=self._live, args=(self._stop,), name="hoard-phone-door", daemon=True)
                self._thread.start()

    def close(self, *, forget: bool = False) -> None:
        """``forget``: the person closes it. Otherwise the Hub ends and will open it again: the addresses stay as they are."""
        with self._lock:
            thread, self._thread = self._thread, None
            self._stop.set()
        if thread is not None and thread is not threading.current_thread():
            thread.join(8)
        if forget and not os.environ.get("HOARD_TRAVEL_PUBLIC"):
            threading.Thread(target=lambda: self.wanted or travel_serve.unpublish(self.ports), name="hoard-phone-unpublish", daemon=True).start()

    def _live(self, stop: threading.Event) -> None:
        awake, before = _stay_awake(True), os.environ.get(SWITCHES_ENV)
        if "--remote-debugging-port" not in (before or ""):
            os.environ[SWITCHES_ENV] = f"{before or ''} {WINDOW_SWITCHES}".strip()
        try:
            while not stop.is_set():
                self._routes = (0.0, {})
                self._listens.clear()
                try:
                    if name := self._name():
                        asyncio.run(self._open(name, stop))
                except Exception:  # noqa: BLE001 - said on the page, and tried again: the person may be far away
                    log.exception("the door for the phone")
                    self._row.update(state="error", error=_t("La puerta del móvil se ha cerrado sola. Se abre otra vez en unos segundos.",
                                                             "The phone's door closed by itself. It opens again in a few seconds."))
                stop.wait(LOOK_S)
        finally:
            if before is None:
                os.environ.pop(SWITCHES_ENV, None)
            else:
                os.environ[SWITCHES_ENV] = before
            if awake:
                _stay_awake(False)

    def _name(self) -> str:
        """How the PC is called on the private network; empty, with the reason written down, while it is not on it."""
        base = os.environ.get("HOARD_TRAVEL_PUBLIC")                      # a rig without a private network
        if base:
            return base
        info = travel_serve.machine()
        phones = [d for d in info.get("devices") or [] if str(d.get("os")).lower() in ("android", "ios")]
        self._row["phones"] = phones
        if info["state"] == "ready":
            self._row.update(error=None)
            return f"https://{info['name']}"
        why = _t("Este PC no tiene Tailscale instalado.", "This PC does not have Tailscale installed.") if info["state"] == "missing" else _t(
            "Este PC no está conectado a Tailscale. Ábrelo y entra.", "This PC is not connected to Tailscale. Open it and sign in.")
        self._row.update(state="error", error=why)
        return ""

    def config(self, name: str) -> dict[str, Any]:
        """The door's settings, from the apps the Hub knows now."""
        at, last = self._routes
        if last and time.monotonic() - at < LOOK_S:
            return last
        rig = bool(os.environ.get("HOARD_TRAVEL_PUBLIC"))

        def route(app: str, label: str, port: int, **more: Any) -> dict[str, Any]:
            listen = self._listen(port)
            return {"app": app, "name": label, "port": port, "listen": listen, "public": f"{name}:{listen if rig else port}", **more}
        port, data = int(self.hub.config.port), Path(self.hub.config.data_dir)
        rows, seen = [route(HUB, "Hoard Hub", port)], {port}
        also = self._also()
        for app in sorted(self.hub.apps, key=lambda a: a.id):
            family = app.family if isinstance(app.family, dict) else {}
            if not app.port or app.port in seen or isinstance(family.get("absorbed_by"), dict) or f"http://127.0.0.1:{app.port}" in also:
                continue
            seen.add(app.port)
            rows.append(route(app.id, short_name(app.id, app.name), app.port, **({"screen": travel_apps.WRITER_SCREEN} if app.id == "writer" else {})))
        config = {"routes": rows, "also": also, "home": True,
                  "hub": {"port": port, "token_file": str(data / "mcp-token"), "launch_file": str(data / "hub-ui-launch-token")}}
        self._routes = (time.monotonic(), config)
        return config

    def _listen(self, port: int) -> int:
        """Where the door waits for the visits of that port: always the same place, or another when Windows or a program has it."""
        if port not in self._listens:
            own = {int(self.hub.config.port), *(app.port for app in self.hub.apps if app.port), *self._listens.values()}
            self._listens[port] = travel_serve.door(port, lambda place: place in own or not _free(place))
        return self._listens[port]

    async def _open(self, name: str, stop: threading.Event) -> None:
        loop, ended = asyncio.get_running_loop(), asyncio.Event()
        rig, seen = bool(os.environ.get("HOARD_TRAVEL_PUBLIC")), ""

        async def follow() -> None:
            nonlocal seen
            looked = 0.0
            try:
                while not stop.is_set():
                    config = await loop.run_in_executor(None, self.config, name)
                    text = json.dumps(config["routes"], sort_keys=True)
                    if text != seen or not self._row.get("reached") or loop.time() - looked > AGAIN_S:
                        url = config["routes"][0]["public"] + "/"
                        if text != seen:
                            self._row.update(state="opening", url=url, total=len(config["routes"]), done=0)
                            await asyncio.sleep(0.5)                         # the door has just taken its ports
                        seen, looked = text, loop.time()
                        done = {"taken": []} if rig else await loop.run_in_executor(
                            None, lambda: travel_serve.publish(config["routes"], self.ports, lambda n: self._row.update(done=n)))
                        reached = await loop.run_in_executor(None, _reached, url)
                        self._row.update(state="open", taken=done["taken"], reached=reached, done=len(config["routes"]) - len(done["taken"]))
                    for _ in range(int(LOOK_S * 4)):
                        if stop.is_set():
                            break
                        await asyncio.sleep(0.25)
            finally:
                ended.set()
        following = asyncio.ensure_future(follow())
        await travel_front.run(lambda: self._routes[1] or self.config(name), lambda: {"phase": "active", "home": True}, ended)
        await following                                                      # what went wrong, if something did


def _free(port: int) -> bool:
    with socket.socket() as probe:
        if os.name != "nt":
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)      # what is left of a door closed a moment ago
        try:
            probe.bind(("127.0.0.1", port))
        except OSError:
            return False
    return True


def _reached(url: str) -> bool:
    for _ in range(4):
        try:
            with urllib.request.urlopen(url + "api/health", timeout=8) as answer:
                if json.loads(answer.read()).get("service") == "hoard-hub":
                    return True
        except (OSError, ValueError):
            time.sleep(1.5)
    return False


def _stay_awake(on: bool) -> bool:
    """Ask Windows not to put the PC to sleep while this thread lives; the person's settings are not touched."""
    if sys.platform != "win32":
        return False
    import ctypes
    ctypes.windll.kernel32.SetThreadExecutionState(ctypes.c_uint(0x80000001 if on else 0x80000000))
    return True


__all__ = ["Phone", "SWITCHES_ENV"]

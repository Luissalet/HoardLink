"""Read disk and backup health in the background for the Hub's front page."""
from __future__ import annotations

import logging
import shutil
import threading
from pathlib import Path
from typing import Any, Callable

logger = logging.getLogger("hoard_hub.ops_watch")
CHECK_S = 600
BACKUP_STALE_S = 30 * 3600
DISK_FREE_BYTES = 50 * 10**9
DISK_FREE_FRACTION = 0.1


def _volume(path: str) -> tuple[int, Path]:
    folder = Path(path).resolve()
    while not folder.exists() and folder != folder.parent:
        folder = folder.parent
    device = folder.stat().st_dev
    while folder != folder.parent and folder.parent.stat().st_dev == device:
        folder = folder.parent
    return device, folder


def copies_off(hub: Any) -> bool:
    """Whoever uses the Hub has jobs or rules that make backups and keeps every one turned off: that there is no fresh
    copy is what they chose, not a fault. With none at all nobody has chosen anything yet."""
    made = [row for kind in ("jobs", "rules") if getattr(hub, kind, None) is not None for row in getattr(hub, kind).list()
            if any(isinstance(step, dict) and step.get("tool") == "hub_backup_run" for step in row.get("then") or ())]
    return bool(made) and not any(row.get("enabled", True) for row in made)


def backup_warnings(store: Any, inventory: dict[str, Any], now: float) -> list[dict[str, Any]]:
    sources = inventory["sources"]
    warnings = []
    volumes = {}
    for path in sources.values():
        try:
            device, folder = _volume(path)
        except (OSError, RuntimeError):
            continue
        volumes[device] = folder
    try:
        device, folder = _volume(store.root)
        if device in volumes:
            warnings.append({"code": "backup_same_disk"})
        volumes[device] = folder
    except (OSError, RuntimeError):
        pass
    for folder in volumes.values():
        try:
            use = shutil.disk_usage(folder)
        except OSError:
            continue
        if use.free < DISK_FREE_BYTES or (use.total and use.free / use.total < DISK_FREE_FRACTION):
            warnings.append({"code": "disk_low", "volume": str(folder), "free_bytes": use.free})

    expected = () if inventory["source_errors"] else sources
    full = [s for s in store.list_snapshots() if store.is_full(s, expected)]
    last_ok = next((s for s in reversed(full) if store.covers_sources(s) and s["ts"] is not None), None)
    if last_ok is None or now - last_ok["ts"] > BACKUP_STALE_S:
        warnings.append({"code": "backup_stale", "snapshot": last_ok["id"] if last_ok else None})
    if full and full[-1]["sqlite_omitted"]:
        warnings.append({"code": "backup_incomplete", "snapshot": full[-1]["id"],
                         "sqlite_omitted": full[-1]["sqlite_omitted"]})
    return warnings


class OpsWatch:
    def __init__(self, hub: Any, clock: Callable[[], float], notify: Callable[[dict[str, Any]], None],
                 settle: Callable[[set[tuple[str, str]]], None] = lambda active: None):
        self.hub = hub
        self.clock = clock
        self.notify = notify
        self.settle = settle            # told what is still so after each look: the notice of what is not leaves
        self.warnings: list[dict[str, Any]] = []
        self._active: set[tuple[str, str]] = set()
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        with self._lock:
            if self._thread is not None or self._stop.is_set():
                return
            self._thread = threading.Thread(target=self._run, name="hub-ops-watch", daemon=True)
            self._thread.start()

    def close(self) -> None:
        self._stop.set()

    def check(self) -> None:
        inventory = self.hub.backup_source_inventory()
        off = copies_off(self.hub)
        self.warnings = [w for w in backup_warnings(self.hub.backups, inventory, self.clock()) if not off or not w["code"].startswith("backup_")]
        if not self.hub.config.jobs_enabled or self.hub.config.isolated or self._stop.is_set():
            return
        current = list(self.warnings)
        panel = self.hub.facet("knowledge_status")
        refresh = (panel.central().get("refresh") or {}) if panel else {}
        long_refresh = "refresh_long" in refresh.get("attention", ()) or any(
            "refresh_long" in source["attention"] for source in refresh.get("sources", ())
        )
        if long_refresh:
            current.append({"code": "refresh_long"})
        active = {key for key in self._active if key[0] == "refresh_long" and not refresh.get("available")}
        for warning in current:
            if self._stop.is_set():
                return
            key = warning["code"], warning.get("volume", "")
            if key not in self._active:
                self.notify(warning)
            active.add(key)
        self._active = active
        self.settle(active)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.check()
            except Exception:
                logger.warning("operational checks failed", exc_info=True)
            self._stop.wait(CHECK_S)

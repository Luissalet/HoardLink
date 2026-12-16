"""Say it before a disk fills up (facet ``disks``).

A full disk breaks every app at once: databases stop writing, backups fail and models cannot be downloaded. The
Hub looks at the fixed drives every :data:`EVERY_S` seconds; one that is nearly full shows among what needs
attention on the front page (:mod:`today_home`) and is notified once, and again only if it gets worse or after it
had recovered. ``GET /api/disks`` and the tool ``hub_disks`` list every drive.
"""

from __future__ import annotations

import logging
import os
import shutil
import sys
import threading
import time
from typing import Any, Callable, Optional

from .facets import Facet, Request, deny_anonymous
from .procs import _psutil

logger = logging.getLogger("hoard_hub.disks")

EVERY_S = 600.0
FIRST_S = 45.0
GB = 1024 ** 3
MIN_TOTAL_GB = 8          # smaller volumes are cards, images and recovery partitions
#: A drive is low under the smaller of a size and a share of it: 25 GB matter on any big drive, 10 % on a small one.
LOW = (25 * GB, 0.10)
CRITICAL = (6 * GB, 0.03)
LEVELS = {"ok": 0, "low": 1, "critical": 2}


def level_of(free: int, total: int) -> str:
    for name, (size, share) in (("critical", CRITICAL), ("low", LOW)):
        if free < min(size, total * share):
            return name
    return "ok"


def fixed_drives() -> list[str]:
    ps = _psutil()
    if ps is None:
        return [os.path.abspath(os.sep)]
    out = []
    for part in ps.disk_partitions(all=False):
        if sys.platform.startswith("win") and "fixed" not in part.opts:
            continue
        if part.mountpoint not in out:
            out.append(part.mountpoint)
    return out


def size_text(value: float, lang: str = "es") -> str:
    text = f"{value / GB:.1f}" if value < 100 * GB else f"{value / GB:.0f}"
    return (text.replace(".", ",") if lang == "es" else text) + " GB"


class DiskFacet(Facet):
    id = "disks"

    def __init__(self, hub: Any, *, drives: Callable[[], list[str]] = fixed_drives,
                 usage: Callable[[str], Any] = shutil.disk_usage):
        super().__init__(hub)
        self._drives, self._usage = drives, usage
        self._told: dict[str, str] = {}
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        config = self.hub.config
        if getattr(config, "jobs_enabled", False) and not getattr(config, "isolated", False) and self._thread is None:
            self._thread = threading.Thread(target=self._run, name="hoard-hub-disks", daemon=True)
            self._thread.start()

    def close(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        wait = FIRST_S
        while not self._stop.wait(wait):
            wait = EVERY_S
            try:
                self.warn()
            except Exception:  # noqa: BLE001 - the next look may work
                logger.exception("disk check failed")

    def list(self) -> list[dict[str, Any]]:
        rows = []
        for mount in self._drives():
            try:
                use = self._usage(mount)
            except OSError:
                continue
            if use.total < MIN_TOTAL_GB * GB:
                continue
            rows.append({"drive": mount.rstrip("\\/") or mount, "total": use.total, "free": use.free,
                         "free_pct": round(use.free / use.total * 100, 1), "level": level_of(use.free, use.total)})
        return rows

    def low(self) -> list[dict[str, Any]]:
        """The drives that need attention, the fullest first."""
        rows = [row for row in self.list() if row["level"] != "ok"]
        return sorted(rows, key=lambda row: (-LEVELS[row["level"]], row["free"]))

    def warn(self) -> list[dict[str, Any]]:
        """Notify each drive that got worse since it was last told; returns those rows."""
        rows = self.list()
        worse = [row for row in rows if LEVELS[row["level"]] > LEVELS[self._told.get(row["drive"], "ok")]]
        self._told = {row["drive"]: row["level"] for row in rows}
        notify = self.hub.facet("notify")
        for row in worse:
            self.hub._safe_emit("hub.disk.low", {k: row[k] for k in ("drive", "free", "total", "level")})
            if notify is None:
                continue
            lang = notify._lang()
            free, total = size_text(row["free"], lang), size_text(row["total"], lang)
            critical = row["level"] == "critical"
            if lang == "es":
                title = f"El disco {row['drive']} está {'lleno' if critical else 'casi lleno'}"
                body = f"Quedan {free} de {total}."
            else:
                title = f"Disk {row['drive']} is {'full' if critical else 'nearly full'}"
                body = f"{free} left of {total}."
            notify.send(title, body, app="hub", priority="high" if critical else "normal", group="disk",
                        dedupe_key=f"disk:{row['drive']}:{row['level']}")
        return worse

    def status(self) -> dict[str, Any]:
        rows = self.list()
        return {"ok": True, "disks": rows, "attention": [r["drive"] for r in rows if r["level"] != "ok"],
                "checked": time.time()}

    def get(self, req: Request) -> Optional[Any]:
        if req.path == "/api/disks":
            return deny_anonymous(req) or self.status()
        return None

    @classmethod
    def tools(cls) -> list[dict[str, Any]]:
        return [{"name": "hub_disks",
                 "description": "Free space of every fixed drive of this PC and which ones are nearly full (level low or "
                                "critical). Check it before a big download, a backup or a build. "
                                "Keywords: disco lleno, espacio libre, almacenamiento, free space.",
                 "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
                 "annotations": {"readOnlyHint": True}}]

    def handlers(self) -> dict[str, Callable[[dict[str, Any]], Any]]:
        return {"hub_disks": lambda _args: self.status()}

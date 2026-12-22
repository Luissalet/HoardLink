"""The ports of the door on the private network (``tailscale serve``), on the Spark of a trip and on the PC alike.

Never on the internet: only the devices of the person's own network reach them. Standard library only; it also runs next to
``travel_node.py`` on the Spark.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

#: Every port of the door starts with a 2: whatever else is published belongs to somebody else and is left alone.
OURS = re.compile(r"^http://127\.0\.0\.1:2\d{4}$")


def door(port: int, busy: Callable[[int], bool] = lambda port: False) -> int:
    """Where the door waits for the visits of ``port``: always the same place, or the next one when it is that very port or is ``busy``."""
    base = int(os.environ.get("HOARD_TRAVEL_DOOR") or 20000)
    places = [base + (port + 137 * n) % 10000 for n in range(60)]
    return next((place for place in places if place != port and not busy(place)), places[0])


def program() -> Optional[str]:
    found = shutil.which("tailscale")
    if found or os.name != "nt":
        return found
    usual = Path(os.environ.get("ProgramFiles") or r"C:\Program Files") / "Tailscale" / "tailscale.exe"
    return str(usual) if usual.is_file() else None


def _ask(*args: str, timeout: float = 25, before: Iterable[str] = ()) -> subprocess.CompletedProcess:
    return subprocess.run([*before, program() or "tailscale", *args], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                          encoding="utf-8", errors="replace", timeout=timeout, creationflags=0x08000000 if os.name == "nt" else 0)


def machine() -> dict[str, Any]:
    """``{state: ready | off | missing, name, devices}`` of this machine on the private network."""
    if not program():
        return {"state": "missing"}
    try:
        data = json.loads(_ask("status", "--json", timeout=10).stdout or "{}")
    except (ValueError, OSError, subprocess.TimeoutExpired):
        return {"state": "off"}
    name = str((data.get("Self") or {}).get("DNSName") or "").rstrip(".")
    devices = [{"name": str(p.get("DNSName") or p.get("HostName") or "").split(".")[0], "os": p.get("OS"), "online": bool(p.get("Online")),
                "seen": p.get("LastSeen")} for p in (data.get("Peer") or {}).values()]
    return {"state": "ready" if data.get("BackendState") == "Running" and name else "off", "name": name, "devices": devices}


def _serve(*args: str) -> subprocess.CompletedProcess:
    """An order that hangs or cannot be given counts as refused: the ports that follow are still opened."""
    try:
        done = _ask("serve", *args)
        if done.returncode and os.name != "nt":
            done = _ask("serve", *args, before=("sudo", "-n"))
        return done
    except (OSError, subprocess.SubprocessError) as exc:
        return subprocess.CompletedProcess(args, 1, f"tailscale: {exc}")


def served() -> dict[int, str]:
    """What this machine publishes now: ``{port: where it goes}``."""
    try:
        web = json.loads(_ask("serve", "status", "--json", timeout=10).stdout or "{}").get("Web") or {}
    except (ValueError, OSError, subprocess.TimeoutExpired):
        return {}
    out = {}
    for host, site in web.items():
        port = str(host).rpartition(":")[2]
        out[int(port) if port.isdigit() else 443] = str(((site.get("Handlers") or {}).get("/") or {}).get("Proxy") or "")
    return out


def _remember(record: Path, ports: Iterable[int]) -> None:
    record.parent.mkdir(parents=True, exist_ok=True)
    record.write_text(json.dumps(sorted(set(ports))), encoding="utf-8")


def _remembered(record: Path) -> list[int]:
    try:
        return [int(port) for port in json.loads(record.read_text(encoding="utf-8"))]
    except (OSError, ValueError, TypeError):
        return []


def publish(routes: Iterable[dict[str, Any]], record: Path, step: Callable[[int], None] = lambda n: None) -> dict[str, Any]:
    """Open each port of the door on this machine's private name. A port somebody else uses is left alone and named. ``record``:
    the file with the ports that are ours to close, written before each one is opened."""
    now, taken, mine = served(), [], []
    earlier = _remembered(record)
    for route in routes:
        port, target = int(str(route["public"]).rpartition(":")[2]), f"http://127.0.0.1:{route['listen']}"
        if now.get(port) not in (None, target) and not OURS.match(now[port]):
            taken.append({"app": route["app"], "port": port, "by": now[port]})
            continue
        if now.get(port) != target:
            _remember(record, [*earlier, *mine, port])
            done = _serve("--bg", f"--https={port}", target)
            if done.returncode:
                taken.append({"app": route["app"], "port": port, "by": done.stdout.strip()[-200:]})
                continue
        mine.append(port)
        step(len(mine))
    for port in set(earlier) - set(mine):                   # an app that is no longer there
        if OURS.match(now.get(port, "")):
            _serve(f"--https={port}", "off")
    _remember(record, mine)
    return {"ok": True, "open": mine, "taken": taken}


def unpublish(record: Path) -> None:
    now = served()
    for port in _remembered(record):
        if OURS.match(now.get(port, "")):
            _serve(f"--https={port}", "off")
    record.unlink(missing_ok=True)


__all__ = ["door", "machine", "program", "publish", "served", "unpublish"]

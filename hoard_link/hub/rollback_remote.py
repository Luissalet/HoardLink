"""The rollback of the apps that run on a Spark (``placement.py``). Their photo is taken there and stays there: the same
program is sent over SSH and run with the system's Python, and this side only asks and shows.

``photo.json`` says where each one is, in ``elsewhere``: ``{app: {"ssh": host, "root": folder of the photo there}}``.
"""

from __future__ import annotations

import io
import json
import os
import re
import shlex
import subprocess
import tarfile
import time
from pathlib import Path
from typing import Any, Callable, Optional

from .._process import run_hidden
from ..atomic import read_json
from . import rollback as rb
from . import rollback_apps as apps

SSH = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=4"]
#: What the placement runs on a Spark: address, name in its health answer, and what of its folders is not state.
PLACED: dict[str, dict[str, Any]] = {
    "faustus": {"name": "Faustus", "port": 7000, "path": "/", "service": None, "timeout": 180.0,
                "skip": [*apps.LEAVE["faustus"], "logs", "whatsapp/bridge.json"]},
    "hermes": {"name": "Hermes's Hoard", "port": 5221, "path": "/api/health", "service": "hermes", "timeout": 60.0, "skip": ["placement-elsewhere.json"]},
    "prometheus": {"name": "Prometheus's Hoard", "port": 5205, "path": "/api/health", "service": "prometheus", "timeout": 60.0,
                   "skip": ["placement-elsewhere.json"]},
}
#: Files copied at once there: it is serving, and it must not get hot.
WORKERS = 3
#: What ssh says when it did not get to the machine at all.
NOT_THERE = re.compile(r"connect to host|could not resolve|connection refused|no route|timed out|banner exchange", re.I)
CODE_SKIP = ["data", "venv", ".venv", "node_modules", "__pycache__", ".git", "logs"]


STATES = {"whole": {"es": "entera", "en": "whole"}, "partial": {"es": "a falta de algo", "en": "something missing"},
          "missing": {"es": "sin foto", "en": "no photo"}, "no_room": {"es": "no cabe", "en": "no room"}, "failed": {"es": "ha fallado", "en": "failed"}}


class Unreachable(OSError):
    """The other machine does not answer. ``reached`` says whether it did at some moment: then what was asked may be going on."""

    def __init__(self, message: str, reached: bool = False):
        super().__init__(message)
        self.reached = reached


def ssh(host: str, command: str, *, data: Optional[bytes] = None, timeout: float = 120.0, runner: Callable[..., Any] = run_hidden) -> str:
    """Run a command there. A connection that hangs or drops is tried again; a command that fails is not."""
    said, reached = "", False
    for attempt in range(3):
        try:
            done = runner([*SSH, host, command], input=data, stdin=None if data is not None else subprocess.DEVNULL, capture_output=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            said, reached = f"{host}: no answer in {timeout:.0f} s", True
            if timeout > 200:
                break
        else:
            out, err = done.stdout.decode("utf-8", "replace"), done.stderr.decode("utf-8", "replace").strip()
            if done.returncode != 255:
                if done.returncode and not out.strip():
                    raise Unreachable(f"{host}: {err[-300:] or done.returncode}", True)
                return out
            said = f"{host}: {err[-300:]}"
            reached = reached or not NOT_THERE.search(err)
        if attempt < 2:
            time.sleep(1 + attempt)
    raise Unreachable(said, reached)


def answers(host: str, *, runner: Callable[..., Any] = run_hidden) -> bool:
    try:
        return ssh(host, "echo ok", timeout=15, runner=runner).strip().endswith("ok")
    except OSError:
        return False


def placed(hub_data: str) -> tuple[str, list[dict[str, Any]]]:
    """``(host, sheets)`` of what the Hub has on a Spark, from its ``placement.json``; an empty host when everything is here."""
    raw = read_json(os.path.join(hub_data, "placement.json"))
    node = raw.get("node") if isinstance(raw, dict) and raw.get("location") == "sparks" else None
    if not isinstance(node, dict) or not node.get("ssh"):
        return "", []
    return str(node["ssh"]), [stack_sheet(app_id) for app_id in PLACED]


def stack_sheet(app_id: str, stack: str = "~/faustus-stack", **changes: Any) -> dict[str, Any]:
    """The sheet of a placed app. ``~`` is opened on the other side."""
    known = PLACED[app_id]
    url = f"http://127.0.0.1:{known['port']}"
    data = [{"path": f"{stack}/{app_id}/data", "skip": known["skip"]}]
    if app_id == "prometheus":
        data.append({"path": f"{stack}/recipes", "skip": []})
    return {"id": app_id, "name": known["name"], "folder": f"{stack}/{app_id}", "kind": "app", "unit": f"{app_id}.service", "url": url, "port": known["port"],
            "health": url + known["path"], "service": known["service"], "auto_start": True, "data": data, "code_skip": CODE_SKIP,
            "launch": {"timeout": known["timeout"]}, "launchable": True, "modules": [], **changes}


def send(host: str, root: str, sheets: list[dict[str, Any]], *, runner: Callable[..., Any] = run_hidden) -> None:
    """Leave the program and the sheets in the folder of the photo there."""
    here = Path(rb.__file__).resolve().parents[1]
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w:gz") as tar:
        for name in rb.MODULES:
            tar.add(here / name, arcname=f"program/hoard_link/{name}")
        for name, text in (("program/hoard_link/__init__.py", ""), ("program/hoard_link/hub/__init__.py", ""), ("run.py", rb.RUN),
                           ("sheets.json", json.dumps(sheets, ensure_ascii=False))):
            info = tarfile.TarInfo(name)
            body = text.encode("utf-8")
            info.size, info.mtime = len(body), int(time.time())
            tar.addfile(info, io.BytesIO(body))
    ssh(host, f"mkdir -p {_q(root)} && tar -xzf - -C {_q(root)} && echo ok", data=raw.getvalue(), timeout=180, runner=runner)


def _q(path: str) -> str:
    return "~/" + shlex.quote(path[2:]) if path.startswith("~/") else shlex.quote(path)


def run(host: str, root: str, *args: str, timeout: float = 1800.0, runner: Callable[..., Any] = run_hidden) -> dict[str, Any]:
    """One order to the program there, in its own session: it ends its work even if the connection drops half way."""
    words = " ".join(shlex.quote(a) for a in args)
    out = ssh(host, f"cd {_q(root)} && setsid -w nice -n 5 python3 run.py {words} --json", timeout=timeout, runner=runner)
    for line in reversed(out.strip().splitlines()):
        try:
            answer = json.loads(line)
        except ValueError:
            continue
        if isinstance(answer, dict):
            return answer
    raise Unreachable(f"{host}: {out.strip()[-300:]}")


def take(photo: rb.Photo, host: str, sheets: list[dict[str, Any]], *, root: str = "~/hoard-photo", days: float = rb.DAYS, second: bool = False,
         say: Callable[[str], None] = print, runner: Callable[..., Any] = run_hidden) -> dict[str, Any]:
    """Take the photo of the apps of a Spark, there, and note here where it is. A Spark that does not answer is noted too: its
    apps have no photo yet, the others keep theirs, and asking again only does what is missing."""
    names = ", ".join(s["name"].split("'")[0] for s in sheets)
    try:
        send(host, root, sheets, runner=runner)
        result = run(host, root, "photo", "--to", ".", "--sheets", "sheets.json", "--days", str(days), "--workers", str(WORKERS),
                     *(["--second"] if second else []), runner=runner)
    except OSError as exc:
        ids = ",".join(s["id"] for s in sheets)
        result = {"ok": False, "apps": {}, "unreachable": True, "said": str(exc)[:300],
                  "error": f"{host} does not answer: there is no photo of {names}. Do not install anything there until you repeat it with --apps {ids}",
                  "error_es": f"{host} no contesta: falta la foto de {names}. No instales nada allí hasta repetirla con --apps {ids}"}

    def write(info: dict[str, Any]) -> None:
        elsewhere = info.setdefault("elsewhere", {})
        for sheet in sheets:
            was = elsewhere.get(sheet["id"]) or {}
            state = (result.get("apps") or {}).get(sheet["id"]) or was.get("state") or "missing"
            elsewhere[sheet["id"]] = {**was, "ssh": host, "root": root, "name": sheet["name"], "state": state}
            say(f"{sheet['id']:14} {host}: {STATES.get(state, {}).get(rb.LANG, state)}")
        if not info.get("taken"):
            info.update(taken=time.time(), expires=time.time() + days * 86400, format=rb.FORMAT)

    photo.note(write)
    return result


def where(photo: rb.Photo, app_id: str) -> Optional[dict[str, Any]]:
    """``{id, ssh, root, name…}`` when the photo of this app is on a Spark."""
    known = {k: {**v, "id": k} for k, v in (photo.info().get("elsewhere") or {}).items()}
    want = app_id.lower().split("'")[0]
    return known.get(app_id) or next((v for k, v in known.items() if want in (k, v.get("name", "").lower().split("'")[0])), None)


def order(photo: rb.Photo, app_id: str, command: str, *args: str, timeout: float = 1800.0, runner: Callable[..., Any] = run_hidden) -> dict[str, Any]:
    """``back``, ``undo`` or ``lost`` for an app of a Spark."""
    place = where(photo, app_id)
    if place is None:
        raise rb.Refused("unknown", f"No hay foto de «{app_id}».", f"There is no photo of “{app_id}”.")
    try:
        return run(place["ssh"], place["root"], command, app_id, *args, timeout=timeout, runner=runner)
    except Unreachable as exc:
        host = place["ssh"]
        if command in ("back", "undo") and exc.reached:
            es, en = (f"Se ha cortado la conexión con {host}. Allí sigue por su cuenta: cuando vuelva, mira cómo ha quedado.",
                      f"The connection with {host} was cut. It goes on there by itself: look at how it ended when it is back.")
        else:
            es, en = f"{host} no contesta. No se ha tocado nada.", f"{host} does not answer. Nothing was touched."
        return {"ok": False, "error": en, "error_es": es, "unreachable": True, "reached": exc.reached, "said": str(exc)[:300]}


def status(photo: rb.Photo, *, runner: Callable[..., Any] = run_hidden) -> list[dict[str, Any]]:
    """The rows of :func:`rollback.status` for the apps of the Sparks; one that does not answer says so."""
    out: list[dict[str, Any]] = []
    known = photo.info().get("elsewhere") or {}
    for host, root in sorted({(v["ssh"], v["root"]) for v in known.values()}):
        try:
            rows = run(host, root, "status", timeout=40, runner=runner).get("apps") or []
        except Unreachable as exc:
            rows = [{"id": k, "name": v["name"], "state": v["state"], "unreachable": str(exc)[:200]} for k, v in known.items() if v["ssh"] == host]
        out += [{**row, "where": host} for row in rows]
    return out


def delete(photo: rb.Photo, *, runner: Callable[..., Any] = run_hidden) -> list[str]:
    """Remove the photos of the Sparks. Returns the hosts that could not be asked: they stay noted, to ask them again."""
    left, known = [], photo.info().get("elsewhere") or {}
    for host, root in sorted({(v["ssh"], v["root"]) for v in known.values() if v.get("state") not in (None, "missing")}):
        try:
            answer = run(host, root, "delete", timeout=300, runner=runner)
            if not answer.get("ok") and answer.get("code") != "none":
                left.append(host)
        except Unreachable:
            left.append(host)
    if known:
        photo.note(lambda info: info.update(elsewhere={k: v for k, v in known.items() if v["ssh"] in left and v.get("state") != "missing"}))
    return left

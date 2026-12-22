"""The rollback tried on this machine with an app made for it: nothing real is read, and everything happens in a temporary
folder that is removed at the end.

    python -m hoard_link.hub.rollback selftest

The app is a small server with a database, a settings file, a page that a build leaves outside git and a big file. Its next
version changes the tables when it starts. The test takes the photo with the app open, loads the next version, adds things,
goes back, undoes it, and then tries what can go wrong: an older version that does not start, a process killed at each step,
a disk without room, a damaged photo and a file that another program holds.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from contextlib import closing
from pathlib import Path
from typing import Any, Callable, Optional

from .._process import popen_hidden, run_hidden
from . import rollback as rb
from . import rollback_apps as apps
from . import rollback_files as files

SERVER = '''
import http.server, json, os, pathlib, sqlite3, sys
HERE = pathlib.Path(__file__).resolve().parent
DATA = HERE / "data"
VERSION = "{version}"
{extra}
DATA.mkdir(exist_ok=True)
db = sqlite3.connect(DATA / "toy.db", check_same_thread=False, isolation_level=None)
db.execute("PRAGMA journal_mode=WAL")
db.execute("CREATE TABLE IF NOT EXISTS documents (id INTEGER PRIMARY KEY, title TEXT)")
{migration}

class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        if self.path == "/api/health":
            body = {{"service": "toy", "version": VERSION, "columns": [r[1] for r in db.execute("PRAGMA table_info(documents)")]}}
        elif self.path == "/api/all":
            body = {{"documents": [r[0] for r in db.execute("SELECT title FROM documents ORDER BY id")],
                    "settings": json.loads((DATA / "settings.json").read_text(encoding="utf-8")),
                    "page": (HERE / "dist" / "index.html").read_text(encoding="utf-8")}}
        else:
            body = {{}}
        raw = json.dumps(body).encode()
        self.send_response(200); self.send_header("Content-Length", str(len(raw))); self.end_headers(); self.wfile.write(raw)
    def do_POST(self):
        title = self.rfile.read(int(self.headers["Content-Length"])).decode("utf-8")
        db.execute("INSERT INTO documents (title) VALUES (?)", (title,))
        self.send_response(200); self.send_header("Content-Length", "2"); self.end_headers(); self.wfile.write(b"{{}}")

http.server.ThreadingHTTPServer(("127.0.0.1", int(os.environ["TOY_PORT"])), Handler).serve_forever()
'''
NEXT = '''
if db.execute("PRAGMA user_version").fetchone()[0] < 2:
    db.executescript("BEGIN; ALTER TABLE documents ADD COLUMN state TEXT NOT NULL DEFAULT 'open'; CREATE TABLE proposals (id INTEGER PRIMARY KEY, title TEXT);"
                     "PRAGMA user_version = 2; COMMIT;")
    s = json.loads((DATA / "settings.json").read_text(encoding="utf-8")) if (DATA / "settings.json").exists() else {}
    (DATA / "settings.json").write_text(json.dumps({"format": 2, "values": s}), encoding="utf-8")
'''
FIRST = '''
if "state" in [r[1] for r in db.execute("PRAGMA table_info(documents)")]:
    sys.exit("RuntimeError: this database is from a later version")
if not (DATA / "settings.json").exists():
    (DATA / "settings.json").write_text(json.dumps({"theme": "dark"}), encoding="utf-8")
'''


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Toy:
    """The app and its repository, with the first version committed and running from it."""

    def __init__(self, base: Path, name: str = "Toy's Hoard", *, port: Optional[int] = None, app_id: str = "toy"):
        self.folder, self.port, self.id = base / name, port or free_port(), app_id
        self.data = self.folder / "data"
        self.folder.mkdir(parents=True)
        self.control = apps.Direct(str(base / "logs"))
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.invalid")
        self.write(".gitignore", "data/\ndist/\n__pycache__/\n*.log\n")
        self.write("faustus-plugin.json", json.dumps({
            "schema": 1, "id": app_id, "name": name, "defaults": {"APP_URL": f"http://127.0.0.1:{self.port}", "TOKEN_FILE": "{TOY_DIR}/data/mcp-token"},
            "app": {"url_default": f"http://127.0.0.1:{self.port}", "health": {"path": "/api/health", "expect": {"service": "toy"}},
                    "launch_hint": {"kind": "process", "executable": sys.executable, "argv": ["server.py"], "cwd": "{TOY_DIR}",
                                    "env": {"TOY_PORT": str(self.port)}, "readiness": {"url": "{APP_URL}/api/health", "timeout_s": 15}}}}))
        self.version("first", FIRST)
        self.build("yesterday")
        self.data.mkdir()
        (self.data / "video.mp4").write_bytes(os.urandom(300_000))
        (self.data / "notes").mkdir()
        (self.data / "notes" / "Año nuevo.md").write_text("Una nota con tildes\n", encoding="utf-8")

    def git(self, *args: str) -> str:
        done = run_hidden(["git", *args], cwd=self.folder, capture_output=True, stdin=subprocess.DEVNULL, timeout=60)
        if done.returncode:
            raise RuntimeError(done.stderr.decode("utf-8", "replace"))
        return done.stdout.decode("utf-8", "replace").strip()

    def write(self, rel: str, text: str) -> None:
        path = self.folder / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def version(self, version: str, migration: str = "", extra: str = "") -> str:
        self.write("server.py", SERVER.format(version=version, migration=migration, extra=extra))
        self.write(f"{version}.txt", version)
        self.git("add", ".")
        self.git("commit", "-q", "-m", f"Version {version}")
        return self.git("rev-parse", "HEAD")

    def build(self, text: str) -> None:
        shutil.rmtree(self.folder / "dist", ignore_errors=True)
        self.write("dist/index.html", text)

    def update(self) -> None:
        """What an update does: new code, a new build, and the app opened with them."""
        self.stop()
        self.version("next", NEXT)
        self.build("today")
        self.start()

    @property
    def sheet(self) -> dict[str, Any]:
        return next(s for s in apps.find([str(self.folder.parent)]) if s["id"] == self.id)

    def start(self) -> None:
        said = self.control.start(self.sheet)
        if not said["ok"]:
            raise RuntimeError(str(said))

    def stop(self) -> None:
        self.control.stop(self.sheet)

    def ask(self, path: str = "/api/all") -> dict[str, Any]:
        return apps.post(f"http://127.0.0.1:{self.port}{path}", None, timeout=5)

    def add(self, title: str) -> None:
        import urllib.request
        urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{self.port}/", data=title.encode("utf-8")), timeout=5).read()

    def everything(self) -> dict[str, Any]:
        """The code, the build and the data as they are, to compare two moments."""
        out: dict[str, Any] = {"commit": self.git("rev-parse", "HEAD"), "branch": self.git("rev-parse", "--abbrev-ref", "HEAD"),
                               "dirty": self.git("status", "--porcelain")}
        for base in (self.data, self.folder / "dist"):
            for path in sorted(p for p in base.rglob("*") if p.is_file()):
                rel = path.relative_to(self.folder).as_posix()
                if rel.endswith(("-shm", "-wal")):
                    continue
                if rel.endswith(".db"):
                    with closing(sqlite3.connect(path)) as conn:
                        out[rel] = [conn.execute("SELECT sql FROM sqlite_master ORDER BY name").fetchall(),
                                    [conn.execute(f'SELECT * FROM "{t}"').fetchall() for (t,) in
                                     conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name").fetchall()]]
                else:
                    out[rel] = path.read_bytes()
        return out


def crash_at(toy: Toy, photo: rb.Photo, step: str, what: str = "back") -> int:
    """Run a change in another process and kill it when it gets to ``step`` ("moving:2" is the second rename of that phase)."""
    code = ("import os, sys; sys.path[:0] = {path!r}\n"
            "from hoard_link.hub import rollback as rb, rollback_files as files\n"
            "phase, _, nth = {step!r}.partition(':')\n"
            "seen = [0]; at = ['']; real, to = files.move, rb.Job.to\n"
            "def move(a, b, **k):\n"
            "    if at[0] == phase and nth:\n"
            "        seen[0] += 1\n"
            "        if seen[0] == int(nth): os._exit(9)\n"
            "    real(a, b, **k)\n"
            "def step(job, name):\n"
            "    to(job, name); at[0] = name\n"
            "    if name == phase and not nth: os._exit(9)\n"
            "files.move = move; rb.Job.to = step\n"
            "rb.change(rb.Photo({root!r}), {app!r}, {what!r})\n").format(
        path=[p for p in sys.path if p] or [os.getcwd()], step=step, root=str(photo.root), app=toy.id, what=what)
    child = popen_hidden([sys.executable, "-c", code], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return child.wait(180)


def selftest(say: Callable[[str], None] = print) -> dict[str, Any]:
    base = Path(tempfile.mkdtemp(prefix="hoard-rollback-"))
    old_pointer, old_steady = os.environ.get("HOARD_HOME"), apps.STEADY_S
    apps.STEADY_S = 0.4
    os.environ["HOARD_HOME"] = str(base / "home")
    results: list[tuple[str, bool, str]] = []
    toy: Optional[Toy] = None

    def check(es: str, en: str, ok: Any, detail: Any = "") -> None:
        results.append((en, bool(ok), str(detail)[:600]))
        say(f"{'bien ' if rb.LANG == 'es' else 'ok   '} {rb.T(es, en)}" if ok else f"{rb.T('MAL  ', 'FAIL ')} {rb.T(es, en)}: {str(detail)[:600]}")

    try:
        toy = Toy(base / "Apps")
        toy.start()
        toy.add("Factura de la luz")
        yesterday = toy.ask()
        photo = rb.Photo(base / "photo")
        taken = rb.take(photo, [toy.sheet], reserve=64 << 20, say=lambda _t: None)
        rec = photo.app("toy") or {}
        check("La foto, con la app abierta", "The photo, with the app open", taken["ok"] and rec.get("state") == "whole", [taken, rec.get("pending"), rec.get("error")])
        toy.update()
        toy.add("Contrato de alquiler")
        toy.add("Póliza de la casa")
        (toy.data / "nuevo.mp4").write_bytes(b"x" * 5000)
        os.unlink(toy.data / "video.mp4")
        (toy.folder / "first.txt").write_text("a change nobody committed", encoding="utf-8")
        today = toy.ask()
        seen = rb.lost(photo, "toy")
        row = next((r for r in seen["things"] if r["where"] == "documents"), {})
        check("Dice lo que se perdería de vista", "It says what would go out of sight", row.get("new") == 2 and "Póliza de la casa" in row.get("titles", []), seen)
        before = toy.everything()

        r = rb.change(photo, "toy", "back")
        now = toy.ask()
        health = toy.ask("/api/health")
        check("Vuelve a la versión de ayer, y arranca", "It goes back to yesterday's version, and starts",
              r["ok"] and now == yesterday and health.get("version") == "first", [r, now, health])
        check("Recupera el fichero grande que se borró, y deja el nuevo", "The big file that was deleted is back, and the new one stays",
              (toy.data / "video.mp4").is_file() and (toy.data / "nuevo.mp4").is_file())
        toy.add("Hecho en la versión de ayer")
        r = rb.change(photo, "toy", "undo")
        now = toy.ask()
        check("Se deshace, con lo de hoy intacto", "It is undone, with today's things intact", r["ok"] and now == today, [r, now])
        toy.stop()
        after = toy.everything()
        (toy.data / "video.mp4").unlink(missing_ok=True)
        after.pop("data/video.mp4", None)
        check("Y los cambios sin confirmar", "And the changes nobody committed", after == before, [k for k in after.keys() | before.keys() if after.get(k) != before.get(k)])
        toy.start()

        for step in ("preparing", "moving", "moving:1", "moving:2", "moving:4", "starting"):
            before = _still(toy)
            died = crash_at(toy, photo, step)
            fixed = rb.repair(photo)
            now = _still(toy)
            check(f"Cortado en «{step}», queda como estaba", f"Killed at “{step}”, it is left as it was",
                  died == 9 and fixed and fixed[0]["result"] == "as_it_was" and now == before, [died, fixed, [k for k in now if now[k] != before.get(k)]])

        good = toy.git("rev-parse", "HEAD")
        record = photo.app("toy") or {}
        toy.git("checkout", "-q", "-f", record["code"]["commit"])
        bad = toy.version("broken", extra="import a_module_that_is_not_there")
        toy.git("checkout", "-q", "-f", "main")
        rb.write_json_atomic(photo.folder("toy") / "app.json", {**record, "code": {**record["code"], "commit": bad}})
        before = _still(toy)
        r = rb.change(photo, "toy", "back")
        check("Si la de ayer no arranca, sigue la de hoy", "If yesterday's does not start, today's goes on",
              not r["ok"] and r.get("untouched") and "a_module_that_is_not_there" in r["error"] and _still(toy) == before and toy.git("rev-parse", "HEAD") == good, r)
        rb.write_json_atomic(photo.folder("toy") / "app.json", record)

        real = files.free_bytes
        files.free_bytes = lambda _p: 1 << 20
        try:
            before = _still(toy)
            r = rb.change(photo, "toy", "back")
            check("Sin sitio en el disco no toca nada", "Without room on the disk it touches nothing",
                  not r["ok"] and r.get("untouched") and _still(toy) == before, r)
        finally:
            files.free_bytes = real
        part = next(photo.folder("toy").glob("p1-0-db*.zip"))
        whole = part.read_bytes()
        part.write_bytes(whole[: len(whole) // 2])
        before = _still(toy)
        r = rb.change(photo, "toy", "back")
        check("Con la foto dañada tampoco", "Nor with a damaged photo", not r["ok"] and r.get("untouched") and _still(toy) == before, r)
        part.write_bytes(whole)

        if os.name == "nt":
            with open(toy.data / "settings.json", "rb"):
                r = rb.change(photo, "toy", "back")
            check("Con un fichero cogido por otro programa tampoco, y dice cuál", "Nor with a file held by another program, and it says which",
                  not r["ok"] and r.get("untouched") and "settings.json" in r["error"], r)
        r = rb.change(photo, "toy", "back", parts=("code",))
        check("Solo el programa, si no entiende los datos, no se queda", "The program alone does not stay if it cannot read the data", not r["ok"] and r.get("untouched"), r)
        toy.stop()
        gone = rb.delete(photo)
        check("La foto se borra entera", "The photo is deleted whole", gone["ok"] and not photo.root.exists(), gone)
    except Exception as exc:  # noqa: BLE001 - the report must say it
        import traceback
        check("La prueba ha llegado al final", "The test got to the end", False, traceback.format_exc()[-900:] or exc)
    finally:
        if toy is not None:
            try:
                toy.stop()
            except Exception:  # noqa: BLE001
                pass
        apps.STEADY_S = old_steady
        if old_pointer is None:
            os.environ.pop("HOARD_HOME", None)
        else:
            os.environ["HOARD_HOME"] = old_pointer
        time.sleep(0.5)
        files.remove_tree(base)
    failed = [name for name, ok, _d in results if not ok]
    say(rb.T(f"{len(results) - len(failed)} de {len(results)} bien.", f"{len(results) - len(failed)} of {len(results)} right."))
    return {"ok": not failed, "checks": len(results), "failed": failed, "error": "; ".join(failed), "error_es": "; ".join(failed)}


def _still(toy: Toy) -> dict[str, Any]:
    """Everything, with the app stopped for a moment so that its files stand still."""
    toy.stop()
    try:
        return toy.everything()
    finally:
        toy.start()

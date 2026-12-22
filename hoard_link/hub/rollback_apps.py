"""The apps half of a rollback (``rollback.py``): which apps there are and where each one keeps its things, the version of
its code, what was built and installed for it, and stopping and starting it, through the Hub or without it.

Standard library only (``psutil`` is used when it is there): it also runs on its own and on a Spark, when the Hub itself is
what has to go back.
"""

from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

from .. import net
from .._process import popen_hidden, run_hidden
from .registry import MANIFEST_NAME, App, expand_env, read_manifest, scan

WINDOWS = os.name == "nt"
#: Folders inside an app's data that are not its state: worker sandboxes and what moving between machines leaves behind.
LEAVE = {"hub": ["agora-console", "placement-trash", "host", "watchdog.json", "hub-closed.json"],
         "faustus": ["fastembed_cache", "desktop-profile", "desktop-profile-apps", "reach-browser", "runtime", "voice-comparison-test"]}
#: Files a build leaves inside the repository, which git ignores and an update replaces.
BUILT = re.compile(r"(^|/)(dist[^/]*|static(/studio|/assets|/index\.html)?|web|bin|\.build|fonts)$|\.exe$|runtime\.generated\.txt$")
NOT_BUILT = re.compile(r"(^|/)(node_modules|__pycache__|\.?venv[^/]*|\.[^/]*venv[^/]*|target|obj|data[^/]*|captures|backups|art|sdk|logs|"
                       r"worktrees|release|build|_[^/]*|\.cache|\.cargo-target|\.expo[^/]*|\.claude|\.agents)(/|$)")
BUILT_MAX = 300 << 20
STEADY_S = float(os.environ.get("HOARD_ROLLBACK_STEADY") or 3.0)


class CannotStop(Exception):
    pass


class CodeError(Exception):
    pass


# ------------------------------------------------------------------------------------------------------------------- the sheets

def sheet_of(app: App) -> dict[str, Any]:
    """What the rollback needs to know about an app, as plain JSON (it is also sent to the machine where the app runs)."""
    data = [app.data_dir]
    if app.id == "writer":                      # its manifest names the folder of the agents' copies; the projects are beside it
        data = [str(Path(app.token_file).parents[1])]
    elif not _inside(app.token_file, app.data_dir):
        data.append(os.path.dirname(app.token_file))
    launch = app.launch
    return {
        "id": app.id, "name": app.name, "folder": app.folder, "kind": app.kind, "url": app.url, "port": app.port,
        "health": app.health_url() if app.url else "", "service": app.expect_service, "auto_start": app.family.get("auto_start") is not False,
        "data": [{"path": os.path.abspath(p), "skip": LEAVE.get(app.id, [])} for p in dict.fromkeys(data) if p],
        "launch": {"executable": launch.executable, "argv": list(launch.argv), "cwd": launch.cwd, "env": dict(launch.env),
                   "ready": launch.readiness_url, "timeout": launch.readiness_timeout_s} if launch else None,
        "launchable": app.launchable, "modules": [],
    }


def _inside(path: str, folder: str) -> bool:
    try:
        return os.path.commonpath([os.path.normcase(os.path.abspath(path)), os.path.normcase(os.path.abspath(folder))]) == os.path.normcase(
            os.path.abspath(folder))
    except ValueError:
        return False


def hub_sheet(folder: str) -> Optional[dict[str, Any]]:
    app = read_manifest(os.path.join(folder, MANIFEST_NAME))
    if app is None:
        return None
    python = next((p for p in (os.path.join(folder, ".venv", *tail) for tail in (("Scripts", "pythonw.exe"), ("bin", "python")))
                   if os.path.isfile(p)), sys.executable)
    sheet = sheet_of(app)
    sheet.update(id="hub", name="Hoard Hub", kind="hub", data=[{"path": os.path.join(folder, "data"), "skip": LEAVE["hub"]}],
                 launch={"executable": python, "argv": ["-m", "hoard_link.hub", "--no-window"], "cwd": folder, "env": {},
                         "ready": app.health_url(), "timeout": 90.0}, launchable=True)
    return sheet


def faustus_sheet(folder: str, port: int = 7000) -> Optional[dict[str, Any]]:
    if not os.path.isfile(os.path.join(folder, "server_runtime.py")):
        return None
    python = next((p for p in (os.path.join(folder, env, *tail) for env in ("venv", ".venv")
                               for tail in (("Scripts", "python.exe"), ("bin", "python"))) if os.path.isfile(p)), sys.executable)
    url = f"http://127.0.0.1:{port}"
    return {"id": "faustus", "name": "Faustus", "folder": folder, "kind": "faustus", "url": url, "port": port, "health": url + "/",
            "service": None, "auto_start": True, "data": [{"path": os.path.join(folder, "data"), "skip": LEAVE["faustus"]}],
            "launch": {"executable": python, "argv": ["server_runtime.py", "start", "--port", str(port), "--owner", "web"], "cwd": folder,
                       "env": {}, "ready": url + "/", "timeout": 180.0}, "launchable": True, "modules": []}


def find(roots: Iterable[str], faustus: str = "") -> list[dict[str, Any]]:
    """The sheets of every app under ``roots`` (the folders that hold the repositories), the Hub and Faustus. An app that
    lives inside another goes and comes back with it: it is named in ``modules``."""
    roots = [os.path.abspath(r) for r in roots]
    out: dict[str, dict[str, Any]] = {}
    guests: list[tuple[str, str, str]] = []
    for app in scan(roots, exclude_ids=("hoardhub",)):
        family = app.family if isinstance(app.family, dict) else {}
        absorbed = family.get("absorbed_by") if isinstance(family.get("absorbed_by"), dict) else {}
        if absorbed.get("id") and absorbed.get("standalone", family.get("standalone")) is not True:
            guests.append((str(absorbed["id"]), app.id, app.name))
        else:
            out[app.id] = sheet_of(app)
    for host, guest, name in guests:
        if host in out:
            out[host]["modules"].append({"id": guest, "name": name})
    for root in roots:
        for folder in [root, *(os.path.join(root, n) for n in (sorted(os.listdir(root)) if os.path.isdir(root) else ()))]:
            if os.path.isfile(os.path.join(folder, "hoard_link", "hub", "core.py")) and "hub" not in out:
                sheet = hub_sheet(folder)
                if sheet:
                    out["hub"] = sheet
    if faustus and (sheet := faustus_sheet(faustus)):
        out["faustus"] = sheet
    return list(out.values())


def fresh(sheet: dict[str, Any]) -> dict[str, Any]:
    """The sheet with the way to start and to ask the app that its manifest says now: it changes with the version."""
    if sheet.get("unit"):
        return sheet
    folder = sheet["folder"]
    new = (hub_sheet(folder) if sheet["id"] == "hub" else faustus_sheet(folder, sheet["port"]) if sheet["id"] == "faustus" else None)
    if new is None and sheet["id"] not in ("hub", "faustus"):
        app = read_manifest(os.path.join(folder, MANIFEST_NAME))
        new = sheet_of(app) if app is not None else None
    if new is None:
        return sheet
    keep = {k: sheet[k] for k in ("data", "modules", "id", "name") if k in sheet}
    if sheet.get("launch") and sheet.get("fixed"):              # started in another way than its manifest says (a test, an override)
        keep.update({k: sheet[k] for k in ("launch", "health", "url", "port", "service", "launchable")})
    return {**new, **keep}


# --------------------------------------------------------------------------------------------------------------------- the code

def git(folder: str, *args: str, ok: tuple[int, ...] = (0,), timeout: float = 180.0) -> str:
    env = {**os.environ, "GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"}
    done = run_hidden(["git", "-c", "core.quotepath=false", "-c", "core.longpaths=true", "-c", f"core.hooksPath={os.devnull}",
                       "-c", "advice.detachedHead=false", *args], cwd=folder, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                      timeout=timeout)
    out = done.stdout.decode("utf-8", "replace")
    if done.returncode not in ok:
        raise CodeError(f"git {args[0]}: " + (done.stderr.decode("utf-8", "replace").strip() or out.strip())[-400:])
    return out if done.returncode == 0 else ""


def is_repo(folder: str) -> bool:
    return os.path.exists(os.path.join(folder, ".git"))


def code_now(folder: str) -> dict[str, Any]:
    branch = git(folder, "symbolic-ref", "-q", "--short", "HEAD", ok=(0, 1)).strip()
    return {"commit": git(folder, "rev-parse", "HEAD").strip(), "branch": branch or None}


def head_of(folder: str) -> Optional[dict[str, Any]]:
    """:func:`code_now` read from git's own files, without starting a program: for whoever asks about forty apps at once."""
    base = Path(folder) / ".git"
    try:
        if base.is_file():                                      # a worktree
            base = (Path(folder) / base.read_text(encoding="utf-8").split(":", 1)[1].strip()).resolve()
        head = (base / "HEAD").read_text(encoding="utf-8").strip()
        if not head.startswith("ref:"):
            return {"commit": head, "branch": None}
        ref = head[4:].strip()
        common = base / "commondir"
        roots = [base, *([(base / common.read_text(encoding="utf-8").strip()).resolve()] if common.is_file() else [])]
        for root in roots:
            if (root / ref).is_file():
                return {"commit": (root / ref).read_text(encoding="utf-8").strip(), "branch": ref.removeprefix("refs/heads/")}
        for root in roots:
            if (root / "packed-refs").is_file():
                for line in (root / "packed-refs").read_text(encoding="utf-8").splitlines():
                    if line.endswith(" " + ref):
                        return {"commit": line.split()[0], "branch": ref.removeprefix("refs/heads/")}
    except (OSError, IndexError, UnicodeError):
        pass
    return None


def version_of(sheet: dict[str, Any]) -> Optional[str]:
    """The commit of the code an app has in its folder now; what was sent to a Spark says it in a file."""
    if is_repo(sheet["folder"]):
        return (head_of(sheet["folder"]) or {}).get("commit")
    return revision(sheet["folder"]) or None


def revision(folder: str) -> str:
    try:
        return (Path(folder) / ".placement-revision").read_text(encoding="utf-8").split("|")[0].strip()
    except OSError:
        return ""


_TREES: dict[tuple[str, str], str] = {}


def same_code(folder: str, one: str, other: str) -> bool:
    """Whether two commits have the same files: undoing a commit makes a new one, and the version is the old one."""
    if one == other:
        return True
    if not is_repo(folder):
        return False
    try:
        for commit in (one, other):
            if (folder, commit) not in _TREES:
                _TREES[(folder, commit)] = git(folder, "rev-parse", f"{commit}^{{tree}}").strip()
        return _TREES[(folder, one)] == _TREES[(folder, other)]
    except (CodeError, OSError, subprocess.SubprocessError):
        return False


def commit_before(folder: str, cut: str) -> dict[str, Any]:
    """The commit this folder was at at ``cut`` ("2026-12-21 22:30"): what its reflog says, or else the last one with an
    earlier date. Without ``cut``, the present one."""
    now = code_now(folder)
    commit = now["commit"]
    if cut:
        seen = git(folder, "rev-parse", "-q", "--verify", f"{now['branch'] or 'HEAD'}@{{{cut}}}", ok=(0, 1, 128)).strip()
        dated = git(folder, "rev-list", "-1", f"--before={cut}", "--first-parent", "HEAD").strip()
        # A reflog that begins after the cut answers with its first entry; that one is not from before.
        if seen and int(git(folder, "log", "-1", "--format=%ct", seen).strip()) <= time.mktime(time.strptime(cut[:16], "%Y-%m-%d %H:%M")):
            commit = seen
        elif dated:
            commit = dated
    line = git(folder, "log", "-1", "--format=%ct%x09%s", commit).strip().split("\t", 1)
    return {"commit": commit, "branch": now["branch"], "at": int(line[0]), "subject": line[1] if len(line) > 1 else "",
            "since": int(git(folder, "rev-list", "--count", f"{commit}..HEAD").strip() or 0)}


def _unlock(folder: str) -> None:
    """A git that was cut leaves its lock behind. It is removed only when it is old and nobody can be using it."""
    lock = Path(git(folder, "rev-parse", "--absolute-git-dir").strip()) / "index.lock"
    for _ in range(40):
        if not lock.exists():
            return
        try:
            if time.time() - lock.stat().st_mtime > 120:
                lock.unlink()
                return
        except OSError:
            pass
        time.sleep(0.5)
    raise CodeError("git: index.lock")


def _index(folder: str, *args: str, patience: float = 20.0) -> str:
    """A git command that writes the index. Another git may have it for a moment (an editor, the app looking at its version);
    ``stash`` does not even say so."""
    deadline = time.monotonic() + patience
    while True:
        _unlock(folder)
        try:
            return git(folder, *args, timeout=600)
        except CodeError as exc:
            said = str(exc).split(": ", 1)[-1].strip()
            if said and "index.lock" not in said or time.monotonic() > deadline:
                raise
        time.sleep(0.4)


def put_edits_aside(folder: str, name: str) -> Optional[str]:
    """Changes of tracked files that nobody committed, kept under ``refs/rollback/<name>``; None when there are none."""
    commit = _index(folder, "stash", "create", name).strip()
    if commit:
        git(folder, "update-ref", f"refs/rollback/{name}", commit)
    return commit or None


def in_the_way(folder: str, commit: str) -> list[str]:
    """Files git does not know here that ``commit`` has: checking it out would write over them."""
    loose = set(git(folder, "ls-files", "--others", "--exclude-standard", "-z").split("\0")) - {""}
    loose |= {p for p in git(folder, "ls-files", "--others", "--ignored", "--exclude-standard", "--directory", "-z").split("\0")
              if p and not p.endswith("/")}
    if not loose:
        return []
    return sorted(loose & set(git(folder, "ls-tree", "-r", "--name-only", "-z", commit).split("\0")))


def checkout(folder: str, code: dict[str, Any], label: str = "") -> None:
    """Have the files of ``code`` in the folder. A ``branch`` is checked out as it is now; otherwise ``commit`` goes on a
    branch called ``label``, so that whoever looks at the repository sees what it is."""
    if code.get("branch"):
        _index(folder, "checkout", "-q", "-f", code["branch"], "--")
    elif label:
        name, n = label, 1
        while (tip := git(folder, "rev-parse", "-q", "--verify", f"refs/heads/{name}", ok=(0, 1)).strip()) and tip != code["commit"]:
            n += 1
            name = f"{label}-{n}"
        _index(folder, "checkout", "-q", "-f", "-B", name, code["commit"])
    else:
        _index(folder, "checkout", "-q", "-f", "--detach", code["commit"])
    if code.get("edits"):
        _index(folder, "stash", "apply", "-q", code["edits"])


def forget_label(folder: str, label: str) -> None:
    """Remove the branches made by :func:`checkout` that nobody committed to."""
    for line in git(folder, "for-each-ref", "--format=%(refname:short) %(objectname)", f"refs/heads/{label}*").splitlines():
        name, commit = line.split()
        if re.fullmatch(re.escape(label) + r"(-\d+)?", name) and git(folder, "branch", "--contains", commit, "--format=%(refname:short)").split() != [name]:
            git(folder, "branch", "-q", "-D", name, ok=(0, 1))


def built_paths(folder: str) -> list[str]:
    """The ignored files and folders that look like the output of a build."""
    names = git(folder, "ls-files", "--others", "--ignored", "--exclude-standard", "--directory", "--no-empty-directory", "-z").split("\0")
    return sorted(rel for rel in (n.rstrip("/") for n in names) if rel and BUILT.search(rel) and not NOT_BUILT.search(rel))


# ------------------------------------------------------------------------------------------------------------- what is installed

def _pythons(folder: str) -> dict[str, tuple[Path, Path]]:
    """``{environment: (its interpreter, its packages)}``."""
    out: dict[str, tuple[Path, Path]] = {}
    for name in sorted(os.listdir(folder)) if os.path.isdir(folder) else ():
        env = Path(folder) / name
        if "venv" not in name or not (env / "pyvenv.cfg").is_file():
            continue
        exe = next((p for p in (env / "Scripts" / "python.exe", env / "bin" / "python") if p.exists()), None)
        packages = next(iter([p for p in (env / "Lib" / "site-packages", *env.glob("lib/python3*/site-packages")) if p.is_dir()]), None)
        if exe is not None and packages is not None:
            out[name] = (exe, packages)
    return out


def installed(folder: str) -> dict[str, dict[str, str]]:
    """``{environment or node_modules: {package: version}}``, read from the names of its folders."""
    out: dict[str, dict[str, str]] = {}
    for name, (_exe, packages) in _pythons(folder).items():
        found = {}
        for item in packages.iterdir():
            match = re.fullmatch(r"(.+?)-([^-]+)\.dist-info", item.name)
            if match:
                found[re.sub(r"[-_.]+", "-", match[1]).lower()] = match[2]
        out[name] = found
    base = Path(folder)
    for lock in (base / "node_modules" / ".package-lock.json", *base.glob("*/node_modules/.package-lock.json"),
                 *base.glob("apps/*/node_modules/.package-lock.json")):
        try:
            packages = json.loads(lock.read_text(encoding="utf-8")).get("packages") or {}
        except (OSError, ValueError):
            continue
        out[lock.parent.relative_to(base).as_posix()] = {k: str(v.get("version")) for k, v in packages.items() if v.get("version")}
    return out


def missing(want: dict[str, dict[str, str]], have: dict[str, dict[str, str]]) -> dict[str, dict[str, str]]:
    """What ``want`` had that is not there at that version. A package that was added is in nobody's way."""
    out = {}
    for env, packages in want.items():
        gone = {name: version for name, version in packages.items() if (have.get(env) or {}).get(name) != version}
        if gone and env in have:
            out[env] = gone
    return out


def install(folder: str, wanted: dict[str, dict[str, str]], log: str) -> list[str]:
    """Put those versions back. Returns what could not be done, by environment."""
    problems = []
    pythons = _pythons(folder)
    for env, packages in wanted.items():
        if env in pythons:
            exe = str(pythons[env][0])
            specs = [f"{name}=={version}" for name, version in sorted(packages.items())]
            tries = [[exe, "-m", "pip", "install", "-q", "--no-deps", "--no-input", "--disable-pip-version-check", *specs],
                     ["uv", "pip", "install", "-q", "--no-deps", "-p", exe, *specs]]
        else:
            root = os.path.dirname(os.path.join(folder, *env.split("/")))
            npm = "npm.cmd" if WINDOWS else "npm"
            tries = [[npm, "install", "--no-save", "--no-audit", "--no-fund", "--prefer-offline", "--prefix", root,
                      *(f"{name.rsplit('node_modules/', 1)[-1]}@{version}" for name, version in packages.items()
                        if name.count("node_modules/") == 1)]]
        said = ""
        for argv in tries:
            try:
                done = run_hidden(argv, cwd=folder, stdin=subprocess.DEVNULL, capture_output=True, timeout=900)
            except (OSError, subprocess.SubprocessError) as exc:
                said = said or str(exc)
                continue
            with open(log, "ab") as fh:
                fh.write(done.stdout + done.stderr)
            if done.returncode == 0:
                said = ""
                break
            said = (done.stderr or done.stdout).decode("utf-8", "replace").strip()[-300:]
        if said:
            problems.append(f"{env}: {said}")
    return problems


# --------------------------------------------------------------------------------------------------------- stopping and starting

def _psutil() -> Any:
    try:
        import psutil  # type: ignore
        return psutil
    except Exception:  # noqa: BLE001
        return None


def answers(sheet: dict[str, Any], timeout: float = 4.0) -> bool:
    """Whether the app itself answers at its address (not any other program on its port)."""
    url = sheet.get("health")
    if not url:
        return False
    if sheet.get("service"):
        body = net.fetch_health(url, timeout=timeout)
        said = next((body[k] for k in ("service", "app", "name") if isinstance(body.get(k), str)), None) if body else None
        return isinstance(said, str) and said.lower() == sheet["service"].lower()
    try:
        with net._OPENER.open(url, timeout=timeout) as resp:
            return resp.status < 500
    except urllib.error.HTTPError as exc:
        return exc.code < 500
    except (OSError, ValueError):
        return False


def listening(port: Optional[int]) -> bool:
    return bool(port) and not net.can_listen(int(port))


def tail(path: str, lines: int = 25) -> list[str]:
    try:
        with open(path, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            fh.seek(max(0, fh.tell() - 32768))
            text = fh.read().decode("utf-8", "replace")
    except OSError:
        return []
    return [line.rstrip()[:300] for line in text.splitlines() if line.strip()][-lines:]


class Direct:
    """The app on this machine, without the Hub."""

    def __init__(self, logs: str = ""):
        self.logs = logs
        self.child: Optional[subprocess.Popen] = None

    # ---- asking
    def up(self, sheet: dict[str, Any]) -> bool:
        return answers(sheet) or bool(self._owners(sheet))

    def _owners(self, sheet: dict[str, Any]) -> list[int]:
        """The processes on the app's port that are the app: they answer as it, or run from its folder."""
        port = sheet.get("port")
        if not port:
            return []
        pids: list[int] = []
        ps = _psutil()
        if ps is not None:
            try:
                pids = sorted({c.pid for c in ps.net_connections(kind="tcp") if c.status == ps.CONN_LISTEN and c.laddr
                               and c.laddr.port == port and c.pid})
            except Exception:  # noqa: BLE001 - not allowed here: ask the system's own tool
                pids = []
        if not pids:
            pids = _pids_on(port)
        mine = answers(sheet)
        folder = os.path.normcase(os.path.abspath(sheet["folder"]))
        return [pid for pid in pids if pid != os.getpid() and (mine or _runs_from(pid, folder))]

    # ---- stopping
    def hold(self, sheet: dict[str, Any], root: str) -> None:
        """A change begins. If this machine goes off in the middle, whatever opens the app next must put it right first; the
        Hub does it for its apps and for itself (:func:`rollback.mend`)."""

    def stop(self, sheet: dict[str, Any], patience: float = 25.0) -> None:
        if sheet["id"] == "hub":
            self._hold_the_hub(sheet, True)
            self._close_the_hub(sheet)
        if sheet["id"] == "faustus" and not sheet.get("fixed"):
            self._runtime(sheet, "stop")
        elif self.child is not None and self.child.poll() is None:
            _end(self.child.pid)
            self.child.wait(10)
        for pid in self._owners(sheet):
            _end(pid, alone=sheet["id"] == "hub")               # what the Hub opened is not the Hub: it stays
        deadline = time.monotonic() + patience
        while listening(sheet.get("port")):
            if time.monotonic() > deadline:
                raise CannotStop(f"{sheet['name']}: {sheet.get('port')}")
            time.sleep(0.3)
        self.child = None

    def _hold_the_hub(self, sheet: dict[str, Any], hold: bool) -> None:
        """While the Hub changes version nothing starts it: neither its watchdog nor the process that hosts apps for it."""
        mark = os.path.join(sheet["data"][0]["path"], "hub-closed.json")
        if not hold:
            try:
                os.unlink(mark)
            except OSError:
                pass
            return
        os.makedirs(os.path.dirname(mark), exist_ok=True)
        with open(mark, "w", encoding="utf-8") as fh:
            json.dump({"ts": time.time(), "why": "rollback"}, fh)
        front = f"http://127.0.0.1:{int(sheet['port']) + 1}"
        if (net.fetch_health(front + "/api/health", timeout=2.0) or {}).get("service") == "hoard-app-host":
            try:
                post(front + "/quit", {}, timeout=60)
            except OSError:
                pass

    def _close_the_hub(self, sheet: dict[str, Any], patience: float = 30.0) -> None:
        """Ask it to end by itself, as its own menu does. One that cannot answer is ended afterwards."""
        try:
            token = Path(sheet["data"][0]["path"], "mcp-token").read_text(encoding="utf-8").strip()
            said = post(sheet["url"] + "/api/hub-lifecycle", {"action": "stop", "force": True}, timeout=10, token=token)
        except (OSError, UnicodeError):
            return
        deadline = time.monotonic() + (patience if said.get("ok") else 0)
        while listening(sheet.get("port")) and time.monotonic() < deadline:
            time.sleep(0.3)

    def _runtime(self, sheet: dict[str, Any], action: str) -> dict[str, Any]:
        launch = sheet["launch"]
        argv = [launch["executable"], "server_runtime.py", action]
        if action == "start":
            argv += ["--port", str(sheet["port"]), "--owner", "web"]
        try:
            done = run_hidden(argv, cwd=sheet["folder"], stdin=subprocess.DEVNULL, capture_output=True, timeout=300)
            raw = json.loads(done.stdout.decode("utf-8", "replace").strip().splitlines()[-1])
            return raw if isinstance(raw, dict) else {}
        except (OSError, subprocess.SubprocessError, ValueError, IndexError) as exc:
            return {"ok": False, "error": str(exc)}

    # ---- starting
    def start(self, sheet: dict[str, Any], say: Callable[[str], None] = lambda _t: None) -> dict[str, Any]:
        """Start the app and see that it answers and keeps answering: ``{ok, error?, log?: last lines}``."""
        if answers(sheet):
            return {"ok": True, "already": True}
        launch = sheet.get("launch")
        if not launch:
            return {"ok": False, "error": "no launch command"}
        if listening(sheet.get("port")):
            return {"ok": False, "error": f"port {sheet['port']} is taken by another program"}
        if sheet["id"] == "faustus" and not sheet.get("fixed"):
            said = self._runtime(sheet, "start")
            return self._settle(sheet, None, launch["timeout"], "") if said.get("ok") else {"ok": False, "error": str(said.get("error"))}
        log = os.path.join(self.logs or launch["cwd"], f"{sheet['id']}-start.log")
        os.makedirs(os.path.dirname(log), exist_ok=True)
        env = {**os.environ, "PYTHONUNBUFFERED": "1"}
        for key, value in (launch.get("env") or {}).items():
            env.pop(key, None) if value is None else env.__setitem__(key, str(value))
        flags = (0x00000200 | 0x01000000) if WINDOWS else 0          # its own group, and out of the job of whoever asks
        try:
            with open(log, "wb") as out:
                options: dict[str, Any] = dict(cwd=launch["cwd"], env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                                               close_fds=True)
                command = [launch["executable"], *launch["argv"]]
                if WINDOWS:
                    try:
                        self.child = popen_hidden(command, creationflags=flags, **options)
                    except OSError as exc:
                        if getattr(exc, "winerror", None) != 5:
                            raise
                        self.child = popen_hidden(command, creationflags=0x00000200, **options)
                else:
                    self.child = popen_hidden(command, start_new_session=True, **options)
        except OSError as exc:
            return {"ok": False, "error": str(exc)}
        return self._settle(sheet, self.child, launch["timeout"], log)

    def release(self, sheet: dict[str, Any]) -> None:
        """The change is over, however it went: the Hub's watchdog may look after it again."""
        if sheet["id"] == "hub":
            self._hold_the_hub(sheet, False)

    def _gave_up(self, sheet: dict[str, Any], child: Optional[subprocess.Popen]) -> str:
        """Why there is no use in waiting for it any longer."""
        if child is not None and child.poll() is not None and sheet.get("kind") != "window-app":
            return f"it ended with code {child.returncode}"
        return ""

    def _settle(self, sheet: dict[str, Any], child: Optional[subprocess.Popen], timeout: float, log: str) -> dict[str, Any]:
        deadline = time.monotonic() + max(30.0, float(timeout or 0) * 2)
        since = None
        while time.monotonic() < deadline:
            if answers(sheet):
                since = since or time.monotonic()
                if time.monotonic() - since >= STEADY_S:
                    return {"ok": True, "pid": child.pid if child else None}
            else:
                since = None
                over = self._gave_up(sheet, child)
                if over:
                    return {"ok": False, "error": over, "log": tail(log)}
            time.sleep(0.4)
        return {"ok": False, "error": "it did not answer in time", "log": tail(log)}


class ThroughHub(Direct):
    """The same, asking the Hub, so that it knows the stop is on purpose and does not start the app half way."""

    def __init__(self, url: str, token: str, logs: str = ""):
        super().__init__(logs)
        self.url, self.token = url.rstrip("/"), token

    def _ask(self, path: str, body: Optional[dict[str, Any]] = None, timeout: float = 60.0) -> Optional[dict[str, Any]]:
        try:
            return post(self.url + path, body, timeout=timeout, token=self.token)
        except OSError:
            return None

    def there(self) -> bool:
        return (net.fetch_health(self.url + "/api/health", timeout=4.0) or {}).get("service") == "hoard-hub"

    def hosted(self, sheet: dict[str, Any]) -> bool:
        seen = self._ask("/api/app-host") or {}
        return bool(seen.get("enabled")) and any(a.get("id") == sheet["id"] and a.get("hosted") for a in seen.get("apps") or [])

    def set_hosted(self, sheet: dict[str, Any], hosted: bool) -> None:
        self._ask("/api/app-host", {"app": sheet["id"], "hosted": hosted}, timeout=90.0)

    def stop(self, sheet: dict[str, Any], patience: float = 25.0) -> None:
        if self.there():
            said = self._ask(f"/api/apps/{sheet['id']}/stop", {}, timeout=90.0)
            if said is not None and not said.get("ok") and "refusing" in str(said.get("error")):
                raise CannotStop(str(said["error"]))
        super().stop(sheet, patience)

    def start(self, sheet: dict[str, Any], say: Callable[[str], None] = lambda _t: None) -> dict[str, Any]:
        for _ in range(20):
            if self.there():
                break
            time.sleep(1.0)
        else:
            return super().start(sheet, say)                    # the Hub is not there: the app must not wait for it
        self._ask("/api/apps/rescan", {}, timeout=60.0)
        said = self._ask(f"/api/apps/{sheet['id']}/start", {"wait": True}, timeout=max(90.0, float((sheet.get("launch") or {}).get("timeout") or 0) * 3))
        if said is None:
            return super().start(sheet, say)
        if not said.get("ok"):
            return {"ok": False, "error": str(said.get("error") or said.get("detail") or "it did not start"),
                    "log": [str(line) for line in said.get("log_tail") or []][-25:]}
        result = self._settle(sheet, None, 15.0, "")
        if not result["ok"] and not result.get("log"):
            result["log"] = [str(line) for line in said.get("log_tail") or []][-25:]
        return result


class Unit(Direct):
    """The app as a service of the person on a Spark."""

    def _ctl(self, *args: str, timeout: float = 90.0) -> str:
        done = run_hidden(["systemctl", "--user", *args], stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout)
        return (done.stdout + done.stderr).decode("utf-8", "replace").strip()

    def _guard(self, sheet: dict[str, Any]) -> Path:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
        return Path(base) / "systemd" / "user" / (sheet["unit"] + ".d") / "hoard-rollback.conf"

    def hold(self, sheet: dict[str, Any], root: str) -> None:
        guard = self._guard(sheet)
        guard.parent.mkdir(parents=True, exist_ok=True)
        guard.write_text(f"[Service]\nTimeoutStartSec=900\nExecStartPre=-{sys.executable} {root}/run.py mend {sheet['id']}\n", encoding="utf-8")
        self._ctl("daemon-reload")

    def release(self, sheet: dict[str, Any]) -> None:
        guard = self._guard(sheet)
        if guard.is_file():
            guard.unlink()
            try:
                guard.parent.rmdir()
            except OSError:
                pass                                            # the unit had others
            self._ctl("daemon-reload")

    def _gave_up(self, sheet: dict[str, Any], child: Optional[subprocess.Popen]) -> str:
        fell = self._ctl("show", "-p", "NRestarts", "--value", sheet["unit"]).splitlines()
        return f"it fell {fell[-1]} times in a row" if fell and fell[-1].isdigit() and int(fell[-1]) >= 3 else ""

    def up(self, sheet: dict[str, Any]) -> bool:
        return self._ctl("is-active", sheet["unit"]) in ("active", "activating", "reloading")

    def stop(self, sheet: dict[str, Any], patience: float = 60.0) -> None:
        self._ctl("stop", sheet["unit"])
        deadline = time.monotonic() + patience
        while self.up(sheet) or listening(sheet.get("port")):
            if time.monotonic() > deadline:
                raise CannotStop(sheet["unit"])
            time.sleep(0.5)

    def start(self, sheet: dict[str, Any], say: Callable[[str], None] = lambda _t: None) -> dict[str, Any]:
        self._ctl("reset-failed", sheet["unit"])
        since = time.strftime("%Y-%m-%d %H:%M:%S")
        said = self._ctl("start", sheet["unit"])
        if said and not self.up(sheet):
            return {"ok": False, "error": said[-300:]}
        result = self._settle(sheet, None, float((sheet.get("launch") or {}).get("timeout") or 60.0), "")
        if not result["ok"]:
            done = run_hidden(["journalctl", "--user", "-u", sheet["unit"], "--since", since, "-n", "25", "--no-pager", "-o", "cat"],
                              stdin=subprocess.DEVNULL, capture_output=True, timeout=30)
            result["log"] = done.stdout.decode("utf-8", "replace").splitlines()[-25:]
        return result


class Still(Direct):
    """For whoever is about to open the app: nothing is stopped or started."""

    def up(self, sheet: dict[str, Any]) -> bool:
        return False

    def stop(self, sheet: dict[str, Any], patience: float = 0.0) -> None:
        pass

    def start(self, sheet: dict[str, Any], say: Callable[[str], None] = lambda _t: None) -> dict[str, Any]:
        return {"ok": True, "left": True}

    def release(self, sheet: dict[str, Any]) -> None:
        pass


def post(url: str, body: Optional[dict[str, Any]], *, timeout: float = 60.0, token: str = "") -> dict[str, Any]:
    """A JSON request to a program of this machine; an error answer is returned as any other. ``OSError`` without an answer."""
    headers = {"Content-Type": "application/json", "User-Agent": "hoard-rollback"}
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(url, data=None if body is None else json.dumps(body).encode(), headers=headers,
                                 method="GET" if body is None else "POST")
    try:
        with net._OPENER.open(req, timeout=timeout) as resp:
            raw = resp.read()
    except urllib.error.HTTPError as exc:
        raw = exc.read()
    try:
        answer = json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        answer = {}
    return answer if isinstance(answer, dict) else {}


def _pids_on(port: int) -> list[int]:
    argv = ["netstat", "-ano", "-p", "tcp"] if WINDOWS else ["ss", "-ltnp"]
    try:
        text = run_hidden(argv, stdin=subprocess.DEVNULL, capture_output=True, timeout=20).stdout.decode("utf-8", "replace")
    except (OSError, subprocess.SubprocessError):
        return []
    found = set()
    for line in text.splitlines():
        parts = line.split()
        if WINDOWS and len(parts) >= 5 and parts[0].upper() == "TCP" and parts[1].endswith(f":{port}") and parts[4].isdigit() \
                and parts[2].endswith(":0"):
            found.add(int(parts[4]))
        elif not WINDOWS and len(parts) > 3 and parts[3].endswith(f":{port}"):
            found.update(int(p) for p in re.findall(r"pid=(\d+)", line))
    return sorted(found)


def _runs_from(pid: int, folder: str) -> bool:
    ps = _psutil()
    texts: list[str] = []
    if ps is not None:
        for read in (lambda p: p.cwd(), lambda p: p.exe(), lambda p: " ".join(p.cmdline())):
            try:
                texts.append(read(ps.Process(pid)))
            except Exception:  # noqa: BLE001
                pass
    elif not WINDOWS:
        for name in ("cwd", "exe"):
            try:
                texts.append(os.readlink(f"/proc/{pid}/{name}"))
            except OSError:
                pass
        try:
            texts.append(Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode("utf-8", "replace"))
        except OSError:
            pass
    return any(folder in os.path.normcase(t) for t in texts if t)


def _above(process: Any) -> list[int]:
    """Who opened ``process``, and who opened them. On Windows the Python of an environment is two processes, and the second ends
    with the first."""
    found: list[int] = []
    try:
        while (process := process.parent()) is not None and process.pid not in found:
            found.append(process.pid)
    except Exception:  # noqa: BLE001 - gone, or not ours to read
        pass
    return found


def _end(pid: int, alone: bool = False) -> None:
    """End a process and what it started (not with ``alone``), giving it a moment to close. Whoever asks is never among them,
    although the one to end had opened it."""
    ps = _psutil()
    if ps is not None:
        try:
            root = ps.Process(pid)
            me = ps.Process()
            mine = {me.pid, *(c.pid for c in me.children(recursive=True)), *(p for p in _above(me) if p != pid)}
            family = [root, *(() if alone else (c for c in root.children(recursive=True) if c.pid not in mine))]
        except Exception:  # noqa: BLE001 - already gone
            return
        def alive() -> list[Any]:
            left = []
            for p in family:
                try:
                    if p.is_running() and p.status() != getattr(ps, "STATUS_ZOMBIE", "zombie"):     # ended, and nobody has read how
                        left.append(p)
                except Exception:  # noqa: BLE001 - it is gone, or it is not ours to ask
                    pass
            return left

        for how, patience in (("terminate", 8.0), ("kill", 5.0)):
            for p in alive():
                try:
                    getattr(p, how)()
                except Exception:  # noqa: BLE001
                    pass
            deadline = time.monotonic() + patience
            while alive() and time.monotonic() < deadline:
                time.sleep(0.05)
        return
    if WINDOWS:
        run_hidden(["taskkill", "/PID", str(pid), *([] if alone else ["/T"]), "/F"], stdin=subprocess.DEVNULL, capture_output=True, timeout=30)
        return
    for sig, wait in ((signal.SIGTERM, 8.0), (signal.SIGKILL, 3.0)):
        try:
            os.killpg(pid, sig) if os.getpgid(pid) == pid and not alone else os.kill(pid, sig)
        except (ProcessLookupError, PermissionError):
            return
        deadline = time.monotonic() + wait
        while time.monotonic() < deadline:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return
            time.sleep(0.1)


def process_mark(pid: Optional[int] = None) -> list[Any]:
    """Who is doing something, so that another process can tell whether it is still doing it: ``[pid, start time]``."""
    pid = pid or os.getpid()
    ps = _psutil()
    if ps is not None:
        try:
            return [pid, round(ps.Process(pid).create_time(), 1)]
        except Exception:  # noqa: BLE001
            return [pid, None]
    try:
        return [pid, Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[19]]
    except (OSError, IndexError):
        return [pid, None]


def still_at_it(mark: Any) -> bool:
    if not isinstance(mark, list) or not mark or not isinstance(mark[0], int):
        return False
    ps = _psutil()
    if ps is not None:
        try:
            p = ps.Process(mark[0])
            return p.status() != getattr(ps, "STATUS_ZOMBIE", "zombie") and (mark[1] is None or abs(p.create_time() - float(mark[1])) < 1.5)
        except Exception:  # noqa: BLE001
            return False
    if WINDOWS:
        out = run_hidden(["tasklist", "/FI", f"PID eq {mark[0]}", "/NH"], stdin=subprocess.DEVNULL, capture_output=True, timeout=20).stdout
        return str(mark[0]).encode() in out
    return process_mark(mark[0])[1] == mark[1] and os.path.exists(f"/proc/{mark[0]}")


def expand(path: str) -> str:
    return os.path.abspath(os.path.expanduser(expand_env(path)))

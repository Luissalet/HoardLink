"""What each app takes on a trip: its data, its packages for the Spark, how it starts there, and what stays behind and why.

Nearly everything comes from what the app already says of itself (``launch_hint``, ``isolated_instance``, its requirements).
``KNOWN`` adds what no manifest says: folders that are not worth carrying, data an app keeps outside its own folder and
what stops working away from the PC. An app can say it itself with ``x-family.travel``::

    "travel": {"ok": false, "why": {"es": "…", "en": "…"}}
    "travel": {"left": ["cache"], "loses": [{"es": "…", "en": "…"}], "folders": [{"name": "media", "path": "%USERPROFILE%/Downloads/X", "env": "X_MEDIA_DIR"}]}
    "travel": {"ok": true, "extras": ["processor"], "env": {"X_ENGINE": "cpu", "X_MODELS": "{data}/models"}, "after": [["venv/bin/python", "-m", "x.models"]]}
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import subprocess
import tarfile
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Any, Iterable, Optional

from .._process import run_hidden
from . import travel_carry as carry
from .registry import App, expand_env
from .travel_state import FOLDER

Text = dict[str, str]


def _t(es: str, en: str) -> Text:
    return {"es": es, "en": en}


DEVICE = _t("Necesita aparatos conectados al PC.", "It needs devices connected to the PC.")
GPU = _t("Trabaja con las gráficas del PC.", "It works with the PC's graphics cards.")
WINDOWS = _t("Su programa es solo de Windows.", "Its program only runs on Windows.")
#: Folders that never pay their way: they are made again, or belong to one machine.
#: No «*.log» here: that is also how a LevelDB store calls the file that holds what was written last.
LEFT = ["logs", "backups", "legacy-material", "*/legacy-material", "cache", "*/cache", "*.bak", "*.bak-*", "app-url", "url", "scheduler.json.lock"]
#: The Hub's own data that belongs to one machine, or is only of use where the agents work.
HUB_LEFT = [FOLDER, "profiles", "logs", "backups", "placement-trash", "host", "agora-console", "integration", "executors", "isolated-apps",
            "hub.json*", "agora.backup*", "agora.db.bak*", "*.bak", "*.bak-*", "url", "app-host.json", "app-ports.json", "running-apps.json",
            "app-restore-last.json", "browser-lanes.json", "leases.json", "resource-claims.json", "watchdog.json", "fleet.json*", "commands.json",
            "manual-stops.json", "link-check-history.json", "suite-baseline.json", "repos.json", "agent_watch.json", "hub-ui-launch-token",
            "keep-alive.json", "instance-tokens.json", "placement-default.json", "windows"]
HUB_ORDERS = "order_pieces"            # finished pieces of the orders: large, carried only when asked

KNOWN: dict[str, dict[str, Any]] = {
    "kafka": {"suggested": True, "alone": True, "loses": [_t("Leer documentos nuevos con la gráfica: los lee el procesador, más despacio.",
                                                           "Reading new documents with the graphics card: the processor does it, slower.")]},
    "cookhoard": {"suggested": True, "left": ["repo-runtime-old"]},
    "links": {"suggested": True, "left": ["sentidos/hf", "sentidos/decoded", "sessions"],
              "folders": [{"name": "media", "path": "%USERPROFILE%/Downloads/Links Hoard", "env": "LINKS_MEDIA_DIR"}],
              "loses": [_t("Bajar vídeos de sitios que piden tu sesión del navegador, y escuchar los vídeos.",
                           "Downloading videos from sites that need your browser session, and listening to videos.")]},
    "people": {"suggested": True},
    "homehoard": {"suggested": True, "alone": True},
    "ledger": {"suggested": True},
    "mopple": {"suggested": True, "alone": True, "embed": True,
               "loses": [_t("Leer lo nuevo de las apps que se quedan en el PC.", "Reading what is new in the apps that stay on the PC.")]},
    "atlas": {"suggested": True, "folders": [{"name": "storage", "setting": ["storage.json", "root"]}]},
    "writer": {"suggested": True, "data": "%APPDATA%/writers-hoard", "left": [
        "ai/image-models", "ai/sd-runtime", "Cache", "Code Cache", "GPUCache", "DawnWebGPUCache", "DawnGraphiteCache", "GrShaderCache", "ShaderCache",
        "Crashpad", "blob_storage", "SingletonLock", "SingletonCookie", "SingletonSocket", "lockfile", "Shared Dictionary",
        "backups/*.placement*", "logs", "Partitions/*/Cache", "Partitions/*/Code Cache", "component_crx_cache", "window-state.json",
        # What the PC encrypts with its own key (sessions of web pages, keys of other services): there nobody could read it, and
        # what the Spark writes in its place would come back over the good one.
        "Local State", "Network", "Partitions/*/Network", "Cookies*", "Trust Tokens*", "DIPS*", "SharedStorage*", "Network Persistent State"],
        "loses": [_t("Abrir y guardar ficheros del móvil, generar imágenes, leer en voz alta y usar las claves de otras IA.",
                     "Opening and saving files of the phone, generating images, reading aloud and using the keys of other AIs.")]},
    "talos": {"loses": [_t("Vigilar el PC (ventanas, portapapeles, discos): queda lo guardado, para consultarlo.",
                           "Watching the PC (windows, clipboard, disks): what it saved stays, to look things up.")]},
    "hypatia": {"left": ["tools"], "folders": [{"name": "resources", "path": "{folder}/resources", "into": "resources"}],
                "loses": [_t("Las herramientas de Windows de los laboratorios.", "The Windows tools of the labs.")]},
    "cicero": {"after": [["venv/bin/python", "-m", "playwright", "install", "chromium"]]},
    "darwin": {"alone": True}, "mercator": {"alone": True}, "gamerhoard": {}, "jobhunter": {}, "coase": {},
    "dorian": {"slow": True, "loses": [_t("Los proveedores con clave: el PC la guarda cifrada y solo él la lee.",
                                          "The providers with a key: the PC keeps it encrypted and only it can read it.")]},
    "nightingale": {}, "silver": {"left": ["avatar_refs"]}, "vitruvius": {}, "nikias": {}, "seurat": {"left": ["models", "trash"]}, "phidias": {},
    "daguerre": {"left": ["models"], "loses": [_t("Generar imágenes: usa las gráficas del PC.", "Generating images: it uses the PC's graphics cards.")]},
    "baird": {"stays": DEVICE}, "kinect-hoard": {"stays": DEVICE},
    "hyde": {"stays": GPU}, "prospero": {"stays": GPU}, "pygmalion": {"stays": GPU},
    "vulcan": {"stays": _t("Usa Blender y el laminador del PC.", "It uses the PC's Blender and slicer.")},
    "magellan": {"stays": WINDOWS}, "dorian-demo": {"stays": _t("Es una demostración.", "It is a demo.")},
}


@dataclass
class Part:
    """One folder of data: where it is on the PC and where it goes under the app's folder on the Spark."""
    into: str
    path: Path
    patterns: list[str] = field(default_factory=list)
    env: str = ""


@dataclass
class Bag:
    app: App
    parts: list[Part]
    stays: Optional[Text] = None
    loses: list[Text] = field(default_factory=list)
    suggested: bool = False
    alone: bool = False                 # works by itself: it must be running from the start
    kind: str = "python"
    note: dict[str, Any] = field(default_factory=dict)


def _path(text: str, app: App) -> Path:
    return Path(expand_env(str(text).replace("{folder}", app.folder))).expanduser()


def bag(app: App) -> Bag:
    """What ``app`` takes. Pure reading: nothing is started and no size is measured here."""
    known = KNOWN.get(app.id, {})
    said = app.family.get("travel") if isinstance(app.family.get("travel"), dict) else {}
    stays = said.get("why") or DEVICE if said.get("ok") is False else None if said.get("ok") else known.get("stays")
    left = [*LEFT, *known.get("left", []), *(said.get("left") or [])]
    data = _path(known["data"], app) if known.get("data") else Path(app.data_dir)
    parts = [Part("data", data, left)]
    for row in [*known.get("folders", []), *(said.get("folders") or [])]:
        where = None
        if row.get("path"):
            where = _path(row["path"], app)
        elif row.get("setting"):
            file, *keys = row["setting"]
            value = carry.read_json(data / file, {})
            for key in keys:
                value = value.get(key) if isinstance(value, dict) else None
            where = Path(value) if isinstance(value, str) and value else None
        if where is not None and where.is_dir():
            parts.append(Part(row.get("into") or f"extra/{row['name']}", where, list(row.get("left") or []), row.get("env") or ""))
    kind = "none"
    if app.launch is None:
        stays = stays or _t("El Hub no sabe arrancarla.", "The Hub cannot start it.")
    else:
        program = re.split(r"[\\/]", app.launch.executable)[-1].lower().removesuffix(".exe")
        kind = "writer" if app.id == "writer" else "python" if program.startswith("python") else "node" if program == "node" else "other"
        if kind == "other":
            stays = stays or WINDOWS
    if app.kind == "window-app" and app.id != "writer":
        stays = stays or WINDOWS
    return Bag(app, parts, stays, [*known.get("loses", []), *(said.get("loses") or [])], bool(said.get("suggested", known.get("suggested"))),
               bool(known.get("alone")), kind, {**known, **{key: said[key] for key in ("extras", "after", "env") if said.get(key)}})


def travellers(apps: Iterable[App], *, placed: Iterable[str] = ()) -> list[Bag]:
    """Every app with a process of its own that is not already on a Spark."""
    out = []
    for app in apps:
        family = app.family if isinstance(app.family, dict) else {}
        inside = isinstance(family.get("absorbed_by"), dict) and family["absorbed_by"].get("standalone", family.get("standalone")) is not True
        if inside or app.id in placed or app.id in ("hub", "hoardhub") or app.kind == "mcp-only":
            continue
        out.append(bag(app))
    return out


# ============================================================================================ code
def _git(folder: str, *args: str) -> bytes:
    done = run_hidden(["git", "-C", folder, *args], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=300)
    if done.returncode:
        raise RuntimeError(f"git {args[0]}: " + (done.stderr or b"").decode("utf-8", "replace").strip()[-300:])
    return done.stdout


def _show(folder: str, name: str) -> Optional[str]:
    try:
        return _git(folder, "show", f"HEAD:{name}").decode("utf-8-sig", "replace")
    except RuntimeError:
        return None


def built(folder: str, app_id: str = "") -> list[str]:
    """Built pages that the repository does not keep: they were made here and travel as they are."""
    if app_id == "writer":
        return []                       # it builds its own on starting
    listed = [row for row in _git(folder, "-c", "core.quotepath=off", "ls-files", "-o", "-i", "--exclude-standard", "--directory").decode("utf-8", "replace").splitlines()
              if not re.search(r"(^|/)(node_modules|\.?venv|data|coverage|\.[^/]+)/", row)]
    out = []
    for row in listed:
        there = Path(folder) / row
        if row.endswith("/"):
            deep = there.name.startswith("dist") and any((sub / "index.html").is_file() for sub in there.iterdir() if sub.is_dir())
            if (deep or (there / "index.html").is_file()) and not any(row.startswith(one + "/") for one in out):
                out.append(row.rstrip("/"))
        elif row.endswith("/index.html"):           # only some files of a folder are made here: its page and what it loads
            beside = row[:-len("index.html")]
            out += [other.rstrip("/") for other in listed if other.startswith(beside)]
    if ".env" in listed:
        out.append(".env")
    return list(dict.fromkeys(out))


def _files(folder: str, rel: str) -> list[str]:
    root = Path(folder) / rel
    return [rel] if root.is_file() else sorted(p.relative_to(folder).as_posix() for p in root.rglob("*") if p.is_file())


def revision(folder: str, app_id: str = "") -> str:
    """The commit, and the built pages with their dates: the same text means the same code on both sides."""
    head = _git(folder, "rev-parse", "HEAD").decode().strip()
    marks = []
    for rel in built(folder, app_id):
        files = _files(folder, rel)
        marks.append(f"{rel}:{len(files)}:{max((os.stat(Path(folder) / f).st_mtime_ns for f in files), default=0)}")
    return "|".join([head, *marks])


def write_code(folder: str, out: IO[bytes], app_id: str = "", extra: Optional[dict[str, bytes]] = None) -> None:
    """The last commit, the built pages and ``extra`` files as one tar."""
    archive = _git(folder, "-c", "core.autocrlf=false", "archive", "--format=tar", "HEAD")
    with tarfile.open(fileobj=out, mode="w|") as tar:
        with tarfile.open(fileobj=io.BytesIO(archive)) as source:
            for member in source:
                tar.addfile(member, source.extractfile(member) if member.isfile() else None)
        for rel in built(folder, app_id):
            for name in _files(folder, rel):
                tar.add(Path(folder) / name, arcname=name, recursive=False)
        for name, data in (extra or {}).items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))


# ============================================================================================ packages
SKIPPED = re.compile(r"^(pytest|pywin32|winotify|uiautomation|winocr|pywebview)\b", re.I)


def _requirements(folder: str, name: str, seen: Optional[set[str]] = None) -> tuple[list[str], bool]:
    seen = seen if seen is not None else set()
    text, out, project = _show(folder, name) or "", [], False
    seen.add(name)
    for line in text.splitlines():
        line = re.sub(r"(^|\s)#.*$", "", line).strip()
        if not line:
            continue
        if line.startswith(("-r ", "--requirement ")) and (other := line.split(None, 1)[1]) not in seen:
            more, also = _requirements(folder, other, seen)
            out, project = out + more, project or also
        elif re.match(r"^-e\s+\.", line):
            project = True
        elif not line.startswith("-") and not SKIPPED.match(line):
            out.append(line)
    return out, project


def _node_folders(item: Bag) -> list[str]:
    """Where the app's Node packages go: next to the program it starts, which can be a part of the repository with a
    ``package.json`` of its own, and at the top when that one asks for something too."""
    folder, top = item.app.folder, json.loads(_show(item.app.folder, "package.json") or "{}")
    script = next((a for a in item.app.launch.argv if a.endswith((".mjs", ".js", ".cjs"))), "")
    script = re.sub(r"[\\/]+", "/", script)
    base = re.sub(r"[\\/]+", "/", folder).rstrip("/") + "/"
    rel = script[len(base):] if script.lower().startswith(base.lower()) else script
    near = next((p.as_posix() for p in Path(rel).parents if p.as_posix() not in (".", "/") and not p.is_absolute()
                 and _show(folder, f"{p.as_posix()}/package.json") is not None), "")
    spaces = top.get("workspaces") or []
    if not near or near in (spaces if isinstance(spaces, list) else spaces.get("packages") or []):
        return ["."] if top.get("dependencies") or spaces or item.kind == "writer" else []
    return [near, *(["."] if top.get("dependencies") else [])]


def packages(item: Bag, *, python: str = "3.13") -> dict[str, Any]:
    """What ``travel_node.py install`` needs to leave the app ready on another machine."""
    app, folder = item.app, item.app.folder
    if item.kind in ("node", "writer"):
        folders = _node_folders(item)
        spec: dict[str, Any] = {"kind": "node" if folders else "none", "npm": ["--include=dev"] if item.kind == "writer" else ["--omit=dev"]}
        if folders not in ([], ["."]):
            spec["folders"] = folders
        mark = "".join(_show(folder, f"{sub}/package-lock.json".removeprefix("./")) or json.dumps(
            json.loads(_show(folder, f"{sub}/package.json".removeprefix("./")) or "{}").get("dependencies")) for sub in folders)
        if spec.get("folders"):
            mark += revision(folder, app.id)                        # new code replaces the packages inside its folders
    else:
        wanted, project = _requirements(folder, "requirements.txt")
        toml = _show(folder, "pyproject.toml")
        described = tomllib.loads(toml).get("project", {}) if toml else {}
        if not wanted:
            wanted = [r for r in described.get("dependencies") or [] if not SKIPPED.match(r)]
        for extra in [*(["embed"] if item.note.get("embed") else []), *(item.note.get("extras") or [])]:
            wanted += (described.get("optional-dependencies") or {}).get(extra) or []
        if app.id == "atlas":
            wanted += ["openpyxl", "pypdf", "reportlab"]
        isolated = bool(app.launch and "-I" in app.launch.argv)
        spec = {"kind": "python", "python": python, "requirements": wanted, "project": bool(described) and (project or isolated)}
        mark = json.dumps(spec)
    if item.note.get("after"):
        spec["after"] = item.note["after"]
    spec["key"] = hashlib.sha256((mark + json.dumps(spec, sort_keys=True)).encode()).hexdigest()[:16]
    return spec


# ============================================================================================ how it starts there
def place(home: str, app_id: str) -> str:
    return f"{home}/hub" if app_id == "hub" else f"{home}/apps/{app_id}"


def pairs(bags: Iterable[Bag], home: str) -> list[list[str]]:
    """Every folder that travels, as it is called on each side."""
    out = []
    for item in bags:
        there = place(home, item.app.id)
        out += [[str(part.path), f"{there}/{part.into}"] for part in item.parts]
        out.append([item.app.folder, there])
    return out


class _Turn:
    def __init__(self, rows: list[list[str]]):
        self.rows = sorted(((re.sub(r"[\\/]+", "/", a).rstrip("/"), b) for a, b in rows), key=lambda r: -len(r[0]))

    def __call__(self, text: str) -> Optional[str]:
        """``text`` with a path of the PC turned into the Spark's; None when it names a place of the PC that did not travel."""
        flat = re.sub(r"[\\/]+", "/", text)
        for pc, there in self.rows:
            at = flat.lower().find(pc.lower())
            if at >= 0 and flat[at + len(pc):at + len(pc) + 1] in ("", "/"):
                return flat[:at] + there + flat[at + len(pc):]
        if re.search(r"(^|=)[A-Za-z]:[\\/]", text) or (os.name != "nt" and re.search(r"(^|=)/(home|Users|tmp)/", text)):
            return None
        return text


def _instance(app: App) -> dict[str, Any]:
    row = app.family.get("isolated_instance")
    return row if isinstance(row, dict) and "unsupported" not in row else {}


def launch(item: Bag, home: str, rows: list[list[str]], *, port: Optional[int] = None) -> dict[str, Any]:
    """The start command on the Spark, in the shape of ``launch_overrides`` of ``hub.json``. ``left``: settings of the PC that
    mean nothing there."""
    app, there, turn = item.app, place(home, item.app.id), _Turn(rows)
    spec, says, left = app.launch, _instance(app), []
    program = f"{there}/venv/bin/python" if item.kind == "python" else f"{home}/tools/node/bin/node"
    argv = []
    for arg in spec.argv:
        new = turn(arg)
        if new is None:
            left.append(arg)
        else:
            argv.append(new)
    env: dict[str, str] = {}
    for name, value in spec.env.items():
        if value is None:
            continue
        new = turn(str(value))
        if new is None:
            left.append(name)
        else:
            env[name] = new
    data = f"{there}/data"
    if says.get("data_env"):
        env[says["data_env"]] = data
    for part in item.parts:
        if part.env:
            env[part.env] = f"{there}/{part.into}"
    env = {k: v for k, v in env.items() if not re.search(r"(_GPU|_CUDA)", k)}
    env.update({k: str(v).replace("{data}", data) for k, v in (item.note.get("env") or {}).items()})
    if item.kind == "writer":
        argv = [f"{there}/scripts/dev-desktop.mjs", "--hub"]
        env.update(WH_USER_DATA_DIR=data, WH_HEADLESS="1", WH_ELECTRON_ARGS=WRITER_SWITCHES)
    return {"executable": program, "argv": argv, "cwd": there, "env": env, "timeout_s": max(spec.readiness_timeout_s, 60.0 if item.kind != "writer" else 240.0),
            "kind": "app", "left": left}


#: Writer draws in a screen that does not exist; what the phone sees comes through its debugging port (``travel_screen.py``).
WRITER_SCREEN = 8767
WRITER_SWITCHES = f"--ozone-platform=headless --no-sandbox --disable-gpu --remote-debugging-port={WRITER_SCREEN}"


def trial(item: Bag, home: str, rows: list[list[str]]) -> Optional[dict[str, Any]]:
    """The same start with empty data and a free port, to see whether the app runs there and what it weighs. None when the app
    has no way to be told so."""
    says = _instance(item.app)
    if item.kind == "writer" or not says:
        return None
    base = launch(item, home, rows)
    argv = says.get("argv")
    argv = argv.split() if isinstance(argv, str) else list(argv) if argv else base["argv"]
    if argv and argv[0].endswith((".py", ".mjs", ".js")) and not argv[0].startswith("/"):
        argv = [f"{base['cwd']}/{argv[0]}", *argv[1:]]
    env = {**base["env"], **(says.get("env") or {})}
    for name, value in (("data_env", "{DATA_DIR}"), ("port_env", "{PORT}"), ("token_env", "{TOKEN_FILE}")):
        if says.get(name):
            env[says[name]] = value
    for part in item.parts:
        if part.env:
            env[part.env] = "{INSTANCE_DIR}/" + part.into
    return {"executable": base["executable"], "argv": argv, "env": env, "health": item.app.health_path, "timeout_s": base["timeout_s"]}

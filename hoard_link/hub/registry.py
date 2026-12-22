"""The apps the hub knows about, read from their own ``faustus-plugin.json``.

An app is a folder with a manifest in it. The manifest is the one the app
already ships for Faustus (``faustus-plugin.json``, schema 1), so nothing
new has to be written for the hub: it takes the same ``app`` block
(``url_default``, ``health``, ``launch_hint``) and resolves the same
placeholders — ``{NAME_DIR}`` is the app's own folder, ``{APP_URL}`` its
URL, ``{PYTHON}`` whatever the manifest defaults it to, ``{FAUSTUS_DIR}`` /
``{FAUSTUS_PYTHON}`` the hub's configuration (or this interpreter, for the
latter). A placeholder nobody can fill does not raise: the app is still
listed, with ``launchable = False`` and the reason, so a card can say "I
can show you this app but not start it, and here is why".

Nothing here touches the network or spawns anything; that is
``procs.py``. This module is pure reading, which is what makes it
testable with a temporary folder and two JSON files.
"""

from __future__ import annotations

import json
import hashlib
import os
import re
import shutil
import stat
import time
import sys
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Optional
from urllib.parse import urlsplit

from .knowledge_manifest import KnowledgeDeclaration, validate_knowledge
from .voice_identity import canonical_voice_id, equivalent_ids

MANIFEST_NAME = "faustus-plugin.json"
ICON_NAMES = ("app-icon.png", "icon.png", "Icon.png", "app-icon.svg", "icon.svg")
_PLACEHOLDER = re.compile(r"\{([A-Z][A-Z0-9_]*)\}")
_MAX_DEPTH = 8


@dataclass
class LaunchSpec:
    executable: str
    argv: list[str]
    cwd: str
    readiness_url: Optional[str]
    readiness_timeout_s: float = 30.0
    env: dict[str, Optional[str]] = field(default_factory=dict)
    port_argument: str = ""  # explicit manifest opt-in; never guess launch CLI support

    def to_dict(self) -> dict[str, Any]:
        return {
            "executable": self.executable,
            "argv": list(self.argv),
            "cwd": self.cwd,
            "readiness_url": self.readiness_url,
            "readiness_timeout_s": self.readiness_timeout_s,
            "port_argument": self.port_argument,
        }


@dataclass
class App:
    id: str
    name: str
    purpose: str
    folder: str
    url: str
    health_path: str
    expect_service: Optional[str]
    capabilities: list[str] = field(default_factory=list)
    icon_path: Optional[str] = None
    launch: Optional[LaunchSpec] = None
    launchable: bool = False
    launch_reason: str = ""
    manifest_path: str = ""
    notes: str = ""
    kind: str = "app"        # app | window-app (opens its own window)
    launch_source: str = "manifest"  # manifest | override (hub.json launch_overrides)
    token_file: str = ""     # where the app keeps its agent bearer token (data/mcp-token)
    data_dir: str = ""       # the app's own data folder (what backups copy)
    #: The manifest's ``x-family`` block (extension namespace Faustus skips): ``agent_contract``
    #: false for an app that has no /api/agent/call at all (the audit stops asking it for one),
    #: ``stack`` to override the node/python guess, ``events`` false when it will never emit.
    family: dict[str, Any] = field(default_factory=dict)
    runtime_url_file: str = ""
    # Search roots retained so ordinary API snapshots can notice icons added
    # after the initial manifest scan without rescanning applications.
    icon_dirs: Optional[list[str]] = field(default=None, repr=False)
    knowledge: Optional[KnowledgeDeclaration] = None
    knowledge_errors: list[str] = field(default_factory=list)

    @property
    def agent_contract(self) -> bool:
        return self.family.get("agent_contract", True) is not False

    @property
    def port(self) -> Optional[int]:
        try:
            return urlsplit(self.url).port
        except ValueError:
            return None

    @property
    def host(self) -> str:
        return urlsplit(self.url).hostname or "127.0.0.1"

    @property
    def icon_revision(self) -> Optional[str]:
        """Cheap stable cache key for the current icon; no file-content hashing per poll."""
        if self.icon_dirs is not None:
            self.icon_path = _find_icon(self.folder, self.id, self.name, self.icon_dirs)
        if not self.icon_path:
            return None
        try:
            info = os.stat(self.icon_path)
        except OSError:
            return None
        if not stat.S_ISREG(info.st_mode):
            return None
        path_key = hashlib.sha256(os.path.normcase(os.path.abspath(self.icon_path)).encode("utf-8")).hexdigest()[:12]
        return f"{path_key}-{info.st_mtime_ns:x}-{info.st_size:x}"

    def health_url(self) -> str:
        return self.url.rstrip("/") + self.health_path

    def to_dict(self, *, check_icon: bool = True) -> dict[str, Any]:
        icon_revision = self.icon_revision if check_icon else None
        return {
            "id": self.id,
            "name": self.name,
            "purpose": self.purpose,
            "folder": self.folder,
            "url": self.url,
            "port": self.port,
            "health_url": self.health_url(),
            "expect_service": self.expect_service,
            "capabilities": list(self.capabilities),
            "has_icon": icon_revision is not None,
            "icon_revision": icon_revision,
            "launchable": self.launchable,
            "launch_reason": self.launch_reason,
            "launch": self.launch.to_dict() if self.launch else None,
            "launch_source": self.launch_source,
            "kind": self.kind,
            "notes": self.notes,
            "token_file": self.token_file,
            "data_dir": self.data_dir,
            "family": dict(self.family),
            "agent_contract": self.agent_contract,
            "port_adaptable": bool(self.launch and self.launch.port_argument),
            **({"x-knowledge": deepcopy(self.knowledge)} if self.knowledge is not None else {}),
            **({"knowledge_errors": list(self.knowledge_errors)} if self.knowledge_errors else {}),
        }


# ---------------------------------------------------------------------------
# placeholders
# ---------------------------------------------------------------------------

def _hub_values(folder: str, faustus_dir: Optional[str], faustus_python: Optional[str]) -> dict[str, str]:
    values = {"FAUSTUS_PYTHON": faustus_python or sys.executable}
    if faustus_dir:
        values["FAUSTUS_DIR"] = faustus_dir.rstrip("/\\")
    return values


_ENV_REF = re.compile(r"%([A-Za-z_][A-Za-z0-9_]*)%")


def expand_env(value: str) -> str:
    """``%APPDATA%`` and ``$HOME`` / ``${HOME}`` from the environment, on every platform
    (``os.path.expandvars`` only knows ``%X%`` on Windows). Unknown names stay as written."""
    value = _ENV_REF.sub(lambda m: os.environ.get(m.group(1), m.group(0)), str(value))
    return os.path.expandvars(value)


def resolve_placeholders(
    template: str,
    *,
    folder: str,
    defaults: dict[str, str],
    extra: dict[str, str],
    missing: set[str],
    _depth: int = 0,
) -> str:
    """Fill ``{NAME}`` in ``template`` from ``extra`` (the hub's values), then
    the manifest ``defaults`` (themselves templates), then, for any
    ``{X_DIR}`` other than ``FAUSTUS_DIR`` without a default, the app's
    folder. A declared default wins over the folder so ``{DATA_DIR}`` lands
    where the manifest says (and where Faustus puts it), not in the repo.
    Unknown names are left in place and recorded in ``missing``."""
    if _depth > _MAX_DEPTH:
        return template

    def one(match: "re.Match[str]") -> str:
        name = match.group(1)
        if name in extra:
            return extra[name]
        if name in defaults:
            return resolve_placeholders(
                str(defaults[name]), folder=folder, defaults=defaults, extra=extra,
                missing=missing, _depth=_depth + 1,
            )
        if name.endswith("_DIR") and name != "FAUSTUS_DIR":
            return folder
        missing.add(name)
        return match.group(0)

    return _PLACEHOLDER.sub(one, template)


def _executable_exists(executable: str, cwd: str) -> bool:
    if not executable:
        return False
    if os.sep in executable or "/" in executable:
        return os.path.isfile(executable) or os.path.isfile(os.path.join(cwd, executable))
    return shutil.which(executable) is not None


def _pick_executable(value: Any, fill, cwd: str) -> str:
    """A launch hint's ``executable`` is one path or a list tried in order: the first that
    exists wins (an installed copy under ``%LOCALAPPDATA%`` before a build in the repo, say).
    With none present, the first candidate is kept so the reason names it."""
    candidates = value if isinstance(value, list) else [value or ""]
    filled = [expand_env(fill(str(c))) for c in candidates if str(c or "").strip()]
    for candidate in filled:
        if _executable_exists(candidate, cwd):
            return candidate
    return filled[0] if filled else ""


def _writer_source(app: App) -> bool:
    entry = Path(app.folder) / "scripts" / "dev-desktop.mjs"
    return bool(app.launch and app.launch.argv
                and Path(app.launch.executable).stem.lower() == "node"
                and (Path(app.launch.cwd) / app.launch.argv[0]).resolve() == entry.resolve()
                and entry.is_file())


def _resolve_voice_storage(app: "App") -> None:
    """Match Boltagon's process settings when locating its agent bearer."""
    if app.id != "boltagon":
        return
    launch = app.launch
    launch_env = launch.env if launch else {}
    cwd = launch.cwd if launch else app.folder

    def setting(name: str) -> str:
        for key in (f"BOLTAGON_{name}", f"CYRANO_{name}"):
            if key in launch_env:
                return launch_env[key]
            if key in os.environ:
                return os.environ[key]
        return ""

    def absolute(path: str) -> str:
        return os.path.abspath(os.path.join(cwd, os.path.expanduser(path)))

    # The app's CLI takes precedence over the process environment.
    argv = launch.argv if launch else []
    cli_data = ""
    for index, arg in enumerate(argv):
        if arg == "--":
            break
        if arg.startswith("--data-dir="):
            cli_data = arg.partition("=")[2]
        elif arg == "--data-dir" and index + 1 < len(argv):
            cli_data = argv[index + 1]

    app.data_dir = absolute(cli_data or setting("DATA_DIR") or os.path.join(app.folder, "data"))
    app.token_file = absolute(setting("TOKEN_FILE") or os.path.join(app.data_dir, "mcp-token"))
    if launch is not None:
        launch.env.update(BOLTAGON_DATA_DIR=app.data_dir, BOLTAGON_TOKEN_FILE=app.token_file)


def apply_launch_override(app: "App", override: Any) -> "App":
    """Replace ``app.launch`` with a per-machine command from ``hub.json``.

    ``override`` is ``{executable, argv, cwd, readiness_url, timeout_s, env, kind}``; ``{APP_DIR}``
    is the app's folder, ``{APP_URL}`` its URL, ``%VAR%`` comes from the environment. An override
    that does not resolve to something runnable leaves the app not launchable, with the reason."""
    if not isinstance(override, dict):
        return app
    values = {"APP_DIR": app.folder, "APP_URL": app.url.rstrip("/")}

    def fill(value: Any) -> str:
        text = _PLACEHOLDER.sub(lambda m: values.get(m.group(1), m.group(0)), str(value))
        return expand_env(text)

    cwd = fill(override.get("cwd") or app.folder) or app.folder
    executable = _pick_executable(override.get("executable"), fill, cwd)
    argv = [fill(a) for a in (override.get("argv") or [])]
    readiness = fill(override.get("readiness_url")) if override.get("readiness_url") else app.health_url()
    try:
        timeout_s = float(override.get("timeout_s") or (app.launch.readiness_timeout_s if app.launch else 30))
    except (TypeError, ValueError):
        timeout_s = 30.0
    env = {str(k): fill(v) for k, v in (override.get("env") or {}).items()}
    app.launch = LaunchSpec(executable, argv, cwd, readiness, timeout_s, env)
    _resolve_voice_storage(app)
    app.launch_source = "override"
    app.kind = str(override.get("kind") or "app")
    app.launchable = False
    if not executable:
        app.launch_reason = "the launch override has no executable"
    elif not _executable_exists(executable, cwd):
        app.launch_reason = f"executable not found: {executable}"
    elif not os.path.isdir(cwd):
        app.launch_reason = f"working directory not found: {cwd}"
    else:
        app.launch_reason = ""
        app.launchable = True
    return app


# ---------------------------------------------------------------------------
# reading one manifest
# ---------------------------------------------------------------------------

_icon_cache: dict[tuple, tuple[tuple, Optional[str]]] = {}


def _dir_signature(paths: Iterable[str]) -> tuple:
    sig = []
    for d in paths:
        try:
            sig.append(os.stat(d).st_mtime_ns)
        except OSError:
            sig.append(None)
    return tuple(sig)


def _find_icon(folder: str, app_id: str, name: str, icon_dirs: Iterable[str]) -> Optional[str]:
    """Reused while the app folder and the shared icon folders are unchanged: adding, renaming or deleting
    an icon changes its folder's modification time, and a file replaced in place is caught by the
    revision's own stat. Listing the shared folders on every poll was most of the page's cost."""
    dirs = tuple(icon_dirs)
    key = (folder, app_id, name, dirs)
    sig = _dir_signature((folder, *dirs))
    hit = _icon_cache.get(key)
    if hit is not None and hit[0] == sig and (hit[1] is None or os.path.isfile(hit[1])):
        return hit[1]
    found = _find_icon_now(folder, app_id, name, dirs)
    _icon_cache[key] = (sig, found)
    return found


def _find_icon_now(folder: str, app_id: str, name: str, icon_dirs: Iterable[str]) -> Optional[str]:
    for candidate in ICON_NAMES:
        p = os.path.join(folder, candidate)
        try:
            if os.path.isfile(p) and stat.S_ISREG(os.stat(p).st_mode):
                return p
        except OSError:
            continue
    # A shared icon folder with loosely named files ("Babels hoard.png").
    wanted = {_slug(name), _slug(app_id), _slug(name.replace("'s", "s"))}
    for d in icon_dirs:
        try:
            entries = os.listdir(d) if os.path.isdir(d) else ()
        except OSError:
            continue
        for entry in entries:
            stem, ext = os.path.splitext(entry)
            if ext.lower() not in (".png", ".svg", ".ico", ".jpg", ".jpeg") :
                continue
            if _slug(stem) in wanted:
                candidate_path = os.path.join(d, entry)
                try:
                    if os.path.isfile(candidate_path) and stat.S_ISREG(os.stat(candidate_path).st_mode):
                        return candidate_path
                except OSError:
                    continue
    return None


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", text.lower())


def _kept_identities(folder: str) -> list[str]:
    """The manifests an app keeps under ``compatibility/`` for the apps it took in."""
    kept = os.path.join(folder, "compatibility")
    try:
        entries = sorted(os.listdir(kept))
    except OSError:
        return []
    return [p for p in (os.path.join(kept, entry, MANIFEST_NAME) for entry in entries) if os.path.isfile(p)]


def read_manifest(
    path: str | Path,
    *,
    faustus_dir: Optional[str] = None,
    faustus_python: Optional[str] = None,
    icon_dirs: Iterable[str] = (),
    include_mcp_only: bool = False,
) -> Optional[App]:
    """One ``faustus-plugin.json`` → an :class:`App`, or None when the file
    is not a usable manifest (malformed JSON, no ``id``, no ``app`` block).
    Never raises."""
    path = str(path)
    folder = os.path.dirname(os.path.abspath(path))
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            raw = json.load(fh)
    except (OSError, ValueError):
        return None
    if not isinstance(raw, dict):
        return None
    knowledge = raw.get("x-knowledge")
    knowledge_errors = validate_knowledge(knowledge) if "x-knowledge" in raw else []
    if knowledge_errors:
        knowledge = None
    app_id = str(raw.get("id") or "").strip()
    family = raw.get("x-family") or raw.get("x_family") or {}
    family = family if isinstance(family, dict) else {}
    canonical = canonical_voice_id(app_id)
    if canonical != app_id and family.get("canonical_id") == canonical:
        app_id = canonical
    app_block = raw.get("app")
    if not app_id:
        return None
    if not isinstance(app_block, dict):
        bridge=raw.get('mcp')
        if include_mcp_only and isinstance(bridge,dict) and bridge.get('transport','stdio')=='stdio' and isinstance(bridge.get('command'),str) and bridge['command'].strip():
            return App(id=app_id,name=str(raw.get('name') or app_id),purpose=str(raw.get('purpose') or ''),folder=folder,url='',health_path='',expect_service=None,
                capabilities=[str(c) for c in raw.get('capabilities',[])],manifest_path=path,notes=str(raw.get('notes') or ''),kind='mcp-only',
                launch_reason='Stdio MCP tools; connect through Faustus. No web service to start.',family={'agent_contract':False,'transport':'stdio'},
                knowledge=knowledge,knowledge_errors=knowledge_errors)
        return None
    try:
        if int(raw.get("schema") or 1) > 1:
            return None
    except (TypeError, ValueError):
        return None                     # one app's unreadable manifest must not keep the Hub from starting

    defaults = {str(k): str(v) for k, v in (raw.get("defaults") or {}).items()}
    extra = _hub_values(folder, faustus_dir, faustus_python)
    missing: set[str] = set()

    def fill(value: Any) -> str:
        return resolve_placeholders(str(value), folder=folder, defaults=defaults, extra=extra, missing=missing)

    url_default = str(app_block.get("url_default") or defaults.get("APP_URL") or "").strip()
    url = fill(url_default) if url_default else ""
    writer_port = os.environ.get("WH_AIBRIDGE_PORT", "")
    if app_id == "writer" and re.fullmatch(r"[0-9]{4,5}", writer_port) and 1024 <= int(writer_port) <= 65535:
        url = f"http://127.0.0.1:{int(writer_port)}"
    if not url:
        return None
    extra.setdefault("APP_URL", url.rstrip("/"))
    health = app_block.get("health") or {}
    health_path = str(health.get("path") or "/api/health")
    if not health_path.startswith("/"):
        health_path = "/" + health_path
    expect = health.get("expect") or {}
    expect_service = str(expect.get("service")) if isinstance(expect, dict) and expect.get("service") else None

    name = str(raw.get("name") or app_id)
    icon_dirs = [str(directory) for directory in icon_dirs]
    app = App(
        id=app_id,
        name=name,
        purpose=str(raw.get("purpose") or ""),
        folder=folder,
        url=url.rstrip("/"),
        health_path=health_path,
        expect_service=expect_service,
        capabilities=[str(c) for c in (raw.get("capabilities") or [])],
        icon_path=_find_icon(folder, app_id, name, icon_dirs),
        icon_dirs=icon_dirs,
        manifest_path=path,
        notes=str(raw.get("notes") or ""),
        family=family,
        knowledge=knowledge,
        knowledge_errors=knowledge_errors,
    )
    # The family contract: the agent bearer token lives in the app's data
    # folder. A manifest may say where (defaults.TOKEN_FILE); else data/mcp-token.
    # ``%APPDATA%``-style environment references are allowed in these two (an
    # Electron app keeps its token under the user's profile, not its folder).
    token_default = str(defaults.get("TOKEN_FILE") or "").strip()
    token_file = expand_env(fill(token_default)) if token_default else ""
    if not token_file or "{" in token_file or "%" in token_file:
        token_file = os.path.join(folder, "data", "mcp-token")
    app.token_file = os.path.normpath(token_file)
    data_default = str(defaults.get("DATA_DIR") or "").strip()
    data_dir = expand_env(fill(data_default)) if data_default else ""
    if not data_dir or "{" in data_dir or "%" in data_dir:
        data_dir = os.path.dirname(app.token_file)
    app.data_dir = os.path.normpath(data_dir)
    if app_id == "writer" and (profile := os.environ.get("WH_USER_DATA_DIR")):
        profile = os.path.abspath(os.path.expanduser(profile))
        app.token_file = os.path.join(profile, "aibridge", "token")
        app.data_dir = os.path.join(profile, "backups")
    if app_block.get("x-url-file"):
        app.runtime_url_file = expand_env(fill(app_block["x-url-file"]))

    hint = app_block.get("launch_hint")
    if not isinstance(hint, dict) or hint.get("kind", "process") != "process":
        app.launch_reason = "the manifest has no process launch hint"
        _resolve_voice_storage(app)
        return app
    missing.clear()
    cwd = expand_env(fill(hint.get("cwd") or folder)) or folder
    executable = _pick_executable(hint.get("executable"), fill, cwd)
    argv = [expand_env(fill(a)) for a in (hint.get("argv") or [])]
    readiness = hint.get("readiness") or {}
    readiness_url = fill(readiness.get("url")) if readiness.get("url") else app.health_url()
    try:
        timeout_s = float(readiness.get("timeout_s") or 30)
    except (TypeError, ValueError):
        timeout_s = 30.0
    # The child gets real paths: "%LOCALAPPDATA%/X" from a default is expanded
    # here, since no shell sits between the hub and the process.
    env = {str(k): expand_env(fill(v)) for k, v in (hint.get("env") or {}).items()}
    app.launch = LaunchSpec(executable, argv, cwd, readiness_url, timeout_s, env)
    _resolve_voice_storage(app)
    port_argument = str(hint.get("port_argument") or "")
    if re.fullmatch(r"--[a-z][a-z0-9-]*", port_argument):
        app.launch.port_argument = port_argument
    if hint.get("opens_window") is True or (
            executable.lower().endswith(".exe") and not argv
            and "python" not in os.path.basename(executable).lower()):
        app.kind = "window-app"

    if missing:
        app.launch_reason = "unresolved placeholders: " + ", ".join(sorted(missing))
    elif not executable:
        app.launch_reason = "the launch hint has no executable"
    elif not _executable_exists(executable, cwd):
        app.launch_reason = f"executable not found: {executable}"
    elif not os.path.isdir(cwd):
        app.launch_reason = f"working directory not found: {cwd}"
    else:
        app.launchable = True
    return app


# ---------------------------------------------------------------------------
# scanning
# ---------------------------------------------------------------------------

def scan(
    roots: Iterable[str],
    *,
    faustus_dir: Optional[str] = None,
    faustus_python: Optional[str] = None,
    icon_dirs: Iterable[str] = (),
    exclude_ids: Iterable[str] = (),
    launch_overrides: Optional[dict[str, Any]] = None,
    include_mcp_only: bool = False,
    fixture_root: Optional[Path] = None,
) -> list[App]:
    """Every ``<root>/*/faustus-plugin.json`` (one level deep) plus any root
    that is itself an app folder, sorted by name. A duplicate ``id`` keeps
    the first folder found and drops the rest, so two clones of the same
    app never make two cards. The identities an app keeps for the ones it took
    in (``<app>/compatibility/<id>/``) come last: without them the Hub would
    refuse the calls of that app's own modules and the old addresses.
    ``launch_overrides`` (app id → command, from ``hub.json``) replaces a
    manifest's launch hint on this machine only.
    Writer uses the source checkout's desktop launcher even if an installed
    manifest or legacy executable override comes first."""
    seen: dict[str, App] = {}
    excluded = set(exclude_ids)
    icon_dirs = list(icon_dirs)
    batches: list[list[str]] = []
    candidates_kept: list[str] = []
    for root in roots:
        root = os.path.abspath(os.path.expanduser(str(root)))
        candidates: list[str] = []
        direct = os.path.join(root, MANIFEST_NAME)
        if os.path.isfile(direct):
            candidates.append(direct)
        elif os.path.isdir(root):
            try:
                entries = sorted(os.listdir(root))
            except OSError:
                entries = []
            for entry in entries:
                p = os.path.join(root, entry, MANIFEST_NAME)
                if os.path.isfile(p):
                    candidates.append(p)
        for path in candidates:
            candidates_kept.extend(_kept_identities(os.path.dirname(path)))
        batches.append(candidates)
    for candidates in [*batches, candidates_kept]:
        for path in candidates:
            if fixture_root is not None and not Path(path).resolve().is_relative_to(fixture_root):
                continue
            app = read_manifest(path, faustus_dir=faustus_dir, faustus_python=faustus_python, icon_dirs=icon_dirs,include_mcp_only=include_mcp_only)
            if app is None or app.id in excluded:
                continue
            if app.id == "writer":
                if _writer_source(app):
                    previous = seen.get(app.id)
                    if previous is None or not _writer_source(previous):
                        seen[app.id] = app
                elif app.id not in seen:
                    app.launch = None
                    app.launchable = False
                    app.launch_reason = "A Writer source checkout is required. Se necesita una copia del código de Writer."
                    seen[app.id] = app
                continue
            if app.id in seen:
                continue
            if launch_overrides:
                for app_id in equivalent_ids(app.id):
                    if app_id in launch_overrides:
                        apply_launch_override(app, launch_overrides[app_id])
                        break
            seen[app.id] = app
    return sorted(seen.values(), key=lambda a: a.name.lower())

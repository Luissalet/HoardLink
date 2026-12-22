"""Helper for moving Faustus, Hermes and Prometheus between this PC and a Spark (see ``placement.py``).

Standard library only: the Hub uploads this file to the Spark and runs it with the system ``python3``; the PC side
imports the same functions, so both ends compute file manifests, pack and apply changes, and patch settings the same way.
Data tars travel as streams over SSH (``-`` = stdin / stdout), without a temporary archive on disk.

    python3 placement_remote.py version                                 -> protocol version on stdout
    python3 placement_remote.py manifest <dir> <excludes.json>            -> file metadata and SQLite checksums on stdout
    python3 placement_remote.py pack <dir> <files.json> <out.tar|->       -> tar of the listed files (mtimes kept)
    python3 placement_remote.py apply <dir> <in.tar|-> <deleted.json|->   -> extract and remove the deleted ones
    python3 placement_remote.py hashes <file>                             -> blake2b of each 4 MB block, as a JSON list
    python3 placement_remote.py readblocks <file> <indices.json>          -> those blocks, framed, on stdout
    python3 placement_remote.py writeblocks <file> <size> <mtime_ns>      -> patch the file with framed blocks from stdin
    python3 placement_remote.py patch <patch.json>                        -> set values in SQLite settings / JSON files
    python3 placement_remote.py install-code <dir> <stage>                 -> promote staged code, keeping data and venv
    python3 placement_remote.py units <stack_dir>                         -> write the systemd user units
    python3 placement_remote.py svc <start|stop|restart|enable|enable-runtime|disable|status|snapshot> [names...]
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import re
import shutil
import signal
import sqlite3
import struct
import sys
import tarfile
from contextlib import contextmanager
from pathlib import Path
from typing import IO, Optional

if __package__:
    from .._process import run_hidden
else:
    try:
        from placement_process import run_hidden
    except ModuleNotFoundError as exc:
        if exc.name != "placement_process":
            raise
        # Direct invocation from the source tree.
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from _process import run_hidden

SERVICES = ("faustus", "hermes", "prometheus")
HELPER_PROTOCOL = "1"
LINK_PORT = 8811  # on the Spark's loopback; 8810 stays free for a Hub of its own
LINK_URL = f"http://127.0.0.1:{LINK_PORT}"
CODE_REVISION = ".placement-revision"


# ====================================================================================== manifests and transfers
def excluded(rel: str, patterns: list[str]) -> bool:
    rel = rel.replace("\\", "/")
    for pattern in patterns:
        p = pattern.rstrip("/")
        if rel == p or rel.startswith(p + "/") or fnmatch.fnmatch(rel, pattern):
            return True
    return False


SQLITE_SUFFIXES = (".db", ".sqlite", ".sqlite3", ".db3", ".s3db", ".sl3")
SQLITE_SIDECARS = ("-wal", "-shm", "-journal")
FileMetadata = list[int | str]


def sqlite_base(rel: str) -> Optional[str]:
    """The database name for a database or any of its SQLite sidecars."""
    lower = rel.lower()
    for sidecar in SQLITE_SIDECARS:
        if lower.endswith(sidecar):
            rel = rel[:-len(sidecar)]
            lower = lower[:-len(sidecar)]
            break
    return rel if lower.endswith(SQLITE_SUFFIXES) else None


def _sqlite_stats(root: Path, database: str) -> dict[str, tuple[int, ...]]:
    stats = {}
    for suffix in ("", *SQLITE_SIDECARS):
        rel = database + suffix
        try:
            st = (root / rel).stat()
        except FileNotFoundError:
            continue
        stats[rel] = (st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_dev, st.st_ino)
    return stats


def _sqlite_metadata(root: Path, database: str) -> dict[str, FileMetadata]:
    before = _sqlite_stats(root, database)
    out = {}
    for rel, (size, mtime, *_) in before.items():
        digest = hashlib.blake2b(digest_size=16)
        with open(root / rel, "rb") as fh:
            while chunk := fh.read(BLOCK):
                digest.update(chunk)
        out[rel] = [size, mtime, digest.hexdigest()]
    if _sqlite_stats(root, database) != before:
        raise OSError(f"{database}: SQLite cambió durante la copia / SQLite changed during transfer")
    return out


def manifest(root: str, patterns: list[str]) -> dict[str, FileMetadata]:
    base = Path(os.path.expanduser(root))
    out: dict[str, FileMetadata] = {}
    if not base.is_dir():
        return out
    databases = set()
    for folder, dirs, files in os.walk(base):
        rel_dir = Path(folder).relative_to(base).as_posix()
        rel_dir = "" if rel_dir == "." else rel_dir + "/"
        dirs[:] = [d for d in dirs if not excluded(rel_dir + d, patterns)]
        for name in files:
            rel = rel_dir + name
            if excluded(rel, patterns):
                continue
            database = sqlite_base(rel)
            if database is not None:
                if database not in databases:
                    databases.add(database)
                    out.update((r, m) for r, m in _sqlite_metadata(base, database).items() if not excluded(r, patterns))
                continue
            path = os.path.join(folder, name)
            try:
                st = os.stat(path)
            except FileNotFoundError:
                continue
            out[rel] = [st.st_size, st.st_mtime_ns]
    return out


def diff(source: dict[str, FileMetadata], target: dict[str, FileMetadata]) -> tuple[list[str], list[str]]:
    """Compare SQLite files by content and other files by size and modification time."""
    changed = set()
    for rel, meta in source.items():
        other = target.get(rel)
        if other is None or meta[0] != other[0]:
            changed.add(rel)
        elif len(meta) > 2:
            if meta[2:] != other[2:]:
                changed.add(rel)
        elif abs(int(meta[1]) - int(other[1])) > 2_000_000_000:
            # FAT/NTFS/ext4 keep different timestamp precisions.
            changed.add(rel)
    deleted = [rel for rel in target if rel not in source]
    # A changed or removed journal changes the database as a whole.
    databases = {sqlite_base(rel) for rel in (*changed, *deleted)} - {None}
    changed.update(rel for rel in source if sqlite_base(rel) in databases)
    return sorted(changed), sorted(deleted)


def pack_to(root: str, files: list[str], fileobj: IO[bytes]) -> int:
    """Write a streamed tar of ``files`` (relative to ``root``) into ``fileobj``."""
    base = Path(root).expanduser()
    requested = set(files)
    databases = {sqlite_base(rel) for rel in requested} - {None}
    snapshots = {database: _sqlite_metadata(base, database) for database in databases}
    for database, snapshot in snapshots.items():
        if not snapshot or not requested.issuperset(snapshot):
            raise OSError(f"{database}: conjunto SQLite incompleto / incomplete SQLite set")
    count = 0
    with tarfile.open(fileobj=fileobj, mode="w|") as tar:
        for rel in files:
            path = base / rel
            with open(path, "rb") as fh:
                info = tar.gettarinfo(arcname=rel, fileobj=fh)
                if not info.isfile():
                    raise OSError(f"{rel}: expected a regular file")
                tar.addfile(info, fh)
            count += 1
        for database, snapshot in snapshots.items():
            if _sqlite_metadata(base, database) != snapshot:
                raise OSError(f"{database}: SQLite cambió durante la copia / SQLite changed during transfer")
    return count


def pack(root: str, files: list[str], out: str) -> int:
    if out == "-":
        n = pack_to(root, files, sys.stdout.buffer)
        sys.stdout.buffer.flush()
        return n
    with open(out, "wb") as fh:
        return pack_to(root, files, fh)


def apply_from(root: str, fileobj: Optional[IO[bytes]], deleted: list[str], trash: Optional[str] = None) -> dict[str, int]:
    """Extract a streamed tar into ``root`` (each file written aside and renamed, mtimes kept), then remove ``deleted``
    — moved into ``trash`` when given, so a bad transfer never loses anything for good."""
    base = Path(os.path.expanduser(root))
    base.mkdir(parents=True, exist_ok=True)
    resolved = base.resolve()
    extracted = 0
    skipped: list[str] = []
    if fileobj is not None:
        with tarfile.open(fileobj=fileobj, mode="r|") as tar:
            for member in tar:
                target = (base / member.name).resolve()
                if not member.isfile() or (resolved not in target.parents):
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                src = tar.extractfile(member)
                tmp = target.with_name(target.name + ".placement-tmp")
                with open(tmp, "wb") as fh:
                    while chunk := src.read(1 << 20):
                        fh.write(chunk)
                try:
                    os.replace(tmp, target)
                except PermissionError:           # a file this account may not replace (locked, or an ACL that shuts it out)
                    tmp.unlink(missing_ok=True)
                    skipped.append(member.name)
                    continue
                os.utime(target, ns=(int(member.mtime) * 1_000_000_000, int(member.mtime) * 1_000_000_000))
                extracted += 1
    removed = 0
    for rel in deleted:
        path = (base / rel).resolve()
        if resolved in path.parents and path.is_file():
            try:
                if trash:
                    dest = Path(trash) / rel
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(path), str(dest))
                else:
                    path.unlink()
            except PermissionError:
                skipped.append(rel)
                continue
            removed += 1
    return {"extracted": extracted, "removed": removed, "skipped": len(skipped), "skipped_files": skipped[:20]}


# ====================================================================================== big files: only the blocks that changed
# Large non-SQLite files can be copied by changed blocks. Both ends hash fixed blocks, framed as
# [offset u64][length u32][bytes] and ended by END.
BLOCK = 4 << 20
BIG_FILE = 16 << 20
END = (1 << 64) - 1
_FRAME = struct.Struct(">QI")


def block_hashes(path: str, bs: int = BLOCK) -> list[str]:
    out = []
    try:
        with open(os.path.expanduser(path), "rb") as fh:
            while chunk := fh.read(bs):
                out.append(hashlib.blake2b(chunk, digest_size=16).hexdigest())
    except FileNotFoundError:
        pass
    return out


def changed_blocks(source: list[str], target: list[str]) -> list[int]:
    return [i for i, h in enumerate(source) if i >= len(target) or target[i] != h]


def send_blocks(path: str, indices: list[int], out: IO[bytes], bs: int = BLOCK) -> int:
    sent = 0
    with open(os.path.expanduser(path), "rb") as fh:
        for i in indices:
            fh.seek(i * bs)
            data = fh.read(bs)
            out.write(_FRAME.pack(i * bs, len(data)))
            out.write(data)
            sent += len(data)
    out.write(_FRAME.pack(END, 0))
    out.flush()
    return sent


def _read_exact(stream: IO[bytes], n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = stream.read(n - len(buf))
        if not chunk:
            raise EOFError("block stream ended early")
        buf += chunk
    return bytes(buf)


def receive_blocks(path: str, stream: IO[bytes], size: int, mtime_ns: int) -> int:
    """Patch ``path`` with the framed blocks read from ``stream`` (on a copy, renamed over it at the end), cut it to ``size``
    and give it ``mtime_ns``. Returns the bytes written."""
    path = os.path.expanduser(path)
    tmp = path + ".placement-tmp"
    if os.path.isfile(path):
        shutil.copyfile(path, tmp)
    else:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        open(tmp, "wb").close()
    written = 0
    try:
        with open(tmp, "r+b") as fh:
            while True:
                offset, length = _FRAME.unpack(_read_exact(stream, _FRAME.size))
                if offset == END:
                    break
                fh.seek(offset)
                fh.write(_read_exact(stream, length))
                written += length
            fh.truncate(size)
        os.utime(tmp, ns=(mtime_ns, mtime_ns))
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    return written


def apply(root: str, tar_path: str, deleted: list[str], trash: Optional[str] = None) -> dict[str, int]:
    if tar_path == "-":
        return apply_from(root, sys.stdin.buffer, deleted, trash)
    if tar_path and tar_path != "none" and os.path.isfile(tar_path):
        with open(tar_path, "rb") as fh:
            return apply_from(root, fh, deleted, trash)
    return apply_from(root, None, deleted, trash)


# ====================================================================================== settings that hold machine paths
def _spark_mail_installation(spec: dict) -> str:
    """Declare the link and fingerprint the tokens deployed with the two mail modules."""
    data = Path(spec["hermes_data"]).expanduser().resolve()
    try:
        modules = json.loads((data / "modules.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        modules = {}
    paths = modules.get("data_paths", {})
    enabled = set(modules.get("enabled", []))
    offline = {}
    registered = {app["id"] for app in spec["apps"]}
    for app, module in (("phileas", "shipments"), ("tantalus", "products")):
        folder = data / module
        stored = paths.get(module)
        if stored:
            parts = re.split(r"[/\\]+", stored)
            if re.match(r"^[A-Za-z]:", stored):
                if "native" in parts:
                    folder = data.joinpath(*parts[parts.index("native"):])
            else:
                folder = Path(stored)
        token_file = (folder / "mcp-token").resolve()
        token = ""
        if app in registered and token_file.is_relative_to(data):
            try:
                token = token_file.read_text(encoding="utf-8-sig").strip()
            except FileNotFoundError:
                pass
        if re.fullmatch(r"[!-~]+", token):
            offline[app] = hashlib.sha256(token.encode("ascii")).hexdigest()
        elif module in enabled:
            raise ValueError(f"mail caller declaration unavailable for {app}")
    path = Path(spec["file"]).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".placement-tmp")
    tmp.write_text(json.dumps({"hub_urls": [LINK_URL], "apps": spec["apps"], "offline": offline,
                               "spheres": spec["spheres"]}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)
    return path.name


def patch(spec: dict) -> list[str]:
    """``{"sqlite": [{"db", "table", "key", "value"}], "json": [{"file", "path": [...], "value"}]}`` -> what changed.
    A ``value`` of None removes the key (back to "not set")."""
    done = []
    for item in spec.get("sqlite") or []:
        db = os.path.expanduser(item["db"])
        if not os.path.isfile(db):
            continue
        con = sqlite3.connect(db, timeout=30)
        try:
            table = item.get("table", "settings")
            if not table.replace("_", "").isalnum():
                continue
            if item["value"] is None:
                con.execute(f"DELETE FROM {table} WHERE key = ?", (item["key"],))
            else:
                con.execute(f"INSERT INTO {table} (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                            (item["key"], item["value"]))
            con.commit()
            done.append(f"{os.path.basename(db)}:{item['key']}")
        finally:
            con.close()
    for item in spec.get("json") or []:
        path = os.path.expanduser(item["file"])
        if not os.path.isfile(path):
            continue
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        node = data
        for key in item["path"][:-1]:
            node = node.setdefault(key, {}) if isinstance(node, dict) else node[int(key)]
        last = item["path"][-1]
        if isinstance(node, list):
            node[int(last)] = item["value"]
        elif item["value"] is None:
            node.pop(last, None)
        else:
            node[last] = item["value"]
        tmp = path + ".placement-tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
        done.append(f"{os.path.basename(path)}:{'/'.join(map(str, item['path']))}")
    if "mail_installation" in spec:
        done.append(_spark_mail_installation(spec["mail_installation"]))
    return done


CODE_PLAN = "promotion.json"
CODE_PRESERVED = {"data", "venv"}


@contextmanager
def _code_lock(active: Path):
    # The detached installer may still be running when the Hub reconnects.
    with (active.parent / f".{active.name}-code.lock").open("a+b") as lock:
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl

            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        yield


def _discard_stage(stage: Path) -> None:
    # Publish the fact that cleanup is safe before any part of the backup or plan disappears.
    discarded = stage.with_name(stage.name + ".discard")
    stage.rename(discarded)
    shutil.rmtree(discarded)


def _rollback_code(active: Path, stage: Path, plan: dict) -> None:
    incoming, previous = stage / "next", stage / "previous"
    old = set(plan["old"])
    for name in plan["new"]:
        # For a replaced file, a backup proves active held the new version. For a new-only file,
        # its absence from incoming proves it was moved. Move it back so rollback is retryable.
        if (not os.path.lexists(incoming / name) and os.path.lexists(active / name)
                and (name not in old or os.path.lexists(previous / name))):
            os.replace(active / name, incoming / name)
    # Republish the old revision last, including after an interruption during rollback itself.
    for name in sorted(old, key=lambda n: (n == CODE_REVISION, n)):
        if os.path.lexists(previous / name):
            os.replace(previous / name, active / name)


def reconcile_code(root: str) -> dict[str, str]:
    """Finish cleanup or reverse an interrupted publication before accepting another archive."""
    active = Path(root).expanduser()
    pattern = re.compile(rf"\.{re.escape(active.name)}-code-[a-f0-9]{{32}}(?:\.discard)?")
    with _code_lock(active):
        for stage in sorted(active.parent.iterdir()):
            if not pattern.fullmatch(stage.name) or stage.is_symlink() or not stage.is_dir():
                continue
            if stage.name.endswith(".discard"):
                shutil.rmtree(stage)
                continue
            incoming = stage / "next" / CODE_REVISION
            current = active / CODE_REVISION
            previous = stage / "previous"
            plan_path = stage / CODE_PLAN
            if plan_path.is_file():
                plan = json.loads(plan_path.read_text(encoding="utf-8"))
                committed = not incoming.is_file() and current.is_file() and current.read_text(
                    encoding="utf-8") == plan["revision"]
                if not committed:
                    _rollback_code(active, stage, plan)
            elif previous.is_dir() and any(previous.iterdir()) and (incoming.is_file() or not current.is_file()):
                # An older installer recorded no inventory of new-only files it had already moved.
                raise OSError(f"{stage.name}: publicación antigua interrumpida / interrupted legacy code promotion")
            _discard_stage(stage)
        current = active / CODE_REVISION
        return {"revision": current.read_text(encoding="utf-8") if current.is_file() else ""}


def install_code(root: str, stage_dir: str) -> None:
    """Promote a complete archive. A persisted plan lets reconciliation undo a hard cut."""
    active, stage = Path(root).expanduser(), Path(stage_dir).expanduser()
    incoming, previous = stage / "next", stage / "previous"
    with _code_lock(active):
        if not (incoming / CODE_REVISION).is_file():
            raise ValueError("staged code has no revision")
        active.mkdir(parents=True, exist_ok=True)
        active_names = {p.name for p in active.iterdir()}
        old = active_names - CODE_PRESERVED
        new = {p.name for p in incoming.iterdir()} - (CODE_PRESERVED & active_names)
        plan = {"old": sorted(old), "new": sorted(new - {CODE_REVISION}),
                "revision": (incoming / CODE_REVISION).read_text(encoding="utf-8")}
        pending = stage / (CODE_PLAN + ".tmp")
        with pending.open("w", encoding="utf-8") as fh:
            json.dump(plan, fh)
            fh.flush()
            os.fsync(fh.fileno())
        pending.replace(stage / CODE_PLAN)
        previous.mkdir()
        try:
            if CODE_REVISION in old:
                os.replace(active / CODE_REVISION, previous / CODE_REVISION)
            for name in sorted((old | new) - {CODE_REVISION}):
                if name in old:
                    os.replace(active / name, previous / name)
                if name in new:
                    os.replace(incoming / name, active / name)
            os.replace(incoming / CODE_REVISION, active / CODE_REVISION)
        except OSError:
            _rollback_code(active, stage, plan)
            _discard_stage(stage)
            raise
        _discard_stage(stage)


# ====================================================================================== systemd user units (Spark side)
UNIT = """[Unit]
Description={desc} (Hoard Hub placement)
After=network-online.target

[Service]
WorkingDirectory={cwd}
ExecStart={cwd}/venv/bin/python {args}
Environment=PYTHONUNBUFFERED=1
{env}Restart=on-failure
RestartSec=10
TimeoutStopSec=30
MemoryMax={memory}
OOMScoreAdjust=800

[Install]
WantedBy=default.target
"""

# name -> (description, folder, arguments, memory cap, extra environment)
# The apps answer loopback only unless told otherwise; on the Spark they are published on the tailnet (tailscale serve),
# whose names end in .ts.net and only reach the person's own devices.
TAILNET = "*.ts.net"
UNITS = {
    # FAUSTUS_HUB_LINK: where the Hub of the PC is while its tunnel is open (placement_link.py), for the Agora and coordination.
    "faustus": ("Faustus", "faustus", "server_runtime.py serve --port 7000 --token placement", "6G",
                {"FAUSTUS_HUB_LINK": "{stack}/hub-link.json", "HOARD_MAIL_REAL_HUB_URLS": LINK_URL,
                 "HOARD_MAIL_REAL_DATA_DIRS": "{stack}/faustus/data"}),
    "hermes": ("Hermes's Hoard", "hermes", "-m hermes_hoard --no-browser", "2G",
               {"FAUSTUS_DIR": "{stack}/faustus", "HOARD_HUB_URL": LINK_URL, "HOARD_MAIL_REAL_HUB_URLS": LINK_URL,
                "HOARD_MAIL_REAL_DATA_DIRS": "{stack}/hermes/data",
                "HERMES_ALLOWED_HOSTS": TAILNET, "TANTALUS_ALLOWED_HOSTS": TAILNET, "PHILEAS_ALLOWED_HOSTS": TAILNET}),
    "prometheus": ("Prometheus's Hoard", "prometheus", "-m prometheus_hoard --no-browser", "1G",
                   {"HOARD_HUB_URL": LINK_URL, "PROMETHEUS_ALLOWED_HOSTS": TAILNET, "PROMETHEUS_SSH_DIR": "{stack}/prometheus-ssh"}),
}


def units(stack: str) -> list[str]:
    """Write the three unit files; returns the services whose unit changed (they need a restart to take it)."""
    stack = os.path.expanduser(stack)
    unit_dir = Path.home() / ".config" / "systemd" / "user"
    unit_dir.mkdir(parents=True, exist_ok=True)
    changed = []
    for name, (desc, folder, args, memory, env) in UNITS.items():
        env_lines = "".join(f"Environment={k}={v.format(stack=stack)}\n" for k, v in env.items())
        text = UNIT.format(desc=desc, cwd=f"{stack}/{folder}", args=args, memory=memory, env=env_lines)
        path = unit_dir / f"{name}.service"
        if not path.is_file() or path.read_text(encoding="utf-8") != text:
            path.write_text(text, encoding="utf-8")
            changed.append(name)
    if changed:
        run_hidden(["systemctl", "--user", "daemon-reload"], check=False)
    return changed


def svc(action: str, names: list[str]) -> dict:
    names = [n for n in (names or SERVICES) if n in SERVICES]
    if action == "snapshot":
        snapshot = {}
        for name in names:
            snapshot[name] = {}
            for field in ("enabled", "active"):
                state = run_hidden(["systemctl", "--user", f"is-{field}", f"{name}.service"],
                                   capture_output=True, text=True)
                snapshot[name][field] = state.stdout.strip() or state.stderr.strip()
        return snapshot
    if action == "status":
        out = {}
        for n in names:
            r = run_hidden(["systemctl", "--user", "is-active", f"{n}.service"], capture_output=True, text=True)
            out[n] = r.stdout.strip() or r.stderr.strip()
        return out
    if action not in ("start", "stop", "restart", "enable", "enable-runtime", "disable"):
        return {"rc": "2", "error": f"unknown action {action}"}
    options = ["--runtime", "enable"] if action == "enable-runtime" else [action]
    r = run_hidden(["systemctl", "--user", *options, *[f"{n}.service" for n in names]], capture_output=True, text=True)
    return {"rc": str(r.returncode), "error": r.stderr.strip()[-400:]}


def _json_arg(path: str) -> list:
    return json.loads(Path(path).read_text(encoding="utf-8")) if path and path != "-" else []


def main(argv: list[str]) -> int:
    cmd = argv[1] if len(argv) > 1 else ""
    if cmd == "version":
        print(json.dumps({"protocol": HELPER_PROTOCOL}))
    elif cmd == "manifest":
        print(json.dumps(manifest(argv[2], _json_arg(argv[3]) if len(argv) > 3 else [])))
    elif cmd == "pack":
        n = pack(argv[2], _json_arg(argv[3]), argv[4])
        if argv[4] != "-":
            print(json.dumps({"packed": n}))
    elif cmd == "apply":
        print(json.dumps(apply(argv[2], argv[3], _json_arg(argv[4]) if len(argv) > 4 else [])))
    elif cmd == "hashes":
        print(json.dumps(block_hashes(argv[2])))
    elif cmd == "readblocks":
        send_blocks(argv[2], _json_arg(argv[3]), sys.stdout.buffer)
    elif cmd == "writeblocks":
        print(json.dumps({"written": receive_blocks(argv[2], sys.stdin.buffer, int(argv[3]), int(argv[4]))}))
    elif cmd == "patch":
        print(json.dumps(patch(json.loads(Path(argv[2]).read_text(encoding="utf-8")))))
    elif cmd == "reconcile-code":
        print(json.dumps(reconcile_code(argv[2])))
    elif cmd == "install-code":
        if hasattr(signal, "SIGHUP"):
            # After publication starts it can finish locally even if the SSH session drops.
            signal.signal(signal.SIGHUP, signal.SIG_IGN)
        install_code(argv[2], argv[3])
        print(json.dumps({"installed": True}))
    elif cmd == "units":
        print(json.dumps(units(argv[2])))
    elif cmd == "svc":
        print(json.dumps(svc(argv[2], argv[3:])))
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

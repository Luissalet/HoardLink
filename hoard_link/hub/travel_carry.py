"""Carry a folder of data between two machines over one pipe, and prove that what arrived is what left.

Both ends run this file: the PC imports it, the Spark runs it from ``~/hoard-travel/bin`` with the system ``python3``.
Standard library only.

* :func:`manifest` lists a folder: size and modification time of every file, and a checksum of every SQLite database
  (with its journal files), because a database can change without its size or date telling.
* :func:`compare` says which files the other side lacks and which it has too many.
* :func:`send_files` / :func:`receive_files` stream them with a checksum each. A file that changes while it is read ends
  the copy; a file that does not match its checksum never replaces the one that was there.
* :func:`settle` moves a verified set of files into a folder keeping the replaced ones, and can be repeated after a power
  cut until it is done. :func:`unsettle` puts the old ones back.
* :func:`fold_journals` closes the write-ahead log of the databases of a stopped app; :func:`check_databases` asks
  SQLite itself whether each one is whole.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import ntpath
import os
import re
import shutil
import sqlite3
import struct
import sys
import time
from pathlib import Path
from typing import IO, Any, Callable, Iterable, Iterator, Optional

CHUNK = 1 << 20
PART = ".travel-part"
SQLITE_MAGIC = b"SQLite format 3\x00"
SQLITE_NAMES = (".db", ".sqlite", ".sqlite3", ".db3")
SIDECARS = ("-wal", "-shm", "-journal")
#: Never data: atomic-write leftovers, locks, caches of interpreters and what a browser window leaves on one machine.
ALWAYS_LEFT = ["*" + PART, "*.whl", "*.placement-tmp", "*.tmp", "*.lock", "*.pid", "*/__pycache__", "__pycache__", "*/node_modules",
               "node_modules", "browser-profile", "*/browser-profile", "placement-elsewhere.json", "dock-origins.json",
               "Thumbs.db", "desktop.ini"]
#: NTFS keeps 100 ns, ext4 1 ns: the same moment may differ by less than this on the two sides.
SAME_TIME_NS = 1_000_000
_HEAD = struct.Struct(">I")
Meta = list                       # [size, mtime_ns] or [size, mtime_ns, checksum]
Manifest = dict[str, Meta]


class Moved(RuntimeError):
    """Something of the folder changed while it was being copied: the copy does not count, and it can be tried again."""


class CarryError(RuntimeError):
    pass


# ============================================================================================ what is in a folder
def left_out(rel: str, patterns: Iterable[str]) -> bool:
    """The same answer on both sides: capitals never count, whatever the file system says about them."""
    rel = rel.lower()
    for pattern in patterns:
        p = pattern.rstrip("/").lower()
        if rel == p or rel.startswith(p + "/") or fnmatch.fnmatchcase(rel, p) or fnmatch.fnmatchcase(rel, p + "/*"):
            return True
    return False


def database_of(rel: str) -> Optional[str]:
    """The database a file belongs to (itself or the one its journal serves); None for anything else."""
    low = rel.lower()
    for tail in SIDECARS:
        if low.endswith(tail):
            rel, low = rel[:-len(tail)], low[:-len(tail)]
            break
    return rel if low.endswith(SQLITE_NAMES) else None


def checksum(path: str | Path) -> str:
    digest = hashlib.blake2b(digest_size=16)
    with open(path, "rb") as fh:
        while chunk := fh.read(CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def unlimited(path: str | Path, windows: bool = os.name == "nt") -> str:
    """The spelling of a path that Windows does not cut at 260 characters. Without it a longer file is not even seen: the walk
    names it, looking at it says that it does not exist, and it would be left behind without a word."""
    text = str(path)
    return text if not windows or text.startswith("\\\\") else "\\\\?\\" + ntpath.abspath(text)


#: How the usual cache of language and search models calls the folder of each one.
MODEL = "models--"


def travels(root: str | Path, patterns: Iterable[str] = ()) -> Iterator[tuple[str, str]]:
    """``(relative path, path)`` of every file of ``root`` that goes with its app."""
    base, patterns = unlimited(root), [*ALWAYS_LEFT, *patterns]
    for folder, dirs, files in os.walk(base):
        where = os.path.relpath(folder, base).replace(os.sep, "/")
        prefix = "" if where == "." else where + "/"
        dirs[:] = sorted(d for d in dirs if not left_out(prefix + d, patterns) and not os.path.islink(os.path.join(folder, d)))
        if "python.exe" in files or "pyvenv.cfg" in files:           # somebody's Python: it only runs on the machine that has it
            dirs[:] = []
            continue
        if any(name.startswith(MODEL) for name in [*dirs, os.path.basename(folder)]):
            dirs[:] = [name for name in dirs if name != "blobs"]      # the same files as in ``snapshots``, which are links to these
        # The files of a LevelDB store are one thing: without any of them it opens empty, or older, and says nothing.
        rules = ["*" + PART] if "CURRENT" in files and any(name.startswith("MANIFEST-") for name in files) else patterns
        for name in files:
            rel, path = prefix + name, os.path.join(folder, name)
            if not left_out(rel, rules) and (not os.path.islink(path) or _within(path, base)):
                yield rel, path


def _within(link: str, base: str) -> bool:
    """A link to another file of the same data goes as the file it stands for; one that leads outside stays."""
    try:
        whole = os.path.normcase(os.path.realpath(base))
        return os.path.isfile(link) and os.path.commonpath([os.path.normcase(os.path.realpath(link)), whole]) == whole
    except (OSError, ValueError):
        return False


def manifest(root: str | Path, patterns: Iterable[str] = (), *, known: Optional[Manifest] = None) -> Manifest:
    """``{relative path: [size, mtime_ns, checksum?]}``. ``known`` is an earlier manifest of the same folder: a database whose
    size and date have not changed since keeps its checksum (only for folders nobody writes to)."""
    out: Manifest = {}
    for rel, path in travels(root, patterns):
        try:
            st = os.stat(path)
            meta: Meta = [st.st_size, st.st_mtime_ns]
            if database_of(rel) is not None:
                old = (known or {}).get(rel)
                same = old is not None and len(old) > 2 and old[0] == meta[0] and abs(int(old[1]) - meta[1]) < SAME_TIME_NS
                meta.append(old[2] if same else checksum(path))
        except FileNotFoundError:
            continue
        out[rel] = meta
    return out


def same(a: Optional[Meta], b: Optional[Meta]) -> bool:
    if a is None or b is None or a[0] != b[0]:
        return False
    if len(a) > 2 and len(b) > 2:
        return a[2] == b[2]
    return abs(int(a[1]) - int(b[1])) < SAME_TIME_NS


def compare(source: Manifest, target: Manifest) -> tuple[list[str], list[str]]:
    """``(files the target lacks or has different, files only the target has)``. A database and its journals go together."""
    changed = {rel for rel, meta in source.items() if not same(meta, target.get(rel))}
    extra = {rel for rel in target if rel not in source}
    touched = {database_of(rel) for rel in changed | extra} - {None}
    changed |= {rel for rel in source if database_of(rel) in touched}
    return sorted(changed), sorted(extra)


def differences(before: Manifest, now: Manifest) -> list[str]:
    """Files added, changed or gone between two looks at one folder."""
    changed, extra = compare(now, before)
    return sorted({*extra, *(rel for rel in changed if not same(now[rel], before.get(rel)))})


def digest(listing: Manifest) -> str:
    return hashlib.blake2b(json.dumps(listing, sort_keys=True).encode(), digest_size=16).hexdigest()


def size(listing: Manifest) -> int:
    return sum(int(meta[0]) for meta in listing.values())


# ============================================================================================ one pipe
def put_message(out: IO[bytes], message: dict[str, Any]) -> None:
    raw = json.dumps(message, ensure_ascii=False).encode("utf-8")
    out.write(_HEAD.pack(len(raw)) + raw)
    out.flush()


def _exactly(stream: IO[bytes], n: int) -> bytes:
    parts, left = [], n
    while left:
        chunk = stream.read(min(left, CHUNK))
        if not chunk:
            raise CarryError("the connection ended in the middle / la conexión se cortó a mitad")
        parts.append(chunk)
        left -= len(chunk)
    return b"".join(parts)


def get_message(stream: IO[bytes]) -> dict[str, Any]:
    (n,) = _HEAD.unpack(_exactly(stream, _HEAD.size))
    if n > 256 << 20:
        raise CarryError("not a carry message / no es un mensaje de traslado")
    message = json.loads(_exactly(stream, n))
    if message.get("error"):
        raise CarryError(str(message["error"]))
    return message


def send_files(root: str | Path, files: list[str], out: IO[bytes], progress: Optional[Callable[[int], None]] = None) -> int:
    """Stream ``files``; returns the bytes sent. Ends with an error if one of them changes while it is read."""
    sent = 0
    for rel in files:
        path = os.path.join(unlimited(root), *rel.split("/"))
        with open(path, "rb") as fh:
            st = os.fstat(fh.fileno())
            put_message(out, {"file": rel, "size": st.st_size, "mtime": st.st_mtime_ns})
            total, left = hashlib.blake2b(digest_size=16), st.st_size
            while left:
                chunk = fh.read(min(CHUNK, left))
                if not chunk:
                    raise Moved(f"{rel}: changed while it was being copied / cambió mientras se copiaba")
                total.update(chunk)
                out.write(chunk)
                left -= len(chunk)
                sent += len(chunk)
                if progress:
                    progress(len(chunk))
            now = os.fstat(fh.fileno())
            if fh.read(1) or (now.st_size, now.st_mtime_ns) != (st.st_size, st.st_mtime_ns):
                raise Moved(f"{rel}: changed while it was being copied / cambió mientras se copiaba")
        put_message(out, {"checksum": total.hexdigest()})
    put_message(out, {"end": len(files)})
    return sent


_RESERVED = re.compile(r"^(con|prn|aux|nul|com[1-9]|lpt[1-9])(\..*)?$", re.I)


def portable(rel: str) -> str:
    """``rel`` with the names Windows cannot hold written another way (``a:b`` → ``a%3Ab``)."""
    parts = []
    for part in rel.split("/"):
        part = re.sub(r'[<>:"\\|?*\x00-\x1f]', lambda m: f"%{ord(m[0]):02X}", part)
        if part[-1:] in (".", " "):
            part = part[:-1] + f"%{ord(part[-1]):02X}"
        parts.append(("_" + part) if _RESERVED.match(part) else part)
    return "/".join(parts)


def _inside(base: Path, rel: str) -> Path:
    if not rel or rel.startswith("/") or ".." in rel.split("/") or re.match(r"^[A-Za-z]:", rel) and os.name == "nt":
        raise CarryError(f"unexpected file name / nombre de fichero inesperado: {rel}")
    return Path(unlimited(base)).joinpath(*rel.split("/"))


def receive_files(root: str | Path, stream: IO[bytes], progress: Optional[Callable[[int], None]] = None, *,
                  names: Callable[[str], str] = lambda rel: rel) -> dict[str, Any]:
    """Write what :func:`send_files` streams. Each file is complete, checked and dated before it takes its name."""
    base, done, renamed = Path(root), {}, {}
    base.mkdir(parents=True, exist_ok=True)
    while True:
        message = get_message(stream)
        if "end" in message:
            if message["end"] != len(done):
                raise CarryError(f"{len(done)} of {message['end']} files arrived / llegaron {len(done)} de {message['end']} ficheros")
            break
        rel, left = message["file"], int(message["size"])
        name = names(rel)
        if name != rel:
            renamed[rel] = name
        target = _inside(base, name)
        target.parent.mkdir(parents=True, exist_ok=True)
        part, total = target.with_name(target.name + PART), hashlib.blake2b(digest_size=16)
        with open(part, "wb") as fh:
            while left:
                chunk = stream.read(min(CHUNK, left))
                if not chunk:
                    raise CarryError("the connection ended in the middle / la conexión se cortó a mitad")
                total.update(chunk)
                fh.write(chunk)
                left -= len(chunk)
                if progress:
                    progress(len(chunk))
            fh.flush()
            if os.name == "nt" or database_of(rel) is not None:
                os.fsync(fh.fileno())
        if get_message(stream).get("checksum") != total.hexdigest():
            part.unlink(missing_ok=True)
            raise CarryError(f"{rel}: arrived damaged / llegó dañado")
        os.utime(part, ns=(int(message["mtime"]), int(message["mtime"])))
        replace(part, target)
        done[rel] = total.hexdigest()
    if hasattr(os, "sync"):
        os.sync()
    return {"files": done, "renamed": renamed}


def replace(source: str | Path, target: str | Path, tries: int = 100) -> None:
    """``os.replace`` that waits a moment for whoever has the file open just now (Windows refuses meanwhile)."""
    for attempt in range(tries):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if attempt == tries - 1:
                raise
            time.sleep(0.1)


# ============================================================================================ put a verified set in place
def write_json(path: str | Path, value: Any) -> None:
    """Written aside, on the disk for good, then renamed: after a power cut there is the old file or the new one."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + PART)
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(value, fh, ensure_ascii=False, indent=1)
        fh.flush()
        os.fsync(fh.fileno())
    replace(tmp, path)
    if os.name != "nt":
        folder = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(folder)
        finally:
            os.close(folder)


def read_json(path: str | Path, default: Any = None) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return default


def _move(source: Path, target: Path) -> None:
    """Rename, or copy and then remove when the two are on different disks."""
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        replace(source, target)
    except PermissionError:
        raise
    except OSError:
        part = target.with_name(target.name + PART)
        shutil.copy2(source, part)
        with open(part, "r+b") as fh:
            os.fsync(fh.fileno())
        replace(part, target)
        _unlink(source)


def settle(root: str | Path, staged: str | Path, kept: str | Path, files: list[str], gone: list[str]) -> dict[str, int]:
    """Move ``files`` from ``staged`` into ``root`` and take ``gone`` out of it; what was there goes to ``kept``. It can be cut at
    any point and called again: what is still in ``staged`` has not been moved, and what is already in ``kept`` is the
    original, which a second call never replaces."""
    base, src, old, moved, removed = Path(root), Path(staged), Path(kept), 0, 0
    for rel in files:
        source, target, before = _inside(src, rel), _inside(base, rel), _inside(old, rel)
        if source.exists():
            if target.exists() and not before.exists():
                _move(target, before)
            _move(source, target)
            moved += 1
        elif not target.exists():
            raise CarryError(f"{rel}: neither staged nor in place / no está ni preparado ni en su sitio")
    for rel in gone:
        target, before = _inside(base, rel), _inside(old, rel)
        if target.exists():
            if before.exists():
                _unlink(target)
            else:
                _move(target, before)
            removed += 1
    return {"moved": moved, "removed": removed}


def _unlink(path: Path, tries: int = 100) -> None:
    for attempt in range(tries):
        try:
            path.unlink()
            return
        except PermissionError:
            if attempt == tries - 1:
                raise
            time.sleep(0.1)


def unsettle(root: str | Path, kept: str | Path, files: list[str], gone: list[str], new: Iterable[str]) -> None:
    """Undo :func:`settle`, however far it got: the kept files back in their place, and out with the ``new`` ones, which were not
    there before. A file that is neither kept nor new had not been touched yet."""
    base, old, new = Path(root), Path(kept), set(new)
    for rel in [*files, *gone]:
        target, before = _inside(base, rel), _inside(old, rel)
        if before.exists():
            part = target.with_name(target.name + PART)
            part.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(before, part)
            replace(part, target)
        elif rel in new and target.exists():
            _unlink(target)


# ============================================================================================ databases of a stopped app
def databases(root: str | Path, patterns: Iterable[str] = ()) -> list[str]:
    """The files that really are SQLite databases, whatever their name."""
    out, patterns, base = [], [*ALWAYS_LEFT, *patterns], unlimited(root)
    for folder, dirs, files in os.walk(base):
        where = os.path.relpath(folder, base).replace(os.sep, "/")
        prefix = "" if where == "." else where + "/"
        dirs[:] = [d for d in dirs if not left_out(prefix + d, patterns) and not os.path.islink(os.path.join(folder, d))]
        for name in files:
            if left_out(prefix + name, patterns) or name.lower().endswith(SIDECARS):
                continue
            try:
                with open(os.path.join(folder, name), "rb") as fh:
                    if fh.read(16) == SQLITE_MAGIC:
                        out.append(prefix + name)
            except OSError:
                continue
    return sorted(out)


def _connect(path: str | Path, mode: str) -> sqlite3.Connection:
    where = Path(str(path).removeprefix("\\\\?\\")).resolve().as_posix().replace("%", "%25").replace("?", "%3f").replace("#", "%23")
    return sqlite3.connect(f"file:{'' if where.startswith('/') else '/'}{where}?mode={mode}", uri=True, timeout=5)


def fold_journals(root: str | Path, patterns: Iterable[str] = ()) -> list[str]:
    """Write into each database what its write-ahead log still holds, as SQLite does when an app closes properly. Databases that
    refuse travel with their journals; their names are returned."""
    refused = []
    for rel in databases(root, patterns):
        path = _inside(Path(root), rel)
        if not path.with_name(path.name + "-wal").exists():
            continue
        try:
            con = _connect(path, "rw")
            try:
                busy = con.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
                if busy and busy[0]:
                    refused.append(rel)
            finally:
                con.close()
        except sqlite3.Error:
            refused.append(rel)
    return refused


def check_databases(root: str | Path, only: Optional[Iterable[str]] = None, patterns: Iterable[str] = ()) -> dict[str, str]:
    """``{database: what SQLite says}`` for the ones that are not whole; empty when all are."""
    wanted, bad = set(only) if only is not None else None, {}
    for rel in databases(root, patterns):
        if wanted is not None and rel not in wanted:
            continue
        try:
            con = _connect(_inside(Path(root), rel), "ro")
            try:
                said = con.execute("PRAGMA quick_check(3)").fetchall()
            finally:
                con.close()
            if [row[0] for row in said] != ["ok"]:
                bad[rel] = "; ".join(str(row[0]) for row in said)[:300]
        except sqlite3.Error as exc:
            if "no such module" not in str(exc) and "unknown tokenizer" not in str(exc):
                bad[rel] = str(exc)[:300]
    return bad


def in_use(root: str | Path, patterns: Iterable[str] = ()) -> list[str]:
    """Databases of ``root`` that some process has open now (the app did not close, or another program reads them)."""
    if sys.platform == "win32":
        return [rel for rel in [*databases(root, patterns), *_browser_stores(root, patterns)] if _held_windows(str(_inside(Path(root), rel)))]
    return sorted(holders(root, patterns))


def holders(root: str | Path, patterns: Iterable[str] = ()) -> dict[str, set[int]]:
    """On Linux, the databases of ``root`` that are open and the processes that have them."""
    names, held = [*databases(root, patterns), *_browser_stores(root, patterns)], {}
    paths = {os.path.realpath(_inside(Path(root), rel)): rel for rel in names}
    for pid in (p for p in os.listdir("/proc") if p.isdigit() and int(p) != os.getpid()) if os.path.isdir("/proc") else ():
        try:
            for fd in os.listdir(f"/proc/{pid}/fd"):
                target = os.readlink(f"/proc/{pid}/fd/{fd}")
                if target in paths:
                    held.setdefault(paths[target], set()).add(int(pid))
        except OSError:
            continue
    return held


def _browser_stores(root: str | Path, patterns: Iterable[str]) -> list[str]:
    """The lock of each LevelDB folder: what a desktop app keeps in its page (Writer's books) lives there, and whoever has it
    open holds that file."""
    out, patterns, base = [], [*ALWAYS_LEFT, *patterns], unlimited(root)
    for folder, dirs, files in os.walk(base):
        where = os.path.relpath(folder, base).replace(os.sep, "/")
        prefix = "" if where == "." else where + "/"
        dirs[:] = [d for d in dirs if not left_out(prefix + d, patterns) and not os.path.islink(os.path.join(folder, d))]
        if "LOCK" in files and "CURRENT" in files:
            out.append(prefix + "LOCK")
    return out


def _held_windows(path: str) -> bool:
    """Open it asking for nobody else to have it open; refused while somebody has. Nothing is changed."""
    import ctypes
    from ctypes import wintypes

    api = ctypes.WinDLL("kernel32", use_last_error=True)
    api.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD,
                                wintypes.HANDLE]
    api.CreateFileW.restype = wintypes.HANDLE
    handle = api.CreateFileW(unlimited(path), 0x80000000, 0, None, 3, 0x80, None)
    if handle in (None, wintypes.HANDLE(-1).value):
        return ctypes.get_last_error() in (32, 33)
    api.CloseHandle.argtypes = [wintypes.HANDLE]
    api.CloseHandle(handle)
    return False


# ============================================================================================ the two ends of a copy
def give(root: str | Path, patterns: Iterable[str], stream_in: IO[bytes], stream_out: IO[bytes],
         progress: Optional[Callable[[int, int], None]] = None, *, before: Optional[Manifest] = None) -> dict[str, Any]:
    """The side that has the data. Sends its list, then the files the other side asks for, then checks that nothing moved
    meanwhile. ``progress(done, total)``."""
    mine = manifest(root, patterns) if before is None else before
    put_message(stream_out, {"manifest": mine})
    asked = get_message(stream_in)
    files, total, done = asked["send"], sum(int(mine[rel][0]) for rel in asked["send"]), 0

    def step(n: int) -> None:
        nonlocal done
        done += n
        if progress:
            progress(done, total)
    if progress:
        progress(0, total)
    sent = send_files(root, files, stream_out, step)
    moved = differences(mine, manifest(root, patterns, known=mine))
    put_message(stream_out, {"moved": moved[:20]})
    if moved:
        raise Moved(f"{', '.join(moved[:5])} changed during the copy / {', '.join(moved[:5])}: ha cambiado durante la copia")
    answer = get_message(stream_in)
    return {**answer, "sent": sent, "asked": len(files), "manifest": mine}


def take(root: str | Path, patterns: Iterable[str], stream_in: IO[bytes], stream_out: IO[bytes],
         progress: Optional[Callable[[int, int], None]] = None, *, staged: Optional[str | Path] = None,
         aside: Optional[str | Path] = None, mine: Optional[Manifest] = None,
         names: Callable[[str], str] = lambda rel: rel) -> dict[str, Any]:
    """The side that lacks it. With ``staged`` the new files wait there and ``root`` is not touched (the caller settles them
    later); without it they go straight into ``root`` and what is left over moves to ``aside``."""
    theirs = get_message(stream_in)["manifest"]
    have = manifest(root, patterns) if mine is None else mine
    changed, extra = compare(theirs, have)
    # An interrupted copy goes on where it was: a file only takes its name in ``staged`` once its checksum is right.
    waiting = manifest(staged) if staged is not None else {}
    send = [rel for rel in changed if not same(theirs[rel], waiting.get(names(rel)))]
    total, done = sum(int(theirs[rel][0]) for rel in send), 0

    def step(n: int) -> None:
        nonlocal done
        done += n
        if progress:
            progress(done, total)
    put_message(stream_out, {"send": send})
    got = receive_files(staged if staged is not None else root, stream_in, step, names=names)
    moved = get_message(stream_in)["moved"]
    if moved:
        raise CarryError("changed during the copy / cambió durante la copia: " + ", ".join(moved[:5]))
    for rel in send:
        if len(theirs[rel]) > 2 and got["files"][rel] != theirs[rel][2]:
            raise CarryError(f"{rel}: changed during the copy / cambió durante la copia")
    if staged is None:
        for rel in extra:
            target = _inside(Path(root), rel)
            if aside is not None:
                keep = _inside(Path(aside), rel)
                keep.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(target), str(keep))
            else:
                _unlink(target)
        changed2, extra2 = compare(theirs, manifest(root, patterns))
        if changed2 or extra2:
            raise CarryError("the copy does not match / la copia no coincide: " + ", ".join([*changed2, *extra2][:5]))
        if hasattr(os, "sync"):
            os.sync()
    put_message(stream_out, {"ok": True, "files": len(theirs), "bytes": size(theirs)})
    return {"ok": True, "manifest": theirs, "changed": changed, "extra": extra, "new": [rel for rel in changed if rel not in have],
            "received": len(send), "bytes": total, "renamed": got["renamed"]}

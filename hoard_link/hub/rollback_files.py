"""The files half of a rollback (``rollback.py``): what an app keeps in a folder, one compressed copy of it, and putting
other contents in that folder in steps that an interruption can only leave undone or done.

What goes in the copy depends on what can be damaged by a program that opens it:

* ``db``: a SQLite database, copied with SQLite's own backup (``sqlkit.copy_database``), also while it is open.
* ``unit``: the files of a LevelDB folder (the storage of a browser window), which only mean something together.
* ``file``: anything else that is small. Its contents are in the copy.
* ``heavy``: what an app writes once and does not touch again (video, images, meshes, model weights) and anything big. Only
  its name, size, date and a fingerprint are noted, plus a hard link when the copy is on the same volume: it takes no space
  and the file comes back if the app removes it.

Logs, caches, browser profiles and environments are left out and never touched.

Standard library only: it also runs on its own and on a Spark.
"""

from __future__ import annotations

import errno
import fnmatch
import hashlib
import json
import os
import re
import shutil
import sqlite3
import stat
import tempfile
import time
import zipfile
import zlib
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, Optional

from ..atomic import replace_with_retry
from ..sqlkit import copy_database
from .backup import DEFAULT_EXCLUDE

WINDOWS = os.name == "nt"
SIDECARS = ("-wal", "-shm", "-journal")
#: A bigger file is noted, not copied.
SMALL = 32 << 20
#: Zips are closed at this many files or bytes, so an interruption costs little and several can be written at once.
PART_FILES = 1500
PART_BYTES = 192 << 20
CHUNK = 1 << 20

#: Names of folders and files that stay out: they are not the person's work and each version makes its own.
SKIP = [p for p in DEFAULT_EXCLUDE if ("/" not in p and not p.startswith("*-") or p in ("*_cache", "*-cache")) and p != "legacy-material"] + [
    "node_modules", "Cache", "Code Cache", "GPUCache", "Dawn*Cache", "GrShaderCache", "ShaderCache", "Crashpad",
    "blob_storage", "CacheStorage", "ScriptCache", "Network", "*.pid", "models", "ollama", "ollama-*", "*.placement-tmp"]
#: Written once by the app, or by the person, and big or many: listed and linked.
HEAVY = frozenset(("." + s) for s in (
    "mp4 mkv mov webm avi m4v ts mpg mpeg wav mp3 flac ogg opus m4a aac aiff mid sf2 png jpg jpeg webp gif bmp tif tiff avif heic "
    "exr hdr psd kra stl 3mf obj glb gltf ply fbx blend blend1 usd usdz dae step stp vox npz gcode bgcode safetensors gguf "
    "onnx pt pth ckpt tflite zip 7z rar tar gz xz zst whl iso exe msi dll pyd so dylib node jar wasm ttf otf woff woff2").split())
#: Nobody writes again on what is in these folders: a second name is enough, whatever it is.
SETTLED = re.compile(r"(^|/)(legacy-material|\.git/(objects|lfs))/")
#: Suffixes that are never a SQLite file, so that nobody opens thousands of images to look.
PLAIN = HEAVY | frozenset("." + s for s in "json jsonl txt md log csv tsv html css js mjs cjs map xml yaml yml toml svg py pdf docx "
                                           "xlsx pptx srt vtt ics lock url tmp ldb".split())
#: Contents that zip cannot make smaller.
PACKED = HEAVY - frozenset("." + s for s in "wav bmp tif tiff obj ply stl gltf dae step stp gcode exe dll pyd so node".split()) | {
    ".pdf", ".docx", ".xlsx", ".pptx", ".ldb"}
#: A copy that some earlier update left beside a database.
OLD_COPY = re.compile(r"(^|[/._-])(backups?|bak|before|copia|legacy|old)([/._-]|$)", re.I)
VERSION_TABLES = re.compile(r"^(schema_?(version|migrations?|info)|migrations?|_migrations|db_version|alembic_version|user_version)$", re.I)


class NoRoom(OSError):
    """The disk has no room for the next step. Nothing that was there has been touched."""

    def __init__(self, message: str = ""):
        super().__init__(errno.ENOSPC, message or os.strerror(errno.ENOSPC))


class Damaged(Exception):
    """A piece of the copy is missing or is not what was written."""


class Busy(OSError):
    """Another program holds a file that has to change."""

    def __init__(self, path: str, holders: Iterable[str] = ()):
        self.path, self.holders = path, list(holders)
        super().__init__(errno.EBUSY, ", ".join(self.holders) or os.strerror(errno.EBUSY), path)


def is_full(exc: BaseException) -> bool:
    return isinstance(exc, OSError) and (exc.errno in (errno.ENOSPC, errno.EDQUOT) or getattr(exc, "winerror", None) in (39, 112))


# ------------------------------------------------------------------------------------------------------------ paths and moves

def far(path: "str | os.PathLike[str]") -> str:
    """The absolute path, in the form Windows needs when it may be longer than 260 characters."""
    text = os.path.abspath(os.fspath(path))
    if not WINDOWS or text.startswith("\\\\?\\"):
        return text
    return "\\\\?\\UNC\\" + text[2:] if text.startswith("\\\\") else "\\\\?\\" + text


def join(root: str, rel: str) -> str:
    return far(os.path.join(root, *rel.split("/")))


def same_name(rel: str) -> str:
    """The key of a relative path: Windows does not tell capitals apart."""
    return rel.lower() if WINDOWS else rel


def volume(path: "str | os.PathLike[str]") -> int:
    """The volume of a path, or of the nearest folder above it that exists."""
    p = os.path.abspath(os.fspath(path))
    while not os.path.exists(p):
        up = os.path.dirname(p)
        if up == p:
            break
        p = up
    return os.stat(p).st_dev


def free_bytes(path: "str | os.PathLike[str]") -> int:
    p = os.path.abspath(os.fspath(path))
    while not os.path.isdir(p):
        p = os.path.dirname(p)
    return shutil.disk_usage(p).free


def _held(exc: OSError) -> bool:
    return isinstance(exc, PermissionError) or getattr(exc, "winerror", None) in (5, 32, 33)


def move(src: str, dst: str, *, patience: float = 20.0) -> None:
    """Rename within a volume, never over something. On Windows another program (an antivirus, an indexer, a backup) can
    hold a file for a moment: wait for it before giving up with :class:`Busy`."""
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    deadline, pause = time.monotonic() + patience, 0.05
    while True:
        if os.path.lexists(dst):
            raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), dst)
        try:
            os.rename(src, dst)
            return
        except OSError as exc:
            if not WINDOWS or not _held(exc):
                raise
            if time.monotonic() >= deadline:
                raise Busy(src, who_holds(src)) from exc
        time.sleep(pause)
        pause = min(0.5, pause * 2)


def who_holds(path: str) -> list[str]:
    """The programs with ``path`` open, by name (Windows, through the Restart Manager); an empty list when unknown."""
    if not WINDOWS:
        return []
    try:
        import ctypes
        from ctypes import wintypes

        class Unique(ctypes.Structure):
            _fields_ = [("pid", wintypes.DWORD), ("start", wintypes.FILETIME)]

        class Info(ctypes.Structure):
            _fields_ = [("process", Unique), ("name", wintypes.WCHAR * 256), ("service", wintypes.WCHAR * 64), ("type", ctypes.c_int),
                        ("status", wintypes.ULONG), ("session", wintypes.DWORD), ("restartable", wintypes.BOOL)]

        manager = ctypes.WinDLL("rstrtmgr")  # type: ignore[attr-defined]
        session, key = wintypes.DWORD(), ctypes.create_unicode_buffer(33)
        if manager.RmStartSession(ctypes.byref(session), 0, key):
            return []
        try:
            names = (wintypes.LPCWSTR * 1)(path[4:] if path.startswith("\\\\?\\") else path)
            if manager.RmRegisterResources(session, 1, names, 0, None, 0, None):
                return []
            needed, count, reasons = wintypes.UINT(), wintypes.UINT(16), wintypes.DWORD()
            rows = (Info * 16)()
            if manager.RmGetList(session, ctypes.byref(needed), ctypes.byref(count), rows, ctypes.byref(reasons)):
                return []
            return [f"{rows[i].name} ({rows[i].process.pid})" for i in range(count.value)]
        finally:
            manager.RmEndSession(session)
    except (OSError, AttributeError):
        return []


def is_held(path: str) -> bool:
    """Whether a file cannot be moved right now. Windows answers when the file is renamed to its own name."""
    if not WINDOWS or not os.path.lexists(path):
        return False
    try:
        os.rename(path, path)
        return False
    except OSError as exc:
        return _held(exc)


def flush(path: str) -> None:
    """Have the contents on the disk before a rename says they are there."""
    try:
        with open(path, "rb+") as fh:
            os.fsync(fh.fileno())
    except OSError as exc:
        if is_full(exc):
            raise NoRoom() from exc


def remove_tree(folder: "str | os.PathLike[str]") -> list[str]:
    """Delete a folder of ours, read-only files and long paths included. What could not be deleted is returned."""
    left: list[str] = []

    def again(_call: Any, path: str, info: Any) -> None:
        exc = info[1] if isinstance(info, tuple) else info
        if isinstance(exc, FileNotFoundError):
            return
        try:
            mode = os.stat(path).st_mode
            os.chmod(path, mode | stat.S_IWRITE)
            (os.rmdir if os.path.isdir(path) and not os.path.islink(path) else os.unlink)(path)
        except OSError:
            left.append(path)

    if os.path.isdir(far(folder)):
        kw = {"onexc": again} if "onexc" in shutil.rmtree.__code__.co_varnames else {"onerror": again}
        shutil.rmtree(far(folder), **kw)        # type: ignore[arg-type]
    return left


# ----------------------------------------------------------------------------------------------------------------- the listing

def _pattern(names: Iterable[str]) -> "re.Pattern[str]":
    return re.compile("|".join(fnmatch.translate(n) for n in names) or r"(?!)")


_SKIP = _pattern(SKIP)


def _is_sqlite(path: str) -> bool:
    try:
        with open(path, "rb") as fh:
            return fh.read(16) == b"SQLite format 3\x00"
    except OSError:
        return False


def _browser_profile(names: set[str]) -> bool:
    return "Local State" in names and bool(names & {"Default", "Last Version", "First Run"})


class Listing:
    """What a folder holds: ``entries`` by relative path (``/`` between names) with ``k`` kind, ``s`` size and ``m`` date in
    nanoseconds; for a database ``w``, the size and date of its ``-wal``, and ``x``, the sidecars it has."""

    def __init__(self, root: str):
        self.root = root
        self.entries: dict[str, dict[str, Any]] = {}
        self.skipped = 0
        self.links: list[str] = []
        self.errors: list[str] = []

    def of(self, *kinds: str) -> dict[str, dict[str, Any]]:
        return {rel: e for rel, e in self.entries.items() if e["k"] in kinds}


def scan(root: str, *, skip: Iterable[str] = (), only: Optional[Iterable[str]] = None, everything: bool = False, by_name: bool = False) -> Listing:
    """List a folder without following links. ``skip`` adds names, or paths from the root, to leave out; ``only`` looks at
    those paths alone and ``everything`` calls every file ``file`` (a built interface is copied whole, images included).
    With ``by_name`` no file is opened, to measure: a database is what is called one."""
    out = Listing(root)
    skip = [s.strip("/") for s in skip]
    names_out, paths_out = _pattern([s for s in skip if "/" not in s]), {same_name(s) for s in skip if "/" in s}
    stack: list[tuple[str, Optional[str]]] = []
    if only is None:
        stack.append(("", None))
    else:
        for rel in only:
            full = join(root, rel)
            if os.path.isdir(full):
                stack.append((rel, None))
            elif os.path.isfile(full):
                st = os.stat(full)
                out.entries[rel] = {"k": "file", "s": st.st_size, "m": st.st_mtime_ns}
    while stack:
        folder, unit = stack.pop()
        try:
            with os.scandir(join(root, folder) if folder else far(root)) as it:
                items = list(it)
        except OSError as exc:
            if folder or not isinstance(exc, FileNotFoundError):
                out.errors.append(f"{folder or '.'}: {exc.strerror or exc}")
            continue
        names = {e.name for e in items}
        if folder and not everything and _browser_profile(names):
            out.skipped += 1
            continue
        if unit is None and "CURRENT" in names and any(n.startswith("MANIFEST-") for n in names) and not everything:
            unit = folder or "."
        for item in items:
            rel = f"{folder}/{item.name}" if folder else item.name
            if (item.name in ("LOCK", "LOG", "LOG.old") if unit is not None else
                    not everything and _SKIP.match(item.name) or names_out.match(item.name) or same_name(rel) in paths_out):
                out.skipped += 1
                continue
            try:
                st = item.stat(follow_symlinks=False)
                if item.is_symlink() or getattr(st, "st_file_attributes", 0) & 0x400:
                    out.links.append(rel)
                    continue
                if stat.S_ISDIR(st.st_mode):
                    # What a page stores in files goes with the database that names them.
                    inner = f"{rel[:-5]}.leveldb" if unit is None and item.name.endswith(".indexeddb.blob") else unit
                    stack.append((rel, inner))
                    continue
                if not stat.S_ISREG(st.st_mode):
                    continue
                if unit is not None:
                    out.entries[rel] = {"k": "unit", "s": st.st_size, "m": st.st_mtime_ns, "u": unit}
                    continue
                if everything:
                    out.entries[rel] = {"k": "file", "s": st.st_size, "m": st.st_mtime_ns}
                    continue
                if SETTLED.search(rel):
                    out.entries[rel] = {"k": "heavy", "s": st.st_size, "m": st.st_mtime_ns}
                    continue
                base = next((item.name[:-len(end)] for end in SIDECARS if item.name.endswith(end)), None)
                if base is not None and base in names:
                    continue                                    # noted with its database
                entry = {"k": "file", "s": st.st_size, "m": st.st_mtime_ns}
                ext = os.path.splitext(item.name)[1].lower()
                sides = [end for end in SIDECARS if item.name + end in names]
                if sides or (st.st_size >= 512 and st.st_size % 512 == 0 and ext not in PLAIN and (
                        ext in (".db", ".sqlite", ".sqlite3", ".db3") if by_name else _is_sqlite(item.path))):
                    entry["k"] = "db"
                    _look_at_db(item.path, entry, sides)
                    if not sides and st.st_size > SMALL and OLD_COPY.search(rel) and time.time() - st.st_mtime > 2 * 86400:
                        entry["k"] = "heavy"
                elif ext in HEAVY or st.st_size > SMALL:
                    entry["k"] = "heavy"
                out.entries[rel] = entry
            except FileNotFoundError:
                continue
            except OSError as exc:
                out.errors.append(f"{rel}: {exc.strerror or exc}")
    return out


def _look_at_db(path: str, entry: dict[str, Any], sides: Iterable[str]) -> None:
    """The dates of a database and its journal as they are now. A folder listing on Windows is late for open files."""
    st = os.stat(path)
    entry.update(s=st.st_size, m=st.st_mtime_ns, x=sorted(sides))
    entry.pop("w", None)
    if "-wal" in entry["x"]:
        try:
            wal = os.stat(path + "-wal")
            if wal.st_size:
                entry["w"] = [wal.st_size, wal.st_mtime_ns]
        except OSError:
            pass


def fingerprint(path: str, size: int) -> str:
    """The beginning, the middle and the end of a big file: enough to know it is still the same one."""
    h = hashlib.blake2b(str(size).encode(), digest_size=12)
    with open(path, "rb") as fh:
        for at in (0, max(0, size // 2 - 32768), max(0, size - 65536)):
            fh.seek(at)
            h.update(fh.read(65536))
    return h.hexdigest()


def crc_of(path: str) -> int:
    crc = 0
    with open(path, "rb") as fh:
        while chunk := fh.read(CHUNK):
            crc = zlib.crc32(chunk, crc)
    return crc


# -------------------------------------------------------------------------------------------------------------- writing the copy

def write_part(path: "str | os.PathLike[str]", fill: Callable[[zipfile.ZipFile], Any]) -> Any:
    """One zip of the copy. It is read back before it gets its name, so a part is there whole or it is not there."""
    final = far(path)
    tmp = final + ".part"
    os.makedirs(os.path.dirname(final), exist_ok=True)
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, allowZip64=True, compresslevel=1) as z:
            result = fill(z)
        with zipfile.ZipFile(tmp) as z:
            bad = z.testzip()
        if bad:
            raise Damaged(f"{os.path.basename(final)}: {bad}")
        flush(tmp)
        replace_with_retry(tmp, final)
        return result
    except BaseException as exc:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        if is_full(exc) and not isinstance(exc, NoRoom):
            raise NoRoom() from exc
        raise


def _add(z: zipfile.ZipFile, path: str, name: str) -> dict[str, Any]:
    """Put a file in a zip, streaming, and return what was read: its size, date, mode and checksum."""
    with open(path, "rb") as fh:
        st = os.fstat(fh.fileno())
        info = zipfile.ZipInfo(name, time.localtime(max(st.st_mtime, 315619200))[:6])
        info.compress_type = zipfile.ZIP_STORED if os.path.splitext(name)[1].lower() in PACKED else zipfile.ZIP_DEFLATED
        info.file_size = st.st_size
        crc = size = 0
        with z.open(info, "w", force_zip64=st.st_size > 1 << 30) as out:
            while chunk := fh.read(CHUNK):
                out.write(chunk)
                crc = zlib.crc32(chunk, crc)
                size += len(chunk)
    got = {"s": size, "m": st.st_mtime_ns, "c": crc}
    if not WINDOWS and stat.S_IMODE(st.st_mode) not in (0o644, 0o664):
        got["o"] = stat.S_IMODE(st.st_mode)
    return got


def _quiet(path: str, entry: dict[str, Any]) -> bool:
    try:
        st = os.stat(path)
    except OSError:
        return False
    return st.st_size == entry["s"] and st.st_mtime_ns == entry["m"]


def keep_files(root: str, rels: list[str], part: "str | os.PathLike[str]") -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
    """Copy small files to a zip. Returns what was kept and, by path, why something was not."""
    name = os.path.basename(os.fspath(part))
    kept: dict[str, dict[str, Any]] = {}
    lost: dict[str, str] = {}

    def fill(z: zipfile.ZipFile) -> None:
        for n, rel in enumerate(rels):
            path = join(root, rel)
            for attempt in range(4):
                inside = f"{n}-{attempt}" if attempt else str(n)
                try:
                    got = _add(z, path, inside + os.path.splitext(rel)[1].lower())
                except FileNotFoundError:
                    lost[rel] = "gone"
                    break
                except PermissionError:
                    lost[rel] = "open"
                except OSError as exc:
                    if is_full(exc):
                        raise
                    lost[rel] = exc.strerror or str(exc)
                else:
                    kept[rel] = {"k": "file", **got, "p": name, "n": inside + os.path.splitext(rel)[1].lower()}
                    lost.pop(rel, None)
                    if _quiet(path, got):
                        break
                    lost[rel] = "changing"                     # written while it was read: read it again
                time.sleep(0.05 * (attempt + 1))

    write_part(part, fill)
    return kept, lost


def keep_unit(root: str, rels: list[str], part: "str | os.PathLike[str]") -> tuple[dict[str, dict[str, Any]], bool]:
    """Copy the files of one LevelDB. Its log only grows, so what must not change while they are read is the rest. The second
    value says whether they stood still; a unit that did not has to be copied again with the app closed."""
    name = os.path.basename(os.fspath(part))
    kept: dict[str, dict[str, Any]] = {}

    def look() -> dict[str, tuple[int, int]]:
        folder = {os.path.dirname(rel) for rel in rels}
        seen = {}
        for f in folder:
            try:
                with os.scandir(join(root, f)) as it:
                    for e in it:
                        if e.is_file(follow_symlinks=False) and not e.name.endswith(".log") and e.name not in ("LOCK", "LOG", "LOG.old"):
                            st = os.stat(e.path)
                            seen[f"{f}/{e.name}" if f else e.name] = (st.st_size, st.st_mtime_ns)
            except OSError:
                pass
        return seen

    steady = True
    for attempt in range(5):
        before = look()
        wanted = sorted({*before, *(r for r in rels if r.endswith(".log"))})

        def fill(z: zipfile.ZipFile) -> None:
            kept.clear()
            for n, rel in enumerate(wanted):
                inside = str(n) + os.path.splitext(rel)[1].lower()
                try:
                    kept[rel] = {"k": "unit", **_add(z, join(root, rel), inside), "p": name, "n": inside}
                except FileNotFoundError:
                    pass
        try:
            write_part(part, fill)
            steady = look() == before and set(before) <= set(kept)
        except PermissionError:
            steady = False
        if steady:
            break
        time.sleep(0.4 * (attempt + 1))
    return kept, steady


def keep_database(path: str, rel: str, entry: dict[str, Any], part: "str | os.PathLike[str]") -> dict[str, Any]:
    """Copy one database, open or not, to a zip of its own. ``entry`` gets what is needed to know later whether it changed:
    its dates, the shape of its tables and how many rows each one had."""
    name = os.path.basename(os.fspath(part))
    tmp = Path(far(part) + ".db")
    os.makedirs(tmp.parent, exist_ok=True)
    entry = {**entry, "p": name, "n": "0.db"}
    _look_at_db(path, entry, [end for end in SIDECARS if os.path.lexists(path + end)])
    try:
        try:
            copy_database(_plain(path), _plain(str(tmp)))
            entry.update(describe(_plain(str(tmp))))
            got = write_part(part, lambda z: _add(z, str(tmp), "0.db"))
            entry.update(d=got["s"], c=got["c"])
        except (sqlite3.DatabaseError, TimeoutError) as exc:
            if isinstance(exc, sqlite3.OperationalError) and not _raw_is_possible(exc):
                raise
            entry.update(_keep_raw(path, part, name), raw=str(exc)[:200])
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass
    return entry


def _plain(path: str) -> str:
    """SQLite takes a URI, which has no form for the long-path prefix; a short enough path goes without it."""
    if path.startswith("\\\\?\\") and not path.startswith("\\\\?\\UNC\\") and len(path) < 256:
        return path[4:]
    return path


def _raw_is_possible(exc: sqlite3.OperationalError) -> bool:
    return getattr(exc, "sqlite_errorcode", 0) & 0xFF in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED, sqlite3.SQLITE_CANTOPEN,
                                                          sqlite3.SQLITE_ERROR)


def _keep_raw(path: str, part: "str | os.PathLike[str]", name: str) -> dict[str, Any]:
    """A database that SQLite cannot copy (encrypted, damaged, held by its app): its files as they are, if they stand still."""
    ends = ["", *(end for end in SIDECARS if os.path.lexists(path + end) and end != "-shm")]
    for attempt in range(5):
        look = lambda: [(os.stat(path + end).st_size, os.stat(path + end).st_mtime_ns) for end in ends]  # noqa: E731
        before = look()
        got = write_part(part, lambda z: [_add(z, path + end, f"0.db{end}") for end in ends])
        if look() == before:
            return {"n": "0.db", "d": sum(g["s"] for g in got), "c": got[0]["c"], "r": ends[1:]}
        time.sleep(0.4 * (attempt + 1))
    raise TimeoutError(f"{os.path.basename(path)} is locked by its app")


def describe(path: str, budget_s: float = 6.0) -> dict[str, Any]:
    """``h``, the shape of a database (its tables and the version it says it is), and ``t``, the rows of each table and its
    last rowid."""
    conn = sqlite3.connect(Path(path).absolute().as_uri() + "?mode=ro&immutable=1", uri=True)
    deadline = time.monotonic() + budget_s
    conn.set_progress_handler(lambda: time.monotonic() > deadline, 20000)
    try:
        rows, h = _shape(conn)
        tables: dict[str, Any] = {}
        for kind, name, _table, sql in rows:
            if kind != "table" or name.startswith("sqlite_") or (sql or "").upper().startswith("CREATE VIRTUAL"):
                continue
            quoted = '"' + name.replace('"', '""') + '"'
            try:
                last = None if "WITHOUT ROWID" in (sql or "").upper() else conn.execute(f"SELECT max(rowid) FROM {quoted}").fetchone()[0]
                tables[name] = [conn.execute(f"SELECT count(*) FROM {quoted}").fetchone()[0], last]
            except sqlite3.OperationalError:
                tables[name] = [None, None]                     # too long to count, or a module this SQLite does not have
        return {"h": h, "t": tables}
    finally:
        conn.close()


def _shape(conn: sqlite3.Connection) -> tuple[list[tuple[Any, ...]], str]:
    """What a database says it is made of, and a digest of it with the version it says it is."""
    rows = conn.execute("SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY type, name").fetchall()
    h = hashlib.blake2b(digest_size=12)
    for row in rows:
        h.update(repr((row[0], row[1], row[2], " ".join((row[3] or "").split()))).encode("utf-8", "surrogatepass"))
    h.update(str(conn.execute("PRAGMA user_version").fetchone()[0]).encode())
    for kind, name, _table, _sql in rows:
        if kind == "table" and VERSION_TABLES.match(name):
            quoted = '"' + name.replace('"', '""') + '"'
            h.update(repr(conn.execute(f"SELECT * FROM {quoted} LIMIT 500").fetchall()).encode("utf-8", "surrogatepass"))
    return rows, h.hexdigest()


def shape_of(path: str) -> str:
    """The digest of a database that may be open, without copying it when it lets itself be read."""
    try:
        conn = sqlite3.connect(Path(_plain(path)).absolute().as_uri() + "?mode=ro", uri=True, timeout=5)
        try:
            return _shape(conn)[1]
        finally:
            conn.close()
    except sqlite3.Error:
        with tempfile.TemporaryDirectory(prefix="hoard-shape-") as folder:
            copy = os.path.join(folder, "0.db")
            copy_database(_plain(path), copy, check=False)
            return describe(copy, 1.0)["h"]


def batches(rels: Iterable[tuple[str, int]]) -> Iterator[list[str]]:
    """Split files among zips."""
    batch: list[str] = []
    total = 0
    for rel, size in rels:
        if batch and (len(batch) >= PART_FILES or total + size > PART_BYTES):
            yield batch
            batch, total = [], 0
        batch.append(rel)
        total += size
    if batch:
        yield batch


def link_heavy(root: str, rels: Iterable[str], folder: str) -> set[str]:
    """Give each file a second name inside the copy. Returns the ones that have it; the disk may not know how."""
    done: set[str] = set()
    for rel in rels:
        dst = join(folder, rel)
        try:
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            os.link(join(root, rel), dst)
            done.add(rel)
        except FileExistsError:
            done.add(rel)
        except OSError as exc:
            if is_full(exc) or exc.errno in (errno.EXDEV, errno.EPERM, errno.ENOTSUP) or getattr(exc, "winerror", None) in (1, 17, 50):
                break
    return done


# ------------------------------------------------------------------------------------------------------- changing what is there

def take_out(parts: str, entry: dict[str, Any], dst: str) -> None:
    """Write one file of the copy at ``dst`` with its date, and check it is what was kept."""
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    try:
        with zipfile.ZipFile(join(parts, entry["p"])) as z:
            for end in ("", *entry.get("r", ())):
                crc = 0
                with z.open(entry["n"] + end) as src, open(dst + end, "wb") as out:
                    while chunk := src.read(CHUNK):
                        out.write(chunk)
                        crc = zlib.crc32(chunk, crc)
                    out.flush()
                    os.fsync(out.fileno())
                if not end and crc != entry["c"]:
                    raise Damaged(f"{entry['p']}: {entry['n']}")
    except (KeyError, zipfile.BadZipFile, zlib.error, EOFError, FileNotFoundError) as exc:
        raise Damaged(f"{entry['p']}: {exc}") from exc
    except OSError as exc:
        if is_full(exc):
            raise NoRoom() from exc
        raise
    if entry.get("o") is not None:
        os.chmod(dst, entry["o"])
    os.utime(dst, ns=(entry["m"], entry["m"]))


def _copy(src: str, dst: str) -> None:
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    try:
        shutil.copy2(src, dst)
    except OSError as exc:
        if is_full(exc):
            raise NoRoom() from exc
        raise
    flush(dst)


class Swap:
    """Put other contents in a folder, one rename at a time.

    What has to leave goes to ``aside`` and what has to be there is prepared in ``stage`` before anything moves; both are on
    the volume of the folder. ``swap.json`` lists the steps before the first one. Where each file is tells how far a step got,
    so :meth:`apply` and :meth:`revert` can be called again after an interruption and only do what is left.
    """

    def __init__(self, work: "str | os.PathLike[str]", root: str = ""):
        self.work = far(work)
        self.root = root
        self.steps: list[dict[str, Any]] = []
        self.before: dict[str, dict[str, Any]] = {}
        self.notes: dict[str, list[str]] = {}

    # ---- the plan
    @property
    def aside(self) -> str:
        return os.path.join(self.work, "aside")

    @property
    def stage(self) -> str:
        return os.path.join(self.work, "stage")

    @classmethod
    def load(cls, work: "str | os.PathLike[str]") -> Optional["Swap"]:
        try:
            with open(os.path.join(far(work), "swap.json"), encoding="utf-8") as fh:
                raw = json.load(fh)
        except (OSError, ValueError):
            return None
        swap = cls(work, raw["root"])
        swap.steps, swap.before, swap.notes = raw["steps"], raw["before"], raw.get("notes") or {}
        return swap

    def save(self) -> None:
        os.makedirs(self.work, exist_ok=True)
        path = os.path.join(self.work, "swap.json")
        with open(path + ".tmp", "w", encoding="utf-8") as fh:
            json.dump({"root": self.root, "steps": self.steps, "before": self.before, "notes": self.notes}, fh, ensure_ascii=False)
            fh.flush()
            os.fsync(fh.fileno())
        replace_with_retry(path + ".tmp", path)

    def prepare(self, now: Listing, then: dict[str, dict[str, Any]], parts: str) -> "Swap":
        """Work out the steps from what is there (``now``) to what must be there (``then``) and get its files ready.

        An entry of ``then`` says where its contents are: ``p`` and ``n`` in a zip of ``parts``, ``a`` a path set aside by an
        earlier swap, or ``l`` a link under ``parts``."""
        mine = {same_name(rel): rel for rel in now.entries}
        theirs = {same_name(rel): rel for rel in then}
        units_now: dict[str, set[str]] = {}
        for rel, e in now.entries.items():
            if e["k"] == "unit":
                units_now.setdefault(e.get("u") or os.path.dirname(rel), set()).add(rel)
        units_then: dict[str, set[str]] = {}
        for rel, e in then.items():
            if e["k"] == "unit":
                units_then.setdefault(e.get("u") or os.path.dirname(rel), set()).add(rel)
        whole: set[str] = set()                                 # units with any difference are changed entirely
        for unit in units_now.keys() | units_then.keys():
            a, b = units_now.get(unit, set()), units_then.get(unit, set())
            if {same_name(r) for r in a} != {same_name(r) for r in b} or any(
                    not self._same(now.entries[r], then[theirs[same_name(r)]], r) for r in a):
                whole |= {same_name(r) for r in a | b}
        steps: list[dict[str, Any]] = []
        kept, gone, changed = [], [], []
        need = 0
        for key in sorted(mine.keys() | theirs.keys()):
            here, there = mine.get(key), theirs.get(key)
            a = now.entries[here] if here is not None else None
            b = then[there] if there is not None else None
            if b is None:
                if a["k"] == "heavy":                           # made since: neither version minds, and it is the person's
                    kept.append(here)
                    continue
                steps.append({"rel": here, "out": True, "in": False, "sides": a.get("x") or []})
                continue
            if a is not None and key not in whole and self._same(a, b, here):
                continue
            if not (b.get("p") or b.get("a") or b.get("l")):
                (gone if a is None else changed).append(there)  # only its name was noted: what is there stays
                continue
            if b["k"] == "heavy" and b.get("l") and not self._link_is_good(parts, there, b):
                (gone if a is None else changed).append(there)
                continue
            steps.append({"rel": here or there, "out": a is not None, "in": True, "sides": (a or {}).get("x") or []})
            need += 0 if b["k"] == "heavy" else (b.get("d") or b["s"] + (b.get("w") or [0])[0])
        room = free_bytes(self.root) - max(256 << 20, need // 20)
        if need > room:
            raise NoRoom(f"{need / 1e6:.0f} MB, {max(0, room) / 1e6:.0f} MB")
        held = next((path for s in steps if s["out"] and is_held(path := join(self.root, s["rel"]))), None)
        if held is not None:
            time.sleep(1.5)
            if is_held(held):
                raise Busy(held, who_holds(held))
        self.steps = steps
        self.notes = {"kept": kept, "gone": gone, "changed": changed}
        # Where the contents of each file as it is now will be: set aside, or where the same contents already are.
        moved = {same_name(s["rel"]) for s in steps if s["out"]}
        self.before = {}
        for rel, e in now.entries.items():
            if same_name(rel) in moved:
                self.before[rel] = {**e, "a": join(self.aside, rel)}
            elif e["k"] != "heavy":
                source = then[theirs[same_name(rel)]]
                self.before[rel] = {**{k: v for k, v in source.items() if k not in ("w", "x")}, **e}
        for step in steps:
            if step["in"]:
                rel = theirs[same_name(step["rel"])]
                self._get_ready(then[rel], parts, rel, join(self.stage, step["rel"]))
        self.save()
        return self

    def _same(self, a: dict[str, Any], b: dict[str, Any], rel: str) -> bool:
        if a["k"] == "db" or b["k"] == "db":
            return a["k"] == b["k"] and a["s"] == b["s"] and a["m"] == b["m"] and (a.get("w") or None) == (b.get("w") or None)
        if a["s"] != b["s"]:
            return False
        if a["m"] == b["m"]:
            return True
        try:
            if b.get("c") is not None:
                return crc_of(join(self.root, rel)) == b["c"]
            if b.get("f"):
                return fingerprint(join(self.root, rel), a["s"]) == b["f"]
        except OSError:
            pass
        return False

    @staticmethod
    def _link_is_good(parts: str, rel: str, entry: dict[str, Any]) -> bool:
        path = join(os.path.join(parts, entry["l"]), rel)
        try:
            size = os.stat(path).st_size
            return size == entry["s"] and (not entry.get("f") or fingerprint(path, size) == entry["f"])
        except OSError:
            return False

    @staticmethod
    def _get_ready(entry: dict[str, Any], parts: str, rel: str, dst: str) -> None:
        for end in ("", *SIDECARS):
            if os.path.lexists(dst + end):
                os.unlink(dst + end)
        if entry.get("p"):
            take_out(parts, entry, dst)
            return
        if entry.get("l"):
            src = join(os.path.join(parts, entry["l"]), rel)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            try:
                os.link(src, dst)
            except OSError:
                _copy(src, dst)
            return
        src = entry["a"]
        if not os.path.isfile(src):
            raise Damaged(rel)
        if entry["k"] == "heavy":
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            try:
                os.link(src, dst)
                return
            except OSError:
                pass
        for end in ("", *(entry.get("x") or ())):
            if os.path.isfile(src + end) and end != "-shm":
                _copy(src + end, dst + end)

    # ---- the steps
    def apply(self) -> None:
        """Do every step that is not done. Each file is moved whole; a database leaves with its journal."""
        for step in self.steps:
            here, aside, stage = (join(folder, step["rel"]) for folder in (self.root, self.aside, self.stage))
            if step["out"] and not os.path.lexists(aside):
                for end in step["sides"]:                       # first, so that no journal is ever next to another database
                    if os.path.lexists(here + end) and not os.path.lexists(aside + end):
                        move(here + end, aside + end)
                if os.path.lexists(here):
                    move(here, aside)
            if step["in"] and os.path.lexists(stage):
                move(stage, here)
                for end in SIDECARS:
                    if os.path.lexists(stage + end):
                        move(stage + end, here + end)

    def revert(self) -> None:
        """Undo the steps that were done, last first, also after an interruption half way."""
        for step in reversed(self.steps):
            here, aside, stage = (join(folder, step["rel"]) for folder in (self.root, self.aside, self.stage))
            left = step["out"] and os.path.lexists(aside)
            if step["in"] and not os.path.lexists(stage) and os.path.lexists(here) and (left or not step["out"]):
                for end in SIDECARS:
                    if os.path.lexists(here + end):
                        self._out_of_the_way(here + end, stage + end)
                move(here, stage)
            elif left and os.path.lexists(here):
                self._out_of_the_way(here, stage)
            if left:
                for end in step["sides"]:
                    if os.path.lexists(aside + end):
                        if os.path.lexists(here + end):
                            self._out_of_the_way(here + end, stage + end)
                        move(aside + end, here + end)
                move(aside, here)
            elif step["out"]:
                for end in step["sides"]:                       # cut between the journal and its database
                    if os.path.lexists(aside + end) and not os.path.lexists(here + end):
                        move(aside + end, here + end)

    @staticmethod
    def _out_of_the_way(path: str, dst: str) -> None:
        n = 0
        while os.path.lexists(dst):
            n += 1
            dst = f"{dst}.{n}"
        move(path, dst)

    def size(self) -> int:
        """What is set aside, in bytes."""
        total = 0
        for folder, _dirs, files in os.walk(self.aside):
            for name in files:
                try:
                    total += os.stat(os.path.join(folder, name)).st_size
                except OSError:
                    pass
        return total

"""One photo of every app before a big update, and any of them back the way it was, code and data.

It is not a backup system: there is one photo, taken on purpose just before new versions are loaded, and it deletes itself
after three weeks. For each app it has the commit its folder was at, what had been built and installed, and its data:
databases copied with SQLite's own backup (the app can be open), small files, and the name, size and fingerprint of the big
ones, with a hard link where the disk can.

    python -m hoard_link.hub.rollback photo  [--roots DIR ...] [--to DIR] [--cut "2026-12-21 22:30"] [--apps a,b]
    python -m hoard_link.hub.rollback photo --second      after closing the apps: only what changed since the first pass
    python -m hoard_link.hub.rollback status | lost APP | back APP [--only code|data] | undo APP | repair | delete | selftest

Going back never deletes what is there. The present data is moved aside, the present code stays in its branch, and only when
the older version has started and keeps answering is it over; if it does not start, everything returns to how it was. What
was set aside is what :func:`change` uses to undo it. Every step is written down before it is done (``returns/<id>/job.json``
and ``rollback_files.Swap``), so after a power cut :func:`repair` knows where it was.

The photo carries a copy of this program (``run.py``), so it works when the Hub is what has to go back, and a Spark can
run it for the apps that live there.
"""

from __future__ import annotations

import argparse
import gzip
import json
import os
import re
import shutil
import sys
import tarfile
import threading
import time
import traceback
import zipfile
import zlib
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, Optional

from ..atomic import read_json, replace_with_retry, write_json_atomic
from . import rollback_apps as apps
from . import rollback_files as files
from .rollback_files import Busy, Damaged, NoRoom, Swap, scan

FORMAT = 1
DAYS = 21
#: Room that is never used, whatever the photo needs.
RESERVE = 5 << 30
#: What each kind usually takes once compressed, to say it before starting.
SHRINK = {"db": 0.35, "file": 0.45, "unit": 0.7}
#: More heavy files than this in an app, and only the ones over ``LINK_MIN`` are looked at inside.
LINK_MANY, LINK_MIN = 20000, 256 << 10
LIVE = ("stopping", "preparing", "moving", "starting", "returning")
MODULES = ("atomic.py", "sqlkit.py", "net.py", "_process.py", "_private_file_windows.py", "service_contracts.py", "_data/family-services.json",
           "hub/rollback.py", "hub/rollback_apps.py", "hub/rollback_files.py", "hub/rollback_lost.py", "hub/backup.py", "hub/registry.py",
           "hub/knowledge_manifest.py", "hub/voice_identity.py", "hub/rollback_remote.py", "hub/rollback_selftest.py")
#: The file that starts the copy a photo carries.
RUN = '''"""The rollback on its own, without the Hub: python run.py status | lost APP | back APP | undo APP"""
import os, sys
sys.dont_write_bytecode = True
here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(here, "program"))
os.environ.setdefault("HOARD_ROLLBACK_DIR", here)
from hoard_link.hub.rollback import main
sys.exit(main())
'''
LANG = "es" if (os.environ.get("HOARD_LANG") or "es").lower().startswith("es") else "en"


def T(es: str, en: str) -> str:
    return es if LANG == "es" else en


class Refused(Exception):
    """It cannot be done, and nothing was touched. ``code`` says why to a program and the text to a person."""

    def __init__(self, code: str, es: str, en: str):
        self.code, self.es, self.en = code, es, en
        super().__init__(T(es, en))


class DidNotStart(Exception):
    def __init__(self, result: dict[str, Any]):
        self.log = [str(x) for x in result.get("log") or []]
        super().__init__(str(result.get("error") or "it did not start"))


def gb(n: float) -> str:
    text = f"{n / 1e9:.1f} GB" if n >= 1e9 else f"{n / 1e6:.1f} MB" if n >= 1e5 else f"{n / 1e3:.0f} KB"
    return text.replace(".", ",") if LANG == "es" else text


def cause(lines: Iterable[str]) -> str:
    """The line of a program's output that says what went wrong."""
    lines = [re.sub(r"\x1b\[[0-9;]*m", "", line).strip() for line in lines]
    for line in reversed(lines):
        if re.match(r"^([\w.]+(Error|Exception|Exit)\b|Error: |error TS|npm ERR!|FATAL|panic:)", line):
            return line[:240]
    return next((line[:240] for line in reversed(lines) if line and not line.startswith(("^", "at ", "---", "Node.js v"))), "")


# ------------------------------------------------------------------------------------------------------------------- the photo

def pointer() -> Path:
    return Path(os.environ.get("HOARD_HOME") or Path.home() / ".hoard") / "rollback.json"


class Photo:
    """The folder of the photo: ``photo.json``, ``apps/<id>/`` and ``returns/<job>/``."""

    def __init__(self, root: "str | os.PathLike[str]"):
        self.root = Path(os.path.abspath(root))

    @classmethod
    def here(cls, root: str = "") -> Optional["Photo"]:
        """The photo of this machine: the folder that was given, ``HOARD_ROLLBACK_DIR`` or where the last one was taken."""
        found = root or os.environ.get("HOARD_ROLLBACK_DIR") or (read_json(pointer()) or {}).get("root")
        photo = cls(found) if found else None
        return photo if photo is not None and (photo.root / "photo.json").is_file() else None

    def info(self) -> dict[str, Any]:
        raw = read_json(self.root / "photo.json")
        return raw if isinstance(raw, dict) else {}

    def write_info(self, **changes: Any) -> dict[str, Any]:
        info = {**self.info(), **changes}
        write_json_atomic(self.root / "photo.json", info)
        return info

    def note(self, change: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
        """Change ``photo.json`` when several may do it at once."""
        for attempt in range(100):
            try:
                with self.lock("info"):
                    info = self.info()
                    change(info)
                    write_json_atomic(self.root / "photo.json", info)
                    return info
            except Refused:
                if attempt == 99:
                    raise
                time.sleep(0.1)
        return self.info()

    def folder(self, app_id: str) -> Path:
        return self.root / "apps" / app_id

    # ---- an app opened with a newer version: from then on its photo does not change
    def closed(self, app_id: str) -> Optional[dict[str, Any]]:
        raw = read_json(self.folder(app_id) / "opened.json")
        return raw if isinstance(raw, dict) else None

    def close(self, app_id: str, commit: str) -> None:
        if self.closed(app_id) is None and self.folder(app_id).is_dir():
            write_json_atomic(self.folder(app_id) / "opened.json", {"at": time.time(), "commit": commit})

    def app(self, app_id: str) -> Optional[dict[str, Any]]:
        raw = read_json(self.folder(app_id) / "app.json")
        return raw if isinstance(raw, dict) else None

    def ids(self) -> list[str]:
        base = self.root / "apps"
        return sorted(p.name for p in base.iterdir() if (p / "app.json").is_file()) if base.is_dir() else []

    def find(self, name: str) -> Optional[dict[str, Any]]:
        """The record of an app by its id, by its name or by the id of one that lives inside it."""
        want = re.sub(r"[^a-z0-9]", "", name.lower())
        for exact in (True, False):
            for app_id in self.ids():
                rec = self.app(app_id) or {}
                names = [app_id, *(m["id"] for m in rec.get("sheet", {}).get("modules") or [])]
                if not exact:
                    names += [rec.get("name", ""), str(rec.get("name", "")).split("'")[0], rec.get("repo") or "",
                              *(m["name"].split("'")[0] for m in rec.get("sheet", {}).get("modules") or [])]
                if want in (re.sub(r"[^a-z0-9]", "", n.lower()) for n in names if n):
                    return rec
        return None

    def entries(self, app_id: str, index: int) -> dict[str, dict[str, Any]]:
        try:
            with gzip.open(self.folder(app_id) / f"data-{index}.json.gz", "rt", encoding="utf-8") as fh:
                return json.load(fh)["entries"]
        except (OSError, ValueError, KeyError, EOFError, zlib.error) as exc:
            raise Damaged(f"{app_id}/data-{index}.json.gz") from exc

    def write_entries(self, app_id: str, index: int, listing: files.Listing) -> None:
        path = self.folder(app_id) / f"data-{index}.json.gz"
        tmp = str(path) + ".part"
        with gzip.open(tmp, "wt", encoding="utf-8", compresslevel=3) as fh:
            json.dump({"root": listing.root, "entries": listing.entries, "links": listing.links}, fh, ensure_ascii=False, separators=(",", ":"))
        files.flush(tmp)
        replace_with_retry(tmp, path)

    # ---- the changes of version
    def jobs(self, app_id: str = "") -> list[dict[str, Any]]:
        base = self.root / "returns"
        out = []
        for folder in sorted(base.iterdir()) if base.is_dir() else ():
            job = read_json(folder / "job.json")
            if isinstance(job, dict) and (not app_id or job.get("app") == app_id):
                out.append(job)
        return sorted(out, key=lambda j: j.get("at") or 0)

    def write_job(self, job: dict[str, Any]) -> None:
        write_json_atomic(self.root / "returns" / job["id"] / "job.json", job)

    def standing(self, app_id: str) -> Optional[dict[str, Any]]:
        """The change that has this app on the older version now, or None."""
        last = next((j for j in reversed(self.jobs(app_id)) if j["phase"] == "done"), None)
        return last if last is not None and last["what"] == "back" else None

    @contextmanager
    def lock(self, name: str) -> Iterator[None]:
        """One at a time, between processes. A lock whose owner is gone does not count."""
        path = self.root / f"{name}.busy"
        self.root.mkdir(parents=True, exist_ok=True)
        for _ in range(3):
            try:
                fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    json.dump(apps.process_mark(), fh)
                break
            except FileExistsError:
                mark = read_json(path)
                fresh = time.time() - path.stat().st_mtime < 3 if path.exists() else False
                if apps.still_at_it(mark) or (mark is None and fresh):
                    raise Refused("busy", "Ya hay un cambio en marcha. Espera a que termine.", "A change is already under way. Wait for it to end.")
                try:
                    path.unlink()
                except OSError:
                    pass
        else:
            raise Refused("busy", "Ya hay un cambio en marcha. Espera a que termine.", "A change is already under way. Wait for it to end.")
        try:
            yield
        finally:
            try:
                path.unlink()
            except OSError:
                pass


class Room:
    """What can still be written on the volume of the photo, shared by everything that writes at once."""

    def __init__(self, root: Path, reserve: int = RESERVE):
        self.root, self.reserve = root, reserve
        self._lock = threading.Lock()
        self._promised = 0

    def left(self) -> int:
        return files.free_bytes(self.root) - self.reserve - self._promised

    @contextmanager
    def take(self, size: int) -> Iterator[None]:
        with self._lock:
            if size > self.left():
                raise NoRoom()
            self._promised += size
        try:
            yield
        finally:
            with self._lock:
                self._promised -= size


def at_home(sheet: dict[str, Any]) -> dict[str, Any]:
    """A sheet written on another machine, with its ``~`` opened on this one."""
    home = lambda p: os.path.abspath(os.path.expanduser(p)) if p.startswith("~") else p  # noqa: E731
    return {**sheet, "folder": home(sheet["folder"]), "data": [{**d, "path": home(d["path"])} for d in sheet["data"]]}


def _when(cut: str) -> str:
    return cut[:16] if cut else ""


def _late(sheet: dict[str, Any], cut: str) -> Optional[str]:
    """When the running app was started after its folder had already changed, the data may have been opened by newer code."""
    ps = apps._psutil()
    if ps is None or not cut or not apps.is_repo(sheet["folder"]):
        return None
    limit = time.mktime(time.strptime(cut[:16], "%Y-%m-%d %H:%M"))
    moves = [int(m) for m in re.findall(r"@\{(\d{9,})", apps.git(sheet["folder"], "reflog", "show", "--date=unix", "--format=%gd", ok=(0, 1, 128)))]
    first = min((m for m in moves if m > limit), default=None)
    if first is None:
        return None
    for pid in apps.Direct()._owners(sheet):
        try:
            started = ps.Process(pid).create_time()
        except Exception:  # noqa: BLE001
            continue
        if started > first:
            return time.strftime("%H:%M", time.localtime(started))
    return None


def _keep_built(sheet: dict[str, Any], repo: str, saved: str, folder: Path, cut: str) -> dict[str, Any]:
    """What a build left in the folder. When somebody saved it before the update began to replace it (``saved``), that copy
    is the good one; what is in the folder now only counts if it is from before the cut."""
    root = sheet["folder"]
    sources: list[Path] = [p for p in (Path(saved) / f"{repo}.zip", Path(saved) / f"{repo}-web.tgz") if p.is_file()] if saved else []
    out: dict[str, Any] = {"entries": {}, "newer": []}
    limit = time.mktime(time.strptime(cut[:16], "%Y-%m-%d %H:%M")) if cut else None
    given: dict[str, tuple[Callable[[], Any], int, int]] = {}
    opened: list[Any] = []
    try:
        for source in sources:
            if source.suffix == ".zip":
                z = zipfile.ZipFile(source)
                opened.append(z)
                for info in z.infolist():
                    if not info.is_dir():
                        given[info.filename] = ((lambda z=z, n=info.filename: z.open(n)), info.file_size,
                                                int(time.mktime((*info.date_time, 0, 0, -1)) * 1e9))
            else:
                t = tarfile.open(source)
                opened.append(t)
                for member in t.getmembers():
                    if member.isfile():
                        given[member.name] = ((lambda t=t, m=member: t.extractfile(m)), member.size, int(member.mtime * 1e9))
        covered = {name for name in given}
        live = []
        for rel in apps.built_paths(root) if apps.is_repo(root) else ():
            if any(name == rel or name.startswith(rel + "/") for name in covered):
                continue
            found = scan(root, only=[rel], skip=["node_modules"], everything=True).entries
            if sum(e["s"] for e in found.values()) > apps.BUILT_MAX:
                continue
            if limit is not None and max((e["m"] for e in found.values()), default=0) / 1e9 > limit:
                out["newer"].append(rel)                        # already replaced, and nobody kept the older one
                continue
            live += found
        if not given and not live:
            return out

        def fill(z: zipfile.ZipFile) -> None:
            for n, (name, (read, size, mtime)) in enumerate(sorted(given.items())):
                inside = f"s{n}{os.path.splitext(name)[1].lower()}"
                crc = 0
                with read() as src, z.open(inside, "w", force_zip64=size > 1 << 30) as dst:
                    while chunk := src.read(files.CHUNK):
                        dst.write(chunk)
                        crc = zlib.crc32(chunk, crc)
                out["entries"][name] = {"k": "file", "s": size, "m": mtime, "c": crc, "p": "built.zip", "n": inside}
            for n, rel in enumerate(live):
                inside = f"l{n}{os.path.splitext(rel)[1].lower()}"
                out["entries"][rel] = {"k": "file", **files._add(z, files.join(root, rel), inside), "p": "built.zip", "n": inside}

        files.write_part(folder / "built.zip", fill)
    finally:
        for f in opened:
            f.close()
    out["paths"] = sorted({_built_root(name) for name in out["entries"]})
    return out


def _built_root(name: str) -> str:
    """The folder a build replaces as a whole: the first part of the path that looks like one."""
    parts = name.split("/")
    for n in range(1, len(parts)):
        if apps.BUILT.search("/".join(parts[:n])):
            return "/".join(parts[:n])
    return name


class Taking:
    """Taking the photo of several apps at once."""

    def __init__(self, photo: Photo, *, cut: str = "", saved: str = "", deps: Optional[dict[str, Any]] = None, reserve: int = RESERVE,
                 workers: int = 0, say: Callable[[str], None] = print):
        self.photo, self.cut, self.saved, self.deps, self.say = photo, cut, saved, deps or {}, say
        self.room = Room(photo.root, reserve)
        self.pool = ThreadPoolExecutor(workers or max(2, min(8, (os.cpu_count() or 4) // 2)), thread_name_prefix="photo")

    # ---- before starting
    def plan(self, sheet: dict[str, Any], repo: str = "", earlier: Optional[dict[str, Any]] = None, *, measure: bool = False) -> dict[str, Any]:
        """The record of an app with everything that can be known without copying: its commit, its files and their size.
        ``earlier`` is its record of a former pass: the version and the places are the ones it says."""
        if earlier:
            sheet, repo = earlier["sheet"], earlier["repo"]
        rec: dict[str, Any] = {"format": FORMAT, "id": sheet["id"], "name": sheet["name"], "repo": repo or sheet["id"], "state": "planned",
                               "sheet": sheet, "data": [], "pending": [], "notes": list(earlier["notes"]) if earlier else [],
                               "passes": (earlier.get("passes") or 1) + 1 if earlier else 1}
        try:
            if earlier:
                rec["code"] = earlier.get("code")
            elif apps.is_repo(sheet["folder"]):
                rec["code"] = apps.commit_before(sheet["folder"], self.cut)
        except (apps.CodeError, OSError, ValueError) as exc:
            rec["pending"].append({"path": sheet["folder"], "why": str(exc)[:300]})
        rec["listings"] = []
        raw = packed = 0
        places = list(sheet["data"])
        if "code_skip" in sheet and not apps.is_repo(sheet["folder"]):      # sent there as files, without its history
            rec["code_files"] = {"index": len(places), "skip": sheet["code_skip"]}
            rec["code"] = {"commit": apps.revision(sheet["folder"]), "at": None, "subject": ""}
            places.append({"path": sheet["folder"], "skip": sheet["code_skip"], "code": True})
        for place in places:
            listing = scan(place["path"], skip=place.get("skip") or (), everything=bool(place.get("code")), by_name=measure)
            rec["listings"].append(listing)
            kinds = {k: listing.of(k) for k in ("db", "unit", "file", "heavy")}
            size = {k: sum(e["s"] + (e.get("w") or [0])[0] for e in found.values()) for k, found in kinds.items()}
            raw += size["db"] + size["unit"] + size["file"]
            packed += sum(size[k] * SHRINK[k] for k in SHRINK)
            rec["data"].append({"path": place["path"], "skip": place.get("skip") or [], "there": os.path.isdir(place["path"]),
                                "dbs": len(kinds["db"]), "files": len(kinds["file"]) + len(kinds["unit"]), "heavy": len(kinds["heavy"]),
                                "heavy_bytes": size["heavy"], "bytes": size["db"] + size["unit"] + size["file"], "skipped": listing.skipped,
                                **({"code": True} if place.get("code") else {})})
            rec["pending"] += [{"path": e, "why": "unreadable"} for e in listing.errors[:20]]
        rec.update(raw=raw, packed=int(packed))
        return rec

    # ---- one app
    def app(self, rec: dict[str, Any], earlier: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        """Copy what :meth:`plan` found. ``earlier`` is the first pass, whose copies are used for what has not changed."""
        t0 = time.monotonic()
        folder = self.photo.folder(rec["id"])
        folder.mkdir(parents=True, exist_ok=True)
        listings = rec.pop("listings")
        pending = rec["pending"]
        try:
            for index, listing in enumerate(listings):
                before = self.photo.entries(rec["id"], index) if earlier else {}
                self._folder(rec, index, listing, before, pending)
                self.photo.write_entries(rec["id"], index, listing)
            if not earlier or not earlier.get("built"):
                rec["built"] = _keep_built(rec["sheet"], rec["repo"], self.saved, folder, self.cut)
                rec["deps"] = self.deps.get(rec["repo"]) or apps.installed(rec["sheet"]["folder"])
            else:
                rec["built"], rec["deps"] = earlier["built"], earlier.get("deps") or {}
            late = _late(rec["sheet"], self.cut) if not earlier else None
            if late:
                rec["notes"].append({"code": "late", "at": late})
            if rec["built"].get("newer"):
                rec["notes"].append({"code": "built_newer", "paths": rec["built"]["newer"]})
            rec["state"] = "partial" if pending else "whole"
        except NoRoom:
            rec["state"] = "no_room"
        except Exception as exc:  # noqa: BLE001 - one app never costs the others their photo
            rec["state"] = "failed"
            rec["error"] = f"{type(exc).__name__}: {exc}"[:400]
            rec["trace"] = traceback.format_exc()[-1500:]
        if rec["state"] in ("no_room", "failed"):
            if earlier:                                         # the first pass is still good
                self._sweep(folder, earlier)
                return {**earlier, "second": rec["state"], "error": rec.get("error")}
            files.remove_tree(folder)
            folder.mkdir(parents=True, exist_ok=True)
        rec.update(at=time.time(), seconds=round(time.monotonic() - t0, 1),
                   stored=sum(p.stat().st_size for p in folder.iterdir() if p.is_file()))
        write_json_atomic(folder / "app.json", rec)
        if earlier:
            rec["stored"] -= self._sweep(folder, rec)
            write_json_atomic(folder / "app.json", rec)
        return rec

    def _sweep(self, folder: Path, rec: dict[str, Any]) -> int:
        """Remove the zips that a later pass left without use."""
        used = {"built.zip"}
        for index in range(len(rec["data"])):
            used |= {e["p"] for e in self.photo.entries(rec["id"], index).values() if e.get("p")}
        freed = 0
        for path in folder.glob("p*.zip"):
            if path.name not in used:
                freed += path.stat().st_size
                path.unlink()
        return freed

    def _folder(self, rec: dict[str, Any], index: int, listing: files.Listing, before: dict[str, dict[str, Any]],
                pending: list[dict[str, str]]) -> None:
        folder = self.photo.folder(rec["id"])
        root = listing.root
        prefix = f"p{rec['passes']}-{index}"
        known = {rel: e for rel, e in before.items() if e.get("p") or e.get("l")}

        def missed(rel: str, why: str) -> None:
            pending.append({"path": rel, "why": why})
            if rel in known:                                    # an earlier pass had it: better that than nothing
                listing.entries[rel] = known[rel]

        def unchanged(rel: str, e: dict[str, Any]) -> bool:
            b = known.get(rel)
            return b is not None and b["k"] == e["k"] and b["s"] == e["s"] and b["m"] == e["m"] and (b.get("w") or None) == (e.get("w") or None)

        for rel, e in listing.entries.items():
            if unchanged(rel, e):
                listing.entries[rel] = before[rel]
        todo = {rel: e for rel, e in listing.entries.items() if not (e.get("p") or e.get("l"))}
        # Databases first: a file is written before the row that names it, so whatever a copied row names is still to be copied.
        jobs: list[tuple[str, Future]] = []
        for n, (rel, e) in enumerate(sorted((r, e) for r, e in todo.items() if e["k"] == "db")):
            jobs.append((rel, self.pool.submit(self._database, files.join(root, rel), rel, e, folder / f"{prefix}-db{n}.zip")))
        units: dict[str, list[str]] = {}
        changed_units = {e["u"] for e in todo.values() if e["k"] == "unit"}
        for rel, e in listing.entries.items():
            if e["k"] == "unit" and e["u"] in changed_units:
                units.setdefault(e["u"], []).append(rel)
        waiting = [(u, rels, self.pool.submit(self._unit, root, rels, listing, folder / f"{prefix}-unit{n}.zip"))
                   for n, (u, rels) in enumerate(sorted(units.items()))]
        for rel, job in jobs:
            try:
                entry = job.result()
                old = before.get(rel)
                if old and old.get("h") and entry.get("h") and old["h"] != entry["h"]:
                    raise Refused("new_version", f"{rec['name']} ya se ha abierto con la versión nueva: se queda la primera foto.",
                                  f"{rec['name']} has already been opened by the new version: the first photo stays.")
                listing.entries[rel] = entry
            except FileNotFoundError:
                listing.entries.pop(rel, None)
            except NoRoom:
                raise
            except (OSError, Damaged, files.sqlite3.Error) as exc:
                missed(rel, "open" if isinstance(exc, (TimeoutError, PermissionError)) else str(exc)[:200])
        for unit, rels, job in waiting:
            kept, steady = job.result()
            for rel in rels:
                listing.entries.pop(rel, None)
            older = {rel: e for rel, e in known.items() if e.get("u") == unit}
            if steady or not older:
                listing.entries.update({rel: {**e, "u": unit} for rel, e in kept.items()})
            else:
                listing.entries.update(older)                   # the files of a unit are of one moment or they are useless
            if not steady:
                pending.append({"path": unit, "why": "open"})
        small = sorted((rel, e["s"]) for rel, e in todo.items() if e["k"] == "file")
        copies = [(batch, self.pool.submit(self._files, root, batch, sum(listing.entries[r]["s"] for r in batch), folder / f"{prefix}-files{n}.zip"))
                  for n, batch in enumerate(files.batches(small))]
        for _batch, job in copies:
            kept, lost = job.result()
            listing.entries.update(kept)
            for rel, why in lost.items():
                if why == "gone":
                    listing.entries.pop(rel, None)
                else:
                    missed(rel, why)
        self._heavy(rec, index, listing, folder)

    def _database(self, path: str, rel: str, entry: dict[str, Any], part: Path) -> dict[str, Any]:
        size = entry["s"] + (entry.get("w") or [0])[0]
        with self.room.take(int(size * 1.5)):                   # the copy and its zip are there at once
            return files.keep_database(path, rel, entry, part)

    def _unit(self, root: str, rels: list[str], listing: files.Listing, part: Path) -> tuple[dict[str, dict[str, Any]], bool]:
        with self.room.take(sum(listing.entries[r]["s"] for r in rels)):
            return files.keep_unit(root, rels, part)

    def _files(self, root: str, batch: list[str], size: int, part: Path) -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
        with self.room.take(size):
            return files.keep_files(root, batch, part)

    def _heavy(self, rec: dict[str, Any], index: int, listing: files.Listing, folder: Path) -> None:
        heavy = {rel: e for rel, e in listing.entries.items() if e["k"] == "heavy" and not e.get("l")}
        if not heavy:
            return
        many = len(heavy) > LINK_MANY
        same_disk = files.volume(listing.root) == files.volume(folder)
        rels = [rel for rel, e in heavy.items() if same_disk or not many or e["s"] >= LINK_MIN]

        def look(batch: list[str]) -> None:
            linked = files.link_heavy(listing.root, batch, str(folder / f"links-{index}")) if same_disk else set()
            for rel in batch:
                entry = heavy[rel]
                if rel in linked:
                    entry["l"] = f"links-{index}"
                if many and entry["s"] < LINK_MIN:
                    continue
                try:
                    entry["f"] = files.fingerprint(files.join(listing.root, rel), entry["s"])
                except OSError:
                    continue

        for job in [self.pool.submit(look, rels[n:n + 400]) for n in range(0, len(rels), 400)]:
            job.result()
        rec["data"][index]["linked"] = sum(1 for e in heavy.values() if e.get("l"))


def _replaced(rec: dict[str, Any]) -> bool:
    """Whether what was sent to a Spark is already another version: there it is opened as soon as it arrives."""
    return bool(rec.get("code_files")) and apps.version_of(rec["sheet"]) != (rec.get("code") or {}).get("commit")


def take(photo: Photo, sheets: list[dict[str, Any]], *, cut: str = "", saved: str = "", deps: Optional[dict[str, Any]] = None,
         repos: Optional[dict[str, str]] = None, second: bool = False, days: float = DAYS, reserve: int = RESERVE, workers: int = 0,
         dry: bool = False, say: Callable[[str], None] = print) -> dict[str, Any]:
    """Take the photo, or the part of it that is missing. ``second`` goes over the apps again, now closed, and copies only
    what changed since the first pass."""
    done = {a: rec for a in photo.ids() if (rec := photo.app(a)) and rec["state"] in ("whole", "partial")}
    over = {s["id"] for s in sheets if s["id"] in done and (photo.closed(s["id"]) or photo.jobs(s["id"]) or _replaced(done[s["id"]]))}
    wanted = [s for s in sheets if (second or s["id"] not in done) and s["id"] not in over]
    for s in sheets:
        if s["id"] in over and second:
            say(T(f"{s['name']}: ya ha arrancado con la versión nueva; se queda la foto que hay.",
                  f"{s['name']}: it has already started with the new version; its photo stays as it is."))
    photo.root.mkdir(parents=True, exist_ok=True)
    taking = Taking(photo, cut=cut, saved=saved, deps=deps, reserve=reserve, workers=workers, say=say)
    t0 = time.monotonic()
    try:
        with ThreadPoolExecutor(8) as look:
            plans = list(look.map(lambda s: taking.plan(s, (repos or {}).get(os.path.normcase(s["folder"]), ""), done.get(s["id"]), measure=dry), wanted))
        plans.sort(key=lambda p: p["raw"])                      # the small ones first: a cut half way leaves more apps covered
        room, fits, out = taking.room.left(), [], []
        for p in plans:
            if p["raw"] <= room:
                room -= p["packed"]
                fits.append(p)
            else:
                out.append(p)
        raw, packed = sum(p["raw"] for p in fits), sum(p["packed"] for p in fits)
        if not plans:
            say(T("Ya está la foto de todas.", "The photo of all of them is already there."))
            if not dry and photo.ids():
                carry(photo.root)
            return {"ok": True, "root": str(photo.root), "apps": {}, "stored": photo.info().get("stored") or 0, "missing": [], "partial": []}
        say(T(f"{len(fits)} apps, {gb(raw)}. Ocupará unos {gb(packed)} en {photo.root}. Libres: {gb(files.free_bytes(photo.root))}.",
              f"{len(fits)} apps, {gb(raw)}. It will take about {gb(packed)} in {photo.root}. Free: {gb(files.free_bytes(photo.root))}."))
        if dry:
            for p in sorted(plans, key=lambda p: -p["raw"])[:60]:
                say(f"  {p['id']:14} {(p.get('code') or {}).get('commit', '')[:8]:8} {gb(p['raw']):>9}  " + T(
                    f"{sum(d['dbs'] for d in p['data'])} bases, {sum(d['files'] for d in p['data'])} ficheros, {sum(d['heavy'] for d in p['data'])} grandes ({gb(sum(d['heavy_bytes'] for d in p['data']))}, solo enlazados)",
                    f"{sum(d['dbs'] for d in p['data'])} databases, {sum(d['files'] for d in p['data'])} files, {sum(d['heavy'] for d in p['data'])} big ones ({gb(sum(d['heavy_bytes'] for d in p['data']))}, only linked)")
                    + ("  " + ", ".join(x["path"] + ": " + x["why"] for x in p["pending"][:2]) if p["pending"] else ""))
        for p in out:
            say(T(f"No cabe: {p['name']}, {gb(p['raw'])}. Solo se apunta su versión.", f"No room: {p['name']}, {gb(p['raw'])}. Only its version is noted."))
        if dry:
            return {"ok": not out, "apps": [{k: v for k, v in p.items() if k != "listings"} for p in plans], "raw": raw, "packed": packed}
        now = time.time()
        photo.note(lambda info: info.update(format=FORMAT, taken=info.get("taken") or now, expires=info.get("expires") or now + days * 86400,
                                            cut=_when(cut), days=days, **({"second": now} if second else {})))
        for p in out:
            p.pop("listings")
            p.update(state="no_room", at=now, seconds=0, stored=0)
            photo.folder(p["id"]).mkdir(parents=True, exist_ok=True)
            if p["id"] not in done:
                write_json_atomic(photo.folder(p["id"]) / "app.json", p)
        results = []
        with ThreadPoolExecutor(max(1, len(fits))) as each:
            for job in [each.submit(taking.app, p, done.get(p["id"])) for p in fits]:
                rec = job.result()
                results.append(rec)
                say(_line(rec))
    finally:
        taking.pool.shutdown(wait=True)
    carry(photo.root)
    try:
        write_json_atomic(pointer(), {"root": str(photo.root)})
    except OSError:
        pass
    bad = [r["id"] for r in [*results, *out] if r["state"] in ("failed", "no_room")]
    part = [r["id"] for r in results if r["state"] == "partial"]
    stored = sum((photo.app(a) or {}).get("stored") or 0 for a in photo.ids())
    states = {a: (photo.app(a) or {}).get("state") for a in photo.ids()}
    photo.note(lambda info: info.update(stored=stored, seconds=round(time.monotonic() - t0, 1), partial=[a for a, s in states.items() if s == "partial"],
                                        missing=[a for a, s in states.items() if s in ("failed", "no_room")]))
    say(T(f"Foto en {photo.root}: {gb(stored)} en {time.monotonic() - t0:.0f} s. Se borra sola el {_day(photo.info()['expires'])}.",
          f"Photo in {photo.root}: {gb(stored)} in {time.monotonic() - t0:.0f} s. It deletes itself on {_day(photo.info()['expires'])}."))
    if part:
        say(T(f"Con ficheros que su app tiene cogidos: {', '.join(part)}. Ciérralas y repite con --repasa.",
              f"With files their app is holding: {', '.join(part)}. Close them and run it again with --second."))
    return {"ok": not bad, "root": str(photo.root), "apps": {r["id"]: r["state"] for r in [*results, *out]}, "stored": stored,
            "missing": bad, "partial": part}


def last_look(photo: Photo, app_id: str, commit: str, *, reserve: int = RESERVE) -> Optional[dict[str, Any]]:
    """Just before an app is opened with a newer version for the first time, days after the photo perhaps: its photo gets what
    it did until now, and does not change any more. Whatever goes wrong here, the photo that there was is still good."""
    rec = photo.app(app_id)
    if rec is None or rec["state"] not in ("whole", "partial") or photo.closed(app_id) or photo.jobs(app_id):
        return None
    taking = Taking(photo, cut=photo.info().get("cut") or "", reserve=reserve, workers=2, say=lambda _t: None)
    try:
        with photo.lock(app_id):
            plan = taking.plan(rec["sheet"], earlier=rec)
            fresh = taking.app(plan, rec) if plan["raw"] <= taking.room.left() else {**rec, "second": "no_room"}
            photo.close(app_id, commit)
            return fresh
    finally:
        taking.pool.shutdown(wait=True)


def _day(ts: float) -> str:
    months = T("ene feb mar abr may jun jul ago sep oct nov dic", "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec").split()
    t = time.localtime(ts)
    return f"{t.tm_mday} {months[t.tm_mon - 1]}"


def _state(state: str) -> str:
    return {"whole": T("entera", "whole"), "partial": T("incompleta", "incomplete"), "no_room": T("no cabe", "no room"), "failed": T("ha fallado", "failed"),
            "missing": T("sin foto", "no photo")}.get(state, state)


def _line(rec: dict[str, Any]) -> str:
    words = {"whole": T("entera", "whole"), "partial": T("a falta de", "missing"), "no_room": T("no cabe", "no room"), "failed": T("ha fallado", "failed")}
    text = f"{rec['id']:14} {(rec.get('code') or {}).get('commit', '')[:8]:8} {gb(rec.get('raw') or 0):>10} -> {gb(rec.get('stored') or 0):>9}  {words.get(rec['state'], rec['state'])}"
    if rec["state"] == "partial":
        text += " " + ", ".join(f"{p['path']} ({p['why']})" for p in rec["pending"][:3]) + (f" +{len(rec['pending']) - 3}" if len(rec["pending"]) > 3 else "")
    if rec.get("error"):
        text += ": " + rec["error"]
    for note in rec.get("notes") or []:
        if note["code"] == "late":
            text += T(f"; arrancó a las {note['at']}, con código posterior al corte", f"; it started at {note['at']}, with code from after the cut")
        if note["code"] == "built_newer":
            text += T(f"; sin compilado de antes: {', '.join(note['paths'][:3])}", f"; no earlier build of {', '.join(note['paths'][:3])}")
    return text


def carry(folder: "str | os.PathLike[str]") -> Path:
    """Leave in ``folder`` a copy of this program that runs on its own: ``run.py`` and the few modules it needs."""
    here = Path(__file__).resolve().parents[1]
    base = Path(folder) / "program" / "hoard_link"
    for name in MODULES:
        target = base / name
        if (here / name).resolve() == target.resolve():
            break                                               # it is the copy that is running
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(here / name, target)
    for name in ("__init__.py", "hub/__init__.py"):
        if not (base / name).exists():
            (base / name).write_text("", encoding="utf-8")
    run = Path(folder) / "run.py"
    run.write_text(RUN, encoding="utf-8")
    return run


# ----------------------------------------------------------------------------------------------------------- changing the version

class Job:
    """One change of version, written down as it goes."""

    def __init__(self, photo: Photo, record: dict[str, Any], say: Callable[[str], None]):
        self.photo, self.r, self.say = photo, record, say

    @property
    def folder(self) -> Path:
        return self.photo.root / "returns" / self.r["id"]

    def save(self, **changes: Any) -> None:
        self.r.update(changes)
        self.photo.write_job(self.r)

    def to(self, phase: str) -> None:
        self.r.setdefault("steps", []).append([round(time.time(), 1), phase])
        self.save(phase=phase)
        words = {"stopping": T("Parando", "Stopping"), "preparing": T("Preparando", "Preparing"), "moving": T("Cambiando", "Changing"),
                 "starting": T("Arrancando", "Starting"), "returning": T("Volviendo a dejarlo como estaba", "Putting it back as it was")}
        if phase in words:
            self.say(words[phase])


def _swap_folder(job: Job, root: str, name: str) -> str:
    """Where to set things aside: with the job, or beside the data when that is on another volume."""
    inside = job.folder / name
    if files.volume(root) == files.volume(job.photo.root):
        return str(inside)
    return os.path.join(os.path.dirname(os.path.abspath(root).rstrip("/\\")), ".rollback", f"{job.r['id']}-{name}")


def _scan_place(place: dict[str, Any]) -> files.Listing:
    if place["kind"] == "built":
        return scan(place["root"], only=place["paths"], everything=True, skip=["node_modules"])
    if place["kind"] == "code":
        return scan(place["root"], skip=place["skip"], everything=True)
    return scan(place["root"], skip=place.get("skip") or ())


def control_for(sheet: dict[str, Any], hub_url: str = "", token: str = "", logs: str = "") -> apps.Direct:
    if sheet.get("unit"):
        return apps.Unit(logs)
    if hub_url and sheet["id"] not in ("hub", "faustus"):
        return apps.ThroughHub(hub_url, token, logs)
    return apps.Direct(logs)


def change(photo: Photo, app_id: str, what: str = "back", *, parts: Iterable[str] = ("code", "data"), why: str = "person", reason: str = "",
           control: Optional[apps.Direct] = None, say: Callable[[str], None] = lambda _t: None, job_id: str = "",
           leave_running: Optional[bool] = None) -> dict[str, Any]:
    """Put an app on the version of the photo (``back``) or return it to the one it left (``undo``).

    The result has ``ok``; when it is false, ``untouched`` says that everything is as it was before asking."""
    rec = photo.find(app_id)
    if rec is None:
        raise Refused("unknown", f"No hay foto de «{app_id}».", f"There is no photo of “{app_id}”.")
    app_id, name = rec["id"], rec["name"]
    if rec["state"] not in ("whole", "partial"):
        raise Refused("no_photo", f"La foto de {name} no llegó a hacerse.", f"The photo of {name} was never finished.")
    if job_id and (known := _asked_before(photo, job_id)) is not None:
        return known
    with photo.lock(app_id):
        for stale in photo.jobs(app_id):
            if stale["phase"] in LIVE and not apps.still_at_it(stale.get("by")):
                _repair_one(photo, stale, control, say)
        base = photo.standing(app_id)
        if what == "back" and base is not None:
            return {"ok": True, "already": True, "job": base["id"], "app": app_id}
        if what == "undo" and base is None:
            raise Refused("not_back", f"{name} no está en la versión de ayer.", f"{name} is not on yesterday's version.")
        parts = tuple(p for p in ("code", "data") if p in (base["parts"] if what == "undo" else parts))
        if not parts:
            raise Refused("nothing", "Elige el programa, los datos o las dos cosas.", "Choose the program, the data or both.")
        stamp = time.strftime("%Y%m%d-%H%M%S")
        job = Job(photo, {"format": FORMAT, "id": job_id or f"{app_id}-{stamp}", "app": app_id, "name": name, "what": what, "parts": list(parts),
                          "why": why, "reason": reason[:600], "at": time.time(), "by": apps.process_mark(), "phase": "stopping", "steps": [],
                          "undoes": base["id"] if base else None}, say)
        job.folder.mkdir(parents=True, exist_ok=True)
        sheet = apps.fresh(rec["sheet"])
        control = control or control_for(sheet, logs=str(job.folder))
        control.logs = str(job.folder)
        target = _target(photo, rec, base, parts)
        try:
            job.save(was_up=control.up(sheet), hosted=control.hosted(sheet) if isinstance(control, apps.ThroughHub) else False)
            control.hold(sheet, str(photo.root))
            job.to("stopping")
            control.stop(sheet)
            job.to("preparing")
            swaps = _prepare(photo, job, rec, target)
            if "code" in parts and apps.is_repo(sheet["folder"]):
                now = apps.code_now(sheet["folder"])
                now["edits"] = apps.put_edits_aside(sheet["folder"], job.r["id"])
                job.save(code={"from": now, "to": target["code"]}, deps_from=apps.installed(sheet["folder"]))
            job.to("moving")
            for swap in swaps:
                swap.apply()
            warnings = _change_code(job, sheet, target) if "code" in parts else []
            if isinstance(control, apps.ThroughHub) and job.r["hosted"] != target["hosted"]:
                control.set_hosted(sheet, target["hosted"])     # an older version runs with the library it was written for
            job.save(warnings=warnings)
            job.to("starting")
            result = control.start(apps.fresh(rec["sheet"]), say)
            if not result.get("ok"):
                raise DidNotStart(result)
        except BaseException as exc:  # noqa: BLE001 - whatever happened, the app must not stay half way
            try:
                return _give_up(photo, job, rec, control, exc)
            finally:
                control.release(sheet)
        control.release(sheet)
        job.save(notes=_notes(swaps), aside=sum(s.size() for s in swaps), done_at=time.time())
        job.to("done")
        if base is not None:
            photo.write_job({**base, "undone_by": job.r["id"]})
        if not (job.r["was_up"] if leave_running is None else leave_running):
            try:
                control.stop(apps.fresh(rec["sheet"]))
            except apps.CannotStop:
                pass
        return {"ok": True, "app": app_id, "job": job.r["id"], "what": what, "parts": list(parts), "warnings": warnings, "notes": job.r["notes"]}


def _asked_before(photo: Photo, job_id: str, patience: float = 1800.0) -> Optional[dict[str, Any]]:
    """The answer of a change that was already asked for with this id: whoever asks from another machine may not have heard it."""
    deadline = time.monotonic() + patience
    while True:
        job = read_json(photo.root / "returns" / job_id / "job.json")
        if not isinstance(job, dict):
            return None
        if job["phase"] == "done":
            return {"ok": True, "app": job["app"], "job": job_id, "what": job["what"], "parts": job["parts"], "warnings": job.get("warnings") or [],
                    "notes": job.get("notes") or {}}
        if job["phase"] == "failed" or not apps.still_at_it(job.get("by")) or time.monotonic() > deadline:
            error = job.get("error") or {}
            return {"ok": False, "app": job["app"], "job": job_id, "error": error.get("en") or "It was cut half way.",
                    "error_es": error.get("es") or "Se cortó a mitad.", "untouched": job["phase"] == "failed", "log": job.get("log") or []}
        time.sleep(1.0)


def _target(photo: Photo, rec: dict[str, Any], base: Optional[dict[str, Any]], parts: tuple[str, ...]) -> dict[str, Any]:
    """What must be there at the end: the photo, or what the change that is being undone set aside."""
    app_id, sheet = rec["id"], rec["sheet"]
    out: dict[str, Any] = {"places": [], "code": None, "deps": {}, "hosted": False}
    if base is not None:
        out["hosted"] = bool(base.get("hosted"))
        for place in base.get("places") or []:
            swap = Swap.load(place["work"])
            if swap is None:
                raise Damaged(place["work"])
            out["places"].append({**{k: v for k, v in place.items() if k != "work"}, "then": swap.before})
        if base.get("code"):
            out["code"], out["deps"] = base["code"]["from"], base.get("deps_from") or {}
        return out
    if "code" in parts:
        if rec.get("built", {}).get("entries"):
            out["places"].append({"kind": "built", "root": sheet["folder"], "paths": rec["built"]["paths"], "then": rec["built"]["entries"]})
        if sheet.get("unit") and rec.get("code_files") is not None:
            out["places"].append({"kind": "code", "root": sheet["folder"], "skip": rec["code_files"]["skip"],
                                  "then": photo.entries(app_id, rec["code_files"]["index"])})
        out["code"] = {"commit": rec["code"]["commit"]} if rec.get("code") else None
        out["deps"] = rec.get("deps") or {}
    if "data" in parts:
        for index, place in enumerate(rec["data"]):
            if place.get("code"):
                continue
            out["places"].append({"kind": "data", "root": place["path"], "skip": place["skip"], "then": photo.entries(app_id, index)})
    return out


def _prepare(photo: Photo, job: Job, rec: dict[str, Any], target: dict[str, Any]) -> list[Swap]:
    from .rollback_lost import compare, merge

    parts, swaps, places, seen = str(photo.folder(rec["id"])), [], [], []
    for n, place in enumerate(target["places"]):
        work = _swap_folder(job, place["root"], f"{place['kind']}-{n}")
        places.append({**{k: v for k, v in place.items() if k != "then"}, "work": work})
        job.save(places=places)
        now = _scan_place(place)
        if now.errors:
            raise OSError(now.errors[0])
        if place["kind"] == "data":
            index = next((i for i, d in enumerate(rec["data"]) if d["path"] == place["root"]), None)
            then = photo.entries(rec["id"], index) if index is not None else place["then"]
            seen.append(compare(place["root"], now, then, parts, budget_s=6.0))
        swaps.append(Swap(work, place["root"]).prepare(now, place["then"], parts))
    if seen:                                                    # what is about to be set aside, to say it afterwards
        lost = merge(seen)
        job.save(lost={**lost, "things": lost["things"][:8]})
    return swaps


def _notes(swaps: list[Swap]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key in ("kept", "gone", "changed"):
        names = [n for s in swaps for n in s.notes.get(key) or []]
        if names:
            out[key] = {"count": len(names), "names": names[:12]}
    return out


def _change_code(job: Job, sheet: dict[str, Any], target: dict[str, Any]) -> list[str]:
    warnings: list[str] = []
    folder = sheet["folder"]
    if target["code"] and apps.is_repo(folder):
        code = target["code"]
        blocked = apps.in_the_way(folder, code["commit"]) if not code.get("branch") else []
        for rel in blocked:
            files.move(files.join(folder, rel), files.join(str(job.folder / "loose"), rel))
        job.save(loose=blocked)
        apps.checkout(folder, code, label="" if code.get("branch") else "yesterday-" + time.strftime("%y%m%d", time.localtime(
            job.photo.info().get("taken") or time.time())))
    if target["deps"]:
        needed = apps.missing(target["deps"], apps.installed(folder))
        if needed:
            count = sum(len(v) for v in needed.values())
            job.say(T(f"Poniendo {count} dependencias en su versión", f"Putting {count} packages back to their version"))
            job.save(deps_changed=needed)
            warnings += apps.install(folder, needed, str(job.folder / "install.log"))
    return warnings


def _put_back(job: Job, rec: dict[str, Any], started: bool) -> None:
    """Undo whatever a change got to do. It can be called again if it is interrupted."""
    sheet = rec["sheet"]
    parts = str(job.photo.folder(rec["id"]))
    for place in reversed(job.r.get("places") or []):
        swap = Swap.load(place["work"])
        if swap is None:
            continue                                            # it was still getting ready: nothing had moved
        swap.revert()
        if started:
            # The other version ran for a moment: take away what it wrote, also in files that were the same for both.
            clean = place["work"] + "-clean"
            files.remove_tree(clean)
            Swap(clean, place["root"]).prepare(_scan_place(place), swap.before, parts).apply()
    code = job.r.get("code")
    if code and apps.is_repo(sheet["folder"]):
        now = apps.code_now(sheet["folder"])
        there = code["from"]
        if now["commit"] != there["commit"] or now["branch"] != there["branch"] or started or there.get("edits"):
            apps.checkout(sheet["folder"], there)
        for rel in job.r.get("loose") or []:
            src = files.join(str(job.folder / "loose"), rel)
            if os.path.lexists(src) and not os.path.lexists(files.join(sheet["folder"], rel)):
                files.move(src, files.join(sheet["folder"], rel))
        if job.r.get("deps_changed"):
            needed = apps.missing(job.r.get("deps_from") or {}, apps.installed(sheet["folder"]))
            if needed:
                apps.install(sheet["folder"], needed, str(job.folder / "install.log"))


def _explain(exc: BaseException) -> tuple[str, str]:
    if isinstance(exc, NoRoom):
        return ("No hay sitio en el disco para prepararlo.", "There is no room on the disk to get it ready.")
    if isinstance(exc, Busy):
        who = ", ".join(exc.holders)
        path = os.path.basename(str(exc.path))
        return (f"Otro programa tiene cogido {path}{': ' + who if who else ''}. Ciérralo y repite.",
                f"Another program is holding {path}{': ' + who if who else ''}. Close it and try again.")
    if isinstance(exc, Damaged):
        return (f"La foto está dañada ({exc}).", f"The photo is damaged ({exc}).")
    if isinstance(exc, apps.CannotStop):
        return ("No se deja parar.", "It cannot be stopped.")
    if isinstance(exc, DidNotStart):
        what = cause(exc.log) or str(exc)
        return (f"No ha arrancado: {what}", f"It did not start: {what}")
    if isinstance(exc, KeyboardInterrupt):
        return ("Cancelado.", "Cancelled.")
    return (f"{type(exc).__name__}: {exc}"[:400],) * 2


def _give_up(photo: Photo, job: Job, rec: dict[str, Any], control: apps.Direct, exc: BaseException) -> dict[str, Any]:
    es, en = _explain(exc)
    phase = job.r["phase"]
    job.save(error={"es": es, "en": en}, failed_in=phase, log=getattr(exc, "log", None) or [], trace=traceback.format_exc()[-2000:]
             if not isinstance(exc, (NoRoom, Busy, Damaged, DidNotStart, apps.CannotStop)) else None)
    try:
        job.to("returning")
        if phase in ("moving", "starting"):
            control.stop(apps.fresh(rec["sheet"]))
            _put_back(job, rec, phase == "starting")
        if isinstance(control, apps.ThroughHub) and job.r.get("hosted"):
            control.set_hosted(rec["sheet"], True)
        if job.r.get("was_up"):
            try:
                job.save(up_again=bool(control.start(apps.fresh(rec["sheet"])).get("ok")))
            except (OSError, ValueError, apps.CannotStop) as worse:
                job.save(up_again=False, log=[*(job.r.get("log") or []), str(worse)[:300]])
        job.to("failed")
    except BaseException as worse:  # noqa: BLE001
        job.save(stuck=" ".join(_explain(worse)[:1]), by=None)  # ``repair`` goes on from here
        job.say(T("Ha quedado a medias. Repite con «repair».", "It is half way. Run “repair”."))
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise exc
        return {"ok": False, "app": rec["id"], "job": job.r["id"], "error": en, "error_es": es, "stuck": True, "untouched": False}
    if isinstance(exc, (KeyboardInterrupt, SystemExit)):
        raise exc
    return {"ok": False, "app": rec["id"], "job": job.r["id"], "error": en, "error_es": es, "untouched": True, "log": job.r.get("log") or []}


def _repair_one(photo: Photo, record: dict[str, Any], control: Optional[apps.Direct], say: Callable[[str], None]) -> dict[str, Any]:
    rec = photo.app(record["app"]) or {}
    job = Job(photo, record, say)
    sheet = apps.fresh(rec["sheet"])
    control = control or control_for(sheet, logs=str(job.folder))
    phase = record["phase"] if record["phase"] != "returning" else record.get("failed_in") or "moving"
    if record["phase"] == "starting" and apps.answers(sheet):
        job.save(done_at=time.time(), notes=_notes([s for p in record.get("places") or [] if (s := Swap.load(p["work"]))]), by=None)
        job.to("done")                                          # only the last word was missing
        if record.get("undoes"):
            older = next((j for j in photo.jobs(record["app"]) if j["id"] == record["undoes"]), None)
            if older:
                photo.write_job({**older, "undone_by": record["id"]})
        return {"app": record["app"], "job": record["id"], "result": "done"}
    job.save(by=apps.process_mark(), failed_in=phase, error=record.get("error") or {"es": "Se cortó a mitad.", "en": "It was cut half way."})
    job.to("returning")
    if phase in ("moving", "starting"):
        control.stop(sheet)
        _put_back(job, rec, phase == "starting")
    if isinstance(control, apps.ThroughHub) and record.get("hosted"):
        control.set_hosted(rec["sheet"], True)
    job.save(by=None, stuck=None)
    job.to("failed")
    up = control.start(apps.fresh(rec["sheet"])).get("ok") if record.get("was_up") else None
    control.release(sheet)
    return {"app": record["app"], "job": record["id"], "result": "as_it_was", "up": up}


def repair(photo: Photo, *, control: Optional[Callable[[dict[str, Any]], apps.Direct]] = None,
           say: Callable[[str], None] = lambda _t: None) -> list[dict[str, Any]]:
    """Finish, or undo, the changes that somebody cut half way."""
    out = []
    for job in photo.jobs():
        if job["phase"] not in LIVE or apps.still_at_it(job.get("by")):
            continue
        try:
            with photo.lock(job["app"]):
                sheet = (photo.app(job["app"]) or {}).get("sheet") or {}
                out.append(_repair_one(photo, job, control(sheet) if control else None, say))
        except Refused:
            continue
        except Exception as exc:  # noqa: BLE001 - one that cannot be repaired does not stop the others
            es, en = _explain(exc)
            photo.write_job({**job, "stuck": T(es, en), "by": None})
            out.append({"app": job["app"], "job": job["id"], "result": "stuck", "error": en, "error_es": es})
    return out


def mend(app_id: str) -> Optional[dict[str, Any]]:
    """For whoever is about to open an app: if this machine went off in the middle of a change of its version, leave its files
    as they were before that change. Nothing is stopped or started."""
    photo = Photo.here()
    cut = next((j for j in photo.jobs(app_id) if j["phase"] in LIVE and not apps.still_at_it(j.get("by"))), None) if photo else None
    if photo is None or cut is None:
        return None
    with photo.lock(app_id):
        done = _repair_one(photo, cut, apps.Still(), lambda _t: None)
    sheet = (photo.app(app_id) or {}).get("sheet") or {}
    if sheet.get("unit"):
        apps.Unit()._guard(sheet).unlink(missing_ok=True)       # systemd is reading it now, and will not ask for it again
    return done


# ------------------------------------------------------------------------------------------------------------- what is there now

def shapes(photo: Photo, app_id: str) -> dict[str, bool]:
    """``{database: whether its tables have the shape they had}``, to know if the older code can read the present data."""
    rec = photo.app(app_id) or {}
    out: dict[str, bool] = {}
    for index, place in enumerate(rec.get("data") or []):
        if place.get("code"):
            continue
        for rel, e in photo.entries(app_id, index).items():
            if e["k"] != "db" or not e.get("h"):
                continue
            path = files.join(place["path"], rel)
            try:
                out[rel] = os.path.isfile(path) and files.shape_of(path) == e["h"]
            except (OSError, files.sqlite3.Error):
                out[rel] = False
    return out


def lost(photo: Photo, app_id: str, *, budget_s: float = 10.0) -> dict[str, Any]:
    """What was done since the photo and would go out of sight (it is set aside, not deleted) by going back; for an app that
    is on yesterday's version, what was done on it. ``fits`` is false when the older code would not know the present data."""
    from .rollback_lost import compare, merge

    rec = photo.find(app_id)
    if rec is None or rec["state"] not in ("whole", "partial"):
        raise Refused("unknown", f"No hay foto de «{app_id}».", f"There is no photo of “{app_id}”.")
    base = photo.standing(rec["id"])
    # Going back left the data as the photo has it, so what is different from it was done on that version.
    places = _target(photo, rec, None, ("data",))["places"] if base is None or "data" in base["parts"] else []
    out = merge([compare(place["root"], _scan_place(place), place["then"], str(photo.folder(rec["id"])), budget_s=budget_s) for place in places])
    if base is not None:
        out["stay"] = {"count": 0, "bytes": 0}
    out.update(ok=True, app=rec["id"], name=rec["name"], since=base["done_at"] if base else rec["at"], on_yesterday=base is not None,
               row=app_status(photo, rec), fits=base is not None or all(shapes(photo, rec["id"]).values()))
    return out


def app_status(photo: Photo, rec: dict[str, Any]) -> dict[str, Any]:
    """An app in a few fields: what a list or a card needs."""
    app_id = rec["id"]
    jobs = photo.jobs(app_id)
    base = photo.standing(app_id)
    last = jobs[-1] if jobs else None
    running = last if last and last["phase"] in LIVE and apps.still_at_it(last.get("by")) else None
    cut = next((j for j in jobs if j["phase"] in LIVE and not apps.still_at_it(j.get("by"))), None)
    code = rec.get("code") or {}
    commit = apps.version_of(rec["sheet"])
    now = {"commit": commit, "branch": (apps.head_of(rec["sheet"]["folder"]) or {}).get("branch")} if commit else None
    return {"id": app_id, "name": rec["name"], "state": rec["state"], "taken": rec.get("at"), "stored": rec.get("stored") or 0,
            "pending": len(rec.get("pending") or []), "modules": [m["name"] for m in rec["sheet"].get("modules") or []],
            "then": {"commit": code.get("commit"), "at": code.get("at"), "subject": code.get("subject")},
            "now": now, "changed": bool(now and code and now["commit"] != code.get("commit")), "opened": (photo.closed(app_id) or {}).get("at"),
            "notes": rec.get("notes") or [],
            "on_yesterday": base is not None, "standing": _brief(base) if base else None, "running": _brief(running) if running else None,
            "cut": _brief(cut) if cut else None, "last": _brief(last) if last else None}


def _brief(job: dict[str, Any]) -> dict[str, Any]:
    keys = ("id", "app", "what", "parts", "why", "reason", "phase", "at", "done_at", "error", "log", "warnings", "notes", "aside", "stuck", "steps",
            "failed_in", "up_again", "lost")
    return {k: job[k] for k in keys if job.get(k) not in (None, [], {})}


def status(photo: Photo) -> dict[str, Any]:
    info = photo.info()
    return {"ok": True, "root": str(photo.root), **{k: info.get(k) for k in ("taken", "expires", "cut", "stored", "missing", "partial", "second")},
            "apps": [app_status(photo, rec) for a in photo.ids() if (rec := photo.app(a))]}


def delete(photo: Photo, *, everything: bool = True) -> dict[str, Any]:
    """Remove the photo. An app that is on yesterday's version keeps its part, which has its newer data. ``everything`` false
    (when it expires by itself) also leaves what was set aside with something in it that is nowhere else."""
    for job in photo.jobs():
        if job["phase"] in LIVE:
            raise Refused("busy", f"{job['name']} está cambiando de versión.", f"{job['name']} is changing version.")
    standing = {a for a in photo.ids() if photo.standing(a)}
    kept = []
    left: list[str] = []
    for job in photo.jobs():
        if job["app"] in standing or not everything and (job.get("lost") or {}).get("total"):
            kept.append(job["id"])
            continue
        for place in job.get("places") or []:
            left += files.remove_tree(place["work"]) + files.remove_tree(place["work"] + "-clean")
            beside = Path(place["work"]).parent
            if beside.name == ".rollback" and beside.is_dir() and not any(beside.iterdir()):
                beside.rmdir()
        left += files.remove_tree(photo.root / "returns" / job["id"])
    for app_id in photo.ids():
        if app_id in standing:
            continue
        folder = (photo.app(app_id) or {}).get("sheet", {}).get("folder")
        if folder and apps.is_repo(folder):
            try:
                apps.forget_label(folder, "yesterday-" + time.strftime("%y%m%d", time.localtime(photo.info().get("taken") or 0)))
            except (apps.CodeError, OSError):
                pass
        left += files.remove_tree(photo.folder(app_id))
    if kept or photo.info().get("elsewhere"):                   # a Spark that was off is asked again later
        photo.note(lambda info: info.update(gone=time.time(), kept=kept, standing=sorted(standing)))
    else:
        left += files.remove_tree(photo.root)
        try:
            if (read_json(pointer()) or {}).get("root") == str(photo.root):
                pointer().unlink()
        except OSError:
            pass
    return {"ok": not left, "kept": kept, "standing": sorted(standing), "left": left[:20]}


def expired(photo: Photo, now: Optional[float] = None) -> bool:
    info = photo.info()
    return bool(info.get("expires")) and not info.get("gone") and (now or time.time()) >= info["expires"]


# ------------------------------------------------------------------------------------------------------------------ on its own

COMMANDS = {"foto": "photo", "vuelve": "back", "deshaz": "undo", "pierde": "lost", "estado": "status", "arregla": "repair", "borra": "delete",
            "prueba": "selftest"}


def main(argv: Optional[list[str]] = None, *, defaults: Optional[dict[str, Any]] = None) -> int:
    global LANG
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    argv = list(sys.argv[1:] if argv is None else argv)
    given = defaults or {}
    p = argparse.ArgumentParser(prog="rollback", description=(__doc__ or "").split("\n\n")[0])
    p.add_argument("command", choices=sorted({*COMMANDS, *COMMANDS.values(), "carry", "mend"}))
    p.add_argument("app", nargs="?", default="")
    p.add_argument("--to", default=given.get("to", ""), help="folder of the photo")
    p.add_argument("--roots", nargs="*", default=given.get("roots") or [])
    p.add_argument("--faustus", default=given.get("faustus", ""))
    p.add_argument("--sheets", default="", help="JSON file with the sheets of the apps, instead of looking for them")
    p.add_argument("--cut", default=given.get("cut", ""))
    p.add_argument("--saved", default=given.get("saved", ""), help="folder with what was built before the update")
    p.add_argument("--repos", default=given.get("repos", ""))
    p.add_argument("--deps", default=given.get("deps", ""))
    p.add_argument("--apps", default="")
    p.add_argument("--without", default="")
    p.add_argument("--only", choices=["code", "data", "codigo", "datos"], default="")
    p.add_argument("--second", "--repasa", action="store_true")
    p.add_argument("--dry", "--mide", action="store_true")
    p.add_argument("--days", type=float, default=DAYS)
    p.add_argument("--workers", type=int, default=0, help="how many files at once")
    p.add_argument("--reserve-gb", type=float, default=RESERVE / (1 << 30))
    p.add_argument("--hub", default=given.get("hub", ""))
    p.add_argument("--token-file", default=given.get("token_file", ""))
    p.add_argument("--job", default="")
    p.add_argument("--why", default="cli")
    p.add_argument("--reason", default="")
    p.add_argument("--leave", choices=["up", "down"], default="")
    p.add_argument("--json", action="store_true")
    p.add_argument("--en", action="store_true")
    a = p.parse_args(argv)
    LANG = "en" if a.en else LANG
    command = COMMANDS.get(a.command, a.command)
    say: Callable[[str], None] = (lambda t: print(t, file=sys.stderr, flush=True)) if a.json else (lambda t: print(t, flush=True))
    try:
        result = _run(command, a, say)
    except Refused as exc:
        result = {"ok": False, "code": exc.code, "error": exc.en, "error_es": exc.es, "untouched": True}
    except (OSError, Damaged, apps.CodeError, apps.CannotStop) as exc:
        es, en = _explain(exc)
        result = {"ok": False, "error": en, "error_es": es}
    if a.json:
        print(json.dumps(result, ensure_ascii=False))
    elif command in ("status", "lost") and result.get("ok"):
        _show(command, result)
    elif not result.get("ok"):
        print(result.get("error_es" if LANG == "es" else "error") or json.dumps(result, ensure_ascii=False)[:600])
        for line in result.get("log") or []:
            print("   ", line)
        if result.get("untouched"):
            print(T("Todo sigue como estaba.", "Everything is as it was."))
    elif command in ("back", "undo"):
        print(T("Hecho.", "Done.") if not result.get("already") else T("Ya estaba en la versión de ayer.", "It was already on yesterday's version."))
        for line in result.get("warnings") or []:
            print("   ", line)
    elif command in ("delete", "repair"):
        print(T("Hecho.", "Done.") if command == "delete" else "\n".join(f"{r['app']}: {r['result']}" for r in result["jobs"]) or T("Nada a medias.", "Nothing half way."))
    return 0 if result.get("ok") else 1


def _run(command: str, a: argparse.Namespace, say: Callable[[str], None]) -> dict[str, Any]:
    if command == "carry":
        return {"ok": True, "run": str(carry(a.to or "."))}
    if command == "selftest":
        from .rollback_selftest import selftest
        return selftest(say)
    from . import rollback_remote as remote
    if command == "photo":
        if not a.to:
            raise Refused("where", "Di dónde con --to.", "Say where with --to.")
        host, there = "", []
        if a.sheets:
            sheets = [at_home(s) for s in json.loads(Path(a.sheets).read_text(encoding="utf-8"))]
        else:
            sheets = apps.find(a.roots, a.faustus)
            hub = next((s for s in sheets if s["id"] == "hub"), None)
            if hub is not None:                                 # what runs on a Spark has its data there
                host, there = remote.placed(hub["data"][0]["path"])
                sheets = [s for s in sheets if s["id"] not in {t["id"] for t in there}]
        chosen, without = ({x for x in v.split(",") if x} for v in (a.apps, a.without))
        repos_raw = read_json(a.repos) if a.repos else None
        repos = {os.path.normcase(v["pc"]): k for k, v in repos_raw.items()} if isinstance(repos_raw, dict) else {}
        sheets = [s for s in sheets if (not chosen or {s["id"], repos.get(os.path.normcase(s["folder"]))} & chosen) and s["id"] not in without]
        deps_raw = read_json(a.deps) if a.deps else None
        deps = {k: _deps_from_names(v.get("deps") or {}) for k, v in deps_raw.items()} if isinstance(deps_raw, dict) else {}
        there = [s for s in there if (not chosen or s["id"] in chosen) and s["id"] not in without]
        photo = Photo(a.to)
        if a.dry:
            result = take(photo, sheets, cut=a.cut, repos=repos, reserve=int(a.reserve_gb * (1 << 30)), dry=True, say=say)
            if there:
                up = remote.answers(host)
                names = ", ".join(s["name"].split("'")[0] for s in there)
                say(T(f"Además, en {host}: {names}. {'Contesta.' if up else 'No contesta ahora.'}",
                      f"Also, on {host}: {names}. {'It answers.' if up else 'It does not answer now.'}"))
            return result
        with photo.lock("photo"):
            result = take(photo, sheets, cut=a.cut, saved=a.saved, deps=deps, repos=repos, second=a.second, days=a.days,
                          reserve=int(a.reserve_gb * (1 << 30)), workers=a.workers, say=say) if sheets else {"ok": True, "apps": {}}
            if there:
                photo.root.mkdir(parents=True, exist_ok=True)
                got = remote.take(photo, host, there, days=a.days, second=a.second, say=say)
                result["apps"].update(got.get("apps") or {})
                if not got.get("ok"):
                    result.update(ok=False, here_ok=result["ok"], error=got.get("error"), error_es=got.get("error_es"), unreachable=got.get("unreachable"))
            return result
    if command == "mend":
        return {"ok": True, "job": mend(a.app)}
    photo_here = Photo.here(a.to)
    if photo_here is None:
        raise Refused("none", "No hay ninguna foto.", "There is no photo.")
    if command == "status":
        answer = status(photo_here)
        answer["apps"] += remote.status(photo_here)
        return answer
    if command == "delete":
        away = remote.delete(photo_here)
        answer = delete(photo_here)
        if away:
            answer.update(ok=False, error=f"{', '.join(away)} does not answer: what is there goes when it is back.",
                          error_es=f"{', '.join(away)} no contesta: lo de allí se borra cuando vuelva.")
        return {**answer, "away": away}

    def control(sheet: dict[str, Any]) -> apps.Direct:
        token = ""
        try:
            token = Path(a.token_file).read_text(encoding="utf-8").strip() if a.token_file else ""
        except OSError:
            pass
        return control_for(sheet, a.hub, token)

    if command == "repair":
        return {"ok": True, "jobs": repair(photo_here, control=control, say=say)}
    if not a.app:
        raise Refused("which", "Di qué app.", "Say which app.")
    rec = photo_here.find(a.app)
    if rec is None and remote.where(photo_here, a.app):
        job = a.job or f"{remote.where(photo_here, a.app)['id']}-{time.strftime('%Y%m%d-%H%M%S')}"
        extra = [w for flag, value in (("--only", a.only), ("--job", job), ("--why", a.why), ("--reason", a.reason), ("--leave", a.leave)) if value
                 for w in (flag, value)] if command != "lost" else []
        return remote.order(photo_here, a.app, command, *extra)
    if command == "lost":
        return lost(photo_here, a.app)
    parts = {"code": ("code",), "codigo": ("code",), "data": ("data",), "datos": ("data",)}.get(a.only, ("code", "data"))
    return change(photo_here, a.app, command, parts=parts, why=a.why, reason=a.reason, say=say, job_id=a.job,
                  control=control(rec["sheet"]) if rec else None, leave_running={"up": True, "down": False}.get(a.leave))


def _deps_from_names(raw: dict[str, list[str]]) -> dict[str, dict[str, str]]:
    """``{environment: ["name-1.2", "node_modules/x@3"]}`` as ``installed`` gives it."""
    out: dict[str, dict[str, str]] = {}
    for env, names in raw.items():
        found = {}
        for item in names:
            if "node_modules" in env:
                name, _, version = item.rpartition("@")
                found[name if "/node_modules/" in name or name.startswith("node_modules/") else "node_modules/" + name] = version
            else:
                name, _, version = item.rpartition("-")
                found[re.sub(r"[-_.]+", "-", name).lower()] = version
        out[env] = found
    return out


def _show(command: str, r: dict[str, Any]) -> None:
    if command == "status":
        print(T(f"Foto del {_day(r['taken'])} en {r['root']}, {gb(r.get('stored') or 0)}. Se borra el {_day(r['expires'])}.",
                f"Photo of {_day(r['taken'])} in {r['root']}, {gb(r.get('stored') or 0)}. It goes on {_day(r['expires'])}."))
        for a in r["apps"]:
            where = a.get("unreachable") and T(f"{a['where']} no contesta", f"{a['where']} does not answer") or T("en la de ayer", "on yesterday's") if (
                a.get("unreachable") or a.get("on_yesterday")) else T("cambia ahora", "changing now") if a.get("running") else (
                T("a medias", "half way") if a.get("cut") else a.get("where") or "")
            print(f"{a['id']:14} {_state(a.get('state') or 'missing'):12} {gb(a.get('stored') or 0):>9} {((a.get('then') or {}).get('commit') or '')[:8]:8} {where}")
        return
    from .rollback_lost import sentences
    lines = sentences(r, LANG)
    print("\n".join(lines) if lines else T("Nada nuevo desde la foto.", "Nothing new since the photo."))


if __name__ == "__main__":
    sys.exit(main())

"""Backups of every app's data folder, deduplicated, restorable, verified.

Twenty apps, twenty ``data/`` folders, twenty SQLite files and none of
them copied anywhere: that is what this fixes. A **snapshot** walks the
data folder of every app the hub knows (plus the hub's own settings),
stores each file once by content hash under ``<backups>/objects/`` and
writes a manifest ``<backups>/snapshots/<stamp>.json`` that maps paths to
hashes. Unchanged files cost nothing the second time; a snapshot of 2 GB
where 5 MB changed adds 5 MB.

SQLite databases are not copied as files (a copy taken mid-write is
corrupt): they are read through ``sqlite3``'s online backup API into a
temporary file first, so what is stored is a consistent database even
while the app writes. Their ``-wal`` / ``-shm`` sidecars are skipped.

What is skipped by default: ``logs/``, ``profiles/`` (browser profiles),
cache folders (``cache``, ``.cache``, ``caches``, ``*_cache``, ``*-cache``, ``__pycache__``; a file whose
name merely contains "cache", such as ``cache_utils.py``, is kept), temporary files,
virtual environments, downloaded models, files over ``max_file_mb`` (or
``max_sqlite_mb`` for SQLite databases), and
what ``backup.exclude`` in ``hub.json`` adds. Every skip is counted and
listed by reason so "why is X not in the backup?" is answered by the
manifest, not by guessing.

**Restore** writes a snapshot's files for one app to a folder: by default
``<app>/data.restored-<stamp>`` next to the live data, never over it; an
in-place restore is allowed only when the app is not running, and the
live folder is moved to ``data.before-restore-<stamp>`` first. **Verify**
re-hashes every object a snapshot references. **Prune** keeps the last N
complete snapshots and the latest usable snapshot for each app, then deletes
objects no retained manifest references.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

DEFAULT_EXCLUDE = ["logs", "logs/**", "profiles", "profiles/**", "*.log", "*.tmp", "*.part", "*-wal", "*-shm",
                   "*-journal", "__pycache__", "__pycache__/**", "tmp", "tmp/**",
                   # cache FOLDERS only: "*cache*" also dropped source files such as transformers/cache_utils.py,
                   # so a restored environment came back broken
                   "cache", ".cache", "caches", "*_cache", "*-cache",
                   ".venv", "venv", "site-packages", "*.whl", "legacy-material", "models--*",
                   *[folder + ext for folder in ("models/*", "*/models/*") for ext in (".safetensors", ".gguf", ".onnx")],
                   "*.lock", "url", "commands.json", "leases.json"]
SQLITE_EXT = (".db", ".sqlite", ".sqlite3", ".db3")
DEFAULT_MAX_FILE_MB = 512
DEFAULT_MAX_SQLITE_MB = 8192
DEFAULT_KEEP = 14
CHUNK = 1 << 20
SQLITE_BUSY_TIMEOUT_S = 30.0
INDEX_VERSION = 3


def _stamp(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%Y%m%d-%H%M%S")


def _excluded(rel: str, patterns: Iterable[str]) -> Optional[str]:
    rel_posix = rel.replace(os.sep, "/")
    parts = rel_posix.split("/")
    for pat in patterns:
        if fnmatch.fnmatchcase(rel_posix, pat) or fnmatch.fnmatchcase(parts[-1], pat):
            return pat
        # A folder pattern ("logs") excludes everything under it.
        if any(fnmatch.fnmatchcase(p, pat) for p in parts[:-1]):
            return pat
    return None


def _sha256_file(path: str) -> tuple[str, int]:
    h = hashlib.sha256()
    size = 0
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(CHUNK)
            if not chunk:
                break
            h.update(chunk)
            size += len(chunk)
    return h.hexdigest(), size


def _is_sqlite(path: str) -> bool:
    with open(path, "rb") as fh:
        return fh.read(16) == b"SQLite format 3\x00"


def _sqlite_consistent_copy(path: str, dest: str) -> None:
    blocked_since = None

    def progress(status: int, remaining: int, total: int) -> None:
        nonlocal blocked_since
        if status not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            blocked_since = None
            return
        now = time.monotonic()
        if blocked_since is None:
            blocked_since = now
        elif now - blocked_since >= SQLITE_BUSY_TIMEOUT_S:
            raise TimeoutError("SQLite backup is locked")

    src = sqlite3.connect(Path(path).as_uri() + "?mode=ro", uri=True, timeout=SQLITE_BUSY_TIMEOUT_S)
    try:
        dst = sqlite3.connect(dest)
        try:
            src.backup(dst, pages=1024, progress=progress, sleep=0.1)
        finally:
            dst.close()
    finally:
        src.close()


class BackupStore:
    def __init__(self, root: str, *, exclude: Optional[list[str]] = None, max_file_mb: float = DEFAULT_MAX_FILE_MB,
                 max_sqlite_mb: float = DEFAULT_MAX_SQLITE_MB, now: Callable[[], float] = time.time,
                 background: bool = True, full_sources: Optional[Callable[[], Iterable[str]]] = None):
        self.root = os.path.abspath(root)
        self.objects_dir = os.path.join(self.root, "objects")
        self.snapshots_dir = os.path.join(self.root, "snapshots")
        self.exclude = list(DEFAULT_EXCLUDE) + [str(p) for p in (exclude or [])]
        self.max_file_bytes = int(float(max_file_mb) * 1024 * 1024)
        self.max_sqlite_bytes = int(float(max_sqlite_mb) * 1024 * 1024)
        self._now = now
        self._full_sources = full_sources
        self._lock = threading.Lock()
        self.busy: Optional[str] = None
        # Manifests can weigh 100+ MB each; summaries are parsed once per file
        # version (name, mtime, size) and kept on disk across restarts.
        self._index_path = os.path.join(self.root, "snapshot-index.json")
        self._index_lock = threading.Lock()
        self._index: Optional[dict[str, Any]] = None
        self._store_cache: Optional[tuple[float, int, int]] = None
        self._store_counting = threading.Event()
        self._background = background

    # -- objects ----------------------------------------------------------------
    def _object_path(self, sha: str) -> str:
        return os.path.join(self.objects_dir, sha[:2], sha)

    def has_object(self, sha: str) -> bool:
        return os.path.isfile(self._object_path(sha))

    def _store_file(self, path: str) -> tuple[str, int, bool]:
        """Hash ``path`` and copy it into the store unless present.
        Returns ``(sha, size, was_new)``."""
        sha, size = _sha256_file(path)
        dest = self._object_path(sha)
        if os.path.isfile(dest):
            return sha, size, False
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        tmp = dest + ".tmp"
        shutil.copyfile(path, tmp)
        os.replace(tmp, dest)
        return sha, size, True

    # -- snapshots ------------------------------------------------------------
    @staticmethod
    def _summary(name: str, m: dict[str, Any]) -> dict[str, Any]:
        totals = m.get("totals", {}) or {}
        apps = m["apps"]
        if not isinstance(apps, dict):
            raise TypeError("Invalid snapshot inventory")
        for entry in apps.values():
            records = entry.get("files", [])
            if not isinstance(records, list) or any(
                not isinstance(record.get("sha"), str) or len(record["sha"]) != 64
                or any(c not in "0123456789abcdef" for c in record["sha"])
                for record in records
            ):
                raise TypeError("Invalid snapshot file list")
        present = {app: entry for app, entry in apps.items() if not entry.get("missing")}
        omissions = {}
        for app, entry in present.items():
            count = (entry.get("totals") or {}).get("sqlite_omitted")
            # Old manifests did not record the file type of a size/lock skip.
            omissions[app] = count if count is not None else sum(
                item["path"].lower().endswith(SQLITE_EXT)
                and (item.get("why", "").startswith("> ") or item.get("why") == "locked by the app (in use)")
                for item in entry.get("skipped") or [] if item.get("path")
            )
        omitted = totals.get("sqlite_omitted", sum(omissions.values()))
        scope = m.get("scope")
        if scope is None and len(apps) > 1 and "hub" in apps:
            if m.get("label") == "nightly":
                scope = "full"
            else:
                # The old format did not distinguish a full run from a selection including the Hub.
                scope = "legacy"
        return {"id": name[:-5], "ts": m.get("ts"), "apps": sorted(apps),
                "present_apps": sorted(present),
                "usable_apps": sorted(app for app, entry in present.items() if not omissions[app] and not entry.get("errors")),
                "files": totals.get("files", 0), "bytes": totals.get("bytes", 0),
                "new_bytes": totals.get("new_bytes", 0), "skipped": totals.get("skipped", 0),
                "label": m.get("label", ""), "scope": scope or "apps", "sqlite_omitted": omitted,
                "ok": m.get("ok", True) and not omitted}

    @staticmethod
    def is_full(summary: dict[str, Any], sources: Iterable[str] = ()) -> bool:
        expected = set(sources)
        return bool(summary["apps"]) and (summary["scope"] == "full" or (
            summary["scope"] == "legacy" and len(expected) > 1 and expected <= set(summary["apps"])
        ))

    @staticmethod
    def covers_sources(summary: dict[str, Any]) -> bool:
        return summary["ok"] and summary["present_apps"] == summary["apps"]

    def _load_index(self) -> dict[str, Any]:
        if self._index is None:
            try:
                with open(self._index_path, "r", encoding="utf-8") as fh:
                    data = json.load(fh)
                self._index = data if isinstance(data, dict) and data.get("version") == INDEX_VERSION else {}
            except (OSError, ValueError):
                self._index = {}
            self._index.setdefault("version", INDEX_VERSION)
            self._index.setdefault("entries", {})
        return self._index

    def list_snapshots(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        if not os.path.isdir(self.snapshots_dir):
            return out
        with self._index_lock:
            index = self._load_index()
            entries: dict[str, Any] = index["entries"]
            changed = False
            names = sorted(n for n in os.listdir(self.snapshots_dir) if n.endswith(".json"))
            for name in names:
                path = os.path.join(self.snapshots_dir, name)
                try:
                    st = os.stat(path)
                except OSError:
                    continue
                key = [st.st_mtime_ns, st.st_size]
                cached = entries.get(name)
                if cached and cached.get("key") == key:
                    out.append(dict(cached["summary"]))
                    continue
                try:
                    with open(path, "r", encoding="utf-8") as fh:
                        m = json.load(fh)
                except (OSError, ValueError):
                    continue
                try:
                    summary = self._summary(name, m)
                except (AttributeError, KeyError, TypeError):
                    continue
                entries[name] = {"key": key, "summary": summary}
                changed = True
                out.append(dict(summary))
            for gone in set(entries) - set(names):
                entries.pop(gone, None)
                changed = True
            if changed:
                try:
                    os.makedirs(self.root, exist_ok=True)
                    tmp = self._index_path + ".tmp"
                    with open(tmp, "w", encoding="utf-8") as fh:
                        json.dump(index, fh)
                    os.replace(tmp, self._index_path)
                except OSError:
                    pass
        return sorted(out, key=lambda s: (s["ts"] or 0, s["id"]))

    def load_snapshot(self, snapshot_id: str) -> Optional[dict[str, Any]]:
        if not snapshot_id or "/" in snapshot_id or "\\" in snapshot_id:
            return None
        path = os.path.join(self.snapshots_dir, snapshot_id + ".json")
        try:
            with open(path, "r", encoding="utf-8") as fh:
                manifest = json.load(fh)
            if not isinstance(manifest, dict):
                return None
            totals = manifest.get("totals")
            if isinstance(totals, dict) and "sqlite_omitted" not in totals:
                summary = self._summary(snapshot_id + ".json", manifest)
                totals["sqlite_omitted"] = summary["sqlite_omitted"]
                manifest["ok"] = summary["ok"]
            return manifest
        except (OSError, ValueError, AttributeError, KeyError, TypeError):
            return None

    def latest(self) -> Optional[str]:
        snaps = self.list_snapshots()
        return snaps[-1]["id"] if snaps else None

    def snapshot(self, sources: dict[str, str], *, label: str = "", full: bool = False,
                 progress: Optional[Callable[[str], None]] = None) -> dict[str, Any]:
        """Back up the sources. The caller knows whether they are the entire inventory."""
        with self._lock:
            if self.busy:
                return {"ok": False, "error": f"a backup is already running: {self.busy}"}
            self.busy = "snapshot"
        try:
            return self._snapshot(sources, label=label, full=full, progress=progress)
        finally:
            with self._lock:
                self.busy = None
                # Keep the last figures on screen but mark them stale: the next read recounts.
                self._store_cache = (0.0, *self._store_cache[1:]) if self._store_cache else None

    def _scan_sources(self, roots: dict[Path, list[str]], apps: dict[str, Any]):
        """Walk outermost roots once, yielding each file with its paths in the owning sources."""
        ancestors = {parent for folder in roots for parent in folder.parents}
        store = Path(self.root).resolve()
        pending: dict[Path, dict[str, str]] = {}
        visited: set[Path] = set()

        def walk_error(exc: OSError) -> None:
            for app in pending.pop(Path(exc.filename), {}):
                apps[app]["errors"].append(str(exc))

        for folder in sorted(roots):
            if any(parent in roots for parent in folder.parents):
                continue
            pending[folder] = dict.fromkeys(roots[folder], "")
            for directory, dirs, names in os.walk(folder, onerror=walk_error):
                current = Path(directory)
                owners = pending.pop(current)
                if current in roots:
                    visited.add(current)
                    owners.update(dict.fromkeys(roots[current], ""))
                if current.is_relative_to(store):
                    dirs[:] = []
                    for app, prefix in owners.items():
                        apps[app]["skipped"].append({"path": (prefix or ".") + "/", "why": "backup store"})
                    continue
                keep_dirs = []
                for name in sorted(dirs):
                    child = current / name
                    child_owners = {}
                    for app, prefix in owners.items():
                        rel = f"{prefix}/{name}" if prefix else name
                        why = "backup store" if child == store else _excluded(rel, self.exclude)
                        if why:
                            apps[app]["skipped"].append({"path": rel + "/", "why": why})
                        else:
                            child_owners[app] = rel
                    if child != store and (child_owners or child in roots or child in ancestors):
                        pending[child] = child_owners
                        keep_dirs.append(name)
                dirs[:] = keep_dirs
                for name in sorted(names):
                    paths = {}
                    for app, prefix in owners.items():
                        rel = f"{prefix}/{name}" if prefix else name
                        why = _excluded(rel, self.exclude)
                        if why:
                            apps[app]["skipped"].append({"path": rel, "why": why})
                        else:
                            paths[app] = rel
                    if paths:
                        yield str(current / name), paths
        for folder in roots.keys() - visited:
            for app in roots[folder]:
                apps[app]["errors"].append("source could not be walked")

    def _snapshot(self, sources: dict[str, str], *, label: str, full: bool,
                  progress: Optional[Callable[[str], None]]) -> dict[str, Any]:
        ts = self._now()
        stamp = sid = _stamp(ts)
        os.makedirs(self.snapshots_dir, exist_ok=True)
        os.makedirs(self.objects_dir, exist_ok=True)
        sequence = 0
        while os.path.exists(os.path.join(self.snapshots_dir, sid + ".json")):
            sequence += 1
            sid = f"{stamp}-{sequence:04d}"
        scope = "full" if full else "apps"
        apps: dict[str, Any] = {}
        roots: dict[Path, list[str]] = {}
        for app_id, folder in sorted(sources.items()):
            if progress:
                progress(app_id)
            entry: dict[str, Any] = {"folder": folder, "files": [], "skipped": [], "errors": []}
            apps[app_id] = entry
            if folder and os.path.isdir(folder):
                roots.setdefault(Path(folder).resolve(), []).append(app_id)
            else:
                entry["missing"] = True

        t_files = t_bytes = t_new = t_new_bytes = sqlite_omitted = 0
        for full_path, paths in self._scan_sources(roots, apps):
            sqlite = full_path.lower().endswith(SQLITE_EXT)
            skip = None
            error = None
            try:
                st = os.stat(full_path)
                # The WAL can hold committed pages even for a small file with a custom suffix.
                sqlite = _is_sqlite(full_path)
                limit = self.max_sqlite_bytes if sqlite else self.max_file_bytes
                if st.st_size > limit:
                    skip = {"why": f"> {limit // (1024 * 1024)} MB", "bytes": st.st_size}
                elif sqlite:
                    fd, tmp = tempfile.mkstemp(prefix="hoard-bk-", suffix=".db")
                    os.close(fd)
                    try:
                        _sqlite_consistent_copy(full_path, tmp)
                        actual = os.path.getsize(tmp)
                        if actual > limit:
                            skip = {"why": f"> {limit // (1024 * 1024)} MB", "bytes": actual}
                        else:
                            sha, size, new = self._store_file(tmp)
                    finally:
                        Path(tmp).unlink(missing_ok=True)
                else:
                    sha, size, new = self._store_file(full_path)
            except (PermissionError, TimeoutError):
                skip = {"why": "locked by the app (in use)"}
            except (OSError, sqlite3.Error) as exc:
                error = f"{type(exc).__name__}: {exc}"
                if sqlite:
                    skip = {"why": "SQLite backup failed"}

            if skip or error:
                sqlite_omitted += int(sqlite)
                for app, rel in paths.items():
                    entry = apps[app]
                    if error:
                        entry["errors"].append(f"{rel}: {error}")
                    if skip:
                        entry["skipped"].append({"path": rel, "kind": "sqlite" if sqlite else "file", **skip})
                continue

            for app, rel in paths.items():
                apps[app]["files"].append({"path": rel, "sha": sha, "bytes": size, "mtime": st.st_mtime,
                                          "kind": "sqlite" if sqlite else "file"})
            t_files += 1
            t_bytes += size
            if new:
                t_new += 1
                t_new_bytes += size

        errors = []
        for app, entry in apps.items():
            entry["totals"] = {"files": len(entry["files"]), "bytes": sum(f["bytes"] for f in entry["files"]),
                               "skipped": len(entry["skipped"]), "errors": len(entry["errors"]),
                               "sqlite_omitted": sum(f.get("kind") == "sqlite" for f in entry["skipped"])}
            errors.extend(f"{app}: {error}" for error in entry["errors"])
        totals = {"apps": len(sources), "files": t_files, "bytes": t_bytes, "new_files": t_new,
                  "new_bytes": t_new_bytes, "skipped": sum(len(e["skipped"]) for e in apps.values()),
                  "errors": len(errors), "sqlite_omitted": sqlite_omitted, "seconds": round(self._now() - ts, 2)}
        manifest = {"id": sid, "ts": ts, "label": label, "scope": scope, "apps": apps, "totals": totals,
                    "ok": not errors and not sqlite_omitted}
        path = os.path.join(self.snapshots_dir, sid + ".json")
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(manifest, fh, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
        return {"ok": manifest["ok"], "snapshot": sid, "ts": ts, "label": label, "scope": scope, "totals": totals,
                "sqlite_omitted": sqlite_omitted, "apps": {k: {"missing": True} if v.get("missing") else v["totals"]
                                                         for k, v in apps.items()},
                "errors": errors[:20], "root": self.root}

    # -- restore --------------------------------------------------------------
    def restore(self, snapshot_id: str, app_id: str, *, dest: Optional[str] = None, in_place: bool = False,
                app_running: Optional[bool] = None,
                destination_guard: Optional[Callable[[str, str], Optional[str]]] = None) -> dict[str, Any]:
        m = self.load_snapshot(snapshot_id)
        if m is None:
            return {"ok": False, "error": f"unknown snapshot: {snapshot_id}"}
        entry = (m.get("apps") or {}).get(app_id)
        if not entry or entry.get("missing"):
            return {"ok": False, "error": f"snapshot {snapshot_id} has no data for {app_id}"}
        live = entry.get("folder") or ""
        stamp = _stamp(self._now())
        if in_place:
            if app_running:
                return {"ok": False, "error": f"{app_id} is running: stop it before restoring in place"}
            if not live:
                return {"ok": False, "error": "the snapshot does not record the live folder"}
            target = live
        else:
            target = dest or (os.path.join(os.path.dirname(live.rstrip("/\\")), os.path.basename(live.rstrip("/\\")) + f".restored-{stamp}")
                              if live else os.path.join(self.root, "restored", f"{app_id}-{stamp}"))
        target = os.path.abspath(target)
        if destination_guard:
            problem = destination_guard(target, live)
            if problem:
                return {"ok": False, "error": problem}
        if os.path.abspath(self.root) in (target, os.path.dirname(target)) and not dest:
            pass
        if target.startswith(self.objects_dir) or target.startswith(self.snapshots_dir):
            return {"ok": False, "error": "refusing to restore into the backup store itself"}
        moved_aside = None
        if in_place and os.path.isdir(target) and os.listdir(target):
            moved_aside = target.rstrip("/\\") + f".before-restore-{stamp}"
            os.rename(target, moved_aside)
        os.makedirs(target, exist_ok=True)
        if not in_place and os.listdir(target):
            return {"ok": False, "error": f"destination is not empty: {target}"}
        written, missing = 0, []
        for f in entry.get("files") or []:
            src = self._object_path(f["sha"])
            if not os.path.isfile(src):
                missing.append(f["path"]); continue
            out = os.path.join(target, f["path"].replace("/", os.sep))
            os.makedirs(os.path.dirname(out), exist_ok=True)
            shutil.copyfile(src, out)
            try:
                os.utime(out, (f.get("mtime") or self._now(), f.get("mtime") or self._now()))
            except OSError:
                pass
            written += 1
        return {"ok": not missing, "snapshot": snapshot_id, "app": app_id, "dest": target, "files": written,
                "missing": missing[:20], "in_place": in_place, "previous_data": moved_aside,
                "skipped_in_snapshot": len(entry.get("skipped") or [])}

    # -- verify / prune -------------------------------------------------------
    def verify(self, snapshot_id: Optional[str] = None) -> dict[str, Any]:
        sid = snapshot_id or self.latest()
        if not sid:
            return {"ok": False, "error": "no snapshots"}
        m = self.load_snapshot(sid)
        if m is None:
            return {"ok": False, "error": f"unknown snapshot: {sid}"}
        checked, bad, missing = 0, [], []
        seen: set[str] = set()
        for app_id, entry in (m.get("apps") or {}).items():
            for f in entry.get("files") or []:
                sha = f["sha"]
                if sha in seen:
                    continue
                seen.add(sha)
                path = self._object_path(sha)
                if not os.path.isfile(path):
                    missing.append(f"{app_id}/{f['path']}"); continue
                got, _ = _sha256_file(path)
                checked += 1
                if got != sha:
                    bad.append(f"{app_id}/{f['path']}")
        return {"ok": not bad and not missing, "snapshot": sid, "objects_checked": checked,
                "sqlite_omitted": (m.get("totals") or {}).get("sqlite_omitted", 0),
                "corrupt": bad[:20], "missing": missing[:20]}

    def prune(self, keep: int = DEFAULT_KEEP) -> dict[str, Any]:
        with self._lock:
            if self.busy:
                return {"ok": False, "error": f"busy: {self.busy}"}
            self.busy = "prune"
        try:
            snaps = self.list_snapshots()
            keep = max(1, int(keep))
            expected: set[str] = set()
            if self._full_sources is not None and any(s["scope"] == "legacy" for s in snaps):
                try:
                    expected.update(self._full_sources())
                except ValueError:
                    pass  # An unreadable source inventory cannot establish the scope of old runs.
            full = [s for s in snaps if self.is_full(s, expected)]
            kept = {s["id"] for s in [s for s in full if self.covers_sources(s)][-keep:]}
            kept.update(s["id"] for s in full[-1:])
            latest_by_app: dict[str, str] = {}
            usable_by_app: dict[str, str] = {}
            for s in snaps:
                # Ambiguous historical family manifests could be old full runs.
                if s["scope"] == "legacy" and not self.is_full(s, expected):
                    kept.add(s["id"])
                latest_by_app.update(dict.fromkeys(s["present_apps"], s["id"]))
                usable_by_app.update(dict.fromkeys(s["usable_apps"], s["id"]))
            kept.update(latest_by_app.values())
            kept.update(usable_by_app.values())

            try:
                manifests = {name[:-5] for name in os.listdir(self.snapshots_dir) if name.endswith(".json")}
            except FileNotFoundError:
                if os.path.isdir(self.objects_dir):
                    return {"ok": False, "error": "prune stopped: snapshot directory is missing"}
                manifests = set()
            except OSError as exc:
                return {"ok": False, "error": f"prune stopped: {exc}"}
            if manifests != {s["id"] for s in snaps}:
                return {"ok": False, "error": "prune stopped: unreadable snapshot manifest"}
            referenced: set[str] = set()
            for sid in kept:
                m = self.load_snapshot(sid)
                if not isinstance(m, dict) or not isinstance(m.get("apps"), dict):
                    return {"ok": False, "error": f"prune stopped: unreadable snapshot {sid}"}
                try:
                    referenced.update(f["sha"] for e in m["apps"].values() for f in e.get("files") or [])
                except (AttributeError, KeyError, TypeError):
                    return {"ok": False, "error": f"prune stopped: invalid file records in snapshot {sid}"}
            dropped = []
            for s in snaps:
                sid = s["id"]
                if sid in kept:
                    continue
                try:
                    os.remove(os.path.join(self.snapshots_dir, sid + ".json"))
                except OSError as exc:
                    return {"ok": False, "dropped_snapshots": dropped, "error": str(exc)}
                dropped.append(sid)
            removed, freed = 0, 0
            if os.path.isdir(self.objects_dir):
                for sub in os.listdir(self.objects_dir):
                    d = os.path.join(self.objects_dir, sub)
                    if not os.path.isdir(d):
                        continue
                    for name in os.listdir(d):
                        if name.endswith(".tmp") or name not in referenced:
                            p = os.path.join(d, name)
                            try:
                                size = os.path.getsize(p)
                                os.remove(p)
                                freed += size
                                removed += 1
                            except OSError:
                                pass
            return {"ok": True, "dropped_snapshots": dropped, "kept": len(kept),
                    "objects_removed": removed, "bytes_freed": freed}
        finally:
            with self._lock:
                self.busy = None
                # Keep the last figures on screen but mark them stale: the next read recounts.
                self._store_cache = (0.0, *self._store_cache[1:]) if self._store_cache else None

    STORE_TOTALS_TTL_S = 300.0

    def _walk_store(self) -> tuple[int, int]:
        size, count = 0, 0
        stack = [self.objects_dir]
        while stack:
            try:
                with os.scandir(stack.pop()) as it:
                    for entry in it:
                        try:
                            if entry.is_dir(follow_symlinks=False):
                                stack.append(entry.path)
                            else:
                                size += entry.stat(follow_symlinks=False).st_size  # cached by the directory read on Windows
                                count += 1
                        except OSError:
                            pass
            except OSError:
                pass
        return size, count

    def _recount_store(self) -> None:
        try:
            size, count = self._walk_store()
            self._store_cache = (self._now(), size, count)
            with self._index_lock:
                index = self._load_index()
                index["store"] = {"ts": self._store_cache[0], "bytes": size, "objects": count}
                try:
                    tmp = self._index_path + ".tmp"
                    with open(tmp, "w", encoding="utf-8") as fh:
                        json.dump(index, fh)
                    os.replace(tmp, self._index_path)
                except OSError:
                    pass
        finally:
            self._store_counting.clear()

    def _store_totals(self) -> tuple[int, int]:
        """Size and count of the object store. Walking it takes seconds, so callers get the last known
        figures (kept in the index across restarts) and a stale or missing answer is refreshed in the
        background; a run or prune drops the in-memory copy so the next read recounts."""
        cached = self._store_cache
        if cached is None:
            with self._index_lock:
                stored = self._load_index().get("store")
            if isinstance(stored, dict):
                cached = (float(stored.get("ts") or 0), int(stored.get("bytes") or 0), int(stored.get("objects") or 0))
                self._store_cache = cached
        stale = cached is None or self._now() - cached[0] >= self.STORE_TOTALS_TTL_S
        if stale and os.path.isdir(self.objects_dir) and not self._store_counting.is_set():
            self._store_counting.set()
            if self._background:
                threading.Thread(target=self._recount_store, name="hoard-hub-backup-count", daemon=True).start()
            else:
                self._recount_store()
                cached = self._store_cache
        return (cached[1], cached[2]) if cached else (0, 0)

    def status(self) -> dict[str, Any]:
        snaps = self.list_snapshots()
        size, count = self._store_totals()
        last = snaps[-1] if snaps else None
        return {"root": self.root, "snapshots": len(snaps), "objects": count, "store_bytes": size,
                "last": last, "busy": self.busy, "exclude": self.exclude,
                "max_file_mb": self.max_file_bytes / CHUNK, "max_sqlite_mb": self.max_sqlite_bytes / CHUNK}

    def diff(self, a: str, b: str, app_id: Optional[str] = None) -> dict[str, Any]:
        ma, mb = self.load_snapshot(a), self.load_snapshot(b)
        if ma is None or mb is None:
            return {"ok": False, "error": "unknown snapshot"}
        out: dict[str, Any] = {"ok": True, "a": a, "b": b, "apps": {}}
        apps = [app_id] if app_id else sorted(set(ma.get("apps", {})) | set(mb.get("apps", {})))
        for aid in apps:
            fa = {f["path"]: f["sha"] for f in (ma.get("apps", {}).get(aid) or {}).get("files") or []}
            fb = {f["path"]: f["sha"] for f in (mb.get("apps", {}).get(aid) or {}).get("files") or []}
            out["apps"][aid] = {"added": sorted(set(fb) - set(fa))[:50], "removed": sorted(set(fa) - set(fb))[:50],
                                "changed": sorted(p for p in set(fa) & set(fb) if fa[p] != fb[p])[:50]}
        return out

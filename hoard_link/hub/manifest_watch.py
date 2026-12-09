"""Manifest freshness: the Hub reads every app's ``faustus-plugin.json`` when it scans, and notices later edits.

A manifest edited while the Hub runs (a new ``x-family.open`` pattern, ``status_path``, ``status_tool``,
``absorbed_by``...) used to stay invisible until the Hub restarted. :class:`ManifestWatch` keeps, for every app, the
manifest's path, its modification time and size at the last read, and compares them cheaply:

* at most every ``CHECK_INTERVAL_S`` seconds, lazily, when the Hub is asked for its apps (no thread of its own);
* for one app when the Hub restarts it, and when opening a URI found no pattern for it;
* on demand with :meth:`ManifestWatch.reload` (the action ``hub_reload_manifests``).

Only a changed manifest is read again. A manifest that no longer parses (half written, broken JSON, no ``id`` or
``app`` block) never replaces the good one: the previous reading stays and the error is kept and logged once per
version of the file. A reload publishes a new app map as a whole, then the Hub drops what it derived from the old
manifest (the snapshot, the URI resolver's view, the central memory panel, the search tool catalogue).

:meth:`ManifestWatch.status` (``GET /api/manifests``, tool ``hub_manifests``) says when each manifest was read.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from typing import Any, Callable, Iterable, Optional

from .facets import Facet, Request, deny_anonymous, deny_unless_hub

log = logging.getLogger("hoard_hub.manifests")

#: How often, at most, the manifests are compared with what was read (seconds).
CHECK_INTERVAL_S = 20.0


def signature(path: str) -> Optional[tuple[int, int]]:
    """``(mtime_ns, size)`` of a file, or None when it cannot be read."""
    try:
        info = os.stat(path)
    except OSError:
        return None
    return info.st_mtime_ns, info.st_size


def parse_error(path: str) -> str:
    """Why a manifest cannot be used as it stands on disk ("" when it parses as a JSON object)."""
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            raw = json.load(fh)
    except OSError as exc:
        return f"cannot read: {exc.strerror or exc}"
    except ValueError as exc:
        return f"invalid JSON: {exc}"
    if not isinstance(raw, dict):
        return "not a JSON object"
    return ""


class ManifestWatch:
    """What was read of each manifest, and the cheap comparison with the disk.

    ``reload_one(app_id)`` is the Hub's: it reads that app's manifest again and publishes it, returning
    ``(ok, detail)``. ``full_rescan()`` scans every root again (used when ids or folders change)."""

    def __init__(self, reload_one: Callable[[str], tuple[bool, str]], full_rescan: Callable[[], Any], *,
                 interval_s: float = CHECK_INTERVAL_S, clock: Callable[[], float] = time.monotonic,
                 enabled: bool = True):
        self._reload_one = reload_one
        self._full_rescan = full_rescan
        self.interval_s = float(interval_s)
        self.clock = clock
        self.enabled = enabled
        self._lock = threading.RLock()
        self._checking = threading.Lock()
        self._records: dict[str, dict[str, Any]] = {}
        self._last_check = clock()
        self.checks = 0

    # -- what was read --------------------------------------------------------------------------------------------
    def record(self, apps: Iterable[Any]) -> None:
        """After a full scan: every app's manifest as it was just read."""
        now = time.time()
        fresh: dict[str, dict[str, Any]] = {}
        with self._lock:
            for app in apps:
                path = str(getattr(app, "manifest_path", "") or "")
                if not path:
                    continue
                old = self._records.get(app.id) or {}
                fresh[app.id] = {"app": app.id, "manifest": path, "signature": signature(path), "read_at": now,
                                 "reloads": int(old.get("reloads") or 0), "error": "", "bad_signature": None,
                                 "checked_at": now}
            self._records = fresh

    def record_one(self, app_id: str, path: str) -> None:
        now = time.time()
        with self._lock:
            old = self._records.get(app_id) or {}
            self._records[app_id] = {"app": app_id, "manifest": path, "signature": signature(path), "read_at": now,
                                     "reloads": int(old.get("reloads") or 0) + 1, "error": "", "bad_signature": None,
                                     "checked_at": now}

    # -- comparing ------------------------------------------------------------------------------------------------
    def due(self) -> bool:
        return self.enabled and self.clock() - self._last_check >= self.interval_s

    def maybe_check(self) -> list[str]:
        """The periodic comparison, when it is due and no other comparison is running. Never raises."""
        if not self.due() or not self._checking.acquire(blocking=False):
            return []
        try:
            return self._check(None, "poll")
        except Exception:  # noqa: BLE001 - a failed comparison never breaks the caller's request
            log.exception("manifest check failed")
            return []
        finally:
            self._checking.release()

    def check(self, app_ids: Optional[Iterable[str]] = None, *, reason: str = "request") -> list[str]:
        """Compare now (only ``app_ids`` when given) and reload what changed; the ids reloaded."""
        if not self.enabled:
            return []
        with self._checking:
            return self._check(None if app_ids is None else [a for a in app_ids if a], reason)

    def _check(self, app_ids: Optional[list[str]], reason: str) -> list[str]:
        self.checks += 1
        if app_ids is None:
            self._last_check = self.clock()
        with self._lock:
            rows = [dict(r) for k, r in self._records.items() if app_ids is None or k in app_ids]
        reloaded = []
        now = time.time()
        for row in rows:
            app_id, path = row["app"], row["manifest"]
            current = signature(path)
            with self._lock:
                if app_id in self._records:
                    self._records[app_id]["checked_at"] = now
            if current == row["signature"] or (current is not None and current == row.get("bad_signature")):
                continue
            if current is None:
                self._note_error(app_id, current, "the manifest is missing: the last good reading stays")
                continue
            problem = parse_error(path)
            if problem:
                self._note_error(app_id, current, problem + " (the last good reading stays)")
                continue
            try:
                ok, detail = self._reload_one(app_id)
            except Exception as exc:  # noqa: BLE001
                ok, detail = False, f"{type(exc).__name__}: {exc}"
            if ok:
                reloaded.append(app_id)
                log.info("manifest of %s reloaded (%s)", app_id, reason)
            else:
                self._note_error(app_id, current, (detail or "not usable") + " (the last good reading stays)")
        return reloaded

    def _note_error(self, app_id: str, sig: Optional[tuple[int, int]], error: str) -> None:
        with self._lock:
            rec = self._records.get(app_id)
            if rec is None:
                return
            first = rec.get("bad_signature") != sig or rec.get("error") != error
            rec["error"], rec["bad_signature"], rec["error_at"] = error, sig, time.time()
        if first:
            log.warning("manifest of %s not reloaded: %s", app_id, error)

    def reload(self, *, full: bool = False) -> dict[str, Any]:
        """The explicit action: compare every manifest now and reload the changed ones (``full``: scan every root
        again, which also finds new and removed apps). Idempotent: a second call with nothing changed reloads
        nothing."""
        if not self.enabled:
            return {"ok": False, "error": "manifests are not watched on this hub (isolated)"}
        if full:
            with self._checking:
                before = {k: r.get("signature") for k, r in self._records.items()}
                apps = self._full_rescan()
                self._last_check = self.clock()
            ids = [a.id for a in apps]
            added = sorted(set(ids) - set(before))
            removed = sorted(set(before) - set(ids))
            changed = sorted(k for k in ids if k in before and before[k] != (self._records.get(k) or {}).get("signature"))
            if added or removed or changed:
                log.info("manifests rescanned: %d added, %d removed, %d changed", len(added), len(removed), len(changed))
            return {"ok": True, "full": True, "reloaded": changed, "added": added, "removed": removed,
                    "apps": len(ids), "errors": self.errors()}
        reloaded = self.check(reason="action")
        return {"ok": True, "full": False, "reloaded": reloaded, "errors": self.errors()}

    # -- views ----------------------------------------------------------------------------------------------------
    def errors(self) -> list[dict[str, Any]]:
        with self._lock:
            return [{"app": r["app"], "error": r["error"]} for r in self._records.values() if r.get("error")]

    def status(self) -> dict[str, Any]:
        with self._lock:
            rows = [{"app": r["app"], "manifest": r["manifest"], "read_at": r["read_at"],
                     "mtime": (r["signature"][0] / 1e9) if r.get("signature") else None,
                     "size": r["signature"][1] if r.get("signature") else None,
                     "checked_at": r.get("checked_at"), "reloads": r.get("reloads", 0),
                     **({"error": r["error"], "error_at": r.get("error_at")} if r.get("error") else {})}
                    for r in sorted(self._records.values(), key=lambda r: r["app"])]
        return {"ok": True, "enabled": self.enabled, "interval_s": self.interval_s, "checks": self.checks,
                "manifests": rows, "errors": sum(1 for r in rows if r.get("error"))}


class ManifestsFacet(Facet):
    """``GET /api/manifests`` (when each manifest was read; a family caller), ``POST /api/manifests/reload``
    (the Hub's page or token) and the tools ``hub_manifests`` / ``hub_reload_manifests``."""

    id = "manifests"

    def _watch(self) -> Optional[ManifestWatch]:
        return getattr(self.hub, "manifests", None)

    def status(self) -> dict[str, Any]:
        watch = self._watch()
        return watch.status() if watch is not None else {"ok": False, "status": 409, "error": "no manifest watch"}

    def reload(self, full: bool = False) -> dict[str, Any]:
        watch = self._watch()
        if watch is None:
            return {"ok": False, "status": 409, "error": "no manifest watch"}
        return watch.reload(full=full)

    def get(self, req: Request) -> Optional[Any]:
        if req.path != "/api/manifests":
            return None
        return deny_anonymous(req) or self.status()

    def post(self, req: Request) -> Optional[Any]:
        if req.path != "/api/manifests/reload":
            return None
        body = req.body if isinstance(req.body, dict) else {}
        return deny_unless_hub(req) or self.reload(full=body.get("full") is True)

    @classmethod
    def tools(cls) -> list[dict[str, Any]]:
        return [
            {"name": "hub_manifests",
             "description": "When the Hub last read each app's manifest (faustus-plugin.json): path, modification time "
                            "and size read, when it was last compared with the disk, how many times it was reloaded, "
                            "and the error when the file on disk cannot be used (the last good reading stays). "
                            "Keywords: manifiestos, recargar manifiesto, manifest freshness.",
             "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
             "annotations": {"readOnlyHint": True}},
            {"name": "hub_reload_manifests",
             "description": "Compare every app manifest with the disk now and read again the ones that changed "
                            "(a broken file never replaces the good reading). full=true scans every root again, "
                            "which also finds new and removed apps. Idempotent. Keywords: recargar manifiestos, "
                            "reload manifests.",
             "inputSchema": {"type": "object", "properties": {
                 "full": {"type": "boolean", "default": False,
                          "description": "Scan every root again (new or removed apps), not only compare."}},
                 "additionalProperties": False},
             "annotations": {"idempotentHint": True}},
        ]

    def handlers(self) -> dict[str, Any]:
        def strip(res: dict[str, Any]) -> dict[str, Any]:
            res.pop("status", None)
            return res
        return {"hub_manifests": lambda _a: strip(self.status()),
                "hub_reload_manifests": lambda a: strip(self.reload(full=(a or {}).get("full") is True))}


__all__ = ["CHECK_INTERVAL_S", "ManifestWatch", "ManifestsFacet", "parse_error", "signature"]
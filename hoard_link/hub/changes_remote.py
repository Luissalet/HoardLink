"""Undoing in an app that only keeps the record: the Node apps (``js/hoard-commons/fam-undo.js``).

They write the same journal as the Python ones, read a thing and write one place of it. What clashes, what goes back and what
an undo that was cut left is worked out here, with the one engine there is (:class:`hoard_link.fam_undo.Changes`), over the
files of the app's data folder and four small routes."""

from __future__ import annotations

import contextlib
import json
import os
import sqlite3
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Iterable, Iterator, Mapping, Optional, Sequence
from urllib.parse import quote

from ..agent_journal import JOURNAL_FILE
from ..agentkit import AppError
from ..fam_proposals import AFTER, MISSING, STORE_FILE, _parse, split_path
from ..fam_undo import Changes, answer
from . import contract, procs

ROUTE = "/api/agent/changes"
OWN_S = 600.0


class Unreachable(BaseException):
    """The app did not answer. It stops the engine where it was, as if the computer had gone off: nothing is known of what the
    app was asked, and the next reading of its record tells."""


class _Store:
    """The app's own ``proposals.db``, opened only while something is read or marked in it."""

    def __init__(self, path: Path) -> None:
        self.path = path

    @contextlib.contextmanager
    def _open(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path, timeout=5.0)
        try:
            conn.row_factory = sqlite3.Row
            with conn:
                yield conn
        finally:
            conn.close()

    def query(self, sql: str, args: Sequence[Any] = ()) -> list[dict[str, Any]]:
        with self._open() as conn:
            return [dict(r) for r in conn.execute(sql, tuple(args)).fetchall()]

    def one(self, sql: str, args: Sequence[Any] = ()) -> Optional[dict[str, Any]]:
        return next(iter(self.query(sql, args)), None)

    def execute(self, sql: str, args: Sequence[Any] = ()) -> None:
        with self._open() as conn:
            conn.execute(sql, tuple(args))


class _Things:
    """The part of :class:`~hoard_link.fam_proposals.Proposals` that undoing uses, asked to the app."""

    def __init__(self, ask: Any, app: str, data_dir: Path, kinds: Mapping[str, Any]) -> None:
        self.ask, self.app, self.data_dir = ask, app, data_dir
        self.kinds = {name: SimpleNamespace(name=name, whole=bool((facts or {}).get("whole")), title=None, label=None, split=None) for name, facts in kinds.items()}
        self.db = _Store(data_dir / STORE_FILE)
        self._tools: dict[str, Any] = {}
        self._lock = threading.RLock()

    def context(self) -> None:
        return None

    def _kind_of(self, uri: str) -> tuple[Any, str]:
        host, kind, ident = _parse(uri)
        if host != self.app or kind not in self.kinds:
            raise AppError("invalid_arguments", f"{self.app} does not keep {uri}.")
        return self.kinds[kind], ident

    def document(self, uri: str) -> Any:
        found = self.ask("GET", f"/thing?uri={quote(uri, safe='')}")
        return found.get("document") if found.get("found") else MISSING

    def _put(self, uri: str, path: str, op: str, value: Any, after: Any = None, change: Optional[Mapping[str, Any]] = None) -> Any:
        change = dict(change or {})
        body: dict[str, Any] = {"uri": uri, "path": path, "op": op, "after": after, "change": {k: v for k, v in change.items() if k not in ("before", "after", "names")}}
        if value is not MISSING:
            body["value"] = value
        if split_path(path)[-1:] != (AFTER,):                      # a move has no value of before to compare with
            body["check"] = True
            if change.get("before", MISSING) is not MISSING:
                body["was"] = change["before"]
        return self.ask("POST", "/put", body).get("made")

    def _rehearse(self, _tool: str) -> bool:
        return False


class RemoteChanges(Changes):
    """The engine over an app's files, whose reads, writes and lines go through the app."""

    def __init__(self, ask: Any, app: str, data_dir: Path, kinds: Mapping[str, Any]) -> None:
        super().__init__(data_dir, app=app, proposals=_Things(ask, app, data_dir, kinds))
        self.ask = ask
        self._labels: dict[tuple[str, str], str] = {}

    def append(self, row: Mapping[str, Any]) -> dict[str, Any]:
        return self.ask("POST", "/note", {"row": dict(row)})["row"]

    def _packed(self, steps: list[dict[str, Any]], *, most: int = 0) -> dict[str, Any]:
        return {"changes": steps} if steps else {}                 # the app keeps the long ones in a file

    def lines(self, rows: Optional[Sequence[dict[str, Any]]] = None) -> list[dict[str, Any]]:
        found = super().lines(rows)
        self._labels = {(str(s.get("uri")), str(s.get("path"))): str(s["label"]) for line in found for s in line["steps"] if s.get("label")}
        return found

    def _label(self, uri: str, step: Mapping[str, Any], old: Any, new: Any) -> str:
        """The app gave its places a name when they were written down; one that has none is told by the names in its path."""
        known = step.get("label") or self._labels.get((uri, str(step.get("path"))))
        if known:
            return str(known)
        here, words = old if step["op"] == "delete" or new is MISSING else new, []
        for part in split_path(step.get("path") or ""):
            here = next((i for i in here if isinstance(i, Mapping) and str(i.get("id")) == part), None) if isinstance(here, list) else here.get(part) if isinstance(here, Mapping) else None
            words.append(str(here.get("title") or here.get("name") or part)[:80] if isinstance(here, Mapping) else part)
        return ", ".join(w for w in words if not w.startswith("@"))[:200]


def asker(app: Any, timeout: float) -> Any:
    """``ask(method, path, body)``: what the app answers, its refusals as :class:`AppError`."""
    def ask(method: str, path: str, body: Optional[Mapping[str, Any]] = None) -> dict[str, Any]:
        token = contract.read_token(app.token_file)
        # not «application/json»: the app reads this body itself, whatever its own limit for the rest
        headers = {"Accept": "application/json", "User-Agent": "hoard-hub", **({"Authorization": f"Bearer {token}"} if token else {}),
                   **({"Content-Type": "application/vnd.hoard.changes"} if body is not None else {})}
        request = urllib.request.Request(app.url + ROUTE + path, data=None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8"), method=method, headers=headers)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), procs._LazyHTTPSHandler(), contract.NoRedirect())
        try:
            with opener.open(request, timeout=timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            try:
                said = json.loads(error.read().decode("utf-8", "replace"))
            except ValueError:
                said = {}
            if error.code >= 500 and not said.get("code"):
                raise Unreachable(f"HTTP {error.code}") from error
            raise AppError(str(said.get("code") or "failed"), str(said.get("error") or f"HTTP {error.code}"), status=error.code) from error
        except (OSError, ValueError) as error:
            raise Unreachable(f"{type(error).__name__}: {error}") from error
    return ask


def record_folders(app: Any) -> list[Path]:
    """Where an app on this computer may keep its record: its data folder, and the one its manifest names from there
    (``x-family.record_dir``: Writer declares its backups as its data, and the record is beside them)."""
    if app is None or not app.data_dir:
        return []
    family = app.family if isinstance(app.family, dict) else {}
    return [Path(app.data_dir), *([Path(os.path.normpath(os.path.join(app.data_dir, str(family["record_dir"]))))] if family.get("record_dir") else ())]


def record_folder(app: Any) -> Optional[Path]:
    """The one that has it; None: it has none yet."""
    return next((folder for folder in record_folders(app) if (folder / JOURNAL_FILE).is_file() or (folder / STORE_FILE).is_file()), None)


class Remotes:
    """One engine per app that needs it, kept while the app is the same."""

    def __init__(self) -> None:
        self._known: dict[str, tuple[Any, RemoteChanges]] = {}
        self._own: dict[str, tuple[str, float]] = {}               # apps that do it themselves, asked again now and then
        self._lock = threading.Lock()

    def answer(self, app: Any, verb: str, body: Mapping[str, Any], timeout: float) -> Optional[tuple[Optional[int], Any]]:
        """``plan`` or ``apply`` for an app that leaves the reckoning to the Hub; None when it does its own."""
        url, asked = self._own.get(app.id, ("", 0.0))
        if url == app.url and time.monotonic() - asked < OWN_S:
            return None
        status, about = contract.app_request(app, "GET", ROUTE + "?limit=1", timeout=15.0)
        if status is None:
            return None, about
        if status != 200 or not isinstance(about, dict) or about.get("reckons") != "hub" or (folder := record_folder(app)) is None:
            if status == 200:
                self._own[app.id] = (app.url, time.monotonic())
            return None
        kinds = about.get("kinds") or {}
        mark = (app.url, str(folder), json.dumps(kinds, sort_keys=True))
        with self._lock:
            known = self._known.get(app.id)
            if known is None or known[0] != mark:
                known = self._known[app.id] = (mark, RemoteChanges(asker(app, min(timeout, 60.0)), str(about.get("app") or app.id), folder, kinds))
        try:
            said, code = answer(known[1], verb, body)
        except Unreachable as error:
            return None, {"error": str(error)}
        return code, said


__all__: Iterable[str] = ("RemoteChanges", "Remotes", "asker", "record_folder")

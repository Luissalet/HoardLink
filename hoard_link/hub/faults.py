"""What is wrong in the family, one line per cause (facet ``faults``, ``docs/facets/faults.md``).

Two things come here. What the person points at in any app («this is wrong», F8), whole: picture, element, steps,
requests, state. And what fails without anybody saying it: errors of pages and servers, joined by cause and not by
times. The list is short because it only shows what bothers somebody, it is looked at when somebody wants to, and it
sends no notice. What stops happening closes itself.

* ``POST /api/faults/report`` · ``/seen {events, passed}`` · ``GET /api/faults/here?app=&commit=&screen=`` ·
  ``POST /api/faults/told|still|forget`` from the apps (``hoard_link/fam_faults.py``) and the Hub's own page;
* ``POST /api/faults/note`` from whoever finds one: a test user, a test run, an agent;
* ``GET /api/faults`` the list, ``GET /api/faults/<id>`` whole, with ``where`` in the source (``fault_where.py``),
  ``/picture[/before|after]``, ``POST /api/faults/<id>/close|reopen|repair|work``.

Reports go to Faustus (``POST /api/faults/take``), which repeats them in a copy of the app, mends them in a branch and
says how it went with ``/work``. Files live in ``<data>/faults/<id>/``.
"""

from __future__ import annotations

import base64
import binascii
import gzip
import json
import logging
import re
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Optional
from urllib.parse import unquote

from .._process import run_hidden
from ..fam_faults import Site, _Logged
from ..sqlkit import Database
from . import fault_where
from .dojo import _NoRedirect, _url
from .facets import Facet, Reply, Request, deny_anonymous

logger = logging.getLogger("hoard_hub.faults")

ROUTE = "/api/faults"
OWN = "/api/family/faults"
ID_RE = re.compile(r"^f_[0-9a-f]{12}$")
#: open: nobody has mended it · working: Faustus is on it · proposed: there is a change to keep or discard · kept: the change is
#: in a branch or in the app, which has not started with it yet · fixed: the app that runs has it · closed
OPEN, WORKING, PROPOSED, KEPT, FIXED, CLOSED = "open", "working", "proposed", "kept", "fixed", "closed"
LIVE = (OPEN, WORKING, PROPOSED, KEPT)
SHOWN = 12
PASSES = 3
QUIET_DAYS = 14
KEEP_CLOSED_DAYS = 45
MAX_LIVE = 400
_PICTURE = re.compile(r"^data:image/(webp|png|jpeg);base64,")


# ---------------------------------------------------------------------------------------------------------------------
# what is the same cause
# ---------------------------------------------------------------------------------------------------------------------

def plain_route(path: str) -> str:
    """An address without what changes from one thing to another (as ``plainRoute`` of ``faults-watch.js``)."""
    return re.sub(r"/(?!v\d/)(?=[^/]*\d)[^/]+|/[^/]{24,}", "/…", str(path or "").split("?")[0])


def plain_message(text: str) -> str:
    """A message without its data: ids, numbers, addresses and long quotes."""
    text = re.sub(r"https?://\S+", "<url>", str(text or ""))
    text = re.sub(r"\b[0-9a-f]{8}-[0-9a-f-]{27,}\b|\b[0-9a-f]{12,}\b|\b[0-9A-HJKMNP-TV-Z]{26}\b", "#", text)
    text = re.sub(r"(['\"«])([^'\"»]*)(['\"»])", lambda m: m.group(0) if len(m.group(2)) <= 32 and not re.search(r"\d", m.group(2)) else f"{m.group(1)}…{m.group(3)}", text)
    return re.sub(r"\s+", " ", re.sub(r"\d+", "#", text)).strip()[:220]


_GENERIC = re.compile(r"^(network error|request failed|error|unknown error|undefined|null|failed|cancel?led|\[object object\])?\.?$", re.I)


def cause_key(event: dict[str, Any]) -> str:
    kind, name, message = event.get("kind") or "page", str(event.get("name") or ""), plain_message(event.get("message") or "")
    asked = event.get("request") or {}
    if kind == "server":
        frames = event.get("frames") or []
        where = f"{frames[-1].get('file')}:{frames[-1].get('func')}" if frames else f"{asked.get('method')} {plain_route(asked.get('path') or '')}"
        return f"server|{name}|{message}|{where}"
    if kind == "request":
        return f"request|{asked.get('method')} {plain_route(asked.get('path') or '')}|{asked.get('status')}"
    if kind == "asset":
        return "asset|" + re.sub(r"[-.][A-Za-z0-9_-]{8,}(\.\w+)$", r"\1", str(asked.get("path") or event.get("message") or ""))
    names = [m for m in re.findall(r"^\s*at (?:async )?([\w$.]+) \(", str(event.get("stack") or ""), re.M) if len(m.split(".")[-1]) > 3][:2]
    alone = "" if message and not _GENERIC.match(message) else plain_route(str(event.get("screen") or ""))
    return f"page|{name}|{message}|{'<'.join(names)}|{alone}"


# ---------------------------------------------------------------------------------------------------------------------
# saying it
# ---------------------------------------------------------------------------------------------------------------------

_DID = {"click": ("al pulsar", "on pressing"), "double": ("con doble clic en", "on double clicking"), "key": ("con la tecla", "with the key"), "type": ("al escribir en", "on typing in"),
        "choose": ("al elegir en", "on choosing in"), "drop": ("al soltar en", "on dropping on"), "file": ("al añadir un fichero en", "on adding a file in"), "menu": ("con el menú de", "with the menu of")}
_WRONG = {"cut": ("texto cortado", "text cut off"), "leak": ("un valor en crudo", "a raw value"), "covered": ("algo lo tapa", "something covers it"), "overflow": ("se sale de la ventana", "runs off the window"),
          "contrast": ("se lee mal", "hard to read"), "image": ("imagen que no carga", "an image that does not load"), "stretched": ("imagen deformada", "a distorted image"), "overlap": ("textos que se pisan", "overlapping texts"),
          "odd": ("no va como los demás", "not like the others"), "language": ("en otro idioma", "in another language"), "format": ("formato de otro sitio", "a format from elsewhere"), "dead": ("no hace nada", "does nothing"),
          "empty": ("vacío", "empty"), "unnamed": ("no dice qué es", "does not say what it is")}


def _on(step: Optional[dict[str, Any]], lang: int) -> str:
    if not step or step.get("do") not in _DID:
        return ""
    return f" {_DID[step['do']][lang]} «{str(step.get('name') or '')[:50]}»" if step.get("name") else ""


def title_of(event: dict[str, Any]) -> tuple[str, str]:
    """One sentence for a cause nobody named, in Spanish and in English."""
    kind, step, asked = event.get("kind"), event.get("step"), event.get("request") or {}
    if kind == "asset":
        name = str(asked.get("path") or "").rsplit("/", 1)[-1]
        return f"No carga «{name}»", f"«{name}» does not load"
    if kind in ("server", "request"):
        frames = event.get("frames") or []
        where = (f" en {frames[-1]['func']}", f" in {frames[-1]['func']}") if frames and frames[-1].get("func") not in ("", "<module>", "<lambda>") else ("", "")
        what = str(event.get("message") or event.get("name") or "")[:110] if kind == "server" else f"{asked.get('method')} {plain_route(asked.get('path') or '')}"
        return (f"El servidor falla{_on(step, 0) or where[0]}: {what}", f"The server fails{_on(step, 1) or where[1]}: {what}")
    return f"La página falla{_on(step, 0)}: {str(event.get('message') or '')[:110]}", f"The page fails{_on(step, 1)}: {str(event.get('message') or '')[:110]}"


def _words_of(report: dict[str, Any]) -> tuple[str, str]:
    said = str(report.get("words") or "").strip()
    if said:
        return said[:300], said[:300]
    place = report.get("place") or {}
    name = str(place.get("name") or place.get("heading") or "")[:50]
    kinds = [w.get("kind") for w in place.get("wrong") or [] if w.get("kind") in _WRONG]
    es, en = _WRONG.get(kinds[0], ("Está mal", "It is wrong")) if kinds else ("Está mal", "It is wrong")
    return (f"«{name}»: {es}" if name else es[:1].upper() + es[1:]), (f"«{name}»: {en}" if name else en[:1].upper() + en[1:])


# ---------------------------------------------------------------------------------------------------------------------
# the facet
# ---------------------------------------------------------------------------------------------------------------------

class _OwnSite(Site):
    """The Hub is one more app: its faults do not need the network to get here."""

    def __init__(self, facet: "FaultsFacet", folder: Path):
        super().__init__("hub", folder, {"id": "hub", "name": "Hub"})
        self.facet = facet

    def deliver(self, path: str, body: dict[str, Any], timeout: float = 0) -> Optional[dict[str, Any]]:
        return self.facet.seen("hub", {**body, "app_name": "Hub", "version": self.version()})


class FaultsFacet(Facet):
    id = "faults"
    ui_scripts = ("faults.js",)
    ui_deferred_tab = ("faults", "Averías", "Faults", 58)

    def __init__(self, hub: Any):
        super().__init__(hub)
        self.folder = Path(hub.config.data_dir) / "faults"
        self.db = Database(Path(hub.config.data_dir) / "faults.db", migrations=[
            "CREATE TABLE faults (id TEXT PRIMARY KEY, app TEXT NOT NULL, app_name TEXT NOT NULL DEFAULT '', key TEXT NOT NULL, by TEXT NOT NULL DEFAULT 'seen', "
            "kind TEXT NOT NULL DEFAULT 'said', es TEXT NOT NULL DEFAULT '', en TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'open', closed_by TEXT NOT NULL DEFAULT '', "
            "first_at REAL NOT NULL, last_at REAL NOT NULL, times INTEGER NOT NULL DEFAULT 1, days TEXT NOT NULL DEFAULT '[]', affects TEXT NOT NULL DEFAULT '{}', "
            "steps TEXT NOT NULL DEFAULT '{}', passes INTEGER NOT NULL DEFAULT 0, passed_at REAL, back INTEGER NOT NULL DEFAULT 0, told REAL, changed_at REAL NOT NULL, "
            "commit_first TEXT NOT NULL DEFAULT '', commit_last TEXT NOT NULL DEFAULT '', version TEXT NOT NULL DEFAULT '', detail TEXT NOT NULL DEFAULT '{}', work TEXT NOT NULL DEFAULT '{}');"
            "CREATE UNIQUE INDEX faults_key ON faults(app, key); CREATE INDEX faults_status ON faults(status, last_at);",
        ])
        self._lock = threading.RLock()
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._ask_again = 0.0
        self._looked = 0.0
        self.own = _OwnSite(self, Path(__file__).resolve().parents[2])

    def start(self) -> None:
        self._handler = _Logged([self.own])
        logging.getLogger().addHandler(self._handler)
        threading.Thread(target=self._tick, daemon=True, name="hub-faults").start()

    def close(self) -> None:
        self._stop.set()
        self._wake.set()
        if getattr(self, "_handler", None):
            logging.getLogger().removeHandler(self._handler)
        self.db.close()

    def _tick(self) -> None:
        swept = 0.0
        while not self._stop.is_set():
            try:
                self._hand_over()
                self._follow()
                if time.time() - swept > 3600:
                    swept = time.time()
                    self.sweep()
            except Exception:  # noqa: BLE001 - the next turn tries again
                if not self._stop.is_set():
                    logger.debug("faults: a turn failed", exc_info=True)
            self._wake.wait(120)
            self._wake.clear()

    # -- keeping ---------------------------------------------------------------------------------------------------
    def _name(self, app: str, given: str = "") -> str:
        found = self.hub.get(app) if app != "hub" else None
        return re.sub(r"['’]s? Hoard$| Hoard$", "", str(getattr(found, "name", "") or given or app))

    def _bump(self, row: Any, event: dict[str, Any], version: dict[str, Any], count: bool = True) -> None:
        now = float(event.get("at") or time.time())
        affects, steps, days = json.loads(row["affects"]), json.loads(row["steps"]), json.loads(row["days"])
        screen = plain_route(str(event.get("screen") or ""))
        if screen:
            affects[screen] = affects.get(screen, 0) + 1
        step = event.get("step") or {}
        if step.get("name"):
            label = f"{step.get('do')}|{str(step['name'])[:60]}"
            steps[label] = steps.get(label, 0) + 1
        day = time.strftime("%Y-%m-%d", time.localtime(now))
        if day not in days:
            days = [*days, day][-30:]
        closed = row["status"] in (CLOSED, FIXED)
        old = json.loads(row["detail"])
        # The richest event stays: the one with frames or with the step that caused it.
        best = {**(old.get("event") or {}), **{k: v for k, v in event.items() if v not in (None, "", [], {})}}
        if (old.get("event") or {}).get("frames") and not event.get("frames"):
            best["frames"], best["kind"], best["name"], best["message"] = (old["event"][k] for k in ("frames", "kind", "name", "message"))
        if (old.get("event") or {}).get("request") and best.get("request"):
            best["request"] = {**old["event"]["request"], **{k: v for k, v in best["request"].items() if v}}
        es, en = (row["es"], row["en"]) if row["by"] == "person" else title_of(best)
        self.db.execute("UPDATE faults SET last_at = MAX(last_at, ?), times = times + ?, days = ?, affects = ?, steps = ?, passes = 0, detail = ?, es = ?, en = ?, commit_last = ?, version = ?, "
                        "status = ?, closed_by = ?, back = back + ?, changed_at = ? WHERE id = ?",
                        (now, max(1, int(event.get("times") or 1)) if count else 0, json.dumps(days), json.dumps(_top(affects), ensure_ascii=False), json.dumps(_top(steps), ensure_ascii=False),
                         json.dumps({**old, "event": best}, ensure_ascii=False), es, en, str(version.get("commit") or row["commit_last"]), str(version.get("version") or row["version"]),
                         OPEN if closed else row["status"], "" if closed else row["closed_by"], int(closed), time.time(), row["id"]))

    def _near(self, app: str, asked: dict[str, Any], at: float, kind: str) -> Optional[Any]:
        """The cause of the other side of one request: what the server said of what the page saw, or the reverse."""
        method, route = asked.get("method"), plain_route(asked.get("path") or "")
        for row in self.db.query("SELECT * FROM faults WHERE app = ? AND kind = ? AND last_at > ? AND last_at < ? ORDER BY last_at DESC LIMIT 20", (app, kind, at - 30, at + 30)):
            other = (json.loads(row["detail"]).get("event") or {}).get("request") or {}
            if other.get("method") == method and plain_route(other.get("path") or "") == route:
                return row
        return None

    def seen(self, app: str, body: dict[str, Any]) -> dict[str, Any]:
        """Errors an app saw, and what went well where something used to fail."""
        version = body.get("version") or {}
        with self._lock:
            for event in [e for e in body.get("events") or [] if isinstance(e, dict)][:40]:
                self._one(app, event, version, str(body.get("app_name") or ""))
            for key in [str(k) for k in body.get("passed") or []][:40]:
                self._passed(key)
        self.hub.events.emit("faults.changed", {"app": app}, source="hub")
        return {"ok": True}

    def _one(self, app: str, event: dict[str, Any], version: dict[str, Any], app_name: str) -> Optional[str]:
        at = float(event.get("at") or time.time())
        asked = event.get("after") or event.get("request") or {}
        if event.get("kind") in ("request", "page") and asked and (event.get("after") or event.get("kind") == "request"):
            cause = self._near(app, asked, at, "server")
            if cause is not None:                                     # the page tells what it did to somebody; the count is the server's
                self._bump(cause, {k: event[k] for k in ("screen", "step", "at") if event.get(k)}, version, count=False)
                return cause["id"]
            if event.get("after"):
                cause = self._near(app, asked, at, "request")
                if cause is not None:
                    self._bump(cause, {k: event[k] for k in ("screen", "step", "at") if event.get(k)}, version, count=False)
                    return cause["id"]
        key = cause_key(event)
        row = self.db.one("SELECT * FROM faults WHERE app = ? AND key = ?", (app, key))
        if row is None and event.get("kind") == "server" and asked:
            other = self._near(app, asked, at, "request")             # the page came first: it was this
            if other is not None and other["by"] == "seen":
                self.db.execute("UPDATE faults SET key = ?, kind = 'server' WHERE id = ?", (key, other["id"]))
                row = self.db.one("SELECT * FROM faults WHERE id = ?", (other["id"],))
                self._bump(row, event, version, count=False)
                return other["id"]
        if row is not None:
            self._bump(row, event, version, count=event.get("times") != 0)
            return row["id"]
        es, en = title_of(event)
        ident, screen, step = "f_" + uuid.uuid4().hex[:12], plain_route(str(event.get("screen") or "")), event.get("step") or {}
        self.db.insert("faults", {
            "id": ident, "app": app, "app_name": self._name(app, app_name), "key": key, "by": "seen", "kind": event.get("kind") or "page", "es": es, "en": en, "status": OPEN,
            "first_at": at, "last_at": at, "times": max(1, int(event.get("times") or 1)), "days": json.dumps([time.strftime("%Y-%m-%d", time.localtime(at))]),
            "affects": json.dumps({screen: 1} if screen else {}, ensure_ascii=False), "steps": json.dumps({f"{step.get('do')}|{str(step['name'])[:60]}": 1} if step.get("name") else {}, ensure_ascii=False),
            "changed_at": time.time(), "commit_first": str(version.get("commit") or ""), "commit_last": str(version.get("commit") or ""), "version": str(version.get("version") or ""),
            "detail": json.dumps({"event": event}, ensure_ascii=False)})
        return ident

    def _passed(self, ident: str) -> None:
        row = self.db.one("SELECT * FROM faults WHERE id = ?", (ident,))
        if row is None or row["status"] != OPEN or (row["passed_at"] or 0) > time.time() - 20:
            return
        passes = row["passes"] + 1
        done = passes >= PASSES and row["by"] == "seen"
        self.db.execute("UPDATE faults SET passes = ?, passed_at = ?, status = ?, closed_by = ?, changed_at = ? WHERE id = ?",
                        (passes, time.time(), CLOSED if done else row["status"], "stopped" if done else row["closed_by"], time.time(), ident))

    def report(self, app: str, body: dict[str, Any]) -> dict[str, Any]:
        """What somebody pointed at, whole. The same one sent twice is one."""
        ident = str(body.get("id") or "f_" + uuid.uuid4().hex[:12])
        if not ID_RE.match(ident):
            return {"ok": False, "status": 400, "error": "id is f_ and 12 hexadecimal digits"}
        with self._lock:
            if self.db.one("SELECT id FROM faults WHERE id = ?", (ident,)):
                return {"ok": True, "id": ident, "again": True}
            version, at = body.get("version") or {}, float(body.get("at") or time.time())
            place, report = body.get("place") or {}, {k: v for k, v in body.items() if k not in ("id", "app", "app_name", "version", "picture", "answers", "state")}
            folder = self.folder / ident
            folder.mkdir(parents=True, exist_ok=True)
            self._picture(folder, body.get("picture") or {}, report)
            with gzip.open(folder / "state.json.gz", "wt", encoding="utf-8") as fh:
                json.dump({"state": body.get("state") or {}, "answers": body.get("answers") or {}}, fh, ensure_ascii=False)
            # What had already failed by itself on the way here is the same thing: it goes inside and leaves the list.
            causes = []
            for event in [e for e in body.get("errors") or [] if isinstance(e, dict) and (e.get("ago") or 0) < 120_000][-4:]:
                cause = self._one(app, {**event, "at": at - float(event.get("ago") or 0) / 1000, "times": 0}, version, "")
                if cause and cause not in causes:
                    causes.append(cause)
            es, en = _words_of(body)
            screen = plain_route(str(body.get("screen") or "").split("#")[0])
            self.db.insert("faults", {
                "id": ident, "app": app, "app_name": self._name(app, str(body.get("app_name") or "")), "key": ident, "by": str(body.get("by") or "person"), "kind": "said", "es": es, "en": en,
                "status": OPEN, "first_at": at, "last_at": at, "times": 1, "days": json.dumps([time.strftime("%Y-%m-%d", time.localtime(at))]),
                "affects": json.dumps({screen: 1} if screen else {}, ensure_ascii=False), "changed_at": time.time(), "commit_first": str(version.get("commit") or ""),
                "commit_last": str(version.get("commit") or ""), "version": str(version.get("version") or ""),
                "detail": json.dumps({"report": report, "causes": causes, "place": {"name": place.get("name"), "role": place.get("role"), "tag": place.get("tag")}}, ensure_ascii=False)})
        self.hub.events.emit("fault.reported", {"id": ident, "app": app, "title": {"es": es, "en": en}}, source="hub")
        self._wake.set()
        return {"ok": True, "id": ident}

    def _picture(self, folder: Path, picture: dict[str, Any], report: dict[str, Any]) -> None:
        for key in ("whole", "crop"):
            found = _PICTURE.match(str(picture.get(key) or ""))
            if not found:
                continue
            try:
                (folder / "picture").write_bytes(base64.b64decode(picture[key][found.end():], validate=True))
            except (binascii.Error, ValueError, OSError):
                continue
            report["picture"] = {"mime": f"image/{found.group(1)}", "whole": key == "whole", "size": picture.get("size"), "box": picture.get("box")}
            return

    def note(self, app: str, body: dict[str, Any]) -> dict[str, Any]:
        """One found by a test user, a test run or an agent: ``{app, words, by, screen?, how?, place?, frames?, key?, severity?}``."""
        words = str(body.get("words") or "").strip()
        if not words or not app:
            return {"ok": False, "status": 400, "error": "app and words are required"}
        by = re.sub(r"[^\w-]", "", str(body.get("by") or "agent"))[:30] or "agent"
        event = {"kind": "note", "name": by, "message": words[:500], "screen": body.get("screen"), "frames": body.get("frames") or [], "how": str(body.get("how") or "")[:1500], "at": time.time(), "times": 1}
        key = f"note|{by}|{body.get('key') or plain_message(words)}"
        with self._lock:
            row = self.db.one("SELECT * FROM faults WHERE app = ? AND key = ?", (app, key))
            if row is not None:
                self._bump(row, event, {})
                self.db.execute("UPDATE faults SET es = ?, en = ? WHERE id = ?", (words[:300], str(body.get("words_en") or words)[:300], row["id"]))
                return {"ok": True, "id": row["id"], "again": True}
            ident = "f_" + uuid.uuid4().hex[:12]
            screen = plain_route(str(body.get("screen") or ""))
            self.db.insert("faults", {"id": ident, "app": app, "app_name": self._name(app), "key": key, "by": by, "kind": "note", "es": words[:300], "en": str(body.get("words_en") or words)[:300], "status": OPEN,
                                      "first_at": time.time(), "last_at": time.time(), "times": 1, "days": json.dumps([time.strftime("%Y-%m-%d")]), "affects": json.dumps({screen: 1} if screen else {}, ensure_ascii=False),
                                      "changed_at": time.time(), "commit_first": str(body.get("commit") or ""), "commit_last": str(body.get("commit") or ""),
                                      "detail": json.dumps({"event": event, "severity": body.get("severity"), "report": {k: body[k] for k in ("place", "steps", "window") if body.get(k)}}, ensure_ascii=False)})
        self.hub.events.emit("faults.changed", {"app": app}, source="hub")
        return {"ok": True, "id": ident}

    # -- reading ---------------------------------------------------------------------------------------------------
    @staticmethod
    def weight(row: Any) -> float:
        """How much it bothers: said by somebody, after something they did, on several days, in several places."""
        if row["by"] == "person":
            return 100.0
        steps, days, affects = json.loads(row["steps"]), json.loads(row["days"]), json.loads(row["affects"])
        if row["kind"] == "note":
            return {1: 34.0, 2: 18.0}.get(json.loads(row["detail"]).get("severity") or 2, 6.0)
        value = {"server": 22.0, "page": 20.0, "request": 14.0, "asset": 6.0}.get(row["kind"], 10.0)
        value += 22 if steps else 0
        value += min(20, 7 * (len(days) - 1)) + min(8, 3 * max(0, len(affects) - 1)) + min(8, row["times"] ** 0.5) + (12 if row["back"] else 0)
        return value * (0.6 if time.time() - row["last_at"] > 4 * 86400 else 1)

    def _short(self, row: Any) -> dict[str, Any]:
        detail, work = json.loads(row["detail"]), json.loads(row["work"])
        report = detail.get("report") or {}
        event = detail.get("event") or {}
        steps = json.loads(row["steps"])
        return {"id": row["id"], "app": row["app"], "app_name": row["app_name"], "by": row["by"], "kind": row["kind"], "title": {"es": row["es"], "en": row["en"]}, "status": row["status"],
                "closed_by": row["closed_by"], "first_at": row["first_at"], "last_at": row["last_at"], "times": row["times"], "days": len(json.loads(row["days"])), "back": bool(row["back"]),
                "affects": list(json.loads(row["affects"]))[:4], "after": [s.split("|", 1)[1] for s in steps][:3], "place": detail.get("place") or {}, "version": row["version"], "commit": row["commit_last"],
                "picture": f"{ROUTE}/{row['id']}/picture" if report.get("picture") else None, "box": report.get("zone"), "wrong": [w.get("kind") for w in (report.get("place") or {}).get("wrong") or []][:4],
                "how": event.get("how") or "", "work": {k: work.get(k) for k in ("state", "text", "repeated", "cause", "summary", "piece", "branch", "commit", "refusal", "tried", "missing", "at", "when", "before", "after", "files") if work.get(k) is not None}}

    def listing(self, app: str = "", everything: bool = False, closed: bool = False, limit: int = SHOWN) -> dict[str, Any]:
        """The short list: ``faults`` bother somebody, ``minor`` is how many are left out, ``closed`` what stopped lately."""
        where, values = ("AND app = ?", (app,)) if app else ("", ())
        rows = self.db.query(f"SELECT * FROM faults WHERE status IN ('open','working','proposed','kept') {where}", values)
        inside = {cause for row in rows if row["by"] == "person" for cause in json.loads(row["detail"]).get("causes") or []}
        ranked = sorted((r for r in rows if r["id"] not in inside), key=lambda r: (-self.weight(r), -r["last_at"]))
        main = ranked if everything else [r for r in ranked if self.weight(r) >= 30 or r["status"] != OPEN]
        shown = main[:200 if everything else max(1, min(limit, 100))]
        out = {"ok": True, "faults": [self._short(r) for r in shown], "minor": len(ranked) - len(shown), "apps": sorted({r["app"] for r in ranked})}
        done = self.db.query(f"SELECT * FROM faults WHERE status IN ('fixed','closed') {where} ORDER BY changed_at DESC LIMIT ?", (*values, 40 if closed else 5))
        out["closed"] = [self._short(r) for r in done]
        return out

    def _row(self, ident: str) -> Any:
        row = self.db.one("SELECT * FROM faults WHERE id = ?", (ident,)) if ID_RE.match(ident or "") else None
        if row is None:
            raise LookupError("There is no such fault")
        return row

    def whole(self, ident: str, state: bool = False) -> dict[str, Any]:
        """Everything an engineer would ask for; with ``state``, also what it takes to repeat it."""
        row = self._row(ident)
        detail = json.loads(row["detail"])
        out = {**self._short(row), "ok": True, "report": detail.get("report") or {}, "event": detail.get("event"), "screens": json.loads(row["affects"]), "did": json.loads(row["steps"]), "work": json.loads(row["work"]),
               "causes": [self.whole(c) for c in detail.get("causes") or [] if self.db.one("SELECT id FROM faults WHERE id = ?", (c,))], "where": self.where(row, detail)}
        if state:
            try:
                with gzip.open(self.folder / ident / "state.json.gz", "rt", encoding="utf-8") as fh:
                    out.update(json.load(fh))
            except (OSError, ValueError):
                out.update(state={}, answers={})
        return out

    def _folder_of(self, app: str) -> Optional[Path]:
        if app == "hub":
            return Path(__file__).resolve().parents[2]
        found = self.hub.get(app)
        return Path(found.folder) if found is not None and found.folder else None

    def where(self, row: Any, detail: dict[str, Any]) -> list[dict[str, Any]]:
        folder = self._folder_of(row["app"])
        if folder is None or not folder.is_dir():
            return []
        causes = [json.loads(r["detail"]).get("event") for c in detail.get("causes") or [] if (r := self.db.one("SELECT detail FROM faults WHERE id = ?", (c,)))]
        try:
            return fault_where.locate(folder, {**(detail.get("report") or {}), "event": detail.get("event"), "causes": [c for c in causes if c]})
        except Exception:  # noqa: BLE001 - a clue, not an answer
            logger.debug("faults: %s could not be placed", row["id"], exc_info=True)
            return []

    # -- the way back ----------------------------------------------------------------------------------------------
    def here(self, app: str, commit: str = "", screen: str = "") -> dict[str, Any]:
        """What the page of an app is told when it opens: what has been fixed (once) and what to keep an eye on."""
        for row in self.db.query("SELECT * FROM faults WHERE app = ? AND status = 'kept'", (app,)):
            work = json.loads(row["work"])
            if commit and self._has(app, commit, work):
                with self._lock:
                    self.db.execute("UPDATE faults SET status = 'fixed', closed_by = 'fixed', changed_at = ? WHERE id = ?", (time.time(), row["id"]))
        fixed = [{"id": r["id"], "text": {"es": r["es"], "en": r["en"]}, "screen": next(iter(json.loads(r["affects"])), ""), "url": self._page(r["id"])}
                 for r in self.db.query("SELECT * FROM faults WHERE app = ? AND status = 'fixed' AND told IS NULL ORDER BY changed_at DESC LIMIT 12", (app,))]
        watching = []
        for r in self.db.query("SELECT * FROM faults WHERE app = ? AND status = 'open' AND by = 'seen' ORDER BY last_at DESC LIMIT 60", (app,)):
            event = json.loads(r["detail"]).get("event") or {}
            asked, steps = event.get("request") or {}, json.loads(r["steps"])
            watching.append({"key": r["id"], "screen": next(iter(json.loads(r["affects"])), ""), **({"route": f"{asked.get('method')} {plain_route(asked.get('path') or '')}"} if asked else {}),
                             **({"step": next(iter(steps)).split("|", 1)[1]} if steps else {})})
        return {"ok": True, "fixed": fixed, "watching": watching}

    def _page(self, ident: str) -> str:
        return f"{self.hub.config.url}/#hub/faults?id={ident}"

    def _has(self, app: str, running: str, work: dict[str, Any]) -> bool:
        """Whether the version of the app that runs has the change: the commit itself or another with the same patch."""
        folder, commit = self._folder_of(app), str(work.get("commit") or "")
        if folder is None or not re.fullmatch(r"[0-9a-f]{7,64}", commit) or not re.fullmatch(r"[0-9a-f]{7,64}", running):
            return False

        def git(*args: str) -> tuple[int, str]:
            try:
                done = run_hidden(["git", "-C", str(folder), *args], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=20)
                return done.returncode, done.stdout.decode("utf-8", "replace")
            except (OSError, subprocess.SubprocessError):
                return 1, ""
        if git("merge-base", "--is-ancestor", commit, running)[0] == 0:
            return True
        status, same = git("cherry", running, commit, f"{commit}~1")
        return status == 0 and same.strip().startswith("- ")

    def told(self, body: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            for ident in [str(i) for i in body.get("ids") or []][:20]:
                self.db.execute("UPDATE faults SET told = ? WHERE id = ? AND status = 'fixed'", (time.time(), ident))
        return {"ok": True}

    def set_status(self, ident: str, status: str, by: str = "person", **work: Any) -> dict[str, Any]:
        with self._lock:
            row = self._row(ident)
            kept = {**json.loads(row["work"]), **work}
            if status in (CLOSED, FIXED) and kept.get("state") == "queued":
                self._withdraw(kept)
                kept = {k: v for k, v in kept.items() if k not in ("state", "mark", "when")}
            self.db.execute("UPDATE faults SET status = ?, closed_by = ?, told = ?, passes = 0, changed_at = ?, work = ?, back = back + ? WHERE id = ?",
                            (status, by if status in (CLOSED, FIXED) else "", None if status != CLOSED else row["told"], time.time(), json.dumps(kept, ensure_ascii=False), int(status == OPEN and row["status"] in (FIXED, CLOSED)), ident))
            for cause in json.loads(row["detail"]).get("causes") or [] if status in (CLOSED, FIXED) else []:
                self.db.execute("UPDATE faults SET status = 'closed', closed_by = ?, changed_at = ? WHERE id = ? AND status = 'open'", (by, time.time(), cause))
        self.hub.events.emit("faults.changed", {"id": ident, "status": status}, source="hub")
        return {"ok": True, "fault": self._short(self._row(ident))}

    def forget(self, ident: str) -> dict[str, Any]:
        with self._lock:
            self._withdraw(json.loads(self._row(ident)["work"]))
            self.db.execute("DELETE FROM faults WHERE id = ?", (ident,))
        shutil.rmtree(self.folder / ident, ignore_errors=True)
        self.hub.events.emit("faults.changed", {"id": ident}, source="hub")
        return {"ok": True}

    def sweep(self) -> None:
        """What has not happened again for two weeks is over; what ended long ago leaves with its files."""
        now = time.time()
        with self._lock:
            self.db.execute("UPDATE faults SET status = 'closed', closed_by = 'quiet', changed_at = ? WHERE status = 'open' AND by != 'person' AND last_at < ?", (now, now - QUIET_DAYS * 86400))
            old = [r["id"] for r in self.db.query("SELECT id FROM faults WHERE status IN ('closed','fixed') AND changed_at < ?", (now - KEEP_CLOSED_DAYS * 86400,))]
            old += [r["id"] for r in self.db.query("SELECT id FROM faults WHERE by = 'seen' AND status IN ('open','closed') ORDER BY last_at DESC LIMIT -1 OFFSET ?", (MAX_LIVE,))]
            for ident in old:
                self.db.execute("DELETE FROM faults WHERE id = ?", (ident,))
                shutil.rmtree(self.folder / ident, ignore_errors=True)

    # -- Faustus ---------------------------------------------------------------------------------------------------
    def _faustus(self, path: str, body: Any, timeout: float = 20.0) -> Optional[dict[str, Any]]:
        base = _url(self.hub)
        if not base:
            return None
        request = urllib.request.Request(base + path, method="POST", data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
                                         headers={"Authorization": "Bearer " + self.hub.token, "Content-Type": "application/json", "Accept": "application/json"})
        try:
            with self._opener.open(request, timeout=timeout) as answer:
                return json.loads(answer.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            exc.close()
            return {"ok": False, "status": exc.code}
        except (OSError, ValueError):
            return None

    def _hand_over(self) -> None:
        """Reports nobody has taken yet go to Faustus; while it is off, or does not know how to take them, they wait here."""
        if time.time() < self._ask_again:
            return
        rows = self.db.query("SELECT * FROM faults WHERE status = 'open' AND by = 'person' AND work = '{}' ORDER BY first_at LIMIT 20")
        for row in rows:
            answer = self._give(row, "tonight")
            if answer is None or not answer.get("ok"):
                self._ask_again = time.time() + (300 if answer is None or answer.get("status") == 503 else 3600)
                return
            work = {"state": answer.get("state") or "queued", "at": time.time(), **({"mark": answer["mark"], "when": "tonight"} if answer.get("mark") else {})}
            with self._lock:
                self.db.execute("UPDATE faults SET work = ? WHERE id = ? AND work = '{}'", (json.dumps(work), row["id"]))
                left = self.db.one("SELECT status FROM faults WHERE id = ?", (row["id"],))
            if left is None or left["status"] in (CLOSED, FIXED):      # taken back while it was on its way
                self._withdraw(work)
        if rows:
            self.hub.events.emit("faults.changed", {}, source="hub")

    def _give(self, row: Any, when: str, **more: Any) -> Optional[dict[str, Any]]:
        """One fault to Faustus: to be repeated and mended by a Faustus that knows how, else to its night queue, from where it
        comes back in writing: the cause, the place and the change."""
        answer = self._faustus("/api/faults/take", {"id": row["id"], "app": row["app"], "title": {"es": row["es"], "en": row["en"]}, "when": when, **more})
        if answer is None or answer.get("status") not in (401, 403, 404):
            return answer
        night = self.hub.facet("night")
        if night is None:
            return answer
        es = getattr(self.hub.config, "language", "es") != "en"
        sent = night._json("POST", "/queue", {"title": f"{row['app_name'] or row['app']}: {row['es' if es else 'en']}"[:180], "instruction": self.brief(row, es), "when": when, "source": "fault"})
        mark = str((sent.get("mark") or {}).get("id") or "")
        return {"ok": True, "state": "queued", "mark": mark} if sent.get("ok") and mark else {**sent, "ok": False}

    def _withdraw(self, work: dict[str, Any]) -> None:
        """What is over, or was taken back, does not wait for the night any more."""
        night = self.hub.facet("night") if work.get("mark") and work.get("state") == "queued" else None
        if night is not None:
            threading.Thread(target=night._json, args=("POST", f"/queue/{work['mark']}/remove"), daemon=True, name="hub-faults-withdraw").start()

    def _follow(self) -> None:
        """What the night made of the faults it was given."""
        waiting = {w["mark"]: r["id"] for r in self.db.query("SELECT id, work FROM faults WHERE status = 'open' AND work LIKE '%\"mark\"%'") if (w := json.loads(r["work"])).get("state") == "queued" and w.get("mark")}
        night = self.hub.facet("night") if waiting else None
        if night is None or time.time() - self._looked < 110:
            return
        self._looked = time.time()
        found = night._json("GET", "/deliveries", timeout=12)
        for piece in found.get("pieces") or []:
            if piece.get("mark") in waiting:
                self.work(waiting[piece["mark"]], {"state": "written", "piece": piece["id"]})
        for piece in [*(found.get("questions") or []), *(found.get("not_delivered") or [])]:
            if piece.get("mark") in waiting:
                why = str(piece.get("question") or piece.get("reason") or "")[:600]
                self.work(waiting[piece["mark"]], {"state": "no_change", "refusal": {"es": why, "en": why}})

    def brief(self, row: Any, es: bool = True) -> str:
        """A fault told in the words of whoever has to mend it, with the code of the places that explain it."""
        t = (lambda a, b: a) if es else (lambda a, b: b)
        detail = json.loads(row["detail"])
        report = detail.get("report") or {}
        place, window, lang = report.get("place") or {}, report.get("window") or {}, 0 if es else 1
        causes = [json.loads(r["detail"]).get("event") for c in detail.get("causes") or [] if (r := self.db.one("SELECT detail FROM faults WHERE id = ?", (c,)))]
        events = [e for e in (detail.get("event"), *causes) if e]
        out = [t(f"Algo va mal en {row['app_name'] or row['app']}: «{row['es']}». Escribe la causa, el fichero y la línea, el cambio exacto (el código de antes y el de después) y cómo comprobarlo. "
                 "Usa solo el código y los datos de aquí. Si no bastan para saberlo, dilo y di qué falta.",
                 f"Something is wrong in {row['app_name'] or row['app']}: “{row['en']}”. Write the cause, the file and the line, the exact change (the code before and after) and how to check it. "
                 "Use only the code and the data given here. If they are not enough to know, say so and say what is missing.")]
        size = "×".join(str(window[k]) for k in ("width", "height") if window.get(k))
        out.append("\n".join(f"{k}: {v}" for k, v in (
            (t("Pantalla", "Screen"), report.get("screen") or ", ".join(list(json.loads(row["affects"]))[:3])), (t("Versión", "Version"), " ".join(filter(None, (row["version"], row["commit_last"][:9])))),
            (t("Ventana", "Window"), " ".join(filter(None, (size, str(window.get("theme") or ""), str(window.get("lang") or ""))))),
            (t("Cómo verlo", "How to see it"), str((detail.get("event") or {}).get("how") or "")[:500])) if v))
        if place:
            named = " ".join(filter(None, (str(place.get("role") or place.get("tag") or ""), f"«{str(place['name'])[:80]}»" if place.get("name") else "", f"({str(place['sel'])[:160]})" if place.get("sel") else "")))
            wrong = [": ".join(filter(None, (_WRONG.get(w.get("kind"), (str(w.get("kind")),) * 2)[lang], ", ".join(f"{k} {str(v)[:80]}" for k, v in w.items() if k not in ("kind", "sel") and isinstance(v, (str, int, float))))))
                     for w in place.get("wrong") or [] if isinstance(w, dict)][:4]
            out.append(f"{t('Elemento', 'Element')}: {named}" + "".join(f"\n- {w}" for w in wrong))
        for event in events[:2]:
            if event.get("kind") != "note":
                trace = str(event.get("trace") or event.get("stack") or "").strip()
                out.append(f"{t('Error', 'Error')}: {event.get('name') or ''} {str(event.get('message') or '')[:300]}".rstrip() + (f"\n```\n{trace[-700:]}\n```" if trace else ""))
        asked = [r for r in [*(report.get("requests") or [])[-3:], *[e["request"] for e in events if e.get("request")]] if isinstance(r, dict)]
        if asked:
            out.append(t("Peticiones que fallaron", "Requests that failed") + "".join(f"\n- {line}" for line in dict.fromkeys(f"{r.get('method')} {str(r.get('path') or '')[:160]} {r.get('status') or r.get('error') or ''}".rstrip() for r in asked)))
        steps = [str(s.get("text") or "")[:120] for s in (report.get("steps") or [])[-8:] if isinstance(s, dict) and s.get("text")] or [s.replace("|", " «", 1) + "»" for s in list(json.loads(row["steps"]))[:4]]
        if steps:
            out.append(t("Lo que se hizo antes", "What was done before") + "".join(f"\n{n}. {s}" for n, s in enumerate(steps, 1)))
        room, folder = 3900 - len("\n\n".join(out)), self._folder_of(row["app"])
        for spot in self.where(row, detail)[:3]:
            code = _around(folder, spot)
            piece = f"{spot['file']}:{spot['line']} ({spot['why'][t('es', 'en')]})" + (f"\n```\n{code}\n```" if code else "")
            if len(piece) + 2 > room:
                break
            room -= len(piece) + 2
            out.append(piece)
        return "\n\n".join(out)[:3990]

    def repair(self, ident: str, body: dict[str, Any]) -> dict[str, Any]:
        row = self._row(ident)
        when = "tonight" if body.get("when") == "tonight" else "now"
        answer = self._give(row, when, asked=True)
        if answer is None:
            return {"ok": False, "status": 503, "code": "faustus_unavailable", "error": "Faustus no contesta ahora / Faustus does not answer now"}
        if answer.get("status") in (401, 403, 404):
            return {"ok": False, "status": 409, "code": "faustus_older", "error": "Este Faustus todavía no arregla averías / This Faustus does not mend faults yet"}
        if not answer.get("ok"):
            return {"ok": False, "status": 409, "error": str(answer.get("error") or f"HTTP {answer.get('status')}")}
        return self.set_status(ident, WORKING if answer.get("state") == "working" else row["status"], state=answer.get("state") or "queued", at=time.time(), **({"mark": answer["mark"], "when": when} if answer.get("mark") else {}))

    def work(self, ident: str, body: dict[str, Any]) -> dict[str, Any]:
        """How it goes, from Faustus: ``{state, repeated?, cause?, summary?, piece?, branch?, commit?, refusal?, before?, after?}``."""
        state = str(body.get("state") or "")
        status = {"queued": OPEN, "repeating": WORKING, "mending": WORKING, "written": OPEN, "proposed": PROPOSED, "kept": KEPT, "not_repeated": OPEN, "no_change": OPEN, "discarded": OPEN, "undone": PROPOSED, "failed": OPEN}.get(state)
        if status is None:
            return {"ok": False, "status": 400, "error": "unknown state"}
        row = self._row(ident)
        fields = {k: v for k, v in body.items() if k not in ("before", "after", "id")}
        for side in ("before", "after"):
            found = _PICTURE.match(str(body.get(side) or ""))
            if found:
                (self.folder / ident).mkdir(parents=True, exist_ok=True)
                (self.folder / ident / side).write_bytes(base64.b64decode(body[side][found.end():]))
                fields[side] = f"{ROUTE}/{ident}/picture/{side}"
        if row["status"] in (CLOSED, FIXED) and status == OPEN:
            status = row["status"]
        return self.set_status(ident, status, by=row["closed_by"], at=time.time(), **fields)

    # -- routes ----------------------------------------------------------------------------------------------------
    def _app_of(self, req: Request, given: Any) -> str:
        who = req.caller()
        return str(given or "hub") if who in ("hub", "ui") else str(who or "")

    def get(self, req: Request) -> Optional[Any]:
        if req.path.startswith(OWN + "/"):
            return self._own_get(req)
        if req.path != ROUTE and not req.path.startswith(ROUTE + "/"):
            return None
        denied = deny_anonymous(req)
        if denied:
            return denied
        if req.path == ROUTE:
            return self.listing(str(req.q("app") or ""), req.q_bool("all"), req.q_bool("closed"), req.q_int("limit", SHOWN))
        parts = [unquote(p) for p in req.path[len(ROUTE) + 1:].split("/")]
        if parts[0] == "here":
            return self.here(self._app_of(req, req.q("app")), str(req.q("commit") or ""), str(req.q("screen") or ""))
        try:
            if len(parts) == 1:
                return self.whole(parts[0], state=req.q_bool("state"))
            row = self._row(parts[0])
        except LookupError as exc:
            return {"ok": False, "status": 404, "error": str(exc)}
        name = parts[2] if len(parts) == 3 and parts[2] in ("before", "after") else "picture"
        path = self.folder / row["id"] / name
        if parts[1] != "picture" or not path.is_file():
            return {"ok": False, "status": 404, "error": "There is no such picture"}
        body = path.read_bytes()
        mime = "image/webp" if body[8:12] == b"WEBP" else "image/png" if body[:4] == b"\x89PNG" else "image/jpeg"
        return Reply(body=body, content_type=mime, headers={"Cache-Control": "no-cache"})

    def _own_get(self, req: Request) -> Any:
        what = req.path[len(OWN) + 1:]
        if what == "version":
            return self.own.version()
        return self.here("hub", self.own.commit, str(req.q("screen") or "")) if what == "here" else {"ok": False, "status": 404, "error": "Not found."}

    def post(self, req: Request) -> Optional[Any]:
        own = req.path.startswith(OWN + "/")
        if not own and not req.path.startswith(ROUTE + "/"):
            return None
        denied = deny_anonymous(req)
        if denied:
            return denied
        parts, body = req.path[len(OWN if own else ROUTE) + 1:].split("/"), dict(req.body or {})
        app = "hub" if own else self._app_of(req, body.get("app"))
        if own:
            body.update(app_name="Hub", version=self.own.version())
        try:
            if len(parts) == 1:
                if parts[0] == "report":
                    return self.report(app, body)
                if parts[0] == "seen":
                    return self.seen(app, body)
                if parts[0] == "note":
                    return self.note(str(body.get("app") or app), body)
                if parts[0] == "told":
                    return self.told(body)
                if parts[0] == "still":
                    return self.set_status(str(body.get("id") or ""), OPEN)
                if parts[0] == "forget":
                    return self.forget(str(body.get("id") or ""))
            elif len(parts) == 2:
                if parts[1] == "close":
                    return self.set_status(parts[0], CLOSED)
                if parts[1] == "reopen":
                    return self.set_status(parts[0], OPEN)
                if parts[1] == "repair":
                    return self.repair(parts[0], body)
                if parts[1] == "work":
                    return self.work(parts[0], body)
        except LookupError as exc:
            return {"ok": False, "status": 404, "error": str(exc)}
        return {"ok": False, "status": 404, "error": "no such action of the faults"}

    # -- tools -----------------------------------------------------------------------------------------------------
    def now(self, app: str = "") -> list[dict[str, Any]]:
        """What is down, full, late or silent at this moment: the list of State, the status bar and the top of this page."""
        home = self.hub.facet("today_home")
        try:
            block = home.report(block="attention")["blocks"]["attention"] if home is not None else {}
        except Exception:  # noqa: BLE001 - the errors of the apps are still an answer
            logger.debug("faults: what is wrong now could not be read", exc_info=True)
            return []
        return [{k: i.get(k) for k in ("app", "name", "text", "reason_text", "detail", "href") if i.get(k)} for i in (block.get("last") or block).get("items") or []
                if not app or i.get("app") == app]

    @classmethod
    def tools(cls) -> list[dict[str, Any]]:
        text = {"type": "string"}
        return [
            {"name": "hub_faults", "description": "Everything that is wrong. now: what is down, full, late or not answering at this moment. faults, one line per cause: what the person pointed at with F8 and the errors of pages and servers that bother them, "
                                                  "with first and last time, what they affect and how the repair goes. With id, one whole: picture, element, steps, requests, traceback and where it is in the "
                                                  "source. Keywords: averías, qué falla, está mal, errores de las apps, bugs, broken.",
             "inputSchema": {"type": "object", "properties": {"id": text, "app": text, "all": {"type": "boolean", "description": "Also the minor ones."}, "closed": {"type": "boolean", "description": "Also the last 40 that ended."}}},
             "annotations": {"readOnlyHint": True}},
            {"name": "hub_fault_note", "description": "Write down something wrong in an app, found by a test user, a test run or an agent. The same one again is the same line. Keywords: apunta este fallo, note a bug.",
             "inputSchema": {"type": "object", "properties": {"app": text, "words": {**text, "description": "What is wrong, one sentence in Spanish."}, "words_en": text, "by": {**text, "description": "Who found it: usuarios, guardia…"},
                                                              "screen": text, "how": {**text, "description": "How to see it."}, "key": {**text, "description": "What makes it the same one next time."},
                                                              "severity": {"type": "integer", "enum": [1, 2, 3]}, "commit": text}, "required": ["app", "words"]}},
            {"name": "hub_fault_repair", "description": "Give a fault to Faustus, now or for tonight. It comes back with the cause, the place in the source and the change, to keep or discard. Keywords: arregla esa avería, fix it.",
             "inputSchema": {"type": "object", "properties": {"id": text, "when": {"type": "string", "enum": ["now", "tonight"]}}, "required": ["id"]}},
            {"name": "hub_fault_close", "description": "Close a fault that is over, or open it again.",
             "inputSchema": {"type": "object", "properties": {"id": text, "open": {"type": "boolean", "description": "true opens it again."}}, "required": ["id"]}},
        ]

    def handlers(self) -> dict[str, Any]:
        def guarded(run: Any) -> Any:
            def call(args: dict[str, Any]) -> dict[str, Any]:
                try:
                    return run(args)
                except LookupError as exc:
                    return {"ok": False, "status": 404, "error": str(exc)}
            return call
        return {"hub_faults": guarded(lambda a: self.whole(a["id"]) if a.get("id") else
                                      {**self.listing(str(a.get("app") or ""), bool(a.get("all")), bool(a.get("closed"))), "now": self.now(str(a.get("app") or ""))}),
                "hub_fault_note": guarded(lambda a: self.note(str(a.get("app") or ""), a)), "hub_fault_repair": guarded(lambda a: self.repair(str(a.get("id") or ""), a)),
                "hub_fault_close": guarded(lambda a: self.set_status(str(a.get("id") or ""), OPEN if a.get("open") else CLOSED))}


def _around(folder: Optional[Path], spot: dict[str, Any], before: int = 5, after: int = 7) -> str:
    """The lines of the source around a place."""
    try:
        path = (folder / spot["file"]).resolve()
        path.relative_to(folder.resolve())
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except (OSError, ValueError, AttributeError):
        return ""
    first = max(0, int(spot["line"]) - 1 - before)
    return "\n".join(line[:180] for line in lines[first:int(spot["line"]) + after])[:1100]


def _top(counts: dict[str, int], limit: int = 12) -> dict[str, int]:
    return dict(sorted(counts.items(), key=lambda kv: -kv[1])[:limit])

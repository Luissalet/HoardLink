"""What the apps remember of a stretch of time, for the yearbook.

Each chosen app is asked its milestones (``GET /api/family/milestones``, :mod:`hoard_link.fam_milestones`). One that does not
answer is told from what the Hub keeps: its things (:mod:`materials`, by the date they were created) and what it said on the
bus about a thing. ``repos`` stands for the git repositories the Hub knows. What came from what is read from the lineage of the
materials and from the references between apps.

An app that is stopped is started, asked and stopped again. Money, health and mail stay out unless the person lets them in:
the apps leave them out themselves, and a net here catches what an app did not mark. Nothing goes out of this computer.
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
import struct
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from typing import Any, Callable, Iterable, Optional
from urllib.parse import urlencode

from .. import fam_materials as fm
from .. import fam_milestones as ms
from .facets import Reply
from .repos import run_git

logger = logging.getLogger("hoard_hub.yearbook")

REPOS = "repos"
REPOS_NAME = {"es": "Código", "en": "Code"}
#: Apps whose whole matter is money: they count only when money is let in.
MONEY_APPS = frozenset({"ledger", "midas"})
#: Listed, and not marked beforehand: papers, other people, looking for work, business.
ASIDE = frozenset({"kafka", "people", "jobhunter", "mercator", "coase", "tantalus"})
#: Apps with nothing of the person's life in them.
MACHINERY = frozenset({"prometheus", "talos", "cassandra", "galton", "hub", "faustus"})
_MONEY = re.compile(r"\b(factura|nomina|recibo|hipoteca|prestamo|impuesto|renta|iva|irpf|extracto|transferencia|multa|seguro|presupuesto|invoice|payslip|receipt|mortgage|loan|"
                    r"tax(?:es)?|salary|insurance)s?\b")
_HEALTH = re.compile(r"\b(medic[oa]|clinica|analitica|hospital|psicolog\w*|psiquiatr\w*|terapeuta|diagnostico|sintoma|vacuna|dentista|fisioterap\w*|ambulatorio|medicamento|prescripcion|"
                     r"doctor|clinic|blood test|diagnosis|symptom|vaccine|dentist|prescription|therapist)s?\b")
_NETTED = frozenset({"document", "deadline", "task", "expense", "page", "link", "contact", "product", "item", "table", "data", "quote"})
#: The last word of an event -> what happened.
_VERBS = {"created": "made", "added": "arrived", "finished": "finished", "completed": "finished", "published": "published", "started": "started", "delivered": "arrived",
          "printed": "made", "passed": "learned", "read": "read"}
START_TOGETHER = 2


def private_of(app: str, row: dict[str, Any]) -> str:
    """``money``, ``health`` or ``mail`` when a row is of that, whoever forgot to say it."""
    if row.get("about") in ms.ABOUT:
        return row["about"]
    kind = str(row.get("type") or "").split("/")[0]
    if app in MONEY_APPS or kind == "expense":
        return "money"
    if row.get("kind") in ("mail", "message", "thread_mail"):
        return "mail"
    if kind in _NETTED:
        text = fm._fold(row.get("title"))
        if _HEALTH.search(text):
            return "health"
        if kind != "page" and _MONEY.search(text):
            return "money"
    return ""


def picture_size(data: bytes) -> tuple[int, int]:
    """Width and height out of the first bytes of a PNG, JPEG, GIF or WebP; ``(0, 0)`` when it is none of them."""
    try:
        if data[:8] == b"\x89PNG\r\n\x1a\n":
            return struct.unpack(">II", data[16:24])
        if data[:3] == b"GIF":
            return struct.unpack("<HH", data[6:10])
        if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
            if data[12:16] == b"VP8X":
                return 1 + int.from_bytes(data[24:27], "little"), 1 + int.from_bytes(data[27:30], "little")
            if data[12:16] == b"VP8L":
                bits = int.from_bytes(data[21:25], "little")
                return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
            wide, high = struct.unpack("<HH", data[26:30])
            return wide & 0x3FFF, high & 0x3FFF
        if data[:2] == b"\xff\xd8":
            at, turned = 2, False
            while at + 9 < len(data):
                if data[at] != 0xFF:
                    at += 1
                    continue
                mark = data[at + 1]
                if mark in (0xD8, 0x01) or 0xD0 <= mark <= 0xD7 or mark == 0xFF:
                    at += 1 if mark == 0xFF else 2
                    continue
                size = struct.unpack(">H", data[at + 2:at + 4])[0]
                if mark == 0xE1 and data[at + 4:at + 10] == b"Exif\0\0":
                    turned = _turned(data[at + 10:at + 2 + size])
                if 0xC0 <= mark <= 0xCF and mark not in (0xC4, 0xC8, 0xCC):
                    high, wide = struct.unpack(">HH", data[at + 5:at + 9])
                    return (high, wide) if turned else (wide, high)
                at += 2 + size
    except (struct.error, IndexError):
        pass
    return 0, 0


def _turned(exif: bytes) -> bool:
    """A photo taken with the camera on its side (EXIF orientation 5 to 8): the browser shows it upright."""
    order = "<" if exif[:2] == b"II" else ">"
    start = struct.unpack(order + "I", exif[4:8])[0]
    for i in range(struct.unpack(order + "H", exif[start:start + 2])[0]):
        tag, _kind, _n, value = struct.unpack(order + "HHIH", exif[start + 2 + 12 * i:start + 12 + 12 * i])
        if tag == 0x0112:
            return 5 <= value <= 8
    return False


class Gatherer:
    def __init__(self, hub: Any):
        self.hub = hub

    @property
    def materials(self) -> Any:
        return self.hub.facet("materials")

    # -- who can tell something --------------------------------------------------------------------------------------------
    def answers(self, app: Any) -> bool:
        """The app declares ``x-family.milestones``."""
        return bool((app.family or {}).get("milestones"))

    def sources(self, first: date, last: date) -> list[dict[str, Any]]:
        """The apps that may have something, with nothing of what they have."""
        span = ms.Span.of(first, last)
        kept = {r["app"]: r["n"] for r in self.materials.rows("SELECT app, count(*) AS n FROM things WHERE created>=? AND created<? GROUP BY app", (span.start_iso, span.end_iso))}
        out = []
        for app in self.hub.apps:
            if app.id in MACHINERY or not (self.answers(app) or kept.get(app.id)):
                continue
            state = self.materials.status(app.id)
            private = "money" if app.id in MONEY_APPS else ""
            out.append({"id": app.id, "name": app.name, "on": not private and app.id not in ASIDE, "private": private, "running": state["running"],
                        "starts": bool(self.answers(app) and not state["running"] and state["can_start"])})
        if self._repos():
            out.append({"id": REPOS, "name": REPOS_NAME, "on": True, "private": "", "running": True, "starts": False})
        return sorted(out, key=lambda a: (not a["on"], str(a["name"]).casefold() if isinstance(a["name"], str) else a["name"]["es"].casefold()))

    def _repos(self) -> list[dict[str, Any]]:
        try:
            return [r for r in self.hub.repos.snapshot().get("repos") or self.hub.repos.discover() if r.get("path") and r.get("name")]
        except Exception:  # noqa: BLE001 - no repositories is an answer
            return []

    # -- asking -------------------------------------------------------------------------------------------------------------
    def gather(self, first: date, last: date, apps: list[str], about: list[str], lang: str, tell: Callable[[str, int, int], None],
               stopped: Callable[[], bool] = lambda: False) -> dict[str, Any]:
        """``{apps, threads, milestones, edges, started}``. ``started`` are the apps this woke: :meth:`rest` stops them once their
        pictures are in."""
        found: dict[str, Any] = {"apps": {}, "threads": [], "milestones": [], "started": []}
        names = {a.id: a.name for a in self.hub.apps} | {REPOS: REPOS_NAME["en" if lang == "en" else "es"]}
        done = 0

        def one(app: str) -> tuple[str, dict[str, Any]]:
            if stopped():
                return app, {"how": "skipped", "threads": [], "milestones": []}
            try:
                return app, self._repos_rows(first, last) if app == REPOS else self._app_rows(app, first, last, about)
            except Exception as exc:  # noqa: BLE001 - one app that fails leaves the others
                logger.exception("the yearbook could not ask %s", app)
                return app, {"how": "failed", "error": str(exc)[:200], "threads": [], "milestones": []}
        with ThreadPoolExecutor(max_workers=START_TOGETHER, thread_name_prefix="yearbook") as pool:
            for app, got in pool.map(one, apps):
                done += 1
                tell(str(names.get(app, app)), done, len(apps))
                found["apps"][app] = {"name": names.get(app, app), "how": got["how"], **({"error": got["error"]} if got.get("error") else {})}
                if got.get("woke"):
                    found["started"].append(got["woke"])
                for part in ("threads", "milestones"):
                    found[part] += [{**r, "app": app, "about": private or None} for r in got[part] if not (private := private_of(app, r)) or private in about]
        found["edges"] = self._edges()
        return found

    def _app_rows(self, app_id: str, first: date, last: date, about: list[str]) -> dict[str, Any]:
        app, facet = self.hub.get(app_id), self.materials
        if app is None:
            return {"how": "missing", "threads": [], "milestones": []}
        woke = None
        if self.answers(app):
            if not facet.status(app_id)["running"]:
                host = facet.host(app_id)
                before = self.hub.stopped_by(host.id)
                error = facet.runner._ensure_running(app_id)
                if error is None:
                    woke = [host.id, before or "agent"]
            query = urlencode({"from": first.isoformat(), "to": last.isoformat(), "about": ",".join(about)})
            status, body = facet.ask(app_id, f"{ms.PATH}?{query}", timeout=45.0)
            if status == 200 and isinstance(body, dict) and body.get("ok"):
                rows = {part: [r for r in body.get(part) or [] if isinstance(r, dict) and fm.parse_uri(r.get("uri")) and r.get("title")] for part in ("threads", "milestones")}
                return {"how": "milestones", "woke": woke, **rows}
        return {"how": "things", "woke": woke, "threads": [], "milestones": self._kept_rows(app_id, first, last)}

    def _kept_rows(self, app_id: str, first: date, last: date) -> list[dict[str, Any]]:
        """What the Hub itself knows of an app: the things created in those dates, and what it said of one on the bus."""
        span, out = ms.Span.of(first, last), {}

        def add(uri: str, kind: str, type_: str, title: str, what: str, at: Any, rank: int) -> None:
            if title and ms.when_of(at) and (uri, what) not in out:
                out[(uri, what)] = {"uri": uri, "kind": kind, "type": type_, "title": " ".join(title.split())[:300], "what": what, "at": ms.when_of(at), "until": None, "of": None,
                                    "note": None, "quote": None, "rank": rank, "first": False, "picture": None, "about": None}
        for r in self.materials.rows("SELECT uri, kind, type, title, created FROM things WHERE app=? AND created>=? AND created<? ORDER BY created", (app_id, span.start_iso, span.end_iso)):
            add(r["uri"], r["kind"], r["type"], r["title"], "arrived" if r["type"] in ("game", "product", "item") else "made", r["created"], 2)
        for event in self.hub.events.query(type=f"{app_id}.*", since_ts=span.start_ts, until_ts=span.end_ts, limit=2000):
            data = event.get("data") or {}
            what, ref = _VERBS.get(str(event.get("type") or "").rsplit(".", 1)[-1]), fm.parse_uri(data.get("uri"))
            if what and ref and ref.app == app_id and isinstance(data.get("title"), str):
                known = next(iter(self.materials.rows("SELECT type, title FROM things WHERE uri=?", (ref.uri,))), None)
                if known:
                    add(ref.uri, ref.kind, known["type"], known["title"], what, event.get("ts"), 3)
        # A date shared by most of what there is, is the day it was imported.
        days = Counter(ms.day_of(r["at"]) for r in out.values())
        crowd = {d for d, n in days.items() if n >= 25 and n > len(out) * .4}
        return [r for r in out.values() if ms.day_of(r["at"]) not in crowd]

    def _repos_rows(self, first: date, last: date) -> dict[str, Any]:
        span = ms.Span.of(first, last)

        def one(repo: dict[str, Any]) -> list[dict[str, Any]]:
            path, name = repo["path"], str(repo["name"])
            log = run_git(path, "log", "--no-merges", "--format=%at", f"--since={span.start_iso}", f"--until={span.end_iso}", timeout=30)
            stamps = [int(x) for x in log.out.split() if x.isdigit()] if log.ok else []
            if not stamps:
                return []
            title = re.sub(r"[-_]+", " ", name).strip()
            title = title[0].upper() + title[1:]
            root = run_git(path, "log", "--max-parents=0", "--format=%at", timeout=30)
            births = [int(x) for x in root.out.split() if x.isdigit()] if root.ok else []
            uri = fm.uri_of("hub", "repo", name)
            rows = [{"thread": True, "uri": uri, "kind": "repo", "type": "code", "title": title, "months": ms.by_month(stamps), "unit": ms.unit_of("commits"), "started": fm.iso(min(births)) if births else None,
                     "last": fm.iso(max(stamps)), "ended": None, "state": "open", "total": len(stamps), "where": None, "first": None, "latest": None, "picture": None, "about": None}]
            tags = run_git(path, "for-each-ref", "refs/tags", "--sort=creatordate", "--format=%(creatordate:unix) %(refname:short)", timeout=15)
            marks = [x.split(" ", 1) for x in tags.out.splitlines() if re.match(r"\d+ v?\d", x)] if tags.ok else []
            marks = [(int(at), tag) for at, tag in marks if span.has(int(at))]
            big = [m for m in marks if re.fullmatch(r"v?\d+(\.0)*", m[1])] or marks[-1:]
            for at, tag in big[:3]:
                version = tag.lstrip("v")
                rows.append({"uri": uri, "kind": "repo", "type": "code", "title": title, "what": "published", "at": fm.iso(at), "until": None, "of": uri,
                             "note": {"es": f"Versión {version}", "en": f"Version {version}"}, "quote": None, "rank": 4 if re.fullmatch(r"1(\.0)*", version) else 3, "first": False, "picture": None, "about": None})
            return rows
        with ThreadPoolExecutor(max_workers=6, thread_name_prefix="yearbook-git") as pool:
            rows = [r for group in pool.map(one, self._repos()) for r in group]
        return {"how": "git", "threads": [{k: v for k, v in r.items() if k != "thread"} for r in rows if r.get("thread")], "milestones": [r for r in rows if not r.get("thread")]}

    def _edges(self) -> list[list[str]]:
        out = [[r["source_uri"], r["result_uri"], "made"] for r in self.materials.rows("SELECT source_uri, result_uri FROM made WHERE source_uri<>'' AND result_uri<>''")]
        refs = self.hub.facet("refs")
        if refs is not None:
            out += [[e["from"], e["to"], e["rel"]] for e in refs.recent(500)]
        return out

    def rest(self, started: Iterable[list[str]]) -> None:
        """Leave the apps as they were."""
        for app_id, by in started:
            try:
                self.hub.stop(app_id, by=by)
            except Exception:  # noqa: BLE001
                logger.exception("could not stop %s again", app_id)

    # -- pictures ---------------------------------------------------------------------------------------------------------------
    def picture(self, key: str, folder: str) -> Optional[dict[str, Any]]:
        """``{file, w, h}`` of a picture kept in ``folder``; ``{}`` when the thing has none worth a page, ``None`` when its app does not
        answer now. ``key`` is the address of a thing, or ``<app>|<address inside the app>``."""
        body, kind = b"", ""
        if "|" in key:
            app, src = key.split("|", 1)
            if not src.startswith(ms.PICTURE_PATH):
                return {}
            status, headers, got = self.materials.fetch(app, src)
            if status is None:
                return None
            if status == 200:
                body, kind = got, headers.get("content-type", "")
        else:
            answer = self.materials.thumb(key)
            if isinstance(answer, Reply) and answer.body:
                body, kind = answer.body, answer.content_type
        kind = kind.split(";")[0].strip().lower()
        suffix = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp", "image/gif": "gif"}.get(kind)
        if not body or not suffix or len(body) > 40_000_000:
            return {}
        wide, high = picture_size(body)
        if wide < 180 or high < 120 or not .2 < wide / high < 5:
            return {}
        body, suffix = lighter(body, suffix, wide, high)
        name = f"{hashlib.sha1(body).hexdigest()[:20]}.{suffix}"
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, name), "wb") as fh:
            fh.write(body)
        return {"file": name, "w": wide, "h": high}


def lighter(body: bytes, suffix: str, wide: int, high: int) -> tuple[bytes, str]:
    """A big photo at the size a page needs (2,000 pixels), when Pillow is here; else as it is."""
    if max(wide, high) <= 2400 and len(body) < 2_500_000:
        return body, suffix
    try:
        from io import BytesIO
        from PIL import Image, ImageOps
        with Image.open(BytesIO(body)) as picture:
            picture = ImageOps.exif_transpose(picture)
            picture.thumbnail((2000, 2000))
            out = BytesIO()
            picture.convert("RGB").save(out, "JPEG", quality=88)
            return out.getvalue(), "jpg"
    except Exception:  # noqa: BLE001 - no Pillow, or a picture it does not read
        return body, suffix


def year_span(year: int) -> tuple[date, date]:
    return date(year, 1, 1), date(year, 12, 31)


def month_span(year: int, month: int) -> tuple[date, date]:
    after = date(year + month // 12, month % 12 + 1, 1)
    return date(year, month, 1), after - timedelta(days=1)


def now_iso() -> str:
    return fm.iso(time.time()) or datetime.now().isoformat()

"""Yesterday's version of every app, one button away.

:mod:`rollback` takes one photo of the apps before a big update and puts any of them back. This facet is its place in the
Hub: what would go out of sight by going back, the button, what is happening and the way to undo it; and for an app that
does not start with its new version, going back by itself.

**The change runs outside the Hub**, in the program the photo carries, so it ends its work if the Hub closes, and the Hub
can go back too. It asks the Hub to stop and start the app; what it does is in ``returns/<job>/job.json``.

**The first time with a newer version**, tomorrow or in ten days, ``Hub.start`` asks here before opening the app
(:meth:`YesterdayFacet.before_start`): the photo gets what the app did since it was taken, and is closed. An app that stays on
its version keeps its photo open.

**An app that does not start.** ``Hub.start`` and the app host say here how each start went (there is no other watch). When
an app whose code changed since the photo fails, it is tried twice more; three failures in a row put it back, once, and the
front page says so with what failed. Only the code goes back when the tables have the shape they had; otherwise the data
goes too, and the present data is set aside. An app that has already worked for a while with its new version is never put
back without asking: there may be things of the person in it. The front page says it instead, with the button.

**An app of a Spark** has its photo there. A Spark that is off is not an error of the others: what is missing is taken before
new code is sent to it (:meth:`YesterdayFacet.before_deploy`), and how a change ended is asked again when it is back.

``GET /api/yesterday`` · ``GET /api/yesterday/app?id=`` · ``GET /api/yesterday/job?id=`` ·
``POST /api/yesterday/back {app, parts?}`` · ``POST /api/yesterday/undo {app}`` · ``POST /api/yesterday/check {apps?}`` ·
``POST /api/yesterday/seen {id}`` · ``POST /api/yesterday/delete {confirm: true}``
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
import threading
import time
from typing import Any, Optional

from ..atomic import read_json, write_json_atomic
from . import procs
from . import rollback as rb
from . import rollback_apps as apps
from . import rollback_remote as remote
from .facets import Facet, Request, deny_anonymous, deny_unless_hub
from .isolation import passive_error
from .registry import App

logger = logging.getLogger("hoard_hub.yesterday")

FILE_NAME = "yesterday.json"
FAILURES = 3
RETRY_S = 4.0
#: An app that has worked this long with its new version is not put back without asking.
GOOD_S = 600.0
KEEP_NEWS = 30
CHECK_PHOTO_S = 6 * 3600
#: How long a start waits for the last look at the data of an app, and how often a Spark that was off is asked again.
LOOK_S = 90.0
ASK_AGAIN_S, ASK_TIMES = 120.0, 60
#: Starts that fail for something that yesterday's version would not change.
NOT_THE_VERSION = re.compile(r"manually stopped|unknown app|explicitly|placement|answers as|answers but not|is taken|not launchable|"
                             r"executable not found|working directory|unresolved placeholders|no process launch hint", re.I)


def _text(es: str, en: str) -> dict[str, str]:
    return {"es": es, "en": en}


class YesterdayFacet(Facet):
    id = "yesterday"
    ui_scripts = ("yesterday_apps.js",)

    def __init__(self, hub: Any):
        super().__init__(hub)
        self.path = os.path.join(hub.config.data_dir, FILE_NAME)
        raw = read_json(self.path)
        raw = raw if isinstance(raw, dict) else {}
        self.state: dict[str, Any] = {"failures": raw.get("failures") or {}, "worked": raw.get("worked") or {}, "news": raw.get("news") or []}
        self._lock = threading.RLock()
        self._closed = threading.Event()
        self._cache: tuple[float, Optional[dict[str, Any]]] = (0.0, None)
        self._lost: dict[str, dict[str, Any]] = {}              # app -> {"key", "at", "result" | "working"}
        self._away: dict[str, dict[str, Any]] = {}              # changes of an app of a Spark: job -> what is known here
        self._check: Optional[dict[str, Any]] = None
        self._timers: list[threading.Timer] = []
        self._until: dict[str, float] = {}                      # apps being tried again or going back, and until when at most

    # -- life ----------------------------------------------------------------------------------------------------------
    def start(self) -> None:
        if not getattr(self.hub.config, "isolated", False):
            threading.Thread(target=self._keep, name="hub-yesterday", daemon=True).start()

    def close(self) -> None:
        self._closed.set()
        for timer in self._timers:
            timer.cancel()

    def _keep(self) -> None:
        """Once the Hub is up: finish what was cut half way. From time to time: delete the photo when its days are over."""
        if self._closed.wait(20):
            return
        while True:
            try:
                photo = rb.Photo.here()
                if photo is not None and ((own := photo.app("hub")) is None or self._same_app(own)):
                    if (commit := self._loaded(photo, "hub")) is not None:
                        photo.close("hub", commit)
                        self._worked("hub")
                    if any(j["phase"] in rb.LIVE and not apps.still_at_it(j.get("by")) for j in photo.jobs()):
                        self._spawn(photo, ["repair"], f"repair-{int(time.time())}")
                    elif rb.expired(photo) or photo.info().get("gone") and photo.info().get("elsewhere"):
                        left = remote.delete(photo) if photo.info().get("elsewhere") else []
                        logger.info("the photo of %s has expired: %s %s", photo.root, rb.delete(photo, everything=False), left)
                        self.forget()
            except Exception:  # noqa: BLE001 - it is looked at again later
                logger.exception("the photo could not be looked after")
            if self._closed.wait(CHECK_PHOTO_S):
                return

    def _save(self) -> None:
        try:
            write_json_atomic(self.path, self.state)
        except OSError:
            logger.exception("Could not save %s", self.path)

    def forget(self) -> None:
        with self._lock:
            self._cache = (0.0, None)
            self._lost.clear()

    # -- what there is -------------------------------------------------------------------------------------------------
    def overview(self, fresh: bool = False) -> dict[str, Any]:
        """The photo and a row for each app: its version then and now, and whether it is on yesterday's."""
        with self._lock:
            at, seen = self._cache
            if seen is not None and not fresh and time.monotonic() - at < 4:
                return seen
        photo = rb.Photo.here()
        if photo is None:
            out: dict[str, Any] = {"ok": True, "photo": None, "apps": []}
        else:
            info = photo.info()
            rows = [rb.app_status(photo, rec) for a in photo.ids() if (rec := photo.app(a))]
            for app_id, place in (info.get("elsewhere") or {}).items():
                if info.get("gone") and not place.get("standing"):
                    continue
                known = place.get("row") or {}
                rows.append({**known, "id": app_id, "name": place["name"], "state": place.get("state"), "where": place["ssh"],
                             "changed": known.get("changed", True), "on_yesterday": bool(place.get("standing")),
                             "taken": known.get("taken") or info.get("taken"), "modules": [], "unsure": bool(place.get("unsure")),
                             "running": next((j for j in self._away.values() if j["app"] == app_id and j["phase"] == "running"), None)})
            for row in rows:
                row["failures"] = (self.state["failures"].get(row["id"]) or {}).get("count") or 0
            kept = {k: info.get(k) for k in ("taken", "expires", "stored", "cut")} | {"root": str(photo.root)}
            out = {"ok": True, "photo": None if info.get("gone") else kept, "apps": rows, "check": self._check}
        out["news"] = [n for n in self.state["news"] if not n.get("seen")]
        with self._lock:
            self._cache = (time.monotonic(), out)
        return out

    def _photo_and(self, app_id: str) -> tuple[rb.Photo, Optional[dict[str, Any]], Optional[dict[str, Any]]]:
        """``(photo, its record, where it is)``: the record of an app of this PC, or the Spark of one that lives there."""
        photo = rb.Photo.here()
        if photo is None:
            raise rb.Refused("none", "No hay foto de antes de la actualización.", "There is no photo from before the update.")
        known = self.hub.get(app_id)
        name = known.id if known is not None else app_id
        rec = photo.find(name)
        if rec is not None and not self._same_app(rec):
            rec = None
        place = None if rec is not None else remote.where(photo, name)
        if rec is None and place is None:
            raise rb.Refused("unknown", f"No hay foto de {known.name if known else app_id}.", f"There is no photo of {known.name if known else app_id}.")
        return photo, rec, place

    def details(self, app_id: str, wait: float = 0.0) -> dict[str, Any]:
        """The row of an app and what was done in it since the photo, which is read in the background."""
        try:
            photo, rec, place = self._photo_and(app_id)
        except rb.Refused as exc:
            return {"ok": False, "status": 404, "code": exc.code, "error": exc.en, "error_es": exc.es}
        real = (rec or place)["id"]
        row = next((r for r in self.overview()["apps"] if r["id"] == real), {})
        key = str((row.get("standing") or {}).get("id") or row.get("on_yesterday"))
        with self._lock:
            known = self._lost.get(real)
            if known is None or known["key"] != key or "result" in known and time.time() - known["at"] > 60:
                known = self._lost[real] = {"key": key, "at": time.time(), "done": threading.Event()}
                threading.Thread(target=self._look, args=(photo, real, place is not None, known), name="hub-yesterday-look", daemon=True).start()
        if wait:
            known["done"].wait(wait)
        return {"ok": True, "photo": self.overview()["photo"], "app": {**row, "since": self._since(rec) if rec and row.get("changed") else None},
                "lost": known.get("result")}

    @staticmethod
    def _since(rec: dict[str, Any]) -> Optional[dict[str, Any]]:
        """How much the program changed since the photo: how many commits, and when the last one was."""
        folder = rec["sheet"]["folder"]
        if not apps.is_repo(folder) or not rec.get("code"):
            return None
        try:
            return {"count": int(apps.git(folder, "rev-list", "--count", f"{rec['code']['commit']}..HEAD").strip() or 0),
                    "at": int(apps.git(folder, "log", "-1", "--format=%ct").strip())}
        except (apps.CodeError, OSError, ValueError):
            return None

    def _look(self, photo: rb.Photo, app_id: str, away: bool, into: dict[str, Any]) -> None:
        try:
            result = remote.order(photo, app_id, "lost", timeout=120) if away else rb.lost(photo, app_id)
            if away and result.get("ok"):
                self._heard(photo, app_id, result)
            if result.get("ok"):
                from .rollback_lost import sentences
                result["lines"] = {lang: sentences(result, lang) for lang in ("es", "en")}
        except rb.Refused as exc:
            result = {"ok": False, "error": exc.en, "error_es": exc.es}
        except Exception as exc:  # noqa: BLE001 - going back is still possible without knowing this
            logger.exception("what changed in %s could not be read", app_id)
            result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:200]}
        into["result"] = result
        into["done"].set()

    # -- the change ----------------------------------------------------------------------------------------------------
    def change(self, app_id: str, what: str, parts: Any = None, *, why: str = "person", reason: str = "") -> dict[str, Any]:
        if getattr(self.hub.config, "isolated", False):
            return passive_error()
        known = self.hub.get(app_id)
        try:
            photo, rec, place = self._photo_and(app_id)
            parts = [p for p in (parts or ["code", "data"]) if p in ("code", "data")]
            if not parts:
                raise rb.Refused("nothing", "Elige el programa, los datos o las dos cosas.", "Choose the program, the data or both.")
            real = (rec or place)["id"]
            row = next((r for r in self.overview(fresh=True)["apps"] if r["id"] == real), {})
            if row.get("running"):
                raise rb.Refused("busy", "Ya está cambiando de versión.", "It is already changing version.")
            if what == "undo" and not row.get("on_yesterday"):
                raise rb.Refused("not_back", f"{row.get('name')} no está en la versión de ayer.", f"{row.get('name')} is not on yesterday's version.")
            if what == "back" and row.get("on_yesterday"):
                return {"ok": True, "already": True, "app": real}
        except rb.Refused as exc:
            return {"ok": False, "status": 409, "code": exc.code, "error": exc.en, "error_es": exc.es}
        job = f"{real}-{time.strftime('%Y%m%d-%H%M%S')}"
        only = [] if len(parts) == 2 else ["--only", parts[0]]
        stopped = why != "auto" and known is not None and self.hub.automation_blocked(known.id)     # off on purpose: it stays off
        args = [what, real, *(only if what == "back" else []), "--job", job, "--why", why, *([] if stopped else ["--leave", "up"]),
                *(["--reason", reason[:500]] if reason else [])]
        if place is not None:
            self._away[job] = {"id": job, "app": real, "what": what, "phase": "running", "at": time.time()}
            threading.Thread(target=self._change_away, args=(photo, real, job, args), name="hub-yesterday-away", daemon=True).start()
        else:
            self._spawn(photo, args, job, hub=real != "hub")
        if why != "auto":
            self.seen(real)                                     # somebody is seeing to it
        self.forget()
        return {"ok": True, "app": real, "job": job, "what": what, "parts": parts}

    def _spawn(self, photo: rb.Photo, args: list[str], job: str, *, hub: bool = True) -> None:
        """Run the program the photo carries, on its own: neither closing the Hub nor changing its code cuts it."""
        out = photo.root / "said" / f"{job}.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        command = [sys.executable, str(photo.root / "run.py"), *args, "--json",
                   *(["--hub", self.hub.config.url, "--token-file", self.hub.config.token_file] if hub else [])]
        env = {k: v for k, v in os.environ.items() if k.upper() not in ("HOARD_HUB_TOKEN", "PYTHONPATH")}
        with open(out, "wb") as said, open(str(out) + ".log", "wb") as log:
            process = procs.spawn_detached(command, cwd=str(photo.root), env=env, stdin=procs.subprocess.DEVNULL, stdout=said, stderr=log,
                                           close_fds=True, **procs._detached_kwargs())
        threading.Thread(target=process.wait, name="hub-yesterday-wait", daemon=True).start()

    def _change_away(self, photo: rb.Photo, app_id: str, job: str, args: list[str]) -> None:
        result = remote.order(photo, args[1], args[0], *args[2:], timeout=2400)
        if result.get("ok"):
            self._note_away(photo, app_id, standing=args[0] == "back", unsure=False)
        elif result.get("reached"):                             # it may have ended well: ask until it answers
            self._note_away(photo, app_id, unsure=True)
            self._later(ASK_AGAIN_S, self._ask_again, app_id, 1)
        self._away[job].update(phase="done" if result.get("ok") else "failed", done_at=time.time(), log=result.get("log") or [],
                               error=None if result.get("ok") else _text(result.get("error_es") or "", result.get("error") or ""))
        self.forget()

    def _note_away(self, photo: rb.Photo, app_id: str, **what: Any) -> None:
        def write(info: dict[str, Any]) -> None:
            if app_id in (info.get("elsewhere") or {}):
                info["elsewhere"][app_id].update(what)
        photo.note(write)

    def _heard(self, photo: rb.Photo, app_id: str, answer: dict[str, Any]) -> None:
        """What a Spark said about one of its apps is what counts, whatever this side believed."""
        self._note_away(photo, app_id, standing=bool(answer.get("on_yesterday")), unsure=False, row=answer.get("row") or {})
        with self._lock:
            self._cache = (0.0, None)

    def _ask_again(self, app_id: str, times: int) -> None:
        photo = rb.Photo.here()
        if photo is None or remote.where(photo, app_id) is None:
            return
        answer = remote.order(photo, app_id, "lost", timeout=120)
        if answer.get("ok"):
            self._heard(photo, app_id, answer)
        elif times < ASK_TIMES:
            self._later(ASK_AGAIN_S, self._ask_again, app_id, times + 1)

    def holds(self, app_id: str) -> bool:
        """Whether an app of a Spark is on yesterday's version on purpose: a deployment must leave it there."""
        photo = rb.Photo.here()
        return bool(photo and ((photo.info().get("elsewhere") or {}).get(app_id) or {}).get("standing"))

    def before_deploy(self, app_id: str, host: str, say: Any) -> None:
        """New code is about to go to an app of a Spark: its photo gets what it did until now, or is taken if that Spark was off
        when the others were. Without it nothing is sent: :class:`rollback.Refused` says why."""
        photo = rb.Photo.here()
        place = (photo.info().get("elsewhere") or {}).get(app_id) if photo else None
        if photo is None or place is None or place["ssh"] != host or place.get("closed") or photo.info().get("gone"):
            return
        had = place.get("state") in ("whole", "partial")
        say(f"{app_id}: " + ("repasando la foto de sus datos" if had else "haciendo la foto de sus datos"))
        got = remote.take(photo, host, [remote.stack_sheet(app_id)], root=place["root"], second=had, say=lambda _t: None)
        state = (got.get("apps") or {}).get(app_id) or (place["state"] if had and got.get("ok") else None)
        if state in ("whole", "partial"):
            self._note_away(photo, app_id, closed=time.time())
        elif not had:
            raise rb.Refused("no_photo", f"No se ha podido hacer la foto de los datos de {app_id} ({got.get('said') or state}). No envío el código nuevo.",
                             f"The photo of the data of {app_id} could not be taken ({got.get('said') or state}). The new code is not sent.")
        else:
            say(f"{app_id}: se queda la foto de antes ({got.get('said') or state})")
        self.forget()

    def job(self, job_id: str) -> dict[str, Any]:
        """How a change goes, for whoever asked for it."""
        if job_id in self._away:
            return {"ok": True, "job": self._away[job_id]}
        photo = rb.Photo.here()
        if photo is None or not re.fullmatch(r"[\w.-]+", job_id):
            return {"ok": False, "status": 404, "error": "unknown job", "error_es": "no existe ese cambio"}
        record = read_json(photo.root / "returns" / job_id / "job.json")
        said = photo.root / "said" / f"{job_id}.json"
        if isinstance(record, dict):
            brief = rb._brief(record)
            if record["phase"] in rb.LIVE and not apps.still_at_it(record.get("by")) and time.time() - (record.get("steps") or [[0]])[-1][0] > 5:
                brief["phase"] = "cut"
            return {"ok": True, "job": brief}
        if not said.is_file():
            return {"ok": False, "status": 404, "error": "unknown job", "error_es": "no existe ese cambio"}
        lines = said.read_text(encoding="utf-8", errors="replace").strip().splitlines()
        try:
            answer = json.loads(lines[-1]) if lines else None
        except ValueError:
            answer = None
        if answer is not None and not answer.get("ok"):         # refused before it began
            return {"ok": True, "job": {"id": job_id, "phase": "failed", "error": _text(answer.get("error_es") or "", answer.get("error") or "")}}
        if answer is None and time.time() - said.stat().st_mtime > 30:
            tail = apps.tail(str(said) + ".log", 6)
            return {"ok": True, "job": {"id": job_id, "phase": "failed", "error": _text(rb.cause(tail), rb.cause(tail)), "log": tail}}
        return {"ok": True, "job": {"id": job_id, "phase": "stopping"}}

    def placed_failed(self, app_id: str, say: Any) -> bool:
        """The new code of an app of a Spark is there and its service falls again and again: back to yesterday's, once."""
        photo = rb.Photo.here()
        place = remote.where(photo, app_id) if photo else None
        if photo is None or place is None or not place.get("closed") or place.get("standing") or place.get("tried"):
            return False
        self._note_away(photo, app_id, tried=time.time())
        try:
            log = remote.ssh(place["ssh"], f"journalctl --user -u {app_id}.service -n 40 --no-pager -o cat", timeout=30).splitlines()
        except OSError:
            log = []
        cause = rb.cause(log) or "it does not answer"
        say(f"{app_id}: no arranca con la versión nueva ({cause}); vuelve a la de ayer")
        fits = remote.order(photo, app_id, "lost", timeout=300).get("fits")
        job: dict[str, Any] = {}
        for parts in [["code"], ["code", "data"]] if fits else [["code", "data"]]:
            asked = self.change(app_id, "back", parts, why="auto", reason=cause)
            job = self._wait(asked["job"], 2400) if asked.get("ok") and asked.get("job") else asked
            if job.get("phase") == "done":
                self._tell(app_id, photo, "back", cause, job)
                return True
        self._tell(app_id, photo, "neither", cause, job)
        return False

    # -- an app that does not start --------------------------------------------------------------------------------------
    def _same_app(self, rec: dict[str, Any]) -> bool:
        """Whether the app of this Hub is the one of the photo, and not a copy of it that another Hub has for a test."""
        mine = self.hub.config.data_dir if rec["id"] == "hub" else getattr(self.hub.get(rec["id"]), "folder", None)
        theirs = rec["data"][0]["path"] if rec["id"] == "hub" and rec.get("data") else rec["sheet"]["folder"]
        return not mine or bool(rec["sheet"].get("unit")) or os.path.normcase(os.path.abspath(mine)) == os.path.normcase(os.path.abspath(theirs))

    def _loaded(self, photo: rb.Photo, app_id: str) -> Optional[str]:
        """The commit this app has now, when it is newer than the one of the photo; None when there is nothing to go back from."""
        rec = photo.app(app_id)
        if rec is None or rec.get("state") not in ("whole", "partial") or not rec.get("code") or not self._same_app(rec):
            return None
        commit = apps.version_of(rec["sheet"])
        return commit if commit and not apps.same_code(rec["sheet"]["folder"], rec["code"]["commit"], commit) else None

    def before_start(self, app: App) -> None:
        """An app is about to be opened, by whatever way. If this machine went off while its version was changing, its files are
        put right first. If it is the first time with a newer version, its photo gets what it did until now and is closed."""
        try:
            photo = rb.Photo.here()
            rec = photo.app(app.id) if photo else None
            if photo is None or rec is None or not self._same_app(rec) or self._changing(app.id):
                return
            if rb.mend(app.id) is not None:
                logger.warning("%s was cut while its version was changing: it is as it was before", app.id)
            commit = self._loaded(photo, app.id)
            if commit is None or photo.closed(app.id):
                return
            now = procs.health(app)
            if now.state == "foreign" or now.state == "healthy" and not now.asleep:
                return                                          # it is running, with the version it was opened with
            look = threading.Thread(target=self._last_look, args=(photo, app.id, commit), name="hub-yesterday-last-look", daemon=True)
            look.start()
            look.join(LOOK_S)
        except Exception:  # noqa: BLE001 - the app is opened anyway, and the photo it had is still there
            logger.exception("the photo of %s could not be looked at before opening it", app.id)

    def _last_look(self, photo: rb.Photo, app_id: str, commit: str) -> None:
        try:
            seen = rb.last_look(photo, app_id, commit)
            if seen and seen.get("second"):
                logger.warning("the photo of %s stays as it was first taken: %s", app_id, seen.get("error") or seen["second"])
        except Exception:  # noqa: BLE001
            logger.exception("the last look at the data of %s failed", app_id)
        photo.close(app_id, commit)
        self.forget()

    def before_hosting(self, found: list[App]) -> None:
        """The same for the apps that the app host opens by itself when somebody asks for them."""
        photo = rb.Photo.here()
        if photo is None:
            return
        todo = [a for a in found if photo.app(a.id) and not photo.closed(a.id) and self._loaded(photo, a.id)
                or any(j["phase"] in rb.LIVE for j in photo.jobs(a.id))]
        workers = [threading.Thread(target=lambda part=todo[n::4]: [self.before_start(a) for a in part], daemon=True) for n in range(min(4, len(todo)))]
        for worker in workers:
            worker.start()
        deadline = time.monotonic() + 2 * LOOK_S
        for worker in workers:
            worker.join(max(0.0, deadline - time.monotonic()))

    def _worked(self, app_id: str) -> None:
        """It started. It only counts if it was opened with the version it has now: another one may still be running from before."""
        self._until.pop(app_id, None)
        photo = rb.Photo.here()
        if photo is None or photo.closed(app_id) is None or (commit := self._loaded(photo, app_id)) is None:
            return
        with self._lock:
            if self.state["failures"].pop(app_id, None) is not None or app_id not in self.state["worked"]:
                self.state["worked"].setdefault(app_id, {"since": time.time(), "commit": commit})
                self._save()

    def started(self, app: App, result: dict[str, Any]) -> None:
        """How a start of ``Hub.start`` went. It never waits: whoever asked for the start is waiting for its answer."""
        try:
            if rb.Photo.here() is None or self._changing(app.id):
                return
            if result.get("ok") and (result.get("ready") or result.get("already")) and not result.get("asleep"):
                self._worked(app.id)
            elif result.get("ok") and result.get("pid") and not result.get("ready"):
                self._later(max(10.0, float(app.launch.readiness_timeout_s if app.launch else 30)), self._look_again, app.id, int(result["pid"]), 1)
            elif not result.get("ok"):
                self._failed(app.id, str(result.get("error") or ""), [str(x) for x in result.get("log_tail") or []])
        except Exception:  # noqa: BLE001 - a start is never spoiled by who looks at it
            logger.exception("the start of %s could not be noted", app.id)

    def hosted(self, rows: list[dict[str, Any]]) -> None:
        """The app host's look at its apps: one that nobody could load by any way has failed once."""
        for row in rows:
            error = str(row.get("error") or "")
            if row.get("state") != "asleep" or not error.startswith("it does not start"):
                if row.get("state") in ("loaded", "alone") and row["id"] not in self.state["worked"]:
                    self._worked(row["id"])
                continue
            with self._lock:
                known = self.state["failures"].get(row["id"]) or {}
            if not known.get("count"):
                log = apps.tail(os.path.join(self.hub.config.logs_dir, f"{row['id']}.log"))
                self._failed(row["id"], error, log)

    def _changing(self, app_id: str) -> bool:
        photo = rb.Photo.here()
        return photo is not None and any(j["phase"] in rb.LIVE and apps.still_at_it(j.get("by")) for j in photo.jobs(app_id))

    def _later(self, seconds: float, call: Any, *args: Any) -> None:
        def run() -> None:
            if not self._closed.is_set():
                try:
                    call(*args)
                except Exception:  # noqa: BLE001
                    logger.exception("a look at an app failed")
        self._timers = [t for t in self._timers if t.is_alive()]
        timer = threading.Timer(seconds, run)
        timer.daemon = True
        self._timers.append(timer)
        timer.start()

    def _look_again(self, app_id: str, pid: int, times: int) -> None:
        """A start nobody waited for: did it get there?"""
        app = self.hub.get(app_id)
        if app is None or self._changing(app_id):
            return
        if procs.health(app).state == "healthy":
            self._worked(app_id)
        elif procs.pid_running(pid) and times < 3:
            self._later(30.0, self._look_again, app_id, pid, times + 1)
        elif not self.hub.automation_blocked(app_id):
            self._failed(app_id, "it did not answer in time", apps.tail(os.path.join(self.hub.config.logs_dir, f"{app_id}.log")))

    def _failed(self, app_id: str, error: str, log: list[str]) -> None:
        if NOT_THE_VERSION.search(error):
            return
        photo = rb.Photo.here()
        commit = self._loaded(photo, app_id) if photo else None
        if photo is None or commit is None or photo.standing(app_id):
            return
        cause = rb.cause(log) or error
        with self._lock:
            known = self.state["failures"].get(app_id) or {}
            if known.get("commit") != commit:
                known = {"commit": commit, "count": 0}
            if known.get("over"):                               # this version has already been answered: once is enough
                return
            known.update(count=known["count"] + 1, cause=cause[:300], at=time.time())
            worked = self.state["worked"].get(app_id)
            asked = worked is not None and time.time() - worked["since"] > GOOD_S
            if known["count"] >= FAILURES:
                known["over"] = True
            self.state["failures"][app_id] = known
            self._save()
            count = known["count"]
        logger.warning("%s did not start with its new version (%d of %d): %s", app_id, count, FAILURES, cause)
        self._until[app_id] = time.monotonic() + (120 if count < FAILURES else 0 if asked else 1800)
        if count < FAILURES:
            self._later(RETRY_S * count, self._try_again, app_id, count)
        elif asked:
            self._tell(app_id, photo, "asks", cause)
        else:
            threading.Thread(target=self._alone, args=(photo, app_id, cause), name="hub-yesterday-alone", daemon=True).start()

    def _try_again(self, app_id: str, count: int) -> None:
        app, host = self.hub.get(app_id), self.hub.facet("app_host")
        if app is None or self.hub.automation_blocked(app_id):
            self._until.pop(app_id, None)
            return
        # An automatic start of a hosted app only opens its address: here it has to load.
        said = self.hub.start(app_id, wait=True, automatic=host is None or not host.hosts(app))
        known = self.state["failures"].get(app_id) or {}
        if known.get("count") == count and not (said.get("ok") and not said.get("ready")):
            self._until.pop(app_id, None)                       # nobody let it start, or it failed for something else

    def _alone(self, photo: rb.Photo, app_id: str, cause: str) -> None:
        """Three failures in a row: back to yesterday's version, and say it once."""
        try:
            same = all(rb.shapes(photo, app_id).values())
        except Exception:  # noqa: BLE001 - not knowing, both go together
            same = False
        tried = [["code"], ["code", "data"]] if same else [["code", "data"]]
        for parts in tried:
            asked = self.change(app_id, "back", parts, why="auto", reason=cause)
            if not asked.get("ok"):
                self._tell(app_id, photo, "stuck", cause, asked)
                return
            job = self._wait(asked["job"])
            if job.get("phase") == "done":
                self._tell(app_id, photo, "back", cause, job)
                return
        self._tell(app_id, photo, "neither", cause, job)

    def _wait(self, job_id: str, limit: float = 1800.0) -> dict[str, Any]:
        deadline = time.monotonic() + limit
        while time.monotonic() < deadline and not self._closed.wait(1.0):
            job = self.job(job_id).get("job") or {}
            if job.get("phase") in ("done", "failed", "cut"):
                return job
        return {}

    def _tell(self, app_id: str, photo: rb.Photo, what: str, cause: str, job: Optional[dict[str, Any]] = None) -> None:
        """One line on the front page and one notice, whatever number of times it failed."""
        known = photo.app(app_id) or remote.where(photo, app_id) or {}
        name = re.sub(r"['’]s Hoard$| ?Hoard$", "", known.get("name") or app_id)
        texts = {"back": _text("ha vuelto a la versión de ayer: no arrancaba", "went back to yesterday's version: it did not start"),
                 "asks": _text("no arranca. Puede volver a la versión de ayer", "does not start. It can go back to yesterday's version"),
                 "neither": _text("no arranca, ni con la versión de ayer", "does not start, not even with yesterday's version"),
                 "stuck": _text("no arranca y no ha podido volver a la versión de ayer", "does not start and could not go back to yesterday's version")}
        item = {"id": f"{app_id}-{int(time.time())}", "app": app_id, "name": name, "what": what, "text": texts[what], "cause": cause[:300], "at": time.time(),
                "job": (job or {}).get("id")}
        with self._lock:
            self.state["news"] = [*self.state["news"], item][-KEEP_NEWS:]
            self._save()
        self._until.pop(app_id, None)
        self.forget()
        self.hub._safe_emit("hub.app.version_failed", {"app": app_id, "what": what, "cause": cause[:300]})
        notify = self.hub.facet("notify")
        if notify is not None:
            from .config import system_language
            lang = getattr(self.hub.config, "language", None) or system_language()
            lang = "es" if str(lang).startswith("es") else "en"
            notify.send(f"{name} {texts[what][lang]}", cause[:300], app="hub", icon_app=app_id, topic="system", thing=f"hoard://hub/version/{app_id}",
                        url=f"{self.hub.config.url}/#hub/apps?version={app_id}", dedupe_key=f"yesterday:{app_id}:{what}:{int(time.time() // 3600)}")

    def attention(self) -> list[dict[str, Any]]:
        """What the front page has to say: each thing once, until somebody looks at it."""
        return [{"kind": "version", "code": f"version_{n['what']}", "app": n["app"], "name": n["name"], "id": n["id"],
                 "text": n["text"], "reason_text": {"es": n["cause"], "en": n["cause"]}, "href": f"#hub/apps?version={n['app']}"}
                for n in self.state["news"] if not n.get("seen")]

    def can_do(self) -> list[dict[str, Any]]:
        """Found by what somebody whose app got worse would say."""
        if self.overview()["photo"] is None:
            return []
        return [{"id": "versions", "does": _text("Volver una app a la versión de ayer", "Put an app back to yesterday's version"), "url": "#hub/apps?versions=1",
                 "words": "deshacer la actualización restaurar como estaba antes va peor no abre no arranca rollback undo the update restore as it was got worse does not open"}]

    def can_start(self, _id: str, _args: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        return {"ok": True, "url": "#hub/apps?versions=1"}

    def waiting(self) -> list[dict[str, Any]]:
        """An app that does not start and may have things of the person made with its new version: what to do is theirs to say."""
        from .waiting import action, row
        return [row(f"version:{n['id']}", "question", _text(f"{n['name']} no arranca", f"{n['name']} does not start"), text=_text(n["cause"], n["cause"]),
                    at=n["at"], app=n["app"], open=f"#hub/apps?version={n['app']}", ref=n["id"],
                    actions=[action("back", _text("Volver a la de ayer", "Go back to yesterday's"), "/api/yesterday/back", {"app": n["app"]}),
                             action("leave", _text("Dejarla así", "Leave it"), "/api/yesterday/seen", {"id": n["id"]})])
                for n in self.state["news"] if n["what"] == "asks" and not n.get("seen")]

    def seen(self, news_id: str) -> dict[str, Any]:
        with self._lock:
            for n in self.state["news"]:
                if news_id in (n["id"], n["app"]):
                    n["seen"] = True
            self._save()
        self.forget()
        return {"ok": True}

    # -- after an update -------------------------------------------------------------------------------------------------
    def check(self, only: Any = None, restart: Optional[bool] = None) -> dict[str, Any]:
        """Open every app once with its new version and its real data, one at a time, and leave it as it was: the ones that do
        not start go back by themselves. One that is running since before the update is only opened again with ``restart``, which
        is what naming the apps means."""
        if getattr(self.hub.config, "isolated", False):
            return passive_error()
        if rb.Photo.here() is None:
            return {"ok": False, "status": 409, "error": "there is no photo", "error_es": "no hay foto"}
        with self._lock:
            if self._check and self._check["running"]:
                return {"ok": True, "check": self._check}
            self._check = {"running": True, "at": time.time(), "done": [], "now": None, "left": 0}
        named = {known.id if (known := self.hub.get(str(a))) is not None else str(a) for a in only} if isinstance(only, list) and only else None
        threading.Thread(target=self._check_all, args=(named, bool(named) if restart is None else restart), name="hub-yesterday-check", daemon=True).start()
        return {"ok": True, "check": self._check}

    def _check_all(self, only: Optional[set[str]], restart: bool) -> None:
        check = self._check or {}
        try:
            photo = rb.Photo.here()
            todo = []
            for app in self.hub.apps:
                rec = photo.app(app.id) if photo else None
                if rec is None or only is not None and app.id not in only or self._loaded(photo, app.id) is None:
                    continue
                why = ("window" if app.kind != "app" else "by_hand" if app.family.get("auto_start") is False else
                       "placed" if self.hub.placement.local_block(app.id) else "stopped" if self.hub.automation_blocked(app.id) else "")
                if why:
                    check["done"].append({"app": app.id, "name": app.name, "result": "skipped", "why": why})
                else:
                    todo.append(app)
            check["left"] = len(todo)
            for app in todo:
                if self._closed.is_set():
                    return
                check["now"] = app.id
                check["done"].append(self._check_one(app, restart))
                check["left"] -= 1
        finally:
            check.update(running=False, now=None, finished=time.time())
            self.forget()

    def _check_one(self, app: App, restart: bool) -> dict[str, Any]:
        t0 = time.monotonic()
        host = self.hub.facet("app_host")
        was = procs.health(app)
        up = was.state == "healthy" and not was.asleep
        watch = self.hub.facet("keepalive")
        remembered = watch is not None and app.id in watch.remembered()
        photo = rb.Photo.here()
        older = up and photo is not None and photo.closed(app.id) is None
        if older and (not restart or isinstance(was.body, dict) and was.body.get("busy")):
            return {"app": app.id, "name": app.name, "result": "older", "why": "busy" if restart else "running", "seconds": 0}
        if older or not up:
            self.hub.restart(app.id) if older else self.hub.start(app.id, wait=True)    # from here it is as when anybody opens it
            while time.monotonic() < self._until.get(app.id, 0.0) and not self._closed.wait(0.5):
                pass
        now = procs.health(app)
        back = photo is not None and photo.standing(app.id) is not None
        row = {"app": app.id, "name": app.name, "result": "back" if back else "ok" if now.state == "healthy" else "down", "seconds": round(time.monotonic() - t0, 1)}
        if row["result"] != "ok":
            row["cause"] = (self.state["failures"].get(app.id) or {}).get("cause") or now.detail
        if not up and not back and now.state == "healthy":      # leave it as it was found
            if host is not None and host.hosts(app):
                host.change({"app": app.id, "action": "sleep"})
            else:
                self.hub.stop(app.id, by="agent")
                self.hub._manual_stop([app.id], False)
                if watch is not None and not remembered:
                    watch.record_stopped([app.id])
        return row

    # -- routes and tools ------------------------------------------------------------------------------------------------
    def get(self, req: Request) -> Optional[Any]:
        if not req.path.startswith("/api/yesterday"):
            return None
        denied = deny_anonymous(req)
        if denied:
            return denied
        if req.path == "/api/yesterday":
            return self.overview(fresh=req.q_bool("fresh"))
        if req.path == "/api/yesterday/app":
            return self.details(str(req.q("id") or ""), wait=min(20.0, float(req.q_int("wait"))))
        if req.path == "/api/yesterday/job":
            return self.job(str(req.q("id") or ""))
        return None

    def post(self, req: Request) -> Optional[Any]:
        if not req.path.startswith("/api/yesterday/"):
            return None
        denied = deny_unless_hub(req)
        if denied:
            return denied
        body = req.body if isinstance(req.body, dict) else {}
        action = req.path.rsplit("/", 1)[-1]
        if action in ("back", "undo"):
            return self.change(str(body.get("app") or ""), action, body.get("parts"))
        if action == "check":
            return self.check(body.get("apps"), body.get("restart") if isinstance(body.get("restart"), bool) else None)
        if action == "seen":
            return self.seen(str(body.get("id") or ""))
        if action == "delete":
            return self.delete(body.get("confirm") is True)
        return None

    def delete(self, confirm: bool) -> dict[str, Any]:
        photo = rb.Photo.here()
        if photo is None:
            return {"ok": True, "already": True}
        standing = [r["name"] for r in self.overview(fresh=True)["apps"] if r.get("on_yesterday")]
        if not confirm:
            return {"ok": False, "status": 409, "code": "confirm", "standing": standing, "error": "Deleting the photo leaves no way back: confirm it.",
                    "error_es": "Sin la foto no se puede volver atrás: confírmalo."}
        try:
            away = remote.delete(photo) if photo.info().get("elsewhere") else []
            result = rb.delete(photo)
        except rb.Refused as exc:
            return {"ok": False, "status": 409, "code": exc.code, "error": exc.en, "error_es": exc.es}
        self.forget()
        return {**result, "ok": result["ok"] and not away, "away": away}

    @classmethod
    def tools(cls) -> list[dict[str, Any]]:
        app = {"type": "string", "description": "App id or name (kafka, writer, faustus, hub…)."}
        return [
            {"name": "hub_yesterday",
             "description": "The photo of every app from before the last big update: when it was taken and expires, each app's version then "
                            "and now, which ones are on yesterday's version and which went back by themselves because they did not start. "
                            "Keywords: versión de ayer, volver atrás, foto, rollback, actualización que falla.",
             "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}, "annotations": {"readOnlyHint": True}},
            {"name": "hub_yesterday_lost",
             "description": "What was done in an app since the photo, and would go out of sight (set aside, not deleted) by going back to "
                            "yesterday's version: new, changed and deleted things with their titles. Read it before hub_yesterday_back.",
             "inputSchema": {"type": "object", "properties": {"app": app}, "required": ["app"], "additionalProperties": False},
             "annotations": {"readOnlyHint": True}},
            {"name": "hub_yesterday_back",
             "description": "Put an app on the version and the data it had before the update. What is there now is set aside first; if "
                            "yesterday's version does not start, everything is left as it was. parts: code, data or both (default). "
                            "Only when the person asks for it. Keywords: volver a la versión de ayer, deshacer actualización.",
             "inputSchema": {"type": "object", "properties": {"app": app, "parts": {"type": "array", "items": {"type": "string", "enum": ["code", "data"]}},
                                                              "wait": {"type": "boolean", "description": "Wait for the end (default true)."}},
                             "required": ["app"], "additionalProperties": False}},
            {"name": "hub_yesterday_undo",
             "description": "Return an app from yesterday's version to its new one, with the data it had when it left it. What was done on "
                            "yesterday's version is set aside.",
             "inputSchema": {"type": "object", "properties": {"app": app, "wait": {"type": "boolean"}}, "required": ["app"], "additionalProperties": False}},
            {"name": "hub_yesterday_check",
             "description": "After an update: open every updated app once with its real data, one at a time, and leave it as it was. The ones "
                            "that fail three times go back to yesterday's version by themselves. One running since before the update is left alone "
                            "(result older) unless it is named in apps or restart is true. wait=false returns at once; ask hub_yesterday.",
             "inputSchema": {"type": "object", "properties": {"apps": {"type": "array", "items": {"type": "string"}}, "restart": {"type": "boolean"}, "wait": {"type": "boolean"}},
                             "additionalProperties": False}},
            {"name": "hub_yesterday_delete",
             "description": "Delete the photo before its day comes. There is no way back afterwards: only with confirm=true, when the person says so.",
             "inputSchema": {"type": "object", "properties": {"confirm": {"type": "boolean"}}, "required": ["confirm"], "additionalProperties": False}},
        ]

    def handlers(self) -> dict[str, Any]:
        def strip(r: dict[str, Any]) -> dict[str, Any]:
            return {k: v for k, v in r.items() if k != "status"}

        def change(what: str, a: dict[str, Any]) -> dict[str, Any]:
            asked = self.change(str(a.get("app") or ""), what, a.get("parts"), why="agent")
            if not asked.get("ok") or asked.get("already") or a.get("wait") is False:
                return strip(asked)
            job = self._wait(asked["job"], 900)
            return {**asked, "ok": job.get("phase") == "done", "job": job}

        def check(a: dict[str, Any]) -> dict[str, Any]:
            asked = self.check(a.get("apps"), a.get("restart"))
            while asked.get("ok") and a.get("wait", True) and (self._check or {}).get("running") and not self._closed.wait(1.0):
                pass
            return strip({**asked, "check": self._check})

        return {"hub_yesterday": lambda _a: self.overview(fresh=True),
                "hub_yesterday_lost": lambda a: strip(self.details(str(a.get("app") or ""), wait=60.0)),
                "hub_yesterday_back": lambda a: change("back", a), "hub_yesterday_undo": lambda a: change("undo", a),
                "hub_yesterday_check": check, "hub_yesterday_delete": lambda a: strip(self.delete(a.get("confirm") is True))}


__all__ = ["YesterdayFacet"]
